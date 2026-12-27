"""Versioned cart and kits. Looking at a cart never extends its lifetime."""

import json

from .access import allow, rights
from .booking_core import booking, key
from .common import (
    bad,
    conflict,
    deny,
    field_errors,
    hidden,
    iso,
    limited,
    only,
    packed,
    require_version,
    timestamp,
)
from .schedule import DAY, PURPOSES

COMMON = ("title", "org", "note", "start", "end")
GEAR = ("items", "purpose", "responsible", "linked", "kit", "own")
ROOM = ("needs", "assistance")


def items(value, *, optional=False):
    if not isinstance(value, dict) or any(
        not isinstance(k, str) or str(key(k)) != k or type(q) is not int or q < 1 or q > 999999
        for k, q in value.items()
    ):
        bad("Проверь модели и количество.")
    if not value and not optional:
        field_errors({"items": "Добавь хотя бы одну модель."})
    return value


def check_gear(c, b, *, draft=False):
    items(b.get("items", {}), optional=draft)
    if type(b.get("responsible", False)) is not bool or b.get("purpose", "") not in (*PURPOSES, ""):
        bad()
    if b.get("linked") is not None:
        r = booking(c, b["linked"])
        if r["user_id"] != c.uid or r["kind"] == "equipment":
            hidden()
    if b.get("kit") is not None:
        get_kit(c, b["kit"])
    own = b.get("own", [])
    if not isinstance(own, list) or any(x not in ("lens", "battery") for x in own) or len(own) > 2:
        bad()


def draft(c):
    allow(c, "member")
    row = c.one("SELECT * FROM rental_drafts WHERE user_id=?", c.uid)
    if not row:
        return {"version": 0, "data": None, "updated": None}
    expired = row["data"] and row["updated"] + 10 * DAY <= c.now
    return {
        "version": row["version"] + int(bool(expired)),
        "data": None if expired else json.loads(row["data"] or "null"),
        "updated": iso(row["updated"]),
        "expires": iso(row["updated"] + 10 * DAY) if row["data"] and not expired else None,
    }


def save(c, b):
    allow(c, "member")
    only(b, "version", "data")
    old = draft(c)
    require_version(b, old["version"])
    if "data" not in b:
        bad()
    data = b["data"]
    if data is not None:
        only(data, *COMMON, *GEAR)
        check_gear(c, data, draft=True)
        for k, n in (("title", 100), ("org", 120), ("note", 400)):
            limited(data.get(k, ""), n, k)
        for k in ("start", "end"):
            if data.get(k):
                timestamp(data[k])
            elif data.get(k) not in (None, ""):
                bad()
    new = old["version"] + 1
    c.sql(
        """INSERT INTO rental_drafts VALUES(?,?,?,?) ON CONFLICT(user_id)
             DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated""",
        c.uid,
        new,
        packed(data) if data is not None else None,
        c.now,
    )
    c.changed()
    return {"version": new}


def expire(c):
    if c.sql(
        "UPDATE rental_drafts SET data=NULL,version=version+1 WHERE data IS NOT NULL AND updated<=?",
        c.now - 10 * DAY,
    ).rowcount:
        c.changed()


def get_kit(c, n):
    allow(c, "member")
    row = c.one("SELECT * FROM kits WHERE id=? AND removed IS NULL", key(n))
    if not row or (
        row["user_id"] != c.uid
        and (row["user_id"] is not None or not (row["published"] or rights(c)["senior"]))
    ):
        hidden()
    return row


def kits(c):
    allow(c, "member")
    return {
        "items": [
            {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "items": json.loads(r["items"]),
                "shared": r["user_id"] is None,
                "published": bool(r["published"]),
                "version": r["version"],
            }
            for r in c.all(
                """SELECT * FROM kits WHERE removed IS NULL AND (user_id=? OR
        (user_id IS NULL AND (published=1 OR ?))) ORDER BY user_id IS NOT NULL,id""",
                c.uid,
                rights(c)["senior"],
            )
        ]
    }


def manage(c, b):
    allow(c, "member")
    only(b, "id", "name", "items", "description", "shared", "published", "remove", "version")
    target = get_kit(c, b["id"]) if b.get("id") is not None else None
    if target:
        require_version(b, target["version"])
    shared = target["user_id"] is None if target else b.get("shared", False)
    if type(shared) is not bool or b.get("shared", shared) != shared:
        bad()
    if shared:
        allow(c, "senior")
    if target and b.get("remove") is True:
        c.sql("UPDATE kits SET removed=?,version=version+1 WHERE id=?", c.now, target["id"])
        c.changed()
        return {"number": target["id"]}
    title = limited(b.get("name"), 80, "name", required=True)
    desc = limited(b.get("description", ""), 400, "description", multiline=True)
    data = items(b.get("items"))
    if any(not c.one("SELECT id FROM models WHERE id=?", int(k)) for k in data):
        bad("Проверь модели в наборе.")
    pub = b.get("published", shared)
    if type(pub) is not bool or (pub and not shared):
        deny()
    if c.one(
        "SELECT id FROM kits WHERE user_id IS ? AND removed IS NULL AND name=? AND id!=?",
        None if shared else c.uid,
        title,
        target["id"] if target else -1,
    ):
        conflict("Набор с таким названием уже есть.")
    if target:
        n = target["id"]
        c.sql(
            "UPDATE kits SET name=?,description=?,items=?,published=?,version=version+1 WHERE id=?",
            title,
            desc,
            packed(data),
            pub,
            n,
        )
    else:
        n = c.sql(
            "INSERT INTO kits(user_id,name,description,items,published) VALUES(?,?,?,?,?)",
            None if shared else c.uid,
            title,
            desc,
            packed(data),
            pub,
        ).lastrowid
    c.changed()
    return {"number": n}
