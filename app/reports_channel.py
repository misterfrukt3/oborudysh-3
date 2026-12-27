"""Одна рабочая карточка на бронь и неизменяемые публикации истории."""

import json

from .booking_core import assigned, name
from .common import conflict, iso, packed
from .reports_config import fault
from .reports_digest import after_approval, describe, held, ref
from .schedule import DAY, fmt, moscow

STATUS = {
    "pending": "На согласовании",
    "approved": "Согласовано",
    "correction": "Нужны исправления",
    "declined": "Отказано",
    "cancelled": "Отменено",
    "expired": "Срок доработки истёк",
    "issued": "На руках",
    "returned": "Ожидает проверки",
    "problem": "Есть проблема",
    "closed": "Закрыто",
}
STEPS = {
    "pending": "Рассмотреть",
    "correction": "Исправить заявку",
    "issued": "Принять",
    "returned": "Проверить сдачу",
    "problem": "Разобрать проблему",
}


def contact(c, uid):
    if not uid:
        return "Пока не назначен"
    username = c.user(uid)["username"]
    return (name(c, uid) or "Сотрудник") + (f" · @{username}" if username else "")


def models(c, items):
    labels = []
    for mid, amount in items.items():
        row = c.one("SELECT name FROM models WHERE id=?", int(mid))
        labels.append(f"{row[0] if row else 'Модель ' + mid} × {amount}")
    return labels


def forecast(row):
    data = json.loads(row["data"])
    if row["status"] == "approved" and data.get("arrivalFor") == [
        row["kind"],
        row["starts"],
        row["ends"],
    ]:
        return data.get("arrival")
    return None


def tags(row):
    resource = "Оборудование" if row["kind"] == "equipment" else "Студия" + row["kind"]
    return f"#{resource} #{resource}_{row['ref_no']}"


def card(c, row):
    n = row["id"]
    data = json.loads(row["data"])
    gear = row["kind"] == "equipment"
    state = STATUS.get(row["status"], row["status"])
    if row["status"] == "issued" and not gear:
        state = "Открыта"
    next_step = STEPS.get(row["status"], "Выдать" if gear else "Открыть")
    at = row["due"] or (row["starts"] if row["status"] in ("approved", "pending") else row["ends"])
    if row["closed_at"]:
        next_step = "Завершено"
    else:
        next_step += " · " + fmt(at)
    lines = [row["title"] + " · " + row["org"], "Автор · " + contact(c, row["user_id"])]
    lines.append(f"{fmt(row['starts'])} — {fmt(row['ends'])}")
    for slot, label in [("opener", "Выдача" if gear else "Открытие"), ("receiver", "Приём")]:
        lines.append(label + " · " + contact(c, assigned(row, slot)))
    if gear:
        items = json.loads(row["items"])
        labels = models(c, items)
        lines.append(
            f"{sum(items.values())} шт. · "
            + ", ".join(labels[:5])
            + (f" · ещё {len(labels) - 5}" if len(labels) > 5 else "")
        )
        if row["issue_at"] and not row["closed_at"]:
            lines.append("На руках · " + (describe(held(c, n)) or "ничего"))
    else:
        lines.append(row["purpose"] or row["title"])
        lines.extend(data.get("needs", []))
        if data.get("assistance"):
            lines.append("Помощь · " + data["assistance"])
    if forecast(row):
        lines.append("Ожидается к " + fmt(data["arrival"]))
    if data.get("eta") and row["status"] == "issued":
        lines.append("Обещанный возврат · " + fmt(data["eta"]))
    warnings = []
    if not row["closed_at"]:
        if row["status"] in ("pending", "approved", "correction"):
            if any(moscow(t).weekday() == 5 for t in (row["starts"], row["ends"])):
                warnings.append("Суббота")
            if row["starts"] - row["created"] < 2 * DAY:
                warnings.append("Меньше 48 часов до начала при подаче")
        if row["status"] == "problem" or c.one(
            "SELECT 1 FROM work_cases WHERE booking_id=? AND resolved IS NULL", n
        ):
            warnings.append("Проблема")
        if (
            row["status"] == "pending"
            and data.get("repeat")
            and after_approval(c, row)
            or c.one("SELECT 1 FROM work_reviews WHERE booking_id=? AND state='pending'", n)
        ):
            warnings.append("Нужно повторно согласовать")
    return {
        "title": ref(row),
        "number": n,
        "displayNo": row["ref_no"],
        "kind": row["kind"],
        "tags": tags(row),
        "status": state,
        "next": next_step,
        "lines": lines,
        "warnings": warnings,
        "route": f"booking/{n}",
        "chat": f"chat/{n}",
        "work": f"work/{n}",
        "version": row["version"],
    }


def history_tag(c, ev, row):
    event = ev["event"]
    tag = {
        "Заявка отправлена": "Создание",
        "Бронь отменена": "Отмена",
        "Самостоятельная сдача": "Сдача",
        "Частичный возврат": "ЧастичныйВозврат",
        "Приём": "Возврат",
        "Приём студии": "Возврат",
        "Заявка согласована": "Согласование",
        "Решение по составу": "ПовторноеСогласование",
        "Решение по проблеме": "Проблема",
        "В заявке отказано": "Отказ",
    }.get(event, event.replace(" ", ""))
    if event == "Заявка согласована" and c.one(
        "SELECT 1 FROM booking_events WHERE booking_id=? AND version<? AND json_extract(detail,'$.approved')=1",
        ev["number"],
        ev["version"],
    ):
        tag = "ПовторноеСогласование"
    return f"{tags(row)} #{tag}"


def history(c):
    for h in c.all(
        """SELECT s.*,b.kind,b.ref_no FROM channel_sim s JOIN bookings b
       ON b.id=json_extract(s.body,'$.number') WHERE s.target='history' AND s.sent IS NULL
       AND s.retry<=? ORDER BY s.created,s.rowid LIMIT 150""",
        c.now,
    ):
        ev = json.loads(h["body"])
        # Preserve the event's room and visible number even after a transfer.
        ev.setdefault("kind", h["kind"])
        ev.setdefault("displayNo", h["ref_no"])
        ev["tags"] = history_tag(c, ev, {"kind": ev["kind"], "ref_no": ev["displayNo"]})
        if h["event_key"].startswith("history:"):
            for photo in ev["detail"].get("photos", []):
                c.sql(
                    """INSERT OR IGNORE INTO channel_sim(event_key,target,created,body) VALUES(?,?,?,?)""",
                    f"photo:{ev['number']}:{photo}",
                    "history",
                    h["created"],
                    packed(
                        {
                            "event": ev["event"],
                            "number": ev["number"],
                            "kind": ev["kind"],
                            "displayNo": ev["displayNo"],
                            "version": ev["version"],
                            "tags": ev["tags"],
                            "photo": photo,
                        }
                    ),
                )
        if fault(c, "history"):
            c.sql(
                "UPDATE channel_sim SET retry=?,attempts=attempts+1 WHERE event_key=?",
                c.now + 60,
                h["event_key"],
            )
        else:
            c.sql(
                "UPDATE channel_sim SET body=?,attempts=attempts+1,sent=? WHERE event_key=?",
                packed(ev),
                c.now,
                h["event_key"],
            )
            c.changed()


def cards(c):
    history(c)
    for row in c.all(
        """SELECT b.*,r.generation,s.event_key FROM bookings b LEFT JOIN report_cards r ON r.booking=b.id
     LEFT JOIN channel_sim s ON s.event_key='work:'||b.id
     WHERE (r.version IS NULL OR r.version!=b.version OR s.event_key IS NULL
         OR json_extract(r.body,'$.displayNo') IS NULL)
        AND coalesce(s.retry,0)<=? ORDER BY b.updated LIMIT 150""",
        c.now,
    ):
        n = row["id"]
        key = f"work:{n}"
        generation = row["generation"] or 1
        data = card(c, row)
        if not row["event_key"] and row["generation"]:
            generation += 1
        data["link"] = f"work:{n}:{generation}"
        body = packed(data)
        c.sql(
            """INSERT INTO channel_sim(event_key,target,created,body,attempts) VALUES(?,'work',?,?,1)
         ON CONFLICT(event_key) DO UPDATE SET attempts=attempts+1,sent=NULL,retry=0,body=excluded.body""",
            key,
            c.now,
            body,
        )
        if fault(c, "work"):
            c.sql("UPDATE channel_sim SET retry=? WHERE event_key=?", c.now + 60, key)
            continue
        c.sql("UPDATE channel_sim SET sent=? WHERE event_key=?", c.now, key)
        c.sql(
            "INSERT OR REPLACE INTO report_cards VALUES(?,?,?,?,?)",
            n,
            row["version"],
            generation,
            body,
            c.now,
        )
        c.changed()


def remove(c, n, version):
    if not c.one("SELECT 1 FROM report_cards WHERE booking=? AND generation=?", n, version):
        conflict("Карточка уже изменилась.")
    c.sql("DELETE FROM channel_sim WHERE event_key=?", f"work:{n}")
    c.audit(None, "Имитация недоступной карточки", {"booking": n})
    return {}


def channel(c):
    return {
        "cards": [
            {
                "number": r["booking"],
                "displayNo": body.get("displayNo", r["ref_no"]),
                "generation": r["generation"],
                "updated": iso(r["updated"]),
                "body": body,
            }
            for r in c.all("""SELECT r.*,b.ref_no FROM report_cards r JOIN bookings b ON b.id=r.booking
                 JOIN channel_sim s ON s.event_key='work:'||r.booking
                 WHERE s.sent IS NOT NULL ORDER BY r.updated DESC LIMIT 100""")
            if (body := json.loads(r["body"]))
        ],
        "history": [
            {
                "event": d["event"],
                "tags": d["tags"],
                "number": d["number"],
                "displayNo": visible,
                "label": ref({"kind": d.get("kind", row["kind"]), "ref_no": visible}),
                "photo": d.get("photo"),
                "at": iso(row["created"]),
            }
            for row in c.all("""SELECT s.*,b.kind,b.ref_no FROM channel_sim s JOIN bookings b
                      ON b.id=json_extract(s.body,'$.number') WHERE s.target='history' AND s.sent IS NOT NULL
                      ORDER BY s.created DESC,s.rowid DESC LIMIT 150""")
            if (d := json.loads(row["body"])) and (visible := d.get("displayNo", row["ref_no"]))
        ],
    }
