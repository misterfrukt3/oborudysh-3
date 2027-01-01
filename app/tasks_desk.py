"""19.06. Presence and accepting visits are two independent transactions."""

import json
from collections import defaultdict

from . import access, rental_actions, schedule
from . import tasks_board as board
from .booking_core import assigned, booking, booking_label, commit, key, name, opening_pending
from .common import bad, conflict, digest, hidden, iso, only, packed, require_version
from .reports_digest import ACTIONS, snapshot
from .work_common import valid_permit


def clock(t):
    return schedule.moscow(t).strftime("%H:%M")


def settings(c, b, current):
    visible = b.get("visible", False)
    free = b.get("free", False)
    if type(visible) is not bool or type(free) is not bool or (visible and "free" not in b):
        bad("Выбери, показывать ли твой статус, и укажи, свободен ли ты.")
    today = schedule.midnight(c.now)
    until = today + 60 * schedule.minute(b.get("until"))
    active = board.active(c, current)
    # The departure instant still belongs to this shift. Allow changing its
    # visibility at that instant, but never start a zero-length shift.
    same_deadline = active and until == current["until_at"]
    if until <= c.now and not same_deadline:
        bad("Выбери время позже текущего, в пределах сегодняшнего дня по Москве.")
    started = current["started"] if active else c.now
    busy = b.get("busy", [])
    if not isinstance(busy, list) or len(busy) > 720:
        bad()
    periods = []
    for slot in busy:
        only(slot, "start", "end")
        a = slot.get("start")
        start = c.now if a == "now" else today + 60 * schedule.minute(a)
        end = today + 60 * schedule.minute(slot.get("end"))
        if start < started // 60 * 60 or start >= end or end > until:
            bad("Занятость должна начинаться и заканчиваться в пределах времени в рубке.")
        periods.append((max(start, started), end))
    periods.sort()
    if any(z > a for (_, z), (a, _) in zip(periods, periods[1:], strict=False)):
        bad("Промежутки занятости пересекаются.")
    return {
        "started": started,
        "until_at": until,
        "visible": visible,
        "willing": free if visible else False,
        "busy": packed(periods),
        "busy_now": any(a <= c.now < z for a, z in periods),
    }


def me(c):
    return c.one("SELECT * FROM desk_presence WHERE user_id=?", c.uid)


def version(c, current):
    if current:
        # A read-only snapshot can precede the expiry worker. Expose exactly
        # the version that tick() will persist, on both reads and writes.
        expired = current["ended"] is None and current["until_at"] < c.now
        return current["version"] + int(expired)
    prior = c.one("SELECT version FROM desk_form_versions WHERE user_id=?", c.uid)
    # The deletion trigger stores OLD.version + 1. An expired form might
    # already have seen that value before revocation and the next tick.
    return prior["version"] + 1 if prior else 0


def visit(c, a):
    r = a["row"]
    return {
        "key": a["key"],
        "version": r["version"],
        "number": r["id"],
        "displayNo": r["ref_no"],
        "kind": r["kind"],
        "action": a["action"],
        "label": ACTIONS[a["action"]],
        "at": iso(a["at"]),
        "slot": a["slot"],
        "owner": a["uid"],
        "staff": name(c, a["uid"]),
        "title": r["title"],
        "user": name(c, r["user_id"]),
        "applicant": r["user_id"],
        "amount": len(r.get("held", [])) or sum(json.loads(r["items"]).values()),
    }


def overlaps(c, actions, uid=None):
    target = uid if uid is not None else c.uid
    times = defaultdict(list)
    for a in actions:
        if a["uid"] == target:
            times[a["at"] // 60].append(visit(c, a))
    return times


def conflicts(c, a, times, current):
    clash = [v for v in times[a["at"] // 60] if v["key"] != a["key"]]
    return {"clash": clash, "busy": bool(current and not board.available(current, a["at"]))}


def signature(v, uid=None):
    return digest(packed([uid, v["key"], v["version"], v["at"], v["busy"], v["clash"]]))


def assignment(c, row, slot="both", uid=None):
    """07.04. Acknowledgements are bound to actor, visits and exact concurrent appointments.

    Personal intervals never leave the server. An authorized colleague sees only whether
    this particular visit conflicts, and the same appointment details as in the team plan.
    """
    access.allow(c, "admin", conceal=True)
    uid = c.uid if uid is None else key(uid)
    if slot not in ("both", "opener", "receiver"):
        bad()
    if row["closed_at"]:
        return {"visits": [], "warning": False, "signature": ""}
    s = snapshot(c)
    if uid not in s["staff"]:
        hidden()
    visits = []
    times = overlaps(c, s["actions"], uid)
    p = c.one("SELECT * FROM desk_presence WHERE user_id=?", uid)
    for a in s["actions"]:
        if a["row"]["id"] != row["id"] or slot not in ("both", a["slot"]):
            continue
        v = visit(c, a)
        v.update(conflicts(c, a, times, p if board.active(c, p) else None))
        v["signature"] = signature(v, uid)
        visits.append(v)
    token = (
        visits[0]["signature"] if len(visits) == 1 else digest(packed([v["signature"] for v in visits]))
    )
    return {
        "visits": visits,
        "warning": any(v["busy"] or v["clash"] for v in visits),
        "signature": token,
    }


def proposed_assignment(c, b):
    only(b, "view", "number", "slot", "uid")
    row = booking(c, b.get("number"))
    uid = key(b.get("uid", c.uid))
    slot = b.get("slot", "both")
    if slot not in ("both", "opener", "receiver"):
        bad()
    if uid != c.uid and not access.rights(c)["senior"]:
        relevant = [
            k
            for k in ("opener", "receiver")
            if slot in ("both", k) and (k == "receiver" or opening_pending(row))
        ]
        if not relevant or any(assigned(row, k) != c.uid for k in relevant):
            hidden()
    return assignment(c, row, slot, uid)


def confirm_assignment(c, row, slot, uid, ack):
    """Re-evaluate immediately before assigning. A denial or release never needs consent."""
    check = assignment(c, row, slot, uid)
    if check["warning"] and (not isinstance(ack, str) or check["signature"] != ack):
        conflict("Есть пересечение. Сверь встречи и ещё раз подтверди решение.")


def eligible(c, a):
    row = a["row"]
    if a["action"] not in ("issue", "return") or row["kind"] != "equipment" or a["at"] < c.now:
        return False
    return not (a["action"] == "return" and valid_permit(c, row))


def list_visits(c, actions, p):
    times = overlaps(c, actions)
    result = []
    for a in actions:
        r = a["row"]
        if not eligible(c, a) or a["at"] > p["until_at"]:
            continue
        v = visit(c, a)
        v.update(**conflicts(c, a, times, p))
        reason = ""
        if a["uid"] == c.uid:
            reason = "Уже твоя задача"
        elif a["slot"] in r["extra"].get("desk", []):
            reason = "Взял коллега в рубке. Нужна явная передача."
        elif r["status"] == "pending":
            reason = "Ожидает согласования"
        elif r["user_id"] == c.uid:
            reason = "Твоя личная бронь"
        v.update(reason=reason, signature=signature(v, c.uid))
        result.append(v)
    return result


def preview(c, b):
    only(b, "view", "visible", "free", "until", "busy")
    p = settings(c, b, me(c))
    return {"visits": list_visits(c, snapshot(c)["actions"], p)}


def desk(c):
    p = me(c)
    active = board.active(c, p)
    actions = snapshot(c)["actions"]
    visits = list_visits(c, actions, p) if active else []
    remaining = []
    for a in actions:
        if a["uid"] != c.uid or a["row"]["kind"] != "equipment":
            continue
        if a["slot"] in a["row"]["extra"].get("desk", []) or (
            p
            and p["started"] <= a["at"] <= p["until_at"]
            and a["action"] in ("issue", "return")
            and not (a["action"] == "return" and valid_permit(c, a["row"]))
        ):
            remaining.append(visit(c, a))
    today = schedule.midnight(c.now)
    rights = access.rights(c)
    closing = max(
        (
            end
            for action in ("issue", "receive")
            for _, end in schedule.windows(c, "equipment", today, rights, action)
            if end > c.now
        ),
        default=None,
    )
    return {
        "now": iso(c.now),
        "active": active,
        "version": version(c, p),
        "show": bool(active and p["visible"]),
        "free": bool(active and p["willing"]),
        "busyNow": bool(active and not board.available(p, c.now)),
        "busy": [{"start": clock(a), "end": clock(z)} for a, z in json.loads(p["busy"])]
        if active
        else [],
        "until": clock(p["until_at"]) if active else "",
        "closing": clock(closing) if closing else "",
        "visits": visits,
        "remaining": remaining,
        "people": board.people(c, public=False),
    }


def change(c, b):
    p = me(c)
    v = version(c, p)
    require_version(b, v)
    action = b.get("action")
    if action == "claim":
        only(b, "action", "version", "visits", "accept")
        if not board.active(c, p):
            conflict("Срок присутствия уже закончился. Сначала отметься в рубке.")
        return claim(c, b, p)
    if action == "leave":
        only(b, "action", "version")
        if not board.active(c, p):
            conflict("Отметка присутствия уже снята.")
        c.sql(
            "UPDATE desk_presence SET ended=?,visible=0,version=version+1 WHERE user_id=?", c.now, c.uid
        )
        c.audit(c.uid, "Ушёл из рубки")
    elif action == "presence":
        only(b, "action", "version", "visible", "audience", "free", "until", "busy")
        # Old clients could send visible=true for activists only, even on a new shift
        # with version zero. Never infer broader consent from that flag or a preview.
        if b.get("visible") is True:
            if b.get("audience") != "members":
                bad("Подтверди показ всем зарегистрированным участникам в обновлённой форме.")
        elif "audience" in b:
            bad("Для внутренней отметки отключи показ на доске.")
        s = settings(c, b, p)
        c.sql(
            """INSERT INTO desk_presence(user_id,version,started,until_at,visible,willing,busy,busy_now)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET version=excluded.version,
            started=excluded.started,until_at=excluded.until_at,ended=NULL,visible=excluded.visible,
            willing=excluded.willing,busy=excluded.busy,busy_now=excluded.busy_now""",
            c.uid,
            v + 1,
            s["started"],
            s["until_at"],
            s["visible"],
            s["willing"],
            s["busy"],
            s["busy_now"],
        )
        c.audit(
            c.uid,
            "Обновлена отметка присутствия",
            {"until": s["until_at"], "audience": "members" if s["visible"] else "staff"},
        )
    else:
        bad()
    board.tick(c)
    return {"version": v + 1}


def take(c, b):
    """07.01. Claim only this one still vacant action, with a new conflict check."""
    only(b, "version", "key", "accept", "signature")
    actions = snapshot(c)["actions"]
    a = next((x for x in actions if x["key"] == b.get("key")), None)
    if not a or a["uid"] or a["row"]["user_id"] == c.uid:
        conflict("Эта задача больше не свободна. Обнови план.")
    row = a["row"]
    require_version(b, row["version"])
    return rental_actions.act(
        c,
        row["id"],
        {
            "version": row["version"],
            "slot": a["slot"],
            "action": "take",
            "scheduleAck": b.get("signature") if b.get("accept") is True else None,
        },
    )


def claim(c, b, p):
    selected = b.get("visits")
    if not isinstance(selected, list) or not selected or type(b.get("accept", False)) is not bool:
        bad("Выбери хотя бы один визит.")
    actions = snapshot(c)["actions"]
    appointments = {v["key"]: v for v in list_visits(c, actions, p)}
    rows = {a["row"]["id"]: a["row"] for a in actions}
    chosen = defaultdict(list)
    seen = set()
    minutes = set()
    for entry in selected:
        only(entry, "key", "signature")
        k = entry.get("key")
        if not isinstance(k, str) or k in seen:
            bad()
        v = appointments.get(k)
        if not v or v["reason"] or entry.get("signature") != v["signature"]:
            conflict("Назначения изменились. Сверь обновлённый список. Новые задачи не взяты.")
        if (v["busy"] or v["clash"] or v["at"] in minutes) and not b.get("accept"):
            conflict("Есть пересечение. Сначала проверь время обоих визитов.")
        chosen[v["number"]].append(v)
        seen.add(k)
        minutes.add(v["at"])

    previous = defaultdict(list)
    events = []
    for n, visits in chosen.items():
        row = rows[n]
        slots = [v["slot"] for v in visits]
        prior = {s: assigned(row, s) for s in slots}
        changes = rental_actions.scope_changes(c, row, slots[0] if len(slots) == 1 else "both", c.uid)
        changes["data"]["desk"] = sorted(set(changes["data"]["desk"] + slots))
        labels = ", ".join(v["label"].lower() for v in visits)
        result = commit(
            c,
            row,
            "Визиты приняты в рубке",
            changes=changes,
            detail={"previous": prior, "acceptedBy": c.uid, "visits": slots, "acceptedAt": c.now},
            message=f"{labels.capitalize()} — {name(c, c.uid)}. Актуальный контакт в карточке.",
        )
        events.append((n, result["version"]))
        for v in visits:
            if v["owner"]:
                previous[v["owner"]].append(f"{booking_label(row)} · {v['label'].lower()}")
    for uid, labels in previous.items():
        c.notify(
            "desk-taken:" + digest(packed(events)),
            uid,
            f"{name(c, c.uid)} берёт визиты в рубке. " + ", ".join(labels) + ".",
            "day",
            staff="admin",
        )
    return {"count": len(seen)}
