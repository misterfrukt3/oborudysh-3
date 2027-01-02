"""Versioned cart and kits. Looking at a cart never extends its lifetime."""

import json

from . import stock_engine
from .access import allow, rights
from .booking_core import booking, camera_accessories, key, review_accessories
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


def check_gear(c, b, *, is_draft=False):
    items(b.get("items", {}), optional=is_draft)
    if type(b.get("responsible", False)) is not bool or b.get("purpose", "") not in (*PURPOSES, ""):
        bad()
    if b.get("linked") is not None:
        r = booking(c, b["linked"])
        if r["user_id"] != c.uid or r["kind"] == "equipment":
            hidden()
    if b.get("kit") is not None:
        source = key(b["kit"])
        b["kit"] = source
        # Saved items are a copy. The kit may disappear between editing, saving and submission.
        previous = draft(c)["data"] or {}
        if previous.get("kit") != source:
            get_kit(c, source)
    if "own" in b:
        b["own"] = camera_accessories(c, b.get("items", {}), b["own"], strict=True)


def draft(c):
    allow(c, "member")
    row = c.one("SELECT * FROM rental_drafts WHERE user_id=?", c.uid)
    if not row:
        return {"version": 0, "data": None, "updated": None}
    expired = row["data"] and row["updated"] + 10 * DAY <= c.now
    data = None if expired else json.loads(row["data"] or "null")
    review = review_accessories(c, data.get("items", {}), data) if data else []
    if data:
        # A read-only reminder. The PUT payload still accepts scoped choices only.
        data.pop("ownReview", None)
    if data and data.get("own"):
        data["own"] = camera_accessories(c, data.get("items", {}), data["own"])
    return {
        "version": row["version"] + int(bool(expired)),
        **({"ownReview": review} if review else {}),
        "data": data,
        "updated": iso(row["updated"]),
        "expires": iso(row["updated"] + 10 * DAY) if row["data"] and not expired else None,
    }


def save(c, b):
    allow(c, "member")
    only(b, "version", "data", "studioVersion")
    old = draft(c)
    require_version(b, old["version"])
    if "data" not in b:
        bad()
    data = b["data"]
    if "studioVersion" in b:
        # Only a copy from a live studio card pins its version. Later edits of
        # the equipment draft are independent of changes to the studio.
        if not isinstance(data, dict) or not data.get("linked") or type(b["studioVersion"]) is not int:
            bad()
        studio = booking(c, data["linked"])
        if studio["user_id"] != c.uid or studio["kind"] not in ("626", "628"):
            hidden()
        if studio["closed_at"] or studio["version"] != b["studioVersion"]:
            conflict("Бронь студии изменилась. Корзина осталась прежней. Открой карточку заново.")
    if data is not None:
        only(data, *COMMON, *GEAR)
        check_gear(c, data, is_draft=True)
        if old.get("ownReview"):
            review = review_accessories(
                c, old["data"]["items"], {**old["data"], "ownReview": old["ownReview"]}, updated=data
            )
            if review:
                data = {**data, "ownReview": review}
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


def kit_items(c, value, previous):
    """A template may outlive a model. Keep existing copies, never disclose hidden IDs."""
    data = items(value)
    visible = {str(m["id"]) for m in stock_engine.catalog(c)}
    missing = {n for n, q in data.items() if n not in visible and q > previous.get(n, 0)}
    if missing:
        # A participant may save their own older booking after a model was retired.
        for r in c.all(
            """SELECT j.key AS model, max(j.value) AS quantity
               FROM bookings b, json_each(b.items) j
               WHERE b.user_id=? AND b.kind='equipment' GROUP BY j.key""",
            c.uid,
        ):
            n = r["model"]
            if n in missing and data[n] <= r["quantity"]:
                missing.remove(n)
    if missing:
        bad("Проверь модели в наборе.")
    return data


def manage(c, b):
    allow(c, "member")
    only(b, "id", "name", "items", "description", "shared", "published", "remove", "version")
    target = get_kit(c, b["id"]) if b.get("id") is not None else None
    shared = b.get("shared", False)
    remove = b.get("remove", False)
    if type(shared) is not bool or type(remove) is not bool:
        bad()
    # Gate is stored with the receipt. Every successful shared write must have
    # matched the senior gate, including rename, unpublish and removal.
    if shared or (target and target["user_id"] is None):
        allow(c, "senior")
    if target:
        if shared != (target["user_id"] is None):
            bad("Нельзя менять владельца набора.")
        require_version(b, target["version"])
    elif remove or "version" in b:
        bad()
    if remove:
        c.sql("UPDATE kits SET removed=?,version=version+1 WHERE id=?", c.now, target["id"])
        c.changed()
        return {"number": target["id"], "version": target["version"] + 1}

    old = dict(target) if target else {}
    title = limited(b.get("name", old.get("name")), 80, "name", required=True)
    desc = limited(b.get("description", old.get("description", "")), 400, "description", multiline=True)
    pub = b.get("published", bool(old.get("published")))
    if type(pub) is not bool:
        bad()
    if not shared and (pub or desc):
        deny()
    previous = json.loads(old.get("items", "{}"))
    data = kit_items(c, b.get("items", previous), previous)
    if c.one(
        "SELECT id FROM kits WHERE user_id IS ? AND removed IS NULL AND name=? AND id!=?",
        None if shared else c.uid,
        title,
        old.get("id", -1),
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
    return {"number": n, "version": old.get("version", 0) + 1}
