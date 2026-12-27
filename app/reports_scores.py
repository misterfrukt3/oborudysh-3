"""Журнал целых тысячных. Выдача, закрытие и фиксация награды — одна транзакция."""

import json
from collections import Counter

from .booking_core import name
from .common import bad, hidden, iso, limited, names, only, packed
from .reports_config import date_id, fault, number, options
from .schedule import DAY, midnight

LABELS = {
    "equipment": "Передача техники",
    "open626": "Открытие 626",
    "receive626": "Приём 626",
    "open628": "Открытие 628",
    "receive628": "Приём 628",
    "bonus": "Администратор дня",
    "correction": "Корректировка",
}


def full(c, uid):
    person = c.user(uid)
    return names(json.loads(person["profile"] or "{}")) if person else ""


def add(c, key, uid, kind, rate, *, booking=None, day=None, original=None, amount=None, reason=None):
    if not uid:
        return
    row = c.sql(
        """INSERT INTO report_scores(id,uid,label,at,booking,day,kind,amount,rate,reason,original,actor)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
        key,
        uid,
        full(c, uid),
        c.now,
        booking,
        day,
        kind,
        rate if amount is None else amount,
        rate,
        reason or LABELS[kind],
        original,
        c.uid if original else None,
    )
    if row.rowcount:
        c.changed()


def award(c, row):
    if row["status"] != "closed" or not row["closed_at"]:
        return
    rates = options(c, "rates")["data"]
    n = row["id"]
    kind = row["kind"]
    if kind == "equipment":
        people = c.all(
            """SELECT issuer FROM holdings WHERE booking_id=?
                 AND json_extract(data,'$.originalBooking') IS NULL
               UNION SELECT receiver FROM holdings WHERE booking_id=? AND receiver IS NOT NULL
               UNION SELECT actor FROM work_events WHERE booking_id=? AND event IN ('issue','extra','receive','exchange')""",
            n,
            n,
            n,
        )
        for (staff,) in people:
            add(c, f"v3:{kind}:{n}:{staff}", staff, kind, rates[kind], booking=n)
    else:
        d = json.loads(row["data"])
        for action, field in [("open", "actualOpener"), ("receive", "actualReceiver")]:
            uid = d.get(field)
            add(c, f"v3:{kind}:{n}:{action}:{uid}", uid, action + kind, rates[action + kind], booking=n)


def operations(c, first, end):
    """Фактические действия по версиям. Отсутствующее время открытия остаётся неизвестным."""
    records = []

    def record(uid, n, kind, at, amount=0):
        if uid:
            records.append({"uid": uid, "booking": n, "kind": kind, "at": at, "amount": amount})

    for ev in c.all(
        """SELECT e.*,
        EXISTS(SELECT 1 FROM booking_events prev WHERE prev.booking_id=e.booking_id AND prev.version<e.version
            AND json_extract(prev.detail,'$.approved')=1) AS previous
        FROM booking_events e WHERE e.at>=? AND e.at<?""",
        first,
        end,
    ):
        d = json.loads(ev["detail"])
        if d.get("approved"):
            record(ev["actor"], ev["booking_id"], "repeat" if ev["previous"] else "approval", ev["at"])
        for slot in ("curator", "opener", "receiver"):
            new = d.get("changes", {}).get(slot, [None, None])[1]
            if new and not any(
                r["booking"] == ev["booking_id"] and r["uid"] == new and r["kind"] == "assigned"
                for r in records[-3:]
            ):
                record(new, ev["booking_id"], "assigned", ev["at"])
        if d.get("changes", {}).get("status", [None, None])[1] == "declined":
            record(ev["actor"], ev["booking_id"], "declined", ev["at"])
    for ev in c.all(
        """SELECT * FROM work_events WHERE at>=? AND at<? AND event IN
               ('issue','extra','receive','exchange','review')""",
        first,
        end,
    ):
        d = json.loads(ev["detail"])
        event = ev["event"]
        if event == "review":
            if d.get("accepted"):
                record(ev["actor"], ev["booking_id"], "repeat", ev["at"])
            continue
        count = len(d.get("added", []))
        if event == "receive":
            count = c.one(
                """SELECT count(*) FROM holdings WHERE booking_id=? AND receiver=? AND
                         json_extract(data,'$.receivedEvent')=?""",
                ev["booking_id"],
                ev["actor"],
                ev["version"],
            )[0]
            if not count:
                count = len(d.get("accepted", []))
        record(
            ev["actor"], ev["booking_id"], "take" if event == "receive" else "issue", ev["at"], count
        )
    for row in c.all(
        """SELECT * FROM bookings WHERE kind!='equipment'
      AND ((issue_at>=? AND issue_at<?) OR (json_extract(data,'$.receivedAt')>=? AND json_extract(data,'$.receivedAt')<?))""",
        first,
        end,
        first,
        end,
    ):
        d = json.loads(row["data"])
        opened = row["issue_at"]
        received = d.get("receivedAt")
        if opened and first <= opened < end or not opened and first <= row["starts"] < end and received:
            record(d.get("actualOpener"), row["id"], "open" + row["kind"], opened)
        if received and first <= received < end:
            record(d.get("actualReceiver"), row["id"], "receive" + row["kind"], received)
    return records


def leaders(c, day):
    date = date_id(day)
    existing = c.one("SELECT winners FROM report_daily WHERE day=?", date)
    if existing:
        return json.loads(existing[0])
    events = operations(c, midnight(day), midnight(day) + DAY)
    counts = Counter(e["uid"] for e in events if e["kind"] not in ("assigned", "declined"))
    top = max(counts.values(), default=0)
    return [
        {
            "uid": uid,
            "name": name(c, uid) or f"Сотрудник {uid}",
            "count": count,
            "actions": [
                e for e in events if e["uid"] == uid and e["kind"] not in ("assigned", "declined")
            ],
        }
        for uid, count in counts.items()
        if count == top
    ]


def daily(c, day, winners):
    date = date_id(day)
    if not c.sql(
        "INSERT OR IGNORE INTO report_daily VALUES(?,?,?)", date, c.now, packed(winners)
    ).rowcount:
        return
    rates = options(c, "rates")["data"]
    if rates["enabled"]:
        for w in winners:
            add(c, f"day:{date}:{w['uid']}", w["uid"], "bonus", rates["bonus"], day=date)


def correct(c, b):
    only(b, "id", "amount", "reason")
    original = c.one(
        "SELECT * FROM report_scores WHERE id=?", limited(b.get("id"), 160, "id", required=True)
    )
    if not original:
        hidden()
    reason = limited(b.get("reason"), 500, "reason", required=True, multiline=True)
    amount = number(b.get("amount"), -1000000, 1000000)
    if not amount:
        bad("Укажи изменение суммы со знаком.")
    num = c.audit(
        original["uid"],
        "Корректировка баллов",
        {"id": original["id"], "reason": reason, "amount": amount},
    )
    add(
        c,
        f"adjust:{num}:{original['uid']}",
        original["uid"],
        "correction",
        original["rate"],
        booking=original["booking"],
        day=original["day"],
        original=original["id"],
        amount=amount,
        reason=reason,
    )
    return {"number": num}


def content(c, item):
    if item["kind"] == "points":
        row = c.one("SELECT * FROM report_scores WHERE id=?", item["ref"])
        label = row["label"] or full(c, row["uid"])
        if not label:
            return None
        return {**dict(row), "label": label}
    row = c.one("SELECT * FROM bookings WHERE id=? AND closed_at IS NOT NULL", item["ref"])
    if not row:
        return None
    return {
        "source": "Оборудыш 3.0",
        "kind": row["kind"],
        "id": row["id"],
        "number": row["id"],
        "starts": iso(row["starts"]),
        "ends": iso(row["ends"]),
        "outcome": row["status"],
        "reason": json.loads(row["data"]).get("reason", ""),
        "closed": iso(row["closed_at"]),
    }


def sync(c, manual=False):
    """При потере ответа локальная сверка читает постоянный ключ и точное содержимое."""
    count = 0
    failed = 0
    for item in c.all(
        """SELECT * FROM report_exports WHERE state!='sent' AND (? OR retry<=?)
        ORDER BY at,key LIMIT ?""",
        manual,
        c.now,
        -1 if manual else 150,
    ):
        key = item["key"]
        payload = content(c, item)
        err = None
        if not payload:
            err = "Нет ФИО сотрудника" if item["kind"] == "points" else "Заявка снова открыта"
        else:
            body = packed(payload)
            if not c.one("SELECT 1 FROM report_sheet WHERE key=? AND content=?", key, body):
                failure = fault(c, item["kind"])
                if failure != "down":
                    c.sql(
                        """INSERT INTO report_sheet VALUES(?,?,?,?)
                        ON CONFLICT(key) DO UPDATE SET content=excluded.content,written=excluded.written""",
                        key,
                        item["sheet"],
                        body,
                        c.now,
                    )
                if failure:
                    err = "Потерян ответ таблицы" if failure == "lost" else "Таблица недоступна"
        c.sql(
            "UPDATE report_exports SET state=?,attempts=attempts+1,retry=?,sent=?,error=? WHERE key=?",
            "error" if err else "sent",
            c.now + 300 if err else 0,
            None if err else c.now,
            err,
            key,
        )
        if err:
            failed += 1
        else:
            count += 1
    if count or failed:
        c.sql("UPDATE report_health SET sync=?", c.now)
        c.changed()
    return {
        "sent": count,
        "failed": failed,
        "waiting": c.one("SELECT count(*) FROM report_exports WHERE state!='sent'")[0],
    }


def status(c):
    result = []
    for kind in ("points", "final"):
        counts = dict(
            c.all("SELECT state,count(*) FROM report_exports WHERE kind=? GROUP BY state", kind)
        )
        sent = c.one("SELECT max(sent) FROM report_exports WHERE kind=?", kind)[0]
        errors = c.all(
            "SELECT * FROM report_exports WHERE kind=? AND state='error' ORDER BY retry DESC", kind
        )
        result.append(
            {
                "kind": kind,
                "last": iso(sent),
                "sent": counts.get("sent", 0),
                "waiting": counts.get("waiting", 0),
                "error": counts.get("error", 0),
                "errors": [{"id": e["ref"], "message": e["error"]} for e in errors],
            }
        )
    return result


def journal(c):
    rows = []
    for r in c.all("""SELECT s.*,x.state,x.error,x.sent FROM report_scores s JOIN report_exports x
        ON x.key='points:'||s.id ORDER BY s.at DESC,s.rowid DESC"""):
        rows.append(
            {
                **dict(r),
                "at": iso(r["at"]),
                "sent": iso(r["sent"]),
                "label": full(c, r["uid"]) or r["label"] or f"Сотрудник {r['uid']}",
                "actor": name(c, r["actor"]),
                "title": LABELS[r["kind"]],
            }
        )
    return {
        "rows": rows,
        "rates": options(c, "rates"),
        "labels": LABELS,
        "exchange": status(c),
        "daily": [
            {"day": r["day"], "winners": json.loads(r["winners"])}
            for r in c.all("SELECT * FROM report_daily ORDER BY day DESC")
        ],
    }
