"""Фактические операции. Выбор серийных номеров подтверждает сотрудник, не сервер."""

import json

from . import booking_core as core
from . import stock
from . import work_cases as cases
from . import work_media as media
from .common import Problem, bad, conflict, only, packed, timestamp
from .stock_engine import quantity
from .work_common import (
    data,
    describe,
    display,
    expect,
    holds,
    items_of,
    nth,
    operation,
    person,
    state,
    text,
    valid_permit,
    when,
)


def stock_args(c, row):
    return {
        "user": c.user(row["user_id"]),
        "responsible": bool(row["responsible"]),
        "exclude": row["id"],
    }


def check(c, row, items):
    stock.check(c, items, c.now, row["ends"], **stock_args(c, row))


def offer(c, row, b):
    action = b["action"]
    d = data(row)
    original = json.loads(row["items"])
    proposal = d.get("replacement")
    changes = {"data": {"replacement": None}}
    if action == "offer":
        expect(b, "items")
        desired = b.get("items")
        check(c, row, desired)
        if not any(desired.get(k, 0) < n for k, n in original.items()) or not any(
            original.get(k, 0) < n for k, n in desired.items()
        ):
            bad("Предложи другую модель взамен недоступной.")
        proposal = {
            "before": original,
            "after": desired,
            "start": row["starts"],
            "end": row["ends"],
            "actor": c.uid,
            "delay": shortage(c, row, desired),
        }
        changes["data"]["replacement"] = proposal
    else:
        expect(b)
    if action == "accept":
        if (proposal["start"], proposal["end"], proposal["before"]) != (
            row["starts"],
            row["ends"],
            original,
        ):
            conflict("Время или состав уже изменились. Запроси новое предложение.")
        if proposal.get("delay") and not shortage(c, row, proposal["after"], planned=True):
            conflict("Исходный комплект уже готов. Эта замена больше не требуется.")
        check(c, row, proposal["after"])
        changes["items"] = proposal["after"]
        changes["data"]["replacementAccepted"] = proposal
    if action == "offer":
        c.notify(
            f"work-offer:{row['id']}:{row['version']}",
            row["user_id"],
            f"{core.booking_label(row)}. Сравни модели и выбери, подходит ли замена.",
            f"work/{row['id']}",
        )
    if action in ("accept", "refuse"):
        core.notice(
            c,
            row,
            "Получатель согласился на замену."
            if action == "accept"
            else "Получатель отказался от замены.",
            staff=True,
            event="replacement",
        )
    return operation(
        c,
        row,
        action,
        changes=changes,
        details={"proposal": proposal},
        message="Предложение отозвано. Исходный состав сохранён." if action == "withdraw" else None,
    )


def permit(c, row, b):
    action = b["action"]
    expect(b, *(() if action == "revoke" else ("place", "instruction", "until")))
    p = None
    if action == "permit":
        place = text(b.get("place"), 120, True)
        until = timestamp(b.get("until"))
        if not until or until <= c.now:
            bad("Укажи, до какого времени действует разрешение.")
        if valid_permit(c, row):
            conflict("Отзови прежнее разрешение, чтобы изменить условия.")
        p = {
            "place": place,
            "instruction": text(b.get("instruction", "")),
            "until": until,
            "actor": c.uid,
            "at": c.now,
        }
        msg = f"Можно сдать самостоятельно до {when(until)}. Место — {place}. {p['instruction']}"
    else:
        msg = "Разрешение на самостоятельную сдачу отозвано. Свяжись с куратором."
    c.notify(
        f"work-permit:{row['id']}:{row['version']}",
        row["user_id"],
        f"{core.booking_label(row)}. {msg}",
        f"work/{row['id']}",
    )
    return operation(c, row, action, changes={"data": {"permit": p}}, details={"permit": p})


def eta(c, row, b):
    expect(b, "eta")
    at = timestamp(b.get("eta"))
    if not at or at < c.now:
        bad("Укажи ожидаемое время прибытия.")
    core.notice(c, row, "Время приезда по словам получателя — " + when(at), staff=True, event="eta")
    return operation(c, row, "eta", changes={"data": {"eta": at}}, details={"eta": at})


def review(c, row, b):
    expect(b, "event", "accept", "reason")
    version = nth(b.get("event"))
    if type(b.get("accept")) is not bool:
        bad()
    accept = b["accept"]
    reason = text(b.get("reason", ""), 400, not accept)
    change = c.one(
        """SELECT e.detail FROM work_reviews r JOIN work_events e USING(booking_id,version)
        WHERE r.booking_id=? AND r.version=? AND r.state='pending'""",
        row["id"],
        version,
    )
    if not change:
        conflict("Решение по этому изменению уже принято.")
    c.sql(
        "UPDATE work_reviews SET state=?,actor=?,decided=?,reason=? WHERE booking_id=? AND version=?",
        "approved" if accept else "declined",
        c.uid,
        c.now,
        reason,
        row["id"],
        version,
    )
    final = cases.resultant(c, row)
    selected = json.loads(change[0])["added"]
    extra = [h for h in holds(c, row["id"]) if h["id"] in selected]
    msg = "Изменённый состав согласован." if accept else f"Изменение отклонено. {reason}."
    if not accept and extra:
        msg += f" Верни {describe(extra)}. Срок — {when(row['ends'])}."
    if final["status"] == "closed":
        msg += " Всё принято. Заявка закрыта."
    return operation(
        c,
        row,
        "review",
        changes=final,
        details={"event": version, "accepted": accept, "reason": reason},
        message=msg,
    )


def sticker_number(value):
    if not quantity(value):
        bad("Номер на наклейке должен содержать от одной до шести цифр.")
    return value


def validate_selection(c, row, b):
    entries = b.get("units")
    if not isinstance(entries, list) or not entries or len(entries) > 1000:
        bad("Отметь фактически выдаваемые номера.")
    chosen = {}
    selected = set()
    pictures = set()
    for entry in entries:
        only(entry, "id", "number", "model", "left", "condition", "photo")
        selected.add(nth(entry.get("model")))
    inventory = stock.issue_inventory(c, row["id"], selected=selected)
    available = {u["id"]: u for model in inventory.values() for u in model["units"]}
    for entry in entries:
        mid = entry["model"]
        uid = nth(entry.get("id"))
        number = sticker_number(entry.get("number"))
        if uid in chosen:
            bad("Один номер нельзя выдать дважды.")
        unit = available.get(uid)
        if not unit or unit["model_id"] != mid or unit["number"] != number:
            raise Problem(
                409,
                "UNIT_CHANGED",
                f"Номер {number} больше недоступен. Выбери другой.",
                {str(uid): "Выбери другой номер"},
            )
        condition = text(entry.get("condition", ""))
        picture = entry.get("photo")
        if condition:
            if picture is None:
                bad("Для изменения состояния приложи снимок этой вещи.")
            if nth(picture) in pictures:
                bad("Для каждой вещи с замечанием нужен отдельный снимок.")
            pictures.add(picture)
        elif picture is not None:
            bad("Добавь описание состояния.")
        name = inventory[mid]["name"]
        chosen[uid] = {
            "model_id": mid,
            "unit_id": uid,
            "name": name,
            "number": number,
            "numbered": unit["numbered"],
            "details": {
                "number": number,
                "name": name,
                "contents": unit["contents"],
                "pinned": unit["pinned"],
                "pinnedPhoto": unit.get("pinnedPhoto", ""),
                "left": text(entry.get("left", "")),
                "condition": condition,
                "photos": [picture] if condition else [],
            },
        }
    return list(chosen.values()), pictures


def shortage(c, row, proposed, *, planned=False):
    before = json.loads(row["items"])
    if not any(n > before.get(k, 0) for k, n in proposed.items()):
        return False
    removed = {int(k): n for k, n in before.items() if proposed.get(k, 0) < n}
    if not removed:
        return False
    start = max(c.now, row["starts"]) if planned else c.now
    models = stock.catalog(c, start, max(start + 1, row["ends"]), **stock_args(c, row))
    quantities = {m["id"]: m["available"] for m in models if m["allowed"]}
    for mid, n in removed.items():
        free = c.one(
            """SELECT count(*) FROM units u WHERE model_id=? AND state='ready' AND missing=0
               AND removed IS NULL AND NOT EXISTS(SELECT 1 FROM holdings h WHERE h.unit_id=u.id AND
               (h.received IS NULL OR h.received>?))""",
            mid,
            start - 1800,
        )[0]
        if min(quantities.get(mid, 0), free) < n:
            return True
    return False


def expire_offers(c):
    # Согласованную замену больше не трогаем. До ответа не предлагаем уже ненужную.
    for row in c.all("""SELECT * FROM bookings WHERE kind='equipment' AND closed_at IS NULL
        AND status='approved' AND json_type(data,'$.replacement')='object'"""):
        proposal = data(row)["replacement"]
        changed = (proposal["start"], proposal["end"], proposal["before"]) != (
            row["starts"],
            row["ends"],
            json.loads(row["items"]),
        )
        if (
            not changed
            and row["ends"] > c.now
            and (not proposal.get("delay") or shortage(c, row, proposal["after"], planned=True))
        ):
            continue
        core.commit(
            c,
            row,
            "Предложение замены устарело",
            changes={"data": {"replacement": None}},
            detail={"proposal": proposal},
            message="Предложение замены больше не действует. Проверь текущий состав.",
        )


def issue(c, row, b):
    action = b["action"]
    exchange = action == "exchange"
    expect(b, "units", "photos", "note", *(("old", "damage", "location") if exchange else ()))
    held = holds(c, row["id"])
    note = text(b.get("note", ""))
    damage = text(b.get("damage", ""))
    holding = None
    receiving = 0
    if exchange:
        location = text(b.get("location", ""), 120, required=bool(damage))
        old = next((h for h in held if h["unit_id"] == nth(b.get("old"))), None)
        if not old:
            conflict("Сверь номер заменяемой вещи.")
        holding = old["id"]
        receiving = 2 if damage else 1
        if c.one("SELECT 1 FROM work_cases WHERE holding_id=? AND resolved IS NULL", old["id"]):
            conflict("По этому номеру уже открыта проверка.")
        held.remove(old)
    chosen, outgoing = validate_selection(c, row, b)
    if exchange and len(chosen) != 1:
        bad("За одну операцию можно заменить только одну вещь.")
    # В каждом замечании уникальный кадр. Общий план и повреждение старой
    # вещи при обмене требуют дополнительных, не занятых выдачей снимков.
    pictures = media.selected(c, row, b, action, receiving + len(outgoing), holding=holding)
    if not outgoing.issubset(pictures):
        bad("Для изменения состояния приложи снимок этой вещи.")
    if not exchange and len(pictures) != len(outgoing):
        bad("Укажи, к какой вещи относится снимок.")
    after = items_of(held + chosen)
    if action == "issue" and shortage(c, row, after):
        conflict("Модель задерживается. Сначала предложи замену получателю и дождись его ответа.")
    check(c, row, after)
    review = action == "extra" or exchange and old["model_id"] != chosen[0]["model_id"]
    detail = {
        "note": note,
        "added": [],
        "before": json.loads(row["items"]),
        "after": after,
        "summary": describe(chosen),
    }
    if exchange:
        cases.accept_one(c, old, {"exchange": row["version"] + 1})
        detail["old"] = old["unit_id"]
        detail["summary"] = display(old) + " → " + describe(chosen)
        if damage:
            detail["case"] = cases.register(
                c, row, old, {"kind": "damage", "description": damage, "location": location}
            )
    for item in chosen:
        entry = {**item["details"], "eventVersion": row["version"] + 1}
        if exchange:
            entry["replaces"] = old["unit_id"]
        added = c.sql(
            "INSERT INTO holdings(booking_id,unit_id,issued,issuer,data) VALUES(?,?,?,?,?)",
            row["id"],
            item["unit_id"],
            c.now,
            c.uid,
            packed(entry),
        ).lastrowid
        detail["added"].append(added)
    detail["numbers"] = [
        {"unit": h["unit_id"], "model": h["model_id"], "number": h["number"]} for h in chosen
    ]
    changes = {"status": "issued", "items": after, "data": {"permit": None, "replacement": None}}
    if action == "issue":
        changes["issue_at"] = c.now
        changes["data"]["agreedItems"] = detail["before"]
    msg = (
        f"{row['title']} · {row['org']}. {person(c, c.uid)}, {when(c.now)}. "
        + ("Выдано " if not exchange else "Заменено ")
        + f"{len(chosen)} шт. · "
        + detail["summary"]
        + "."
    )
    if action != "issue":
        msg += " На руках — " + describe(held + chosen) + "."
    if review:
        msg += " Изменение ждёт согласования."
    msg += f" Верни до {when(row['ends'])}. О расхождении напиши в чате заявки."
    return operation(
        c, row, action, changes=changes, details=detail, message=msg, photos=pictures, review=review
    )


def receive(c, row, b):
    expect(b, "units", "issues", "note", "photos")
    actual = holds(c, row["id"])
    selected = b.get("units", [])
    from .work_common import ids

    received = set(ids(selected, allow_empty=True))
    problems = b.get("issues", [])
    if not isinstance(problems, list) or len(problems) > len(actual):
        bad()
    affected = {}
    for issue_data in problems:
        only(issue_data, "unit", "kind", "description", "location", "number", "photo")
        # The original issue is included in the event, even when its kind changes.
        if "number" in issue_data:
            sticker_number(issue_data["number"])
        if "photo" in issue_data and issue_data.get("kind") != "damage":
            bad("Крупный план укажи только у повреждённой вещи.")
        unit = nth(issue_data.get("unit"))
        if unit in affected or unit in received:
            bad("Выбери один результат проверки для каждой вещи.")
        affected[unit] = issue_data
    by_id = {h["unit_id"]: h for h in actual}
    if not (received or affected) or (received | set(affected)) - by_id.keys():
        bad("Отметь вещи, которые принимаешь, или укажи расхождение.")
    self_drop = row["status"] == "returned"
    submitted = media.evidence(c, row) if self_drop else []
    selected_damage = [p for p in problems if p.get("kind") == "damage"]
    pics = media.selected(c, row, b, "receive", int(not self_drop) + len(selected_damage))
    closeups = {p["photo"] for p in selected_damage if type(p.get("photo")) is int}
    if len(closeups) != len(selected_damage) or not closeups.issubset(pics):
        bad("Для каждой повреждённой вещи выбери отдельный крупный план.")
    details = {
        "note": text(b.get("note", "")),
        "cases": [],
        "submittedPhotos": submitted,
        "submittedAt": row["submitted_at"],
        "mode": "self" if self_drop else "personal",
        "photoAuthor": row["user_id"] if self_drop else c.uid,
    }
    for uid, issue_data in affected.items():
        details["cases"].append(cases.register(c, row, by_id[uid], issue_data))
        if issue_data["kind"] not in ("missing", "mismatch"):
            received.add(uid)
    accepted = [h for h in actual if h["unit_id"] in received]
    for h in accepted:
        cases.accept_one(c, h, {"receivedEvent": row["version"] + 1})
        # Недостача может быть закрыта только после фактической сдачи или решения старшего.
        opened = c.one(
            "SELECT * FROM work_cases WHERE holding_id=? AND resolved IS NULL AND kind IN ('missing','mismatch')",
            h["id"],
        )
        if opened:
            stock.problem(
                c, h["unit_id"], "Вещь найдена. До решения старшего исключена из выдачи.", row["id"]
            )
            cases.decision(c, opened, "found", "Номер принят. Проверь результат.", False)
    remaining = holds(c, row["id"])
    final = state(c, row, remaining)
    details.update(
        accepted=sorted(received),
        remaining=[h["unit_id"] for h in remaining],
        issues=problems,
        summary=f"Принято — {describe(accepted)}. Осталось — {describe(remaining)}.",
    )
    changes = {"status": final, "items": items_of(remaining), "data": {"permit": None, "eta": None}}
    if remaining:
        changes.update(submitted_at=None)
        changes["data"]["submittedVersion"] = None
    msg = f"{person(c, c.uid)}, {when(c.now)}. " + details["summary"]
    if remaining:
        msg += f" Верни до {when(row['ends'])}."
    if final == "closed":
        msg += " Заявка закрыта."
    elif final == "problem" or problems:
        msg += " Проверка продолжается."
    return operation(c, row, "receive", changes=changes, details=details, message=msg, photos=pics)
