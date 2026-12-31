"""16.12 and 16.15. One editable card plus an optional reminder to selected seniors."""

import json

from . import access, schedule
from .booking_core import assigned, name
from .common import bad, conflict, only, packed, require_version
from .reports_config import number
from .reports_delivery import deliver, seen
from .reports_digest import doc, line, ref

DEFAULT = {"enabled": True, "channelHours": 6, "seniorHours": 2, "recipients": []}
TEXT = {"decision": "Срочно · нет решения по выдаче", "curator": "Срочно · нужен куратор выдачи"}


def current(c):
    row = c.one("SELECT * FROM report_settings WHERE scope='alerts'")
    return {
        "version": row["version"] if row else 0,
        "data": json.loads(row["body"]) if row else {**DEFAULT, "recipients": []},
    }


def read(c):
    access.allow(c, "senior")
    data = current(c)
    senior_ids = [u for u in access.staff_ids(c) if access.rights(c, c.user(u))["senior"]]
    return {
        **data,
        "decisionHours": schedule.settings(c)["priority"]["soon"],
        "team": [{"id": u, "name": name(c, u) or "Старший админ"} for u in senior_ids],
    }


def save(c, b):
    access.allow(c, "senior")
    only(b, "version", "data")
    opt = read(c)
    require_version(b, opt["version"])
    data = b.get("data")
    only(data, *DEFAULT)
    if data.keys() != DEFAULT.keys() or type(data["enabled"]) is not bool:
        bad("Заполни параметры поиска куратора.")
    channel = number(data["channelHours"], 1, 720)
    number(data["seniorHours"], 1, channel)
    selected = data["recipients"]
    if (
        not isinstance(selected, list)
        or any(type(i) is not int for i in selected)
        or len(set(selected)) != len(selected)
    ):
        bad("Проверь список получателей.")
    if set(selected) - {u["id"] for u in opt["team"]}:
        conflict("Список старших изменился. Обнови получателей.")
    version = opt["version"] + 1
    c.sql("INSERT OR REPLACE INTO report_settings VALUES('alerts',?,?,?)", version, c.now, packed(data))
    c.audit(None, "Изменён поиск куратора", {"version": version, "recipients": len(selected)})
    return {"version": version}


def reason(c, row, config=None):
    delta = row["starts"] - c.now
    if row["kind"] != "equipment" or row["closed_at"] or delta <= 0:
        return ""
    if row["status"] == "pending" and delta < schedule.settings(c)["priority"]["soon"] * 3600:
        return "decision"
    if row["status"] == "approved" and not assigned(row, "opener"):
        config = config or current(c)["data"]
        if config["enabled"] and delta < config["channelHours"] * 3600:
            return "curator"
    return ""


def observe(c, row, config=None):
    n = row["id"]
    signal = reason(c, row, config)
    old = c.one("SELECT * FROM report_alerts WHERE booking=?", n)
    if signal == (old["signal"] if old else ""):
        return old
    c.sql(
        """INSERT INTO report_alerts(booking,signal,revision) VALUES(?,?,1)
           ON CONFLICT(booking) DO UPDATE SET signal=excluded.signal,revision=revision+1""",
        n,
        signal,
    )
    return c.one("SELECT * FROM report_alerts WHERE booking=?", n)


def refresh(c):
    config = current(c)["data"]
    horizon = max(schedule.settings(c)["priority"]["soon"], config["channelHours"]) * 3600
    for row in c.all(
        """SELECT * FROM bookings WHERE id IN
         (SELECT id FROM bookings WHERE kind='equipment' AND closed_at IS NULL
          AND status IN ('approved','pending') AND starts>? AND starts<?
          UNION SELECT booking FROM report_alerts WHERE signal!='')""",
        c.now,
        c.now + horizon,
    ):
        observe(c, row, config)


def posted(c, n, revision):
    c.sql("UPDATE report_alerts SET posted=? WHERE booking=? AND revision=?", revision, n, revision)


def escalate(c, staff):
    config = current(c)["data"]
    targets = [u for u in config["recipients"] if staff.get(u, {}).get("senior")]
    if not config["enabled"] or not targets:
        return
    for row in c.all(
        """SELECT * FROM bookings WHERE kind='equipment' AND status='approved'
                 AND starts>? AND starts<=? AND closed_at IS NULL""",
        c.now,
        c.now + 3600 * config["seniorHours"],
    ):
        if reason(c, row, config) != "curator":
            continue
        for uid in targets:
            event = f"vacancy:{row['id']}:{row['starts']}:{uid}"
            if seen(c, event):
                continue
            body = doc("Нужен куратор выдачи", row["starts"], "orders/unclaimed", "Свободные задачи")
            text = f"{ref(row)} · {schedule.fmt(row['starts'])} · {row['title']}"
            body["items"] = [line(c, row, event, "Без куратора", text, events=[event], urgent=True)]
            deliver(c, "vacancy", uid, body, run=event, expires=row["starts"], audience="senior")
