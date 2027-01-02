"""Проверка конкретной вещи или помещения не меняет прав заявителя."""

import json

from . import access, stock, work_retention
from . import booking_core as core
from . import work_media as media
from .common import bad, conflict, hidden, iso, packed, require_version
from .work_common import (
    ISSUES,
    VERDICTS,
    data,
    display,
    expect,
    holds,
    items_of,
    nth,
    operation,
    person,
    person_name,
    state,
    text,
)


def blocked_needs(c, room):
    return {
        r[0]
        for r in c.all(
            """SELECT p.feature FROM work_cases p JOIN bookings b ON b.id=p.booking_id
            WHERE p.resolved IS NULL AND p.effect='feature' AND b.kind=?""",
            room,
        )
    }


def block(c, row, reason):
    return c.sql(
        "INSERT INTO studio_blocks(room,starts,ends,reason,actor) VALUES(?,?,?,?,?)",
        row["kind"],
        c.now,
        4102444800,
        "Помещение на проверке. " + reason,
        c.uid,
    ).lastrowid


def create(
    c,
    row,
    kind,
    description,
    *,
    held=None,
    location="",
    presented=None,
    related=None,
    target=None,
    effect=None,
    feature=None,
):
    unit = held["unit_id"] if held else None
    block_id = block(c, row, description) if effect == "room" else None
    no = c.sql(
        """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description,location,
          holding_id,unit_id,presented,related,target,effect,feature,block_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        row["id"],
        row["version"] + 1,
        c.now,
        c.uid,
        kind,
        description,
        location,
        held["id"] if held else None,
        unit,
        presented,
        related,
        target,
        effect,
        feature,
        block_id,
    ).lastrowid
    if held and kind not in ("missing", "mismatch"):
        stock.problem(c, unit, description, row["id"])
    c.seniors(
        f"work-case:{no}",
        f"Проблема №{no}. {core.booking_label(row)} · {ISSUES[kind]}.",
        f"problems/{no}",
    )
    return no


def accept_one(c, h, extra=None):
    if (
        c.sql(
            """UPDATE holdings SET received=?,receiver=?,data=? WHERE id=? AND received IS NULL""",
            c.now,
            c.uid,
            packed({**data(h), **(extra or {})}),
            h["id"],
        ).rowcount
        != 1
    ):
        conflict("Этот номер уже принят.")


CASES = """SELECT p.*, b.kind AS booking_kind, b.ref_no, m.name, m.numbered, u.number,
                  u.model_id, json_extract(h.data,'$.completedAt') AS completed
           FROM work_cases p JOIN bookings b ON b.id=p.booking_id
           LEFT JOIN units u ON u.id=p.unit_id LEFT JOIN models m ON m.id=u.model_id
           LEFT JOIN holdings h ON h.id=p.holding_id"""


def caseline(case):
    return {
        "id": case["id"],
        "kind": case["kind"],
        "title": ISSUES[case["kind"]],
        "item": display(case) if case["unit_id"] else "Студия " + case["booking_kind"],
        "booking": case["booking_id"],
        "bookingKind": case["booking_kind"],
        "displayNo": case["ref_no"],
        "resolved": iso(case["resolved"]),
        "at": iso(case["reported"]),
        "status": case["status"],
        "result": VERDICTS.get(case["status"], "Ждёт решения"),
        "effect": case["effect"],
        "feature": case["feature"],
    }


def register(c, row, h, issue):
    kind = issue.get("kind")
    if kind not in tuple(ISSUES) or kind in ("foreign", "studio"):
        bad("Выбери вид расхождения.")
    reason = text(issue.get("description"), required=True)
    place = text(issue.get("location", ""), 120, kind in ("damage", "fault", "incomplete"))
    if c.one("SELECT 1 FROM work_cases WHERE holding_id=? AND resolved IS NULL", h["id"]):
        conflict("По этому номеру уже открыта проблема. Перейди к её рассмотрению.")
    if kind != "mismatch":
        return create(c, row, kind, reason, held=h, location=place)
    number = nth(issue.get("number"))
    alt = c.one(
        """SELECT * FROM units WHERE model_id=? AND number=? AND removed IS NULL AND state!='retired'""",
        h["model_id"],
        number,
    )
    if not alt or number == h["number"] or not h["numbered"]:
        bad("Выбери другой существующий номер этой модели.")
    linked = c.one("SELECT * FROM holdings WHERE unit_id=? AND received IS NULL", alt["id"])
    if linked and linked["booking_id"] == row["id"]:
        bad("Этот номер есть в том же комплекте. Отметь его в собственной строке.")
    target = linked["booking_id"] if linked else None
    no = create(c, row, kind, reason, held=h, location=place, presented=alt["id"], target=target)
    if linked:
        # Одна фактическая сдача предъявленного номера. Имена двух заявителей не пересекаются.
        other = core.booking(c, target)
        accept_one(c, linked, {"foreignCase": no})
        other_case = create(
            c, other, "foreign", reason, held=linked, location=place, presented=h["unit_id"], related=no
        )
        c.sql("UPDATE work_cases SET related=? WHERE id=?", other_case, no)
        after = holds(c, target)
        operation(
            c,
            other,
            "foreign",
            changes={
                "status": ("returned" if other["status"] == "returned" else "issued")
                if after
                else "problem",
                "items": items_of(after),
                "data": {"permit": None},
            },
            details={"case": other_case, "linkedCase": no, "unit": alt["id"]},
            message=f"Номер {number} принят на проверку. Проверь, у тебя ли {display(h)}.",
        )
        c.notify(
            f"work-locate:{no}",
            other["user_id"],
            f"{core.booking_label(other)}. Проверь, у тебя ли {display(h)}. Подтверди только фактический номер.",
            f"work/{target}",
        )
    else:
        stock.problem(c, alt["id"], reason, row["id"])
    return no


def decision(c, case, verdict, reason, final):
    c.sql(
        "INSERT INTO work_decisions(case_id,actor,at,verdict,reason) VALUES(?,?,?,?,?)",
        case["id"],
        c.uid,
        c.now,
        verdict,
        reason,
    )
    c.sql(
        "UPDATE work_cases SET status=?,resolved=?,revision=revision+1 WHERE id=?",
        verdict,
        c.now if final else None,
        case["id"],
    )


def resultant(c, row):
    if row["kind"] == "equipment":
        remaining = holds(c, row["id"])
        current = state(c, row, remaining)
        if remaining and row["status"] == "returned":
            current = "returned"
        return {"status": current, "items": items_of(remaining)}
    return {"status": state(c, row, [])}


def resolve(c, row, b):
    expect(b, "case", "revision", "verdict", "reason")
    case = c.one("SELECT * FROM work_cases WHERE id=? AND booking_id=?", nth(b.get("case")), row["id"])
    if not case:
        hidden()
    require_version({"version": b.get("revision")}, case["revision"])
    action = b["action"]
    verdict = "reopen" if action == "reopen" else b.get("verdict")
    reason = text(b.get("reason"), required=True)
    if (case["resolved"] is not None) != (action == "reopen"):
        conflict("Проверка уже изменилась.")
    if verdict not in ("clear", "minor", "repair", "lost", "wait", "inspect") and action != "reopen":
        bad()
    final = verdict not in ("inspect", "wait", "reopen")
    if case["unit_id"] is not None:
        h = c.one("SELECT * FROM holdings WHERE id=?", case["holding_id"])
        missing = case["kind"] in ("missing", "mismatch")
        if verdict == "lost":
            if not missing or h["received"] is not None or h["booking_id"] != row["id"]:
                bad(
                    "Утрату можно отметить только для не найденного номера. Недостающая деталь учитывается отдельно."
                )
            c.sql(
                "UPDATE holdings SET received=?,data=? WHERE id=?",
                c.now,
                packed({**data(h), "lost": True, "lostBy": c.uid}),
                h["id"],
            )
            stock.problem(c, h["unit_id"], reason, row["id"])
            stock.resolve_problem(c, h["unit_id"], "fault", reason, row["id"], missing=True)
        elif verdict == "reopen":
            if not missing:
                stock.problem(c, case["unit_id"], reason, row["id"])
        elif final:
            if case["kind"] == "incomplete" and verdict == "clear" and not data(h).get("completedAt"):
                bad("Сначала прими недостающую принадлежность с фото или укажи другое решение.")
            if missing and verdict == "repair" and not h["received"]:
                bad("Сначала прими найденную вещь.")
            if not missing or h["received"] is not None:
                stock.resolve_problem(
                    c, case["unit_id"], "repair" if verdict == "repair" else "ready", reason, row["id"]
                )
        if case["kind"] == "mismatch" and not case["related"]:
            if final:
                stock.resolve_problem(c, case["presented"], "ready", reason, row["id"])
            if action == "reopen":
                stock.problem(c, case["presented"], reason, row["id"])
    else:
        if verdict in ("lost", "repair", "wait"):
            bad("Для студии выбери результат проверки помещения.")
        if case["effect"] == "room":
            if final:
                c.sql(
                    "UPDATE studio_blocks SET removed=? WHERE id=? AND removed IS NULL",
                    c.now,
                    case["block_id"],
                )
            elif action == "reopen":
                c.sql(
                    "UPDATE work_cases SET block_id=? WHERE id=?",
                    block(c, row, case["description"]),
                    case["id"],
                )
    decision(c, case, verdict, reason, final)
    # Новый разбор архивной заявки не меняет дату её фактического приёма и не начисляет баллы заново.
    changes = {} if row["closed_at"] else resultant(c, row)
    msg = "Проверка завершена." if final else "Проверка продолжается."
    if changes.get("status") == "closed":
        msg += " Все позиции учтены. Бронь закрыта."
    return operation(
        c,
        row,
        action,
        changes=changes,
        details={"case": case["id"], "verdict": verdict, "reason": reason},
        message=msg,
    )


def part(c, row, b):
    expect(b, "case", "photos", "note")
    case = c.one(
        """SELECT * FROM work_cases WHERE id=? AND booking_id=? AND kind='incomplete' AND resolved IS NULL""",
        nth(b.get("case")),
        row["id"],
    )
    if not case:
        hidden()
    h = c.one("SELECT * FROM holdings WHERE id=?", case["holding_id"])
    if data(h).get("completedAt"):
        conflict("Деталь уже принята.")
    pics = media.selected(c, row, b, "part")
    c.sql("UPDATE holdings SET data=? WHERE id=?", packed({**data(h), "completedAt": c.now}), h["id"])
    decision(c, case, "found", "Принадлежность принята. Нужна проверка старшего.", False)
    return operation(
        c,
        row,
        "part",
        photos=pics,
        details={"case": case["id"], "note": text(b.get("note", ""))},
        message="Недостающая принадлежность принята. Осталось решение старшего.",
    )


def handover(c, row, b):
    expect(b, "case")
    case = c.one(
        """SELECT * FROM work_cases WHERE id=? AND target=? AND resolved IS NULL AND kind='mismatch'""",
        nth(b.get("case")),
        row["id"],
    )
    if not case:
        hidden()
    other = (
        core.booking(c, case["booking_id"])
        if access.rights(c)["admin"]
        else c.one("SELECT * FROM bookings WHERE id=?", case["booking_id"])
    )
    h = c.one(
        "SELECT * FROM holdings WHERE id=? AND booking_id=? AND received IS NULL",
        case["holding_id"],
        other["id"],
    )
    if not h or other["closed_at"] or row["closed_at"] or other["status"] == "returned":
        conflict("Проверь текущий состав.")
    # Уточнение фактического держателя не создаёт фиктивной физической сдачи.
    c.sql(
        "UPDATE holdings SET booking_id=?,data=? WHERE id=?",
        row["id"],
        packed({**data(h), "originalBooking": other["id"], "transferAt": c.now, "transferBy": c.uid}),
        h["id"],
    )
    decision(c, case, "handover", "Получатель подтвердил номер в своей заявке.", True)
    operation(
        c,
        other,
        "relocate",
        changes={**resultant(c, other), "data": {"permit": None}},
        details={"case": case["id"], "newBooking": row["id"]},
        message="Номер найден. Комплект пересчитан.",
    )
    return operation(
        c,
        row,
        "handover",
        changes={"status": "issued", "items": items_of(holds(c, row["id"])), "data": {"permit": None}},
        details={"case": case["id"], "from": other["id"]},
        message="Номер закреплён за твоей заявкой. Срок возврата сохранён.",
    )


def case_photos(c, case, *, include_submission=True):
    """В журнале остаётся вся передача. В случае нужны общие кадры и снимки этой вещи."""
    booking = case["booking_id"]
    event = c.one(
        "SELECT event,detail FROM work_events WHERE booking_id=? AND version=?",
        booking,
        case["version"],
    )
    detail = json.loads(event["detail"]) if event else {}
    closeups = {
        issue["photo"]: issue["unit"]
        for issue in detail.get("issues", [])
        if issue.get("kind") == "damage" and type(issue.get("photo")) is int
    }
    excluded = {pic for pic, uid in closeups.items() if uid != case["unit_id"]}
    if event and event["event"] == "exchange":
        # При обмене замечание о новой вещи не относится к повреждению старой.
        for h in c.all(
            "SELECT data FROM holdings WHERE id IN (SELECT value FROM json_each(?))",
            packed(detail.get("added", [])),
        ):
            excluded.update(data(h).get("photos", []))
    photos = [
        r
        for r in c.all(
            "SELECT id,booking_id FROM work_photos WHERE booking_id=? AND attached=? ORDER BY id",
            booking,
            case["version"],
        )
        if r["id"] not in excluded
    ]
    photos.sort(key=lambda r: r["id"] not in closeups)
    if include_submission and detail.get("submittedPhotos"):
        photos += c.all(
            """SELECT id,booking_id FROM work_photos WHERE booking_id=? AND attached IS NOT NULL
             AND purpose='submit' AND id IN (SELECT value FROM json_each(?)) ORDER BY id""",
            booking,
            packed(detail["submittedPhotos"]),
        )
    return photos


def queue(c, number=None):
    access.allow(c, "admin")
    if number is None:
        return {
            "items": [caseline(p) for p in c.all(CASES + " ORDER BY p.resolved IS NOT NULL,p.id DESC")]
        }
    p = c.one(CASES + " WHERE p.id=?", number)
    if not p:
        hidden()
    row = core.booking(c, p["booking_id"])
    details = {
        **caseline(p),
        "version": row["version"],
        "revision": p["revision"],
        "description": p["description"],
        "reporter": person(c, p["reporter"]),
        "owner": person(c, row["user_id"]),
        "curator": person(c, row["curator"] or row["receiver"]),
        "unit": p["unit_id"],
        "model": p["model_id"],
        "related": p["related"],
        "location": p["location"],
        "decisions": [],
        "visits": [],
        "affected": [],
    }
    if p["presented"]:
        details["otherNumber"] = c.one("SELECT number FROM units WHERE id=?", p["presented"])[0]
    photos = case_photos(c, p)
    photos += c.all(
        """SELECT w.id,w.booking_id FROM work_photos w JOIN work_events e ON e.booking_id=w.booking_id AND w.attached=e.version
        WHERE e.booking_id=? AND e.event='part' AND json_extract(e.detail,'$.case')=?""",
        row["id"],
        p["id"],
    )
    if p["related"]:
        related = c.one("SELECT * FROM work_cases WHERE id=?", p["related"])
        if related:
            photos += case_photos(c, related, include_submission=False)
    visible = {n: work_retention.visible(c, n) for n in {item[1] for item in photos}}
    details["photos"] = [{"id": i[0], "booking": i[1]} for i in photos if i[0] in visible[i[1]]]
    for item in c.all(
        """SELECT d.*, u.profile, u.first_name FROM work_decisions d
           JOIN users u ON u.id=d.actor WHERE d.case_id=? ORDER BY d.id""",
        p["id"],
    ):
        details["decisions"].append(
            {
                "at": iso(item["at"]),
                "actor": person_name(item),
                "verdict": VERDICTS[item["verdict"]],
                "reason": item["reason"],
            }
        )
    if p["unit_id"]:
        details["visits"] = [
            {
                "id": h["booking_id"],
                "kind": h["kind"],
                "displayNo": h["ref_no"],
                "issued": iso(h["issued"]),
                "received": iso(h["received"]),
            }
            for h in c.all(
                """SELECT h.booking_id,h.issued,h.received,b.kind,b.ref_no
                   FROM holdings h JOIN bookings b ON b.id=h.booking_id
                   WHERE h.unit_id=? ORDER BY h.issued DESC,h.id DESC""",
                p["unit_id"],
            )
        ]
        if not p["resolved"]:
            details["affected"] = [
                affected_booking(future)
                for future in c.all(
                    """SELECT id,kind,ref_no,title,starts FROM bookings
              WHERE kind='equipment' AND closed_at IS NULL AND id!=? AND ends>?
              AND status IN ('pending','approved') AND json_extract(items,?)>0 ORDER BY starts,id""",
                    row["id"],
                    c.now,
                    '$."' + str(details["model"]) + '"',
                )
            ]
    elif not p["resolved"]:
        for future in c.all(
            "SELECT * FROM bookings WHERE kind=? AND starts>=? AND closed_at IS NULL AND id!=?",
            row["kind"],
            c.now,
            row["id"],
        ):
            if (
                p["effect"] == "room"
                or p["effect"] == "feature"
                and p["feature"] in data(future).get("needs", [])
            ):
                details["affected"].append(affected_booking(future))
    return details


def affected_booking(row):
    return {
        "id": row["id"],
        "kind": row["kind"],
        "displayNo": row["ref_no"],
        "title": row["title"],
        "start": iso(row["starts"]),
    }
