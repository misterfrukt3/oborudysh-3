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
    if not c.links or not c.links.work:
        return None
    room = str(c.links.work)
    if not re.fullmatch(r"-100[1-9][0-9]*", room):
        return None
    ref = c.one("SELECT message FROM bot_cards WHERE chat=? AND booking=?", c.links.work, n)
    if ref:
        return f"https://t.me/c/{room[4:]}/{ref[0]}"
    return None


def routes(c, body, staff):
    result = {"route": body.get("route", ""), "routes": [], "labels": {}, "workLinks": {}}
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
        for field in ("detail", "chat"):
            if i.get(field):
                result["routes"].append(i[field])
    if body.get("decisionRoute") and staff:
        result["routes"].append(body["decisionRoute"])
    return result
