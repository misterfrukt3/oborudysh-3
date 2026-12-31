"""Access checks and data shared by the local support service. No global user directory exports."""

import json
import re
import secrets

from . import access
from .common import (
    Problem,
    bad,
    field_errors,
    hidden,
    limited,
    names,
    only,
    packed,
    require_version,
)

COMPLAINT = "complaint"
FINAL = {"cancelled", "declined", "expired", "closed"}


def number(n):
    if not isinstance(n, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", n):
        hidden()
    return int(n)


def identifier(n):
    if type(n) is not int or not 1 <= n < 10**16:
        bad()
    return n


def public_id(c, kind):
    # Independent random numbers avoid disclosing other users' traffic, including private notes.
    table, key = {
        "thread": ("talk_threads", "id"),
        "message": ("talk_messages", "public_id"),
        "photo": ("talk_photos", "id"),
        "upload": ("talk_media", "id"),
    }[kind]
    while True:
        n = secrets.randbelow(9000000 if kind == "thread" else 10**14) + 1000000
        if not c.one(f"SELECT 1 FROM {table} WHERE {key}=?", n):
            return n


def config(c):
    row = c.one("SELECT * FROM talk_config WHERE id=1")
    return {"version": row["version"], **json.loads(row["data"])}


def category(c, key):
    item = next((v for v in config(c)["categories"] if v["key"] == key), None)
    if not item:
        field_errors({"topic": "Выбери тему обращения."})
    return item


def person(c, uid):
    u = c.user(uid) if uid else None
    if not u:
        return None
    return {
        "id": uid,
        "name": names(json.loads(u["profile"])) if u["profile"] else u["first_name"],
        "username": u["username"] or "",
        "role": u["staff"],
    }


def active_staff(c, uid, confidential=False):
    u = c.user(uid) if uid else None
    return bool(u and access.rights(c, u)["senior" if confidential else "admin"])


def staff(c, *, confidential=False, exclude=None):
    return [
        person(c, r[0])
        for r in c.all("SELECT user_id FROM grants WHERE staff!='none' ORDER BY user_id")
        if r[0] != exclude and active_staff(c, r[0], confidential)
    ]


def topics(c):
    # Anonymous reporters must never see a list of the notification recipients.
    return [{"key": x["key"], "title": x["title"]} for x in config(c)["categories"]]


def targets(c, *, author=None):
    # Support must still work when maintenance disables the staff interface.
    return [
        {"id": x[0], "name": person(c, x[0])["name"]}
        for x in c.all(
            "SELECT u.id FROM users u JOIN grants g ON u.id=g.user_id WHERE g.staff='admin' "
            "AND u.verified IS NOT NULL AND u.archived IS NULL AND u.id<>? ORDER BY u.id",
            c.uid if author is None else author,
        )
    ]


def configure(c, b):
    access.allow(c, "senior")
    only(
        b,
        "version",
        "categories",
        "templates",
        "warnMinutes",
        "urgentMinutes",
        "chatMonths",
        "appealMonths",
    )
    old = config(c)
    require_version(b, old["version"])
    categories = b.get("categories")
    if not isinstance(categories, list) or not 2 <= len(categories) <= 48:
        bad("Оставь от двух до 48 категорий.")
    keys, labels = set(), set()
    result = []
    grants = {r[0]: r[1] for r in c.all("SELECT user_id,staff FROM grants WHERE staff!='none'")}
    for item in categories:
        only(item, "key", "title", "recipients")
        key, ids = item.get("key"), item.get("recipients")
        title = limited(item.get("title"), 80, "title", required=True)
        if not isinstance(key, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,39}", key) or key in keys:
            bad("Нужны разные категории.")
        if title.casefold() in labels:
            bad("Укажи уникальное название каждой категории.")
        if not isinstance(ids, list) or len(ids) > 200:
            bad()
        for uid in ids:
            if identifier(uid) not in grants or (key == COMPLAINT and grants[uid] != "senior"):
                bad("Проверь получателей. Жалобы могут получать только старшие.")
        keys.add(key)
        labels.add(title.casefold())
        result.append({"key": key, "title": title, "recipients": list(dict.fromkeys(ids))})
    if COMPLAINT not in keys or "other" not in keys:
        bad("Сохрани категории жалоб и других вопросов.")
    templates = b.get("templates")
    if not isinstance(templates, list) or len(templates) > 50:
        bad("Проверь тексты быстрых ответов.")
    out = {
        "categories": result,
        "templates": [limited(x, 1000, "templates", required=True, multiline=True) for x in templates],
    }
    for key, limit in (
        ("chatMonths", 120),
        ("appealMonths", 120),
        ("warnMinutes", 43200),
        ("urgentMinutes", 43200),
    ):
        if type(b.get(key)) is not int or not 1 <= b[key] <= limit:
            bad("Проверь сроки хранения и ожидания.")
        out[key] = b[key]
    if out["warnMinutes"] >= out["urgentMinutes"]:
        bad("Второй срок ожидания должен быть больше первого.")
    c.sql("UPDATE talk_config SET data=?,version=version+1", packed(out))
    c.audit(None, "Изменены настройки переписок")
    return {"version": old["version"] + 1}


def booking(c, n):
    access.allow(c, "member", conceal=True)
    b = c.one("SELECT * FROM bookings WHERE id=?", n)
    if not b or (b["user_id"] != c.uid and not access.rights(c)["admin"]):
        hidden()
    return b


def closed_at(t, b):
    if b:
        return b["closed_at"] or (b["updated"] if b["status"] in FINAL else None)
    return t["closed"]


def route(t):
    return f"chat/{t['booking_id']}" if t["booking_id"] else f"talk/{t['id']}"


def staff_access(c, t, uid):
    if not uid or uid in (t["owner"], t["subject"]):
        return False
    return active_staff(c, uid, bool(t["subject"]))


def visible(c, t):
    # Owner view always takes precedence, even for an administrator's personal question.
    if t["owner"] == c.uid:
        return not t["booking_id"] or access.rights(c)["member"]
    return staff_access(c, t, c.uid)


def thread(c, n):
    access.allow(c, "session")
    t = c.one("SELECT * FROM talk_threads WHERE id=?", n)
    if not t or not visible(c, t):
        hidden()
    return t


def assigned(c, t, b):
    if t and t["assigned"]:
        # Ignore inaccessible legacy assignments too, including an anonymous author.
        uid = t["assigned"]
        return uid if staff_access(c, t, uid) else None
    if not b:
        return None
    if b["kind"] == "equipment":
        after = bool(b["issue_at"] or b["status"] in {"issued", "returned", "problem"})
        uid = (b["receiver"] or b["curator"]) if after else (b["curator"] or b["opener"])
    else:
        uid = b["receiver"] if b["issue_at"] or b["starts"] <= c.now else b["opener"]
    return uid if uid != b["user_id"] and active_staff(c, uid) else None


def message_input(b, *, chat=False, anonymous=False, uploads=False):
    limit = 1000 if chat else 1600
    body = limited(b.get("text", ""), limit, "text", multiline=True)
    photos = b.get("photos", [])
    if not isinstance(photos, list) or len(photos) > 5:
        field_errors({"photos": "Выбери до пяти фотографий на сообщение."})
    seen = set()
    for item in photos:
        if type(item) is int and 1 <= item <= 6:
            continue  # Historical samples and the isolated broadcast simulator.
        if not uploads or not isinstance(item, dict) or set(item) != {"upload"}:
            field_errors({"photos": "Выбери фото заново."})
        n = identifier(item["upload"])
        if n in seen:
            field_errors({"photos": "Это фото уже добавлено."})
        seen.add(n)
    if anonymous and photos:
        raise Problem(422, "ANONYMOUS", "В анонимной переписке нельзя отправлять фотографии.")
    if not body and not photos:
        field_errors({"text": "Напиши сообщение."})
    return body, photos
