"""Private presence, a deliberately smaller public projection, and one-shot alerts."""

import json

from . import access
from .booking_core import profile_name
from .common import bad, hidden, iso, only

PREFIX = "desk-board:"


def can_board(c, user=None):
    u = user if user is not None else c.me
    return bool(u and access.rights(c, u)["member"])


def available(p, t):
    return not any(a <= t < b for a, b in json.loads(p["busy"]))


def active(c, p):
    return bool(p and p["ended"] is None and p["started"] <= c.now <= p["until_at"])


def people(c, *, public=True):
    present = c.all(
        """SELECT * FROM desk_presence WHERE ended IS NULL AND started<=? AND until_at>=?
           AND (?=0 OR visible=1)""",
        c.now,
        c.now,
        public,
    )
    staff = access.staff_profiles(c, {p["user_id"] for p in present})
    rows = []
    for p in present:
        uid = p["user_id"]
        user, allowed = staff.get(uid, (None, False))
        if not allowed:
            continue
        # Never fall back to a Telegram display name or a surname on the member board.
        first = json.loads(user["profile"] or "{}").get("first") or "Администратор"
        card = {
            "name": first if public else profile_name(user),
            "until": iso(p["until_at"]),
            "free": bool(p["willing"] and available(p, c.now)),
        }
        if not public:
            card.update(
                uid=uid,
                visible=bool(p["visible"]),
                busy=[[iso(a), iso(b)] for a, b in json.loads(p["busy"])],
            )
        rows.append(card)
    return sorted(rows, key=lambda x: (not x["free"], x["until"], x["name"]))


def board_count(c):
    return sum(x["free"] for x in people(c)) if can_board(c) else 0


def board(c):
    if not can_board(c):
        hidden()
    rows = people(c)
    return {
        "people": rows,
        "count": sum(x["free"] for x in rows),
        "watching": bool(c.one("SELECT 1 FROM desk_watch WHERE user_id=?", c.uid)),
        "now": iso(c.now),
    }


def watch(c, b):
    if not can_board(c):
        hidden()
    only(b, "enabled")
    enabled = b.get("enabled")
    if type(enabled) is not bool:
        bad()
    if enabled and not board_count(c):
        modified = c.sql("INSERT OR IGNORE INTO desk_watch(user_id,created) VALUES(?,?)", c.uid, c.now)
    elif not enabled:
        modified = c.sql("DELETE FROM desk_watch WHERE user_id=?", c.uid)
    else:
        return {}
    if modified.rowcount:
        c.changed()
    return {}


def revoke(c, uid):
    """Call after a rights change. Never implicitly release a booking."""
    u = c.user(uid)
    if not u or not access.rights(c, u)["admin"]:
        if c.sql("DELETE FROM desk_presence WHERE user_id=?", uid).rowcount:
            c.changed()
    if not u or not can_board(c, u):
        if c.sql("DELETE FROM desk_watch WHERE user_id=?", uid).rowcount:
            c.changed()


def before_delivery(c, job):
    """Called under the same writer lock as local delivery or dispatch preparation."""
    event = job["event_key"]
    if not event.startswith(PREFIX):
        return True
    uid = job["recipient"]
    sub = c.one("SELECT id FROM desk_watch WHERE user_id=?", uid)
    permitted = can_board(c, c.user(uid))
    if not sub or event != PREFIX + str(sub["id"]) or not permitted:
        if not permitted:
            revoke(c, uid)
        c.sql("UPDATE outbox SET discarded=? WHERE id=? AND delivered IS NULL", c.now, job["id"])
        return False
    if not any(x["free"] for x in people(c)):
        # Keep the watch. This unsent job may reappear only on the next transition.
        if not c.demo:
            # SQLite may reuse the deleted outbox rowid. Retire only this pending
            # delivery, never a request in flight or an unconfirmed receipt.
            c.sql(
                """DELETE FROM bot_delivery WHERE code=? AND kind='notice' AND status='waiting'
                     AND owner=? AND json_extract(body,'$.key')=?""",
                f"outbox:{job['id']}",
                uid,
                event,
            )
        c.sql("DELETE FROM outbox WHERE id=? AND delivered IS NULL", job["id"])
        return False
    return True


def tick(c):
    if access.maintenance(c):
        return
    for p in c.all("SELECT * FROM desk_presence WHERE ended IS NULL"):
        uid = p["user_id"]
        if not access.rights(c, c.user(uid))["admin"]:
            revoke(c, uid)
            continue
        if p["until_at"] < c.now:
            c.sql(
                "UPDATE desk_presence SET ended=?,visible=0,version=version+1 WHERE user_id=?",
                p["until_at"],
                uid,
            )
            c.changed()
        elif p["busy_now"] != int(not available(p, c.now)):
            c.sql(
                "UPDATE desk_presence SET busy_now=? WHERE user_id=?", int(not available(p, c.now)), uid
            )
            c.changed()
    subs = c.all("SELECT * FROM desk_watch")
    if not subs:
        return
    free = any(x["free"] for x in people(c))
    for sub in subs:
        uid = sub["user_id"]
        if not can_board(c, c.user(uid)):
            revoke(c, uid)
        elif free:
            c.notify(PREFIX + str(sub["id"]), uid, "В рубке есть свободный администратор", "board")
