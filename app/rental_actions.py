"""State changes before handover. All reads and writes here use the same SQLite transaction."""

import json

from . import access
from . import rental_cart as cart
from . import schedule as sc
from .booking_core import (
    assigned,
    booking,
    booking_label,
    commit,
    key,
    name,
    notice,
    opening_pending,
    record,
)
from .common import (
    OTHER,
    Problem,
    bad,
    conflict,
    deny,
    field_errors,
    iso,
    limited,
    only,
    organization_names,
    packed,
    require_version,
    strings,
)

STAFF = {
    "approve",
    "approve_take",
    "take",
    "assign",
    "release",
    "transfer",
    "answer_transfer",
    "confirm",
    "propose",
    "keep_time",
    "decline",
    "correct",
    "cancel_staff",
}
SLOTS = ("opener", "receiver")
CORRECTION_TIME = 8 * 3600


def extras(c, b, room):
    needs = b.get("needs", [])
    if (
        not strings(needs)
        or len(set(needs)) != len(needs)
        or set(needs) - set(sc.settings(c)[room]["needs"])
    ):
        field_errors({"needs": "Проверь выбранные потребности студии."})
    assist = limited(
        b.get("assistance", ""),
        400,
        "assistance",
        multiline=True,
        required=bool({"Помощь Media Tech", "Другое"} & set(needs)),
    )
    return {"needs": needs, "assistance": assist if needs else ""}


def alert_team(c, row, message):
    route = f"booking/{row['id']}"
    target = sc.settings(c)[row["kind"]].get("approval", "admin")
    for r in c.all("SELECT user_id,staff FROM grants WHERE staff!='none'"):
        if r["user_id"] != c.uid and (target == "admin" or r["staff"] == "senior"):
            c.notify(
                f"booking:decision:{row['id']}:{row['version']}",
                r["user_id"],
                f"{booking_label(row)} · {message}",
                route,
                staff=True if target == "senior" else "admin",
            )


def create(c, b):
    access.allow(c, "member")
    kind = b.get("kind")
    if kind not in sc.KINDS:
        bad()
    gear = kind == "equipment"
    only(b, "kind", *cart.COMMON, *((*cart.GEAR, "draftVersion") if gear else cart.ROOM))
    title = limited(b.get("title", ""), 100, "title", required=True)
    note = limited(b.get("note", ""), 400, "note", multiline=True)
    org = limited(b.get("org", ""), 120, "org", required=True)
    profile = json.loads(c.me["profile"])
    organizations = organization_names(profile)
    # Older clients submit the picker code. A new draft holds the actual name,
    # so a later profile change cannot silently reassign an event.
    if org == OTHER and OTHER in profile["org"]:
        org = profile.get("other") or org
    if org not in organizations:
        field_errors({"org": "Выбери одну из подтверждённых организаций."})
    if gear:
        cart.check_gear(c, b)
        cart_version = cart.draft(c)["version"]
        if type(b.get("draftVersion", 0)) is not int or b.get("draftVersion", 0) != cart_version:
            conflict("Комплект уже изменился или был отправлен. Обнови корзину.")
        ext = {"kit": b.get("kit"), "own": b.get("own", []), "initialItems": b["items"]}
    else:
        ext = extras(c, b, kind)
    start, end = sc.period(b)
    sc.check(
        c,
        kind,
        start,
        end,
        items=b.get("items"),
        responsible=b.get("responsible", False),
        needs=ext.get("needs"),
    )
    n = c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,note,purpose,responsible,items,linked,data,created,updated)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        c.uid,
        kind,
        start,
        end,
        title,
        org,
        note,
        b.get("purpose", ""),
        b.get("responsible", False),
        packed(b.get("items", {})),
        b.get("linked"),
        packed({**ext, "submittedAt": c.now, "orgs": organizations, "units": profile.get("unit", [])}),
        c.now,
        c.now,
    ).lastrowid
    row = booking(c, n)
    if gear:
        cart.save(c, {"version": cart_version, "data": None})
    alert_team(c, row, "Новая заявка. Требуется решение.")
    return record(
        c,
        row,
        "Заявка отправлена",
        {
            "title": title,
            "org": org,
            "start": iso(start),
            "end": iso(end),
            "items": b.get("items", {}),
            "needs": ext.get("needs", []),
            **({"assistance": ext["assistance"]} if ext.get("assistance") else {}),
        },
    )


def offer_active(c, row):
    if not opening_pending(row) or row["status"] == "correction":
        return False
    if row["kind"] == "equipment":
        return True
    # Until the end of an approved booking the employee can still keep the
    # original time. The author cannot choose a new slot after the start.
    return c.now < (row["ends"] if row["status"] == "approved" else row["starts"])


def offer(c, row):
    if not offer_active(c, row):
        return None
    return c.one("SELECT * FROM schedule_offers WHERE booking_id=?", row["id"])


def can_keep_time(c, row, proposal, rights):
    """Only a currently responsible employee can settle the question with the author."""
    if (
        not proposal
        or not rights["admin"]
        or row["user_id"] == c.uid
        or row["closed_at"]
        or row["issue_at"]
        or row["status"] not in ("pending", "approved")
        or row["ends"] <= c.now
    ):
        return False
    # An approved room may still be waiting at the door. Keeping that booking
    # changes neither its hours nor its approval, even at the opening minute.
    gear = row["kind"] == "equipment"
    if not gear and row["starts"] <= c.now and row["status"] != "approved":
        return False
    owners = {assigned(row, slot) for slot in SLOTS} - {None}
    return rights["senior"] or c.uid in owners or (gear and not owners and c.uid == proposal["actor"])


def check_reserved(c, row):
    sc.check(
        c,
        row["kind"],
        row["starts"],
        row["ends"],
        user=c.user(row["user_id"]),
        existing=row,
        items=json.loads(row["items"]),
        responsible=bool(row["responsible"]),
        needs=json.loads(row["data"]).get("needs"),
    )


def keep_time(c, row, b, rights):
    only(b, "action", "version")
    proposal = offer(c, row)
    if not proposal:
        conflict("Предложение уже снято.")
    if row["ends"] <= c.now:
        conflict("Срок брони истёк. Проверь время.")
    if not can_keep_time(c, row, proposal, rights):
        deny()
    if sc.closed_studio_bookings(c, [row]):
        raise Problem(
            409, "OCCUPIED", "На исходное время студия закрыта. Предложение переноса остаётся."
        )
    check_reserved(c, row)
    c.sql("DELETE FROM schedule_offers WHERE booking_id=?", row["id"])
    decision = "Согласование сохранено." if row["status"] == "approved" else "Заявка ждёт согласования."
    message = f"Оставили исходное время. {sc.fmt(row['starts'])} — {sc.fmt(row['ends'])}. {decision}"
    result = commit(
        c,
        row,
        "Оставили исходное время",
        detail={"proposedBy": proposal["actor"], "start": iso(row["starts"]), "end": iso(row["ends"])},
        message=message,
    )
    recipients = {proposal["actor"], *(assigned(row, s) for s in SLOTS)}
    for uid in recipients - {None, c.uid, row["user_id"]}:
        if access.rights(c, c.user(uid))["admin"]:
            c.notify(
                f"booking:{row['id']}:{result['version']}:keep_time",
                uid,
                f"{booking_label(row)} · {message}",
                f"booking/{row['id']}",
                staff="admin",
            )
    return result


def transfer_invitation(row, slot):
    gear = row["kind"] == "equipment"
    opening = "Выдача" if gear else "Открытие"
    task = {
        "opener": "выдачу техники" if gear else "открытие студии",
        "receiver": "приём техники" if gear else "приём студии",
        "both": "выдачу и приём техники" if gear else "открытие и приём студии",
    }[slot]
    return (
        f"Предлагают взять {task}. {booking_label(row)} · {row['title']}.\n"
        f"{opening} · {sc.fmt(row['starts'])}. Приём · {sc.fmt(row['ends'])}."
    )


def scope_changes(c, row, slot, uid):
    if slot not in ("both", *SLOTS):
        bad()
    changes = {}
    slots = SLOTS if slot == "both" else (slot,)
    # Materialise both visits on any split. NULL should never inherit a removed curator.
    a, b = (assigned(row, k) for k in SLOTS)
    if "opener" in slots and opening_pending(row):
        a = uid
    if "receiver" in slots:
        b = uid
    changes.update(opener=a, receiver=b, curator=a if a == b else None)
    if not opening_pending(row) and slot == "opener":
        conflict("Этот визит уже завершён.")
    c.sql(
        """UPDATE transfers SET ended=? WHERE booking_id=? AND ended IS NULL
        AND (slot=? OR slot='both' OR ?='both')""",
        c.now,
        row["id"],
        slot,
        slot,
    )
    data = json.loads(row["data"])
    changes["data"] = {
        "reconfirm": [s for s in data.get("reconfirm", []) if s not in slots],
        # 19.06. Подтверждение времени не передаёт визит другому сотруднику.
        "desk": [
            s
            for s in data.get("desk", [])
            if s not in slots or (uid is not None and assigned(row, s) == uid)
        ],
    }
    return changes


def reassign(c, row, b):
    from .tasks_desk import confirm_assignment

    action = b["action"]
    only(b, "action", "version", "slot", "target", "accept", "invite", "scheduleAck")
    p = access.rights(c)
    if not p["admin"]:
        deny()
    slot = b.get("slot", "both")
    if slot not in ("both", *SLOTS):
        bad()
    if action == "answer_transfer":
        invitation = c.one(
            "SELECT * FROM transfers WHERE id=? AND booking_id=? AND ended IS NULL AND recipient=?",
            key(b.get("invite")),
            row["id"],
            c.uid,
        )
        if not invitation:
            conflict("Приглашение больше не действует.")
        slot = invitation["slot"]
    if not opening_pending(row) and slot == "both":
        slot = "receiver"
    slots = [s for s in SLOTS if slot in ("both", s) and (s == "receiver" or opening_pending(row))]
    if not slots:
        conflict("Эта передача уже завершена.")
    owners = {assigned(row, s) for s in slots}
    uid = c.uid
    if action == "take":
        if row["status"] not in ("approved", "issued", "returned", "problem"):
            conflict("Дождись согласования.")
        if owners != {None}:
            conflict("На встречу уже назначен сотрудник.")
        label = "Сотрудник взял задачу"
    elif action == "assign":
        access.allow(c, "senior")
        uid = key(b.get("target"))
        label = "Назначен сотрудник"
    elif action == "answer_transfer":
        if owners != {invitation["sender"]}:
            conflict("Назначение уже изменилось.")
        if type(b.get("accept")) is not bool:
            bad()
        if not b["accept"]:
            c.sql("UPDATE transfers SET ended=? WHERE id=?", c.now, invitation["id"])
            c.notify(
                f"transfer:reject:{invitation['id']}",
                invitation["sender"],
                f"{booking_label(row)}. Коллега отказался от передачи задачи.",
                f"booking/{row['id']}",
                staff="admin",
            )
            return commit(c, row, "Отказ от передачи коллеге", detail={"slot": slot})
        label = "Передача коллеге подтверждена"
    else:
        if owners != {c.uid}:
            deny()
        if action == "transfer":
            uid = key(b.get("target"))
            if uid == c.uid or not c.user(uid) or not access.rights(c, c.user(uid))["admin"]:
                deny()
            if c.one(
                "SELECT id FROM transfers WHERE booking_id=? AND ended IS NULL AND (slot=? OR slot='both' OR ?='both')",
                row["id"],
                slot,
                slot,
            ):
                conflict("Передача уже предложена.")
            i = c.sql(
                "INSERT INTO transfers(booking_id,slot,sender,recipient,created) VALUES(?,?,?,?,?)",
                row["id"],
                slot,
                c.uid,
                uid,
                c.now,
            ).lastrowid
            c.notify(
                f"transfer:{i}",
                uid,
                transfer_invitation(row, slot),
                f"booking/{row['id']}",
                staff="admin",
            )
            return commit(
                c,
                row,
                "Предложена передача",
                detail={"target": uid, "targetName": name(c, uid), "slot": slot},
            )
        if action == "confirm":
            if type(b.get("accept")) is not bool:
                bad()
            pending = json.loads(row["data"]).get("reconfirm", [])
            if not set(slots).issubset(pending):
                conflict("Подтверждение уже не требуется.")
            uid = c.uid if b["accept"] else None
            label = "Новое время подтверждено" if uid else "Нужен новый исполнитель"
        elif action == "release":
            uid = None
            label = "Встреча в свободной очереди"
        else:
            bad()
    if uid and (not c.user(uid) or not access.rights(c, c.user(uid))["admin"]):
        deny()
    if action != "confirm" and owners == {uid}:
        conflict("Сотрудник уже назначен.")
    if uid:
        confirm_assignment(c, row, slot, uid, b.get("scheduleAck"))
    changes = scope_changes(c, row, slot, uid)
    result = commit(
        c,
        row,
        label,
        changes=changes,
        detail={"slot": slot},
        message=f"{label}. {name(c, uid) or 'Ожидается назначение'}.",
    )
    for who in (owners | {uid}) - {None, c.uid}:
        c.notify(
            f"assignment:{row['id']}:{row['version']}",
            who,
            f"{booking_label(row)} · {label}.",
            f"booking/{row['id']}",
            staff="admin",
        )
    return result


def check_option(c, row, option):
    only(option, "start", "end", "kind")
    kind = option.get("kind", row["kind"])
    if (kind == "equipment") != (row["kind"] == "equipment") or kind not in sc.KINDS:
        bad()
    start, end = sc.period(option)
    if (start, end, kind) == (row["starts"], row["ends"], row["kind"]):
        bad("Предложи другое время или помещение.")
    sc.check(
        c,
        kind,
        start,
        end,
        user=c.user(row["user_id"]),
        existing=row,
        items=json.loads(row["items"]),
        responsible=bool(row["responsible"]),
    )
    return {"kind": kind, "start": iso(start), "end": iso(end)}


def editable(c, row):
    return (
        row["status"] in ("pending", "approved", "correction")
        and not row["issue_at"]
        and not row["closed_at"]
        and (row["kind"] == "equipment" or c.now < row["starts"])
    )


def limited_correction(row):
    return (
        row["status"] == "correction"
        and row["kind"] != "equipment"
        and row["due"] is not None
        and row["due"] >= row["starts"]
    )


def legacy_correction_hint(c, row, *, studio_closed):
    """Keep the original expiry on older bookings and state the actual editing window."""
    if not limited_correction(row):
        return None
    prefix = "На выбранное время студия закрыта. " if studio_closed else ""
    deadline = sc.fmt(row["starts"])
    expiry = sc.fmt(row["due"])
    if c.now < row["starts"]:
        return (
            f"{prefix}Исправления можно отправить до {deadline}. С начала брони правки закрыты. "
            f"Если не отправить их вовремя, резерв освободится {expiry}."
        )
    return (
        f"{prefix}Время исправлений закончилось {deadline}. "
        f"Резерв освободится {expiry}. Обсуди дальнейшие действия в чате заявки."
    )


def staff_can_cancel(c, row, perm):
    if (
        not perm["admin"]
        or row["closed_at"]
        or row["issue_at"]
        or row["status"] not in ("pending", "correction", "approved")
    ):
        return False
    owners = {assigned(row, slot) for slot in SLOTS} - {None}
    return perm["senior"] or (
        editable(c, row) and (c.uid in owners or (row["kind"] == "equipment" and not owners))
    )


def edit(c, row, b, *, accepted=None):
    if not editable(c, row):
        conflict("Эту бронь больше нельзя редактировать.")
    if row["status"] == "correction" and row["user_id"] != c.uid:
        deny()
    gear = row["kind"] == "equipment"
    if gear:
        only(b, "action", "version", "items", "note", "start", "end", "purpose", "kind", "own")
    else:
        only(b, "action", "version", "note", "start", "end", "kind", "needs", "assistance")
    kind = b.get("kind", row["kind"])
    if kind not in sc.KINDS or (kind == "equipment") != gear:
        bad()
    start, end = sc.period(b) if "start" in b or "end" in b else (row["starts"], row["ends"])
    moved = (start, end, kind) != (row["starts"], row["ends"], row["kind"])
    note = limited(b.get("note", row["note"]), 400, "note", multiline=True)
    data = json.loads(row["data"])
    old = json.loads(row["items"])
    items = cart.items(b.get("items", old), optional=not gear)
    update = {}
    changes = {"kind": kind, "starts": start, "ends": end, "note": note}
    if gear:
        purpose = b.get("purpose", row["purpose"])
        if purpose not in (*sc.PURPOSES, ""):
            bad()
        changes["purpose"] = purpose
        changes["items"] = items
        if "own" in b:
            selection = {"items": items, "own": b["own"]}
            cart.check_gear(c, selection)
            update["own"] = selection["own"]
        added = any(q > old.get(m, 0) for m, q in items.items())
    else:
        update = extras(c, {**data, **b}, kind)
        added = bool(set(update["needs"]) - set(data.get("needs", []))) or (
            bool(update["assistance"]) and update["assistance"] != data.get("assistance", "")
        )
    if (
        not moved
        and items == old
        and note == row["note"]
        and changes.get("purpose", row["purpose"]) == row["purpose"]
        and all(data.get(k) == v for k, v in update.items())
    ):
        conflict("Пока ничего не изменилось.")
    sc.check(
        c,
        kind,
        start,
        end,
        user=c.user(row["user_id"]),
        existing=row,
        items=items,
        responsible=bool(row["responsible"]),
        needs=update.get("needs"),
    )
    reset = moved or added or row["status"] == "correction"
    repeat = row["status"] in ("approved", "correction") or bool(data.get("repeat"))
    if reset:
        changes.update(status="pending", approved_at=None, approved_by=None, due=None)
        update.update(repeat=repeat, reason="")
        if row["status"] in ("approved", "correction"):
            update.update(submittedAt=c.now)
    if moved:
        c.sql("DELETE FROM schedule_offers WHERE booking_id=?", row["id"])
        c.sql("UPDATE transfers SET ended=? WHERE booking_id=? AND ended IS NULL", c.now, row["id"])
        update["reconfirm"] = [
            s for s in SLOTS if assigned(row, s) and assigned(row, s) not in (accepted, c.uid)
        ]
    changes["data"] = update
    new_review = reset and row["status"] in ("approved", "correction")
    msg = "Изменения сохранены. " + (
        "Нужно повторное согласование."
        if new_review
        else "Заявка ждёт решения."
        if row["status"] == "pending"
        else "Решение осталось прежним."
    )
    result = commit(
        c, row, "Изменены условия", changes=changes, message=msg, detail={"repeat": new_review}
    )
    fresh = booking(c, row["id"])
    notice(c, fresh, msg, staff=True, event="details")
    if new_review:
        alert_team(c, fresh, "Требуется повторное согласование.")
    return result


def close(c, row, status, reason, *, team_unavailable=False):
    label = {
        "cancelled": "Бронь отменена",
        "declined": "В заявке отказано",
        "expired": "Срок доработки истёк",
    }[status]
    msg = label + ". Резерв освобождён." + (" " + reason if reason else "")
    result = commit(
        c,
        row,
        label,
        changes={"status": status, "closed_at": c.now, "due": None, "data": {"reason": reason}},
        message=msg,
        detail={"reason": reason, **({"teamUnavailable": True} if team_unavailable else {})},
    )
    notice(c, row, msg, staff=True, event="close")
    return result


def tick(c):
    cart.expire(c)
    for row in c.all(
        "SELECT * FROM bookings WHERE status='correction' AND due<=? AND closed_at IS NULL", c.now
    ):
        close(c, row, "expired", "")


def act(c, n, b):
    row = booking(c, n)
    action = b.get("action")
    if (
        action in ("approve", "approve_take")
        and type(b.get("version")) is int
        and b["version"] < row["version"]
        and row["status"] == "approved"
        and row["approved_by"]
    ):
        access.allow(c, "admin")
        conflict(f"Заявка уже согласована. Решение принял сотрудник «{name(c, row['approved_by'])}».")
    require_version(b, row["version"])
    if not isinstance(action, str):
        bad()
    p = access.rights(c)
    me = c.uid == row["user_id"]
    gear = row["kind"] == "equipment"
    if not me or action in STAFF:
        access.allow(c, "admin")
    if row["closed_at"] or (row["due"] and row["due"] <= c.now):
        conflict("Бронь закрыта или срок исправления истёк.")
    if action in ("take", "assign", "release", "transfer", "answer_transfer", "confirm"):
        return reassign(c, row, b)
    if action == "edit":
        return edit(c, row, b)
    if action == "accept_offer":
        only(b, "action", "version", "index", "needs", "assistance")
        suggestion = offer(c, row)
        if not me:
            deny()
        if not suggestion:
            conflict("Предложение уже снято.")
        options = json.loads(suggestion["options"])
        i = b.get("index")
        if type(i) is not int or not 0 <= i < len(options):
            bad()
        optional = {k: b[k] for k in ("needs", "assistance") if k in b}
        return edit(c, row, {**options[i], **optional}, accepted=suggestion["actor"])
    if row["issue_at"] or row["status"] not in ("approved", "pending", "correction"):
        conflict("После передачи используй возврат.")
    assigned_ids = {assigned(row, s) for s in SLOTS} - {None}
    decision = p["admin"] and (gear or p[sc.settings(c)[row["kind"]]["approval"]])
    started = not gear and c.now >= row["starts"]
    if action in ("cancel", "cancel_staff", "decline"):
        only(
            b,
            "action",
            "version",
            "reason",
            *(("teamUnavailable",) if action == "cancel_staff" else ()),
        )
        team_unavailable = b.get("teamUnavailable", False)
        if type(team_unavailable) is not bool:
            bad()
        if action == "cancel":
            if not me or started:
                deny()
            reason = ""
        else:
            if started and not p["senior"]:
                deny()
            if action == "decline" and not decision:
                deny()
            if action == "cancel_staff" and not staff_can_cancel(c, row, p):
                deny()
            if (
                action == "decline"
                and gear
                and assigned_ids
                and c.uid not in assigned_ids
                and not p["senior"]
            ):
                deny()
            reason = limited(b.get("reason", ""), 400, "reason", required=True, multiline=True)
        return close(
            c,
            row,
            "declined" if action == "decline" else "cancelled",
            reason,
            team_unavailable=team_unavailable,
        )
    if action == "keep_time":
        return keep_time(c, row, b, p)
    if started:
        conflict("Время начала уже прошло.")
    if action == "correct":
        only(b, "action", "version", "reason")
        if not decision:
            deny()
        if row["status"] == "correction" or offer(c, row):
            conflict("Сначала дождись ответа на предыдущий запрос.")
        due = c.now + CORRECTION_TIME
        if not gear and due >= row["starts"]:
            conflict(
                "До начала брони осталось 8 часов или меньше. Вернуть заявку на доработку уже нельзя. "
                "Свяжись с автором в чате или согласуй перенос."
            )
        reason = limited(b.get("reason", ""), 400, "reason", required=True, multiline=True)
        result = commit(
            c,
            row,
            "Возврат на доработку",
            changes={
                "status": "correction",
                "due": due,
                "approved_at": None,
                "approved_by": None,
                "data": {"reason": reason},
            },
            message=f"Исправь заявку до {sc.fmt(due)}. {reason} Через 8 часов резерв освободится.",
        )
        notice(c, row, "Заявку вернули на доработку.", staff=True, event="correct")
        return result
    if row["status"] == "correction":
        conflict("Заявка на доработке.")
    if action == "propose":
        only(b, "action", "version", "reason", "options")
        if not gear and not p["senior"] and c.uid not in assigned_ids:
            deny()
        reason = limited(b.get("reason", ""), 400, "reason", required=True, multiline=True)
        if not isinstance(b.get("options"), list) or not 1 <= len(b["options"]) <= 10:
            bad()
        options = [check_option(c, row, o) for o in b["options"]]
        if gear:
            hint = "Исходный резерв сохранён."
        elif sc.closed_studio_bookings(c, [row]):
            hint = "На исходное время студия закрыта. Выбери другой вариант или напиши в чат брони."
        else:
            hint = "Проверь доступность студии и варианты переноса в карточке брони."
        c.sql(
            "INSERT OR REPLACE INTO schedule_offers VALUES(?,?,?,?,?)",
            row["id"],
            c.uid,
            packed(options),
            reason,
            c.now,
        )
        return commit(
            c,
            row,
            "Предложен перенос",
            detail={"options": options, "reason": reason},
            message=f"Предложили другое время. {reason} {hint}",
        )
    if action in ("approve", "approve_take"):
        only(b, "action", "version", *(("scheduleAck",) if action == "approve_take" else ()))
        if not decision:
            deny()
        if row["status"] != "pending" or offer(c, row):
            conflict("Проверь решение и предложение переноса.")
        check_reserved(c, row)
        changes = {"approved_by": c.uid, "approved_at": c.now, "status": "approved"}
        if action == "approve_take":
            if assigned_ids:
                conflict("Уже есть ответственный.")
            from .tasks_desk import confirm_assignment

            confirm_assignment(c, row, "both", c.uid, b.get("scheduleAck"))
            changes.update(curator=c.uid, opener=c.uid, receiver=c.uid)
        msg = "Заявка согласована. "
        if action == "approve_take":
            msg += "Куратор — " + name(c, c.uid) + "."
        elif not assigned_ids:
            msg += "Ожидается назначение куратора."
        else:
            msg += "Встречи указаны в карточке."
        return commit(
            c, row, "Заявка согласована", changes=changes, message=msg, detail={"approved": True}
        )
    bad()
