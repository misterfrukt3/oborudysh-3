"""Telegram buttons for a fixed set of destinations. The destination never grants access."""

import re
from datetime import date

PAGES = {
    "queue/registration": "Анкеты на проверке",
    "queue/change": "Изменения профиля",
    "orders/first": "Первичное согласование",
    "orders/repeat": "Повторное согласование",
    "orders/decisions": "Открыть очередь",
    "orders/unclaimed": "Свободные задачи",
    "orders/check": "Ожидают приёма",
    "orders/priority": "Проверка времени",
    "tasks": "Задачи админов",
    "problems": "Проблемные возвраты",
    "scores": "Баллы",
    "stats": "Статистика",
}


def page(route):
    if route in PAGES:
        return route
    found = re.fullmatch(r"(?:day|tasks)/(\d{4}-\d{2}-\d{2})(?:/[1-9]\d{0,15})?", route)
    if found:
        try:
            date.fromisoformat(found[1])
        except ValueError:
            return None
        return route
    return None


def channel_url(c, n):
    if not c.links or not c.work_channel:
        return None
    room = str(c.work_channel)
    if not re.fullmatch(r"-100[1-9][0-9]*", room):
        return None
    ref = c.one("SELECT message FROM bot_cards WHERE chat=? AND booking=?", c.work_channel, n)
    if ref:
        return f"https://t.me/c/{room[4:]}/{ref[0]}"
    return None


def direct(c, job):
    """Use the same owner actions if a direct receipt wins the scheduler race."""
    from . import access, schedule
    from .reports_config import options
    from .reports_notifications import receipt_actions, start_text

    match = re.fullmatch(r"booking:(\d+):(\d+):update", job["event_key"])
    if job["staff_only"] or not match or not access.rights(c)["member"]:
        return None
    row = c.one(
        """SELECT b.*,w.event action,e.at approval_at,json_extract(e.detail,'$.approved') approval FROM bookings b LEFT JOIN work_events w
           ON w.booking_id=b.id AND w.version=b.version
           LEFT JOIN booking_events e ON e.booking_id=b.id AND e.version=b.version
           WHERE b.id=? AND b.version=? AND b.user_id=? AND b.closed_at IS NULL""",
        match[1],
        match[2],
        job["recipient"],
    )
    if not row:
        return None
    n = row["id"]
    item = {
        "number": n,
        "kind": row["kind"],
        "displayNo": row["ref_no"],
        "version": row["version"],
        "route": job["route"],
        "chat": f"chat/{n}",
        "text": job["message"],
    }
    cfg = options(c, "channel")["data"]
    if row["action"] in ("issue", "extra", "exchange"):
        receipt_actions(c, row, row["action"], item, cfg)
    elif row["status"] == "approved" and c.now < row["starts"]:
        gear = row["kind"] == "equipment"
        interval = cfg["pickup" if gear else "studio"]
        if (
            interval
            and row["approval"]
            and row["starts"] - interval * 60 <= row["approval_at"] <= c.now
            and not schedule.closed_studio_bookings(c, [row])
        ):
            item.update(arrival=True, rules=None if gear else row["kind"])
            item["text"] += "\n" + start_text(c, row, cfg)
    else:
        return None
    payload = {"text": item["text"], **routes(c, {"items": [item]}, False)}
    if c.links and item.get("arrival"):
        event = f"owner:{n}:start:{row['starts']}"
        payload["reminder"] = {
            **item,
            "key": event,
            "events": [event],
            "group": "Согласовано · скоро начало",
        }
    return payload


def routes(c, body, staff):
    result = {"route": body.get("route", ""), "routes": [], "labels": {}, "workLinks": {}}
    multiple = len({item.get("number") for item in body["items"] if item.get("number")}) > 1
    for i in body["items"]:
        route = i.get("route", "")
        n = i.get("number")
        if route:
            result["routes"].append(route)
        if n and route and i.get("displayNo"):
            kind = i.get("kind")
            what = {"626": "626", "628": "628", "equipment": "Техника"}.get(kind, "Бронь")
            result["labels"][route] = f"{what} №{i['displayNo']}"
            if staff and (url := channel_url(c, n)):
                result["workLinks"][route] = url
        if staff and i.get("schedule") and i.get("employee"):
            result["routes"].append(i["schedule"])
            result["labels"][i["schedule"]] = i["employee"][:48] + " · план"
        version = i.get("version")
        addressed = type(n) is int and n > 0 and type(version) is int and version > 0
        suffix = " · " + result["labels"][route] if multiple and route in result["labels"] else ""
        if addressed:
            if i.get("dispute") and route:
                result["labels"][route] = "Открыть заявку" + suffix
            for flag, label in (
                ("arrival", "Опаздываю"),
                ("rules", "Правила студии " + str(i.get("rules"))),
                ("delay", "Задерживаюсь"),
                ("submit", "Сдать студию"),
                ("dispute", "Сообщить о расхождении"),
            ):
                if not i.get(flag) or (flag == "rules" and i[flag] not in ("626", "628")):
                    continue
                dest = f"visit/{n}/{flag}/{version}"
                result["routes"].append(dest)
                result["labels"][dest] = label + suffix
        for field in ("detail", "chat"):
            if i.get(field):
                if addressed and (
                    field == "chat" and i.get("dispute") or field == "detail" and i.get("submit")
                ):
                    continue
                result["routes"].append(i[field])
                if field == "detail" and i.get("delay"):
                    result["labels"][i[field]] = "Перейти к возврату" + suffix
                elif suffix and field == "chat":
                    result["labels"][i[field]] = "Перейти в чат" + suffix
                elif suffix and field == "detail" and i[field].startswith("work/"):
                    result["labels"][i[field]] = "Открыть передачу" + suffix
    if body.get("decisionRoute") and staff:
        result["routes"].append(body["decisionRoute"])
    return result
