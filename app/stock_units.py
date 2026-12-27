"""Physical passports. Operations never release a holder or change an issued snapshot."""

import base64
import binascii
import json
from datetime import date

from . import access
from .common import bad, clean, conflict, hidden, iso, names, only, packed, require_version, timestamp
from .stock_engine import quantity

ICONS = ("camera", "lens", "battery", "audio", "light", "stand", "other")
STATES = {"ready": "Готов", "fault": "Неисправен", "repair": "На ремонте", "retired": "Списан"}


def text(value, limit=500, *, required=False):
    if not isinstance(value, str):
        bad("Ожидается текстовое значение.")
    try:
        valid = len(value.encode("utf-16-le")) <= 2 * limit
    except UnicodeError:
        valid = False
    if not valid or (required and not value.strip()) or "\x00" in value:
        bad(f"Проверь текст. Допустимо до {limit} символов, обязательные поля нужно заполнить.")
    return value.strip()


def photo(value):
    if not isinstance(value, str):
        bad()
    if not value or value in {f"/art/equipment-{k}.svg" for k in ICONS}:
        return value
    head, _, encoded = value.partition(",")
    signatures = {
        "data:image/jpeg;base64": b"\xff\xd8\xff",
        "data:image/png;base64": b"\x89PNG\r\n\x1a\n",
        "data:image/webp;base64": b"RIFF",
    }
    if head not in signatures or len(encoded) > 110000:
        bad("Нужно фото JPEG, PNG или WebP до 80 КБ.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        bad("Не удалось прочитать фото.")
    if (
        not raw.startswith(signatures[head])
        or len(raw) > 81920
        or (head == "data:image/webp;base64" and raw[8:12] != b"WEBP")
    ):
        bad("Проверь формат и размер фото.")
    return value


def boolean(value):
    if type(value) is not bool:
        bad()
    return int(value)


def price(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 999999999):
        bad("Укажи стоимость в целых рублях.")
    return value


def id_number(value):
    if type(value) is not int or not 0 < value < 2**53:
        bad("Проверь номер записи.")
    return value


def get_unit(c, unit_id):
    row = c.one("SELECT * FROM units WHERE id=? AND removed IS NULL", id_number(unit_id))
    if not row:
        hidden()
    return row


def stamp(c, unit, event, *, reason="", picture="", booking_id=None, details=None):
    n = c.sql(
        """INSERT INTO stock_events(model_id,unit_id,number,actor,at,event,booking_id,note,photo,detail)
       VALUES(?,?,?,?,?,?,?,?,?,?)""",
        unit["model_id"],
        unit["id"],
        unit["number"],
        c.uid,
        c.now,
        event,
        booking_id,
        reason,
        picture,
        packed(details or {}),
    ).lastrowid
    c.changed()
    return n


def held(c, unit_id):
    return c.one("SELECT * FROM holdings WHERE unit_id=? AND received IS NULL", unit_id)


def change_unit(c, unit, fields, event, *, reason="", picture="", booking_id=None, details=None):
    # This function only receives explicit, application-owned column names.
    changes = {k: v for k, v in fields.items() if unit[k] != v}
    cols = "".join(f"{key}=?," for key in changes)
    cursor = c.sql(
        f"UPDATE units SET {cols}version=version+1 WHERE id=? AND version=?",
        *changes.values(),
        unit["id"],
        unit["version"],
    )
    if cursor.rowcount != 1:
        conflict()
    delta = {key: [unit[key], v] for key, v in changes.items() if key not in ("photo", "pinned_photo")}
    stamp(
        c,
        unit,
        event,
        reason=reason,
        picture=picture,
        booking_id=booking_id,
        details={**(details or {}), "diff": delta},
    )
    return {"number": unit["id"], "version": unit["version"] + 1}


def validate_label(c, model_id, number, exclude=0):
    if not quantity(number):
        bad("Номер на наклейке должен содержать от одной до шести цифр.")
    if c.one(
        """SELECT 1 FROM units WHERE model_id=? AND number=? AND id!=?
                AND state!='retired' AND removed IS NULL""",
        model_id,
        number,
        exclude,
    ):
        conflict(f"Номер {number} уже используется у этой модели.")


def add_units(c, model, body):
    only(body, "version", "numbers", "place", "contents")
    require_version(body, model["version"])
    if model["archived"] is not None:
        conflict("Сначала восстанови модель из архива.")
    labels = body.get("numbers")
    if (
        not isinstance(labels, list)
        or not labels
        or not all(quantity(n) for n in labels)
        or len(set(labels)) != len(labels)
    ):
        bad("Укажи разные номера от 1 до 999999.")
    place = text(body.get("place"), 120, required=True)
    contents = text(body.get("contents", ""))
    for number in labels:
        validate_label(c, model["id"], number)
    for number in labels:
        uid = c.sql(
            "INSERT INTO units(model_id,number,place,contents) VALUES(?,?,?,?)",
            model["id"],
            number,
            place,
            contents,
        ).lastrowid
        stamp(c, get_unit(c, uid), "Добавлен экземпляр", reason=place)
    c.sql("UPDATE models SET version=version+1 WHERE id=?", model["id"])
    return {"number": model["id"], "version": model["version"] + 1}


def passport_patch(c, unit, data):
    only(data, "number", "inventory", "serial", "contents", "purchased", "warranty", "cost", "photo")
    out = {}
    if "number" in data and data["number"] != unit["number"]:
        if held(c, unit["id"]):
            conflict("Менять наклейку можно после фактического приёма.")
        validate_label(c, unit["model_id"], data["number"], unit["id"])
        out["number"] = data["number"]
    elif "number" in data and not quantity(data["number"]):
        bad()
    for k in ("inventory", "serial"):
        if k not in data:
            continue
        value = clean(text(data[k], 100))
        if value and any(
            r[0].casefold() == value.casefold()
            for r in c.all(
                f"SELECT {k} FROM units WHERE id!=? AND {k}!='' AND removed IS NULL", unit["id"]
            )
        ):
            conflict("Этот серийный или инвентарный номер уже записан в другом паспорте.")
        out[k] = value
    for k in ("purchased", "warranty"):
        if k in data:
            v = text(data[k], 10)
            try:
                if v and date.fromisoformat(v).isoformat() != v:
                    raise ValueError
            except ValueError:
                bad("Укажи дату в формате ГГГГ-ММ-ДД.")
            out[k] = v
    warranty = out.get("warranty", unit["warranty"])
    purchased = out.get("purchased", unit["purchased"])
    if warranty and purchased and warranty < purchased:
        bad("Проверь дату покупки и гарантию.")
    if "contents" in data:
        out["contents"] = text(data["contents"])
    if "photo" in data:
        out["photo"] = photo(data["photo"])
    if "cost" in data:
        out["cost"] = price(data["cost"])
    return {k: v for k, v in out.items() if unit[k] != v}


def problem(c, unit_id, reason, booking_id=None, *, picture=""):
    access.allow(c, "admin")
    u = get_unit(c, unit_id)
    if u["state"] == "retired":
        conflict("Экземпляр списан.")
    reason = text(reason, 500, required=True)
    picture = photo(picture)
    if booking_id is not None and not c.one(
        "SELECT 1 FROM bookings WHERE id=? AND kind='equipment'", id_number(booking_id)
    ):
        hidden()
    c.sql(
        """INSERT INTO stock_faults(unit_id,booking_id,actor,opened,reason,photo)
             VALUES(?,?,?,?,?,?)""",
        unit_id,
        booking_id,
        c.uid,
        c.now,
        reason,
        picture,
    )
    result = change_unit(
        c,
        u,
        {"state": "fault" if u["state"] == "ready" else u["state"]},
        "Нужна проверка",
        reason=reason,
        picture=picture,
        booking_id=booking_id,
    )
    c.seniors(
        f"fault:{unit_id}:{result['version']}",
        f"Нужна проверка экземпляра №{u['number']}. {reason}",
        f"inventory/{u['model_id']}",
    )
    return result


def start_repair(c, u, reason, booking_id=None, *, data=None):
    data = data or {}
    only(data, "responsible", "destination", "expected", "cost", "note", "photo", "discovered")
    if u["state"] in ("repair", "retired") or held(c, u["id"]):
        conflict("Сначала проверь состояние и фактический возврат.")
    who = id_number(data.get("responsible", c.uid))
    if not c.one(
        """SELECT 1 FROM grants g JOIN users u ON g.user_id=u.id
                    WHERE g.staff IN ('admin','senior') AND u.archived IS NULL AND u.id=?""",
        who,
    ):
        bad("Выбери действующего сотрудника.")
    dest = text(data.get("destination", "Ожидает передачи в мастерскую"), 120, required=True)
    expected = timestamp(data.get("expected"))
    detected = timestamp(data.get("discovered")) if data.get("discovered") else c.now
    if detected > c.now or (expected is not None and expected < c.now):
        bad("Проверь дату обнаружения и ожидаемый возврат.")
    picture = photo(data.get("photo", ""))
    booking = c.one(
        "SELECT * FROM stock_faults WHERE unit_id=? AND closed IS NULL ORDER BY id DESC LIMIT 1",
        u["id"],
    )
    if booking:
        picture = picture or booking["photo"]
        booking_id = booking_id or booking["booking_id"]
        if not data.get("discovered"):
            detected = booking["opened"]
    rid = c.sql(
        """INSERT INTO stock_repairs(unit_id,booking_id,fault,photo,discovered,responsible,destination,
       expected,cost,actor,sent,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        u["id"],
        booking_id,
        reason,
        picture,
        detected,
        who,
        dest,
        expected,
        price(data.get("cost")),
        c.uid,
        c.now,
        text(data.get("note", "")),
    ).lastrowid
    return change_unit(
        c,
        u,
        {"state": "repair", "place": dest},
        "Передано в ремонт",
        reason=reason,
        picture=picture,
        booking_id=booking_id,
        details={"repair": rid},
    )


def resolve_problem(c, unit_id, state, reason, booking_id=None, *, missing=False):
    access.allow(c, "senior")
    u = get_unit(c, unit_id)
    reason = text(reason, 500, required=True)
    if state not in ("ready", "repair", "fault") or (missing and state != "fault"):
        bad()
    if u["state"] == "retired":
        conflict("Экземпляр списан.")
    if booking_id is not None:
        if not c.one("SELECT 1 FROM bookings WHERE id=? AND kind='equipment'", id_number(booking_id)):
            hidden()
    if state == "repair" and u["state"] != "repair":
        result = start_repair(c, u, reason, booking_id)
    else:
        result = None
    c.sql(
        """UPDATE stock_faults SET closed=?,result=?,resolved_by=?
               WHERE unit_id=? AND booking_id IS ? AND closed IS NULL""",
        c.now,
        reason,
        c.uid,
        unit_id,
        booking_id,
    )
    if result:
        return result
    changes = {}
    if state == "fault":
        if u["state"] != "repair":
            changes["state"] = "fault"
        if missing:
            changes["missing"] = 1
    elif state == "ready" and u["state"] != "repair":
        if not c.one("SELECT 1 FROM stock_faults WHERE unit_id=? AND closed IS NULL", unit_id):
            if not u["missing"] or booking_id is None:
                changes.update(state="ready", missing=0)
    return change_unit(c, u, changes, "Решение по неисправности", reason=reason, booking_id=booking_id)


def act(c, unit_id, b):
    action = b.get("action")
    access.allow(c, "admin" if action in ("note", "move", "problem") else "senior")
    u = get_unit(c, unit_id)
    require_version(b, u["version"])
    if u["state"] == "retired":
        conflict("Списанная вещь хранится в архиве.")
    required = ("action", "version")
    if action == "edit":
        only(b, *required, "data")
        patch = passport_patch(c, u, b.get("data"))
        if not patch:
            conflict("Паспорт не изменился.")
        return change_unit(c, u, patch, "Изменён паспорт", picture=patch.get("photo", ""))
    if action == "move":
        only(b, *required, "place")
        place = text(b.get("place"), 120, required=True)
        if place == u["place"]:
            conflict("Уже указано это место.")
        return change_unit(c, u, {"place": place}, "Перемещение", reason=place)
    if action == "note":
        only(b, *required, "note", "photo", "pin")
        message, picture = text(b.get("note", "")), photo(b.get("photo", ""))
        if not message and not picture:
            bad("Добавь заметку или фото.")
        fields = {"pinned": message, "pinned_photo": picture} if boolean(b.get("pin", False)) else {}
        return change_unit(
            c, u, fields, "Закреплена заметка" if fields else "Заметка", reason=message, picture=picture
        )
    if action == "unpin":
        only(b, *required)
        if not u["pinned"] and not u["pinned_photo"]:
            conflict("Нет закреплённой заметки.")
        return change_unit(c, u, {"pinned": "", "pinned_photo": ""}, "Заметка откреплена")
    if action == "problem":
        only(b, *required, "reason", "photo")
        return problem(c, unit_id, b.get("reason"), picture=b.get("photo", ""))
    if action == "remove":
        only(b, *required, "confirmed", "reason")
        if b.get("confirmed") is not True:
            bad("Подтверди удаление ошибочного паспорта.")
        if c.one("SELECT 1 FROM holdings WHERE unit_id=?", unit_id) or c.one(
            "SELECT 1 FROM stock_events WHERE unit_id=? AND event!='Добавлен экземпляр'", unit_id
        ):
            conflict("У вещи есть история. Для вывода из рентала используй списание.")
        return change_unit(
            c,
            u,
            {"removed": c.now},
            "Удалена ошибочная запись",
            reason=text(b.get("reason"), required=True),
        )
    if action == "state":
        only(
            b,
            *required,
            "state",
            "reason",
            "checked",
            "confirmed",
            "repair",
            "place",
            "cost",
            "missing",
        )
        state = b.get("state")
        reason = text(b.get("reason"), required=True)
        if state not in ("ready", "retired", "repair", "fault") or b.get("confirmed") is not True:
            bad("Подтверди выбранное действие.")
        if held(c, unit_id):
            conflict("Экземпляр ещё на руках. Сначала прими возврат.")
        if state == "repair":
            return start_repair(c, u, reason, data=b.get("repair"))
        if state == "fault":
            if u["state"] == "repair":
                conflict("Сначала заверши ремонт.")
            return change_unit(
                c,
                u,
                {"state": "fault", "missing": boolean(b.get("missing", False))},
                "Экземпляр недоступен",
                reason=reason,
            )
        if state == "ready" and b.get("checked") is not True:
            bad("Сначала проверь исправность экземпляра.")
        if state == "ready" and u["state"] == "ready" and not u["missing"]:
            conflict("Экземпляр уже готов.")
        if c.one(
            "SELECT 1 FROM stock_faults WHERE unit_id=? AND closed IS NULL AND booking_id IS NOT NULL",
            unit_id,
        ):
            conflict("Сначала прими решение по проблеме в заявке.")
        patch = {"state": state, "missing": 0}
        if u["state"] == "repair":
            if state == "ready":
                patch["place"] = text(b.get("place"), 120, required=True)
            c.sql(
                """UPDATE stock_repairs SET finished=?,result=?,checked_by=?,cost=coalesce(?,cost)
                       WHERE unit_id=? AND finished IS NULL""",
                c.now,
                reason,
                c.uid,
                price(b.get("cost")),
                unit_id,
            )
        c.sql(
            "UPDATE stock_faults SET closed=?,result=?,resolved_by=? WHERE unit_id=? AND closed IS NULL",
            c.now,
            reason,
            c.uid,
            unit_id,
        )
        return change_unit(
            c, u, patch, "Списан" if state == "retired" else "Исправность проверена", reason=reason
        )
    hidden()


def passport(c, unit_id):
    u = get_unit(c, unit_id)
    record = dict(u)
    record.update({"pinnedPhoto": record.pop("pinned_photo"), "missing": bool(u["missing"])})
    events = []
    for row in c.all(
        """SELECT s.*,u.profile,b.ref_no,old.ref_no AS previous_ref_no
       FROM stock_events s LEFT JOIN users u ON s.actor=u.id
       LEFT JOIN bookings b ON b.id=s.booking_id
       LEFT JOIN bookings old ON old.id=json_extract(s.detail,'$.previous')
       WHERE s.unit_id=? ORDER BY s.at DESC,s.id DESC""",
        unit_id,
    ):
        events.append(
            {
                "id": row["id"],
                "event": row["event"],
                "at": iso(row["at"]),
                "actor": names(json.loads(row["profile"])) if row["profile"] else "Система",
                "booking": row["booking_id"],
                "displayNo": row["ref_no"],
                "previousDisplayNo": row["previous_ref_no"],
                "number": row["number"],
                "note": row["note"],
                "photo": row["photo"],
                "detail": json.loads(row["detail"]),
            }
        )
    history = c.all(
        """SELECT h.*,b.ends,b.ref_no,u.profile FROM holdings h JOIN bookings b ON h.booking_id=b.id
                    JOIN users u ON b.user_id=u.id WHERE h.unit_id=? ORDER BY h.id DESC""",
        unit_id,
    )
    holder = next((h for h in history if h["received"] is None), None)
    seconds = sum(
        max(0, (h["received"] if h["received"] is not None else c.now) - h["issued"]) for h in history
    )
    repairs = [
        dict(r)
        for r in c.all(
            """SELECT r.*,u.profile,b.ref_no AS displayNo FROM stock_repairs r
                         JOIN users u ON r.responsible=u.id LEFT JOIN bookings b ON b.id=r.booking_id
                         WHERE r.unit_id=? ORDER BY r.id DESC""",
            unit_id,
        )
    ]
    for repair in repairs:
        repair["person"] = names(json.loads(repair.pop("profile")))
        for key in ("expected", "finished", "sent", "discovered"):
            repair[key] = iso(repair[key])
    record.update(
        {
            "holder": names(json.loads(holder["profile"])) if holder else None,
            "due": iso(holder["ends"]) if holder else None,
            "booking": holder["booking_id"] if holder else None,
            "displayNo": holder["ref_no"] if holder else None,
            "issues": len(history),
            "days": (seconds + 86399) // 86400,
            "events": events,
            "repairs": repairs,
            "lastService": next((r["finished"] for r in repairs if r["finished"]), None),
        }
    )
    return record
