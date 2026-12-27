"""Common transaction boundary for bookings, delegated visits and physical transfers."""

import json
import re

from .access import maintenance, rights
from .common import conflict, deny, hidden, packed


def key(value):
    if type(value) is int and 0 < value < 10**16:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,15}", value):
        return int(value)
    hidden()


def booking_label(row):
    """Use a resource and its visible number. Links always use the permanent id."""
    kind = "Техника" if row["kind"] == "equipment" else "Студия " + row["kind"]
    return f"{kind} №{row['ref_no']}"


def assigned(row, slot):
    assert slot in ("opener", "receiver")
    return row[slot] or (row["curator"] if row["kind"] == "equipment" else None)


def can_return(row, now):
    return not row["closed_at"] and (
        row["status"] in ("issued", "returned", "problem")
        or (row["kind"] != "equipment" and row["status"] == "approved" and row["starts"] <= now)
    )


def booking(c, number, *, version=None):
    if maintenance(c):
        deny()
    row = c.one("SELECT * FROM bookings WHERE id=?", key(number))
    if not row:
        hidden()
    perms = rights(c)
    if not perms["admin"] and not (
        row["user_id"] == c.uid and (perms["member"] or can_return(row, c.now))
    ):
        hidden()
    if version is not None and (type(version) is not int or row["version"] != version):
        conflict("Бронь уже изменилась. Сверь новую карточку.")
    return row


def name(c, uid):
    if not uid:
        return None
    return profile_name(c.user(uid))


def profile_name(u):
    if not u:
        return None
    d = json.loads(u["profile"] or "{}")
    return " ".join(v for v in (d.get("first"), d.get("last")) if v) or u["first_name"]


def team(c):
    return [
        {"id": r[0], "name": name(c, r[0])}
        for r in c.all("SELECT user_id FROM grants WHERE staff!='none' ORDER BY user_id")
        if rights(c, c.user(r[0]))["admin"]
    ]


def notice(c, row, message, *, staff=False, event="update", omit_actor=True):
    ids = (
        set([row["curator"], assigned(row, "opener"), assigned(row, "receiver")])
        if staff
        else {row["user_id"]}
    )
    for uid in ids - {None}:
        if uid == c.uid and omit_actor:
            continue
        c.notify(
            f"booking:{row['id']}:{row['version']}:{event}",
            uid,
            f"{booking_label(row)} · {message}",
            f"booking/{row['id']}",
            staff="admin" if staff else False,
        )


def record(c, row, event, details):
    event_id = c.sql(
        """INSERT INTO booking_events(booking_id,version,actor,at,event,detail)
            VALUES(?,?,?,?,?,?)""",
        row["id"],
        row["version"],
        c.uid,
        c.now,
        event,
        packed(details),
    ).lastrowid
    # Outbound channel simulation is written transactionally, never sent to real chats.
    c.sql(
        "INSERT INTO channel_sim(event_key,target,created,body) VALUES(?,?,?,?)",
        f"history:{event_id}",
        "history",
        c.now,
        packed(
            {
                "number": row["id"],
                "displayNo": row["ref_no"],
                "kind": row["kind"],
                "version": row["version"],
                "actor": c.uid,
                "event": event,
                "detail": details,
            }
        ),
    )
    c.changed()
    return {"number": row["id"], "version": row["version"]}


def commit(c, row, event, *, changes=None, detail=None, message=None):
    fields = dict(changes or {})
    if fields.keys() - set(row.keys()) or fields.keys() & {
        "version",
        "id",
        "ref_no",
        "user_id",
        "title",
        "org",
        "responsible",
        "created",
        "updated",
    }:
        raise ValueError("Недопустимое изменение брони")
    if "data" in fields:
        fields["data"] = packed({**json.loads(row["data"]), **fields["data"]})
    if "items" in fields:
        fields["items"] = packed(fields["items"])
    delta = {k: [row[k], v] for k, v in fields.items() if row[k] != v}
    fields.update(updated=c.now, version=row["version"] + 1)
    query = "UPDATE bookings SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=? AND version=?"
    if c.sql(query, *fields.values(), row["id"], row["version"]).rowcount != 1:
        conflict()
    fresh = c.one("SELECT * FROM bookings WHERE id=?", row["id"])
    if fresh["closed_at"]:
        c.sql("DELETE FROM schedule_offers WHERE booking_id=?", row["id"])
        c.sql("UPDATE transfers SET ended=? WHERE booking_id=? AND ended IS NULL", c.now, row["id"])
    result = record(c, fresh, event, {**(detail or {}), "changes": delta})
    if message:
        notice(c, fresh, message, omit_actor=False)
    if fresh["status"] == "closed" and row["status"] != "closed":
        from .reports import award

        award(c, fresh)
    return result
