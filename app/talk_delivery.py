"""Access, retention, private message queue and local delivery. Network I/O is handled separately."""

import calendar
import json
from datetime import datetime, timedelta, timezone

from . import access, broadcast_media, talk_media
from .booking_core import booking_label
from .common import hidden, iso
from .talk_core import assigned, closed_at, config, public_id, route, staff_access, thread

MSK = timezone(timedelta(hours=3))


def fault(c, channel, target):
    return bool(c.one("SELECT 1 FROM talk_faults WHERE channel=? AND target IN (?,0)", channel, target))


def attach(c, message, photos, t=None, *, private=False, initial=False):
    for slot, item in enumerate(photos, 1):
        n = public_id(c, "photo")
        c.sql(
            "INSERT INTO talk_photos(id,message,slot,sample) VALUES(?,?,?,?)",
            n,
            message,
            slot,
            item if type(item) is int else None,
        )
        if isinstance(item, dict):
            talk_media.bind(c, item["upload"], n, t, private=private, initial=initial)


def expiration(c, t, b):
    stamp = closed_at(t, b)
    if not stamp or talk_media.unresolved(c, b["id"] if b else t["related"]):
        return None
    at = datetime.fromtimestamp(stamp, MSK)
    months = config(c)["chatMonths" if b else "appealMonths"]
    year, m = divmod(at.month - 1 + months, 12)
    last = calendar.monthrange(at.year + year, m + 1)[1]
    return int(at.replace(year=at.year + year, month=m + 1, day=min(last, at.day)).timestamp())


def expire_media(c, t, b):
    if (expires := expiration(c, t, b)) and expires <= c.now:
        return bool(
            c.sql(
                """UPDATE talk_photos SET removed=?, sample=NULL WHERE removed IS NULL
                     AND message IN (SELECT id FROM talk_messages WHERE thread=?)""",
                c.now,
                t["id"],
            ).rowcount
        )
    return False


def photo(c, n, *, preview=False):
    access.allow(c, "session")
    row = c.one(
        """SELECT p.*,m.thread,m.private,m.sender FROM talk_photos p
                 JOIN talk_messages m ON p.message=m.id WHERE p.id=?""",
        n,
    )
    if not row:
        hidden()
    t = thread(c, row["thread"])
    if t["anonymous"] or (row["private"] and t["owner"] == c.uid):
        hidden()
    b = c.one("SELECT * FROM bookings WHERE id=?", t["booking_id"]) if t["booking_id"] else None
    expires = expiration(c, t, b)
    if (
        row["removed"]
        or (expires and expires <= c.now)
        or (not row["delivered"] and row["sender"] != c.uid)
    ):
        hidden()
    result = {"delivered": iso(row["delivered"]), "expires": iso(expires)}
    if row["sample"] is not None:
        return {**result, "sample": row["sample"]}
    item = c.one(
        """SELECT * FROM talk_media WHERE photo=? AND owner=? AND private=?
           AND booking IS ? AND thread IS ?""",
        n,
        row["sender"],
        row["private"],
        t["booking_id"],
        None if b else t["id"],
    )
    if not item or item["state"] == "lost":
        hidden()
    if item["state"] == "stored":
        from .talk_channel import Remote

        return Remote.from_row(item, preview, result)
    return {**result, "image": talk_media.data_uri(item["picture"], preview)}


def queue(c, t, body, *, author=False, message=None, key=None, to=None):
    row = c.one("SELECT * FROM bookings WHERE id=?", t["booking_id"]) if t["booking_id"] else None
    if author:
        recipients = [t["owner"]]
    else:
        owner = to or assigned(c, t, row)
        key_for_topic = "complaint" if t["subject"] else t["topic"]
        category = next((x for x in config(c)["categories"] if x["key"] == key_for_topic), None)
        if owner:
            recipients = [owner]
        elif category and category["recipients"]:
            # Freeze the requested pool. Never widen a failed confidential delivery.
            recipients = category["recipients"]
        else:
            recipients = [
                r[0]
                for r in c.all(
                    "SELECT user_id FROM grants WHERE staff IN ('admin','senior') AND (?=0 OR staff='senior')",
                    bool(t["subject"]),
                )
            ]
        recipients = [uid for uid in recipients if uid not in (t["owner"], t["subject"])]
    # Existing app questions on a connected installation share the private dialogue.
    # Do this only for new answer events. Do not resend the pre-upgrade history.
    if author and c.links and t["booking_id"] is None and t["origin"] == "app":
        c.sql(
            """INSERT OR IGNORE INTO telegram_question_links(thread,telegram_id)
               SELECT ?,g.telegram_id FROM users u JOIN test_guests g ON u.telegram_id=g.telegram_id
               JOIN test_owner b ON b.bot_id=? WHERE u.id=?""",
            t["id"],
            c.links.bot_id,
            t["owner"],
        )
    caption = booking_label(row) if row else f"Обращение №{t['id']}"
    for uid in recipients or [None]:
        c.sql(
            """INSERT OR IGNORE INTO talk_delivery(thread,message,event_key,recipient,audience,body,at)
                 VALUES(?,?,?,?,?,?,?)""",
            t["id"],
            message,
            key or f"message:{message}",
            uid,
            "author" if author else "staff",
            caption + " · " + body,
            c.now,
        )


def permitted(c, t, d):
    uid = d["recipient"]
    if d["audience"] == "author":
        return uid == t["owner"] and (not t["booking_id"] or access.rights(c, c.user(uid))["member"])
    if not staff_access(c, t, uid):
        return False
    if d["event_key"].startswith("invite:"):
        if not t["anonymous"] or t["assigned"] or t["closed"]:
            return False
        # A later handoff, claim, skip or closure retires the invitation, even after reopening.
        event_id = int(d["event_key"].split(":", 1)[1])
        return not c.one(
            """SELECT 1 FROM talk_events WHERE thread=? AND id>?
               AND event IN ('Передача диалога','В работе','Ответ не требуется','Закрыто') LIMIT 1""",
            t["id"],
            event_id,
        )
    return not d["event_key"].startswith("transfer:") or t["assigned"] == uid


def tick(c):
    """Retry each local recipient and fixture independently, even during a maintenance window."""
    changed = talk_media.prune(c)
    for d in c.all(
        """SELECT * FROM talk_delivery WHERE delivered IS NULL
                      AND (recipient IS NOT NULL OR event_key LIKE 'invite:%')
                      AND next_attempt<=? ORDER BY next_attempt,id LIMIT 200""",
        c.now,
    ):
        t = c.one("SELECT * FROM talk_threads WHERE id=?", d["thread"])
        allowed = permitted(c, t, d)
        if d["event_key"].startswith("invite:") and not allowed:
            # A suppressed invitation still consumes one queue item and one revision.
            # Its sender must not learn whether the candidate was the anonymous author.
            c.sql("DELETE FROM talk_delivery WHERE id=?", d["id"])
            changed = True
            continue
        if c.links:
            from .bot_queue import conversation

            if allowed:
                conversation(c, d)
            # Move this row out of the first batch. Permission is checked again on every attempt.
            c.sql("UPDATE talk_delivery SET next_attempt=? WHERE id=?", c.now + 300, d["id"])
            continue
        ok = allowed and not fault(c, "bot", d["recipient"])
        c.sql(
            "UPDATE talk_delivery SET attempts=attempts+1,next_attempt=?,delivered=? WHERE id=?",
            c.now + min(3600, 15 * 2 ** min(8, d["attempts"])),
            c.now if ok else None,
            d["id"],
        )
        changed = changed or ok or not d["attempts"]
    for row in c.all(
        """SELECT p.*,m.thread FROM talk_photos p JOIN talk_messages m ON p.message=m.id
                        LEFT JOIN talk_media a ON a.photo=p.id
                        WHERE p.removed IS NULL AND p.delivered IS NULL AND p.next_attempt<=?
                        AND a.channel IS NULL AND (p.sample IS NOT NULL OR a.picture IS NOT NULL)
                        ORDER BY p.next_attempt,p.id LIMIT 200""",
        c.now,
    ):
        ok = not fault(c, "photo", row["slot"])
        c.sql(
            "UPDATE talk_photos SET attempts=attempts+1,next_attempt=?,delivered=? WHERE id=?",
            c.now + min(3600, 15 * 2 ** min(8, row["attempts"])),
            c.now if ok else None,
            row["id"],
        )
        changed = changed or ok or not row["attempts"]
    for t in c.all("""SELECT DISTINCT t.* FROM talk_threads t JOIN talk_messages m ON m.thread=t.id
                   JOIN talk_photos p ON p.message=m.id LEFT JOIN bookings b ON t.booking_id=b.id
                   WHERE p.removed IS NULL AND (t.closed IS NOT NULL OR b.closed_at IS NOT NULL
                     OR b.status IN ('closed','expired','declined','cancelled'))"""):
        b = c.one("SELECT * FROM bookings WHERE id=?", t["booking_id"]) if t["booking_id"] else None
        changed = expire_media(c, t, b) or changed
    if changed:
        c.changed()


def inbox(c):
    """Simulated bot view, also usable via the local bot adapter without rendering Mini App."""
    access.allow(c, "session")
    items = []
    for d in c.all(
        """SELECT * FROM talk_delivery WHERE recipient=? AND delivered IS NOT NULL
                      ORDER BY id DESC""",
        c.uid,
    ):
        t = c.one("SELECT * FROM talk_threads WHERE id=?", d["thread"])
        if not permitted(c, t, d):
            continue
        items.append(
            {
                "title": d["body"],
                "route": route(t),
                "at": iso(d["delivered"]),
                "canReply": not t["booking_id"] and t["owner"] == c.uid,
                "number": t["id"],
            }
        )
        if len(items) >= 50:
            break
    if access.rights(c)["member"]:
        for row in c.all(
            """SELECT b.id,b.actor,b.data,r.delivered FROM talk_recipients r
                         JOIN talk_broadcasts b ON b.id=r.batch WHERE r.recipient=?
                         AND r.delivered IS NOT NULL ORDER BY r.delivered DESC LIMIT 20""",
            c.uid,
        ):
            data = json.loads(row["data"])
            visible = broadcast_media.available(c, data["photos"], row["actor"], row["id"])
            items.append(
                {
                    "title": data["text"],
                    "photos": data["photos"] if visible else [],
                    "at": iso(row["delivered"]),
                    **({} if visible else {"photosExpired": True}),
                }
            )
    items.sort(key=lambda i: i["at"], reverse=True)
    return {"items": items, "actions": ["Открыть Оборудыш", "Задать вопрос"]}
