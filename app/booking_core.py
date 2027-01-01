"""Common transaction boundary for bookings, delegated visits and physical transfers."""

import json
import re

from .access import maintenance, rights, staff_ids
from .common import bad, conflict, deny, hidden, packed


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


def completed_kits(c, rows):
    """Reconstruct the final kit for a page without changing live inventory.

    A physical issue stays in the movement history even when it was exchanged.
    Only the final unit of each exchange chain belongs in a repeat booking.
    A partial return does not remove a unit from the completed kit.
    """
    ids = [r["id"] for r in rows if r["kind"] == "equipment" and r["status"] == "closed"]
    result = {}
    if ids:
        for booking_id, model_id, count in c.all(
            """SELECT h.booking_id, u.model_id, count(DISTINCT h.unit_id)
                 FROM holdings h JOIN units u ON u.id = h.unit_id
                WHERE h.booking_id IN (SELECT value FROM json_each(?))
                  AND json_extract(h.data, '$.exchange') IS NULL
                GROUP BY h.booking_id, u.model_id""",
            packed(ids),
        ):
            result.setdefault(booking_id, {})[str(model_id)] = count
    return result


def display_items(c, row, *, completed=None):
    """Display only. Reservation and handover checks keep using the live balance."""
    items = json.loads(row["items"])
    if row["kind"] != "equipment" or row["status"] != "closed":
        return items
    if completed is None:
        completed = completed_kits(c, [row])
    if actual := completed.get(row["id"]):
        return actual
    # Older records may predate the first physical handover log.
    data = json.loads(row["data"])
    return items or data.get("agreedItems") or data.get("initialItems") or {}


def assigned(row, slot):
    assert slot in ("opener", "receiver")
    return row[slot] or (row["curator"] if row["kind"] == "equipment" else None)


def opening_pending(row):
    """A studio may be submitted with photos without recording who opened it."""
    return (
        not row["closed_at"]
        and not row["issue_at"]
        and row["status"] in ("pending", "approved", "correction")
    )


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
        {"id": uid, "name": name(c, uid)} for uid in staff_ids(c) if rights(c, c.user(uid))["admin"]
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


def notice_keys(row, *, owner):
    n, v = row["id"], row["version"]
    # Some operation keys identify the version submitted by the actor, others
    # the resulting version. Invitations are independent of these status changes.
    if owner:
        return {
            f"booking:{n}:{v}:update": None,
            f"work-offer:{n}:{v - 1}": None,
            f"work-permit:{n}:{v - 1}": None,
        }
    return {
        f"booking:{n}:{v}:details": "review" if json.loads(row["data"]).get("repeat") else "change",
        f"booking:{n}:{v}:keep_time": "change",
        f"booking:decision:{n}:{v}": "review" if v > 1 else None,
        f"assignment:{n}:{v - 1}": "assign",
        f"staff-transfer:{n}:{v}": "assign",
        f"work-submit:{n}:{v - 1}": "photo",
        f"work-review:{n}:{v}": "review",
        f"booking:{n}:{v - 1}:close": "cancel" if row["status"] == "cancelled" else "change",
        f"booking:{n}:{v - 1}:correct": "change",
        f"booking:{n}:{v - 1}:replacement": "change",
        f"booking:{n}:{v - 1}:eta": "delay",
    }


def staff_notification_enabled(c, job, category):
    from .reports_config import options

    if category is None:
        return True
    settings = options(c, "personal", job["recipient"])
    return settings["updated"] <= job["created"] and category in settings["data"]["events"]


def current_notice(c, job):
    """Direct jobs may wait through several operations before their first attempt."""
    event = job["event_key"]
    if event.startswith("desk-taken:"):
        return staff_notification_enabled(c, job, "assign")
    route = re.fullmatch(r"(?:booking|work)/(\d+)", job["route"])
    if not route:
        return True
    if invite := re.fullmatch(r"transfer:(reject:)?(\d+)", event):
        transfer = c.one(
            """SELECT t.* FROM transfers t JOIN bookings b ON b.id=t.booking_id
               WHERE t.id=? AND b.id=? AND b.closed_at IS NULL""",
            invite[2],
            route[1],
        )
        return bool(
            transfer
            and transfer["sender" if invite[1] else "recipient"] == job["recipient"]
            and bool(invite[1]) == (transfer["ended"] is not None)
            and staff_notification_enabled(c, job, "assign")
        )
    if not event.startswith(
        (
            "booking:",
            "assignment:",
            "staff-transfer:",
            "work-offer:",
            "work-permit:",
            "work-submit:",
            "work-review:",
        )
    ):
        return True
    row = c.one("SELECT * FROM bookings WHERE id=?", route[1])
    owner = not job["staff_only"]
    if not row:
        return False
    keys = notice_keys(row, owner=owner)
    if event not in keys:
        return False
    if owner:
        return row["user_id"] == job["recipient"] and (rights(c)["member"] or can_return(row, c.now))
    if event.startswith("booking:decision:"):
        from .schedule import settings

        if (
            row["status"] != "pending"
            or not rights(c)[settings(c)[row["kind"]].get("approval", "admin")]
        ):
            return False
    return staff_notification_enabled(c, job, keys[event])


def merge_notice(c, row, recipient, item, *, prefix=""):
    """Keep a single Telegram delivery for one booking action and one recipient.

    The operation can create a direct notification before the scheduler builds a
    richer event. Only take over notifications without a transport job. Retain the
    source text for subsequent rebuilds, including read-only checks before a retry.
    """
    if not c.links:
        return True
    keys = notice_keys(row, owner=recipient == row["user_id"])
    notices = c.all(
        """SELECT o.*, d.status FROM outbox o LEFT JOIN bot_delivery d ON d.code='outbox:'||o.id
           WHERE o.recipient=? AND o.event_key IN (SELECT value FROM json_each(?)) ORDER BY o.id""",
        recipient,
        packed(list(keys)),
    )
    if not notices:
        return True
    # Never widen a senior-only notice to an ordinary admin report, or bypass a
    # pending send, a rate limit or a lost receipt via another delivery path.
    separate = False
    for msg in notices:
        if msg["delivered"] is not None or msg["status"] or msg["staff_only"] == 1:
            separate = True
        elif msg["discarded"] is None and not hasattr(c, "report_probe"):
            c.sql("UPDATE outbox SET discarded=? WHERE id=?", c.now, msg["id"])
            c.changed()
    if separate:
        return False
    direct = notices[0]
    extra = item["text"].removeprefix(prefix).lstrip(". ")
    item["text"] = direct["message"]
    if extra and extra not in item["text"]:
        item["text"] += "\n" + extra
    item["route"] = direct["route"]
    return True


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


def camera_ids(c, items):
    return {
        str(row["id"])
        for row in c.all(
            """SELECT id FROM models WHERE kind='camera'
               AND id IN (SELECT CAST(key AS INTEGER) FROM json_each(?))""",
            packed(items),
        )
    }


def camera_accessories(c, items, own, *, strict=False):
    """Resolve legacy marks against the original basket, never the proposed replacement."""
    error = "Уточни, для какой камеры у тебя есть свой объектив или аккумулятор."
    if not isinstance(own, list):
        if strict:
            bad(error)
        return []
    if not own:
        return []
    if strict and len(own) > 2 * len(items):
        bad(error)
    cameras = camera_ids(c, items)
    valid = {f"{kind}:{mid}" for mid in cameras for kind in ("lens", "battery")}
    result = []
    for mark in own:
        if mark in ("lens", "battery") and len(cameras) == 1:
            mark = f"{mark}:{next(iter(cameras))}"
        if isinstance(mark, str) and mark in valid:
            result.append(mark)
            valid.remove(mark)
        elif strict:
            bad(error)
    return result


def review_accessories(c, items, data, *, updated=None):
    """Keep ambiguous pre-model choices visible, never assign them on a later edit."""
    own = data.get("own", [])
    review = data.get("ownReview", [])
    legacy = {key for key in ("lens", "battery") if isinstance(own, list) and key in own}
    if not legacy and not review:
        return []
    cameras = camera_ids(c, items)
    if len(cameras) > 1:
        legacy.update(review)
    else:
        legacy = set(review)
    if updated is not None:
        cameras.intersection_update(updated.get("items", {}))
        own = updated.get("own", [])
    if not cameras:
        return []
    selected = {mark.partition(":")[0] for mark in own if isinstance(mark, str) and ":" in mark}
    return sorted(legacy - selected)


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
    if "items" in fields and row["kind"] == "equipment" and not row["issue_at"]:
        # Edits without a new choice, an accepted replacement and the issue checklist
        # must not transfer a mark to another model. Returns only reduce the live balance.
        previous = json.loads(row["data"])
        original = previous.get("own")
        if original and "own" not in fields.get("data", {}):
            marks = camera_accessories(c, json.loads(row["items"]), original)
            kept = [mark for mark in marks if mark.split(":")[1] in fields["items"]]
            fields["data"] = {**fields.get("data", {}), "own": kept}
        review = review_accessories(
            c,
            json.loads(row["items"]),
            previous,
            updated={"items": fields["items"], "own": fields.get("data", {}).get("own", [])},
        )
        if review or previous.get("ownReview"):
            fields["data"] = {**fields.get("data", {}), "ownReview": review}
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
