"""Журнал целых тысячных. Выдача, закрытие и фиксация награды — одна транзакция."""

import json
from collections import Counter

from .booking_core import booking_label, name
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
               UNION SELECT actor FROM work_events WHERE booking_id=?
                 AND event IN ('issue','extra','receive','exchange')
                 AND (event!='receive' OR coalesce(json_array_length(detail,'$.accepted'),1)>0)""",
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


def booking_fields(row):
    return {"displayNo": row["ref_no"], "bookingLabel": booking_label(row), "bookingKind": row["kind"]}


def identify(c, rows):
    """Attach human references in one pass. Recorded daily winners keep their historical labels."""
    missing = [r for r in rows if r.get("booking") and not r.get("bookingLabel")]
    if not missing:
        return
    ids = sorted({r["booking"] for r in missing})
    details = {
        r["id"]: booking_fields(r)
        for r in c.all(
            "SELECT id,kind,ref_no FROM bookings WHERE id IN (SELECT value FROM json_each(?))",
            packed(ids),
        )
    }
    for row in missing:
        row.update(details.get(row["booking"], {}))


def operations(c, first, end, *, for_report=False):
    """Фактические действия по версиям. Отсутствующее время открытия остаётся неизвестным."""
    records = []

    def record(uid, n, kind, at, amount=0, **source):
        if uid:
            entry = {"uid": uid, "booking": n, "kind": kind, "at": at, "amount": amount}
            if for_report:
                entry.update(source)
            records.append(entry)

    for ev in c.all(
        """SELECT e.*,
        EXISTS(SELECT 1 FROM booking_events prev WHERE prev.booking_id=e.booking_id AND prev.version<e.version
            AND json_extract(prev.detail,'$.approved')=1) AS previous
        FROM booking_events e WHERE e.at>=? AND e.at<?""",
        first,
        end,
    ):
        d = json.loads(ev["detail"])
        n, at, version = ev["booking_id"], ev["at"], ev["version"]
        if d.get("approved"):
            record(ev["actor"], n, "repeat" if ev["previous"] else "approval", at, version=version)
        changes = d.get("changes", {})
        # Одно назначение на оба визита может менять все три поля одновременно.
        for uid in dict.fromkeys(
            changes[k][1] for k in ("curator", "opener", "receiver") if k in changes
        ):
            record(uid, n, "assigned", at, version=version)
        if changes.get("status", [None, None])[1] == "declined":
            record(
                ev["actor"], n, "declined", at, version=version, reason=d.get("reason") or "Без причины"
            )
    for ev in c.all(
        """SELECT * FROM work_events WHERE at>=? AND at<? AND event IN
               ('issue','extra','receive','exchange','review')""",
        first,
        end,
    ):
        d = json.loads(ev["detail"])
        event = ev["event"]
        uid, n, at, version = ev["actor"], ev["booking_id"], ev["at"], ev["version"]
        if event == "review":
            if d.get("accepted"):
                record(uid, n, "repeat", at, version=version)
            continue
        if event == "receive":
            # Чек-лист хранит именно принятые номера, включая частичный возврат.
            # Для старых записей без списка восстанавливаем число по версии приёма.
            count = (
                len(d["accepted"])
                if "accepted" in d
                else c.one(
                    """SELECT count(*) FROM holdings WHERE booking_id=? AND receiver=? AND
                         json_extract(data,'$.receivedEvent')=?""",
                    n,
                    uid,
                    version,
                )[0]
            )
            # Один лишь акт о недостаче не подтверждает передачу вещи.
            if count or ("accepted" not in d and not for_report):
                record(uid, n, "take", at, count, version=version)
            continue
        record(uid, n, "issue", at, len(d.get("added", [])), version=version, event=event)
        # В статистике обмен содержит и приём старой вещи. Для выбора
        # администратора дня это по-прежнему одна физическая операция.
        if for_report and event == "exchange" and d.get("old"):
            record(uid, n, "take", at, 1, version=version, event=event)
    for row in c.all(
        """SELECT * FROM bookings WHERE kind!='equipment'
      AND ((issue_at>=? AND issue_at<?)
           OR (json_extract(data,'$.receivedAt')>=? AND json_extract(data,'$.receivedAt')<?)
           OR (? AND issue_at IS NULL AND starts>=? AND starts<? AND json_extract(data,'$.receivedAt') IS NOT NULL))""",
        first,
        end,
        first,
        end,
        for_report,
        first,
        end,
    ):
        d = json.loads(row["data"])
        opened = row["issue_at"]
        received = d.get("receivedAt")
        if opened and first <= opened < end or not opened and first <= row["starts"] < end and received:
            record(
                d.get("actualOpener"),
                row["id"],
                "open" + row["kind"],
                opened,
                day=date_id(opened or row["starts"]),
            )
        if received and first <= received < end:
            record(d.get("actualReceiver"), row["id"], "receive" + row["kind"], received)
    return records


def leaders(c, day):
    date = date_id(day)
    existing = c.one("SELECT winners FROM report_daily WHERE day=?", date)
    if existing:
        return json.loads(existing[0])
    events = operations(c, midnight(day), midnight(day) + DAY)
    identify(c, events)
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


def final_record(row):
    return {
        "source": "Оборудыш 3.0",
        "kind": row["kind"],
        "id": row["id"],
        "number": row["ref_no"],
        "displayNo": row["ref_no"],
        "starts": iso(row["starts"]),
        "ends": iso(row["ends"]),
        "outcome": row["status"],
        "reason": json.loads(row["data"]).get("reason", ""),
        "closed": iso(row["closed_at"]),
    }


def payloads(c, pending):
    final = [int(x["ref"]) for x in pending if x["kind"] == "final"]
    scores = [x["ref"] for x in pending if x["kind"] == "points"]
    data = {}
    if final:
        for row in c.all(
            """SELECT * FROM bookings WHERE closed_at IS NOT NULL
                            AND id IN (SELECT value FROM json_each(?))""",
            packed(final),
        ):
            data["final", str(row["id"])] = final_record(row)
    if scores:
        for raw in c.all(
            """SELECT s.*,u.profile FROM report_scores s JOIN users u ON u.id=s.uid
                            WHERE s.id IN (SELECT value FROM json_each(?))""",
            packed(scores),
        ):
            row = dict(raw)
            profile = json.loads(row.pop("profile") or "{}")
            row["label"] = row["label"] or names(profile)
            if row["label"]:
                data["points", row["id"]] = row
        identify(c, data.values())
    return data


def sync(c, manual=False):
    """При потере ответа локальная сверка читает постоянный ключ и точное содержимое."""
    count = 0
    failed = 0
    pending = c.all(
        """SELECT x.*,s.content FROM report_exports x LEFT JOIN report_sheet s ON x.key=s.key
           WHERE x.state!='sent' AND (? OR x.retry<=?) ORDER BY x.at,x.key LIMIT ?""",
        manual,
        c.now,
        -1 if manual else 150,
    )
    data = payloads(c, pending)
    for item in pending:
        key = item["key"]
        payload = data.get((item["kind"], item["ref"]))
        err = None
        if not payload:
            err = "Нет ФИО сотрудника" if item["kind"] == "points" else "Заявка снова открыта"
        else:
            body = packed(payload)
            if item["content"] != body:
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
            "UPDATE report_exports SET state=?,attempts=attempts+1,retry=?,sent=?,error=?,error_at=? WHERE key=?",
            "error" if err else "sent",
            c.now + 300 if err else 0,
            None if err else c.now,
            err,
            c.now if err else None,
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
            """SELECT x.ref,x.error,b.kind,b.ref_no FROM report_exports x LEFT JOIN bookings b
               ON x.kind='final' AND b.id=CAST(x.ref AS INTEGER)
               WHERE x.kind=? AND x.state='error' ORDER BY x.error_at DESC,x.retry DESC,x.rowid DESC""",
            kind,
        )
        result.append(
            {
                "kind": kind,
                "last": iso(sent),
                "sent": counts.get("sent", 0),
                "waiting": counts.get("waiting", 0),
                "error": counts.get("error", 0),
                "errors": [
                    {
                        "id": e["ref"],
                        "message": e["error"],
                        **(booking_fields(e) if e["ref_no"] else {}),
                    }
                    for e in errors
                ],
            }
        )
    return result


def journal(c):
    rows = []
    for raw in c.all("""SELECT s.*,x.state,x.error,x.sent,u.profile AS current_profile,
        a.profile AS actor_profile,a.first_name AS actor_name FROM report_scores s JOIN report_exports x
        ON x.key='points:'||s.id LEFT JOIN users u ON u.id=s.uid LEFT JOIN users a ON a.id=s.actor
        ORDER BY s.at DESC,s.rowid DESC"""):
        r = dict(raw)
        current = json.loads(r.pop("current_profile") or "{}")
        actor = json.loads(r.pop("actor_profile") or "{}")
        fallback = r.pop("actor_name")
        rows.append(
            {
                **r,
                "at": iso(r["at"]),
                "sent": iso(r["sent"]),
                "label": names(current) or r["label"] or f"Сотрудник {r['uid']}",
                "actor": " ".join(v for v in (actor.get("first"), actor.get("last")) if v) or fallback,
                "title": LABELS[r["kind"]],
            }
        )
    daily = [
        {"day": r["day"], "winners": json.loads(r["winners"])}
        for r in c.all("SELECT * FROM report_daily ORDER BY day DESC")
    ]
    actions = [e for d in daily for w in d["winners"] for e in w.get("actions", [])]
    identify(c, [*rows, *actions])
    return {
        "rows": rows,
        "rates": options(c, "rates"),
        "labels": LABELS,
        "exchange": status(c),
        "daily": daily,
    }
