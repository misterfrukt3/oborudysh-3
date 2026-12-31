"""08.13. Short-lived, private broadcast photos and per-recipient acknowledgements."""

import hashlib
import json
import secrets

from . import access, bot_queue, talk_media
from .common import bad, conflict, hidden, units

FIRST_ID = 200_000_000_000_000
CAPTION = 1024


def prune(c):
    # Keep a time-stamped deletion record in the same transaction. The snapshot
    # may be restored with a different wall clock or a different training offset.
    c.sql(
        """UPDATE talk_broadcasts SET data=json_set(data,'$.photosRemovedAt',?)
           WHERE sent IS NOT NULL AND sent<=? AND id IN (
              SELECT batch FROM broadcast_media WHERE expires<=? AND batch IS NOT NULL
           )""",
        c.now,
        c.now - talk_media.QUEUE_TTL,
        c.now,
    )
    return bool(c.sql("DELETE FROM broadcast_media WHERE expires<=?", c.now).rowcount)


def stage(c, image):
    access.allow(c, "senior")
    picture = talk_media.prepare(c, talk_media.decode(image))
    while True:
        n = FIRST_ID + secrets.randbelow(10**14)
        if not c.one("SELECT 1 FROM broadcast_media WHERE id=?", n):
            break
    c.sql(
        """INSERT INTO broadcast_media(id,owner,added,expires,fingerprint,picture)
           VALUES(?,?,?,?,?,?)""",
        n,
        c.uid,
        c.now,
        c.now + talk_media.DRAFT_TTL,
        hashlib.sha256(picture).hexdigest(),
        picture,
    )
    return n


def discard(c, n):
    access.allow(c, "senior", conceal=True)
    c.sql("DELETE FROM broadcast_media WHERE id=? AND owner=? AND batch IS NULL", n, c.uid)


def thumbnail(c, n):
    # A simulated inbox has no Telegram client. Only in that mode may its actual
    # recipients see a delivered photo, and only while they are still members.
    row = c.one(
        """SELECT owner,batch,picture,fingerprint FROM broadcast_media
           WHERE id=? AND expires>?""",
        n,
        c.now,
    )
    if not row:
        hidden()
    if row["owner"] == c.uid:
        access.allow(c, "senior", conceal=True)
    else:
        if (
            c.links
            or not row["batch"]
            or not c.one(
                """SELECT 1 FROM talk_recipients WHERE batch=? AND recipient=?
               AND delivered IS NOT NULL""",
                row["batch"],
                c.uid,
            )
        ):
            hidden()
        access.allow(c, "member", conceal=True)
    talk_media.check_picture(row["picture"], row["fingerprint"])
    return {"image": talk_media.data_uri(row["picture"], preview=True)}


def available(c, photos, owner, batch=None):
    """The same draft may appear in several previews. Only one can consume it."""
    if not photos:
        return True
    if all(type(item) is int for item in photos):
        return not c.links
    if not 1 <= len(photos) <= 5 or any(
        not isinstance(item, dict) or type(item.get("upload")) is not int for item in photos
    ):
        return False
    ids = [item["upload"] for item in photos]
    return len(set(ids)) == len(ids) and all(
        c.one(
            """SELECT 1 FROM broadcast_media WHERE id=? AND owner=?
               AND batch IS ? AND expires>?""",
            n,
            owner,
            batch,
            c.now,
        )
        for n in ids
    )


def validate(c, photos):
    if any(type(item) is int for item in photos):
        if c.links:
            bad("Учебные снимки недоступны для рассылки через Telegram.")
        if not all(type(item) is int for item in photos):
            bad("Выбери свои фото или учебные снимки.")
    if not available(c, photos, c.uid):
        bad("Некоторые фото недоступны. Убери их и выбери заново.")


def confirm(c, batch, photos, *, retry):
    if not available(c, photos, c.uid, batch if retry else None):
        conflict("Фотографии больше недоступны. Создай новую рассылку.")
    for item in photos:
        if type(item) is int:
            continue
        row = c.one("SELECT picture,fingerprint FROM broadcast_media WHERE id=?", item["upload"])
        talk_media.check_picture(row["picture"], row["fingerprint"])
        if not retry:
            c.sql(
                """UPDATE broadcast_media SET batch=?,expires=?
                   WHERE id=? AND owner=? AND batch IS NULL""",
                batch,
                c.now + talk_media.QUEUE_TTL,
                item["upload"],
                c.uid,
            )


def split(body):
    return bool(body.get("photos")) and units(body["text"]) > CAPTION


def payload(c, batch, body, row, data):
    """Called after the transport has checked sender, recipient and filters anew."""
    n = batch["id"]
    uid = row["owner"]
    part = data.get("part")
    pictures = body.get("photos", [])
    code = f"broadcast:{n}:{uid}"
    if (
        not c.links
        or c.uid != uid
        or row["gate"] != "member"
        or row["chat"] <= 0
        or bot_queue.target(c, uid) != row["chat"]
        or uid not in json.loads(batch["audience"])
        or uid in json.loads(batch["excluded"])
        or data.get("batch") != n
        or row["code"] != code + (":photos" if part else "")
        or not available(c, pictures, batch["actor"], n)
    ):
        return None
    if part is not None and (
        part != "photos"
        or not split(body)
        or not c.one(
            """SELECT 1 FROM bot_delivery WHERE code=? AND owner=? AND chat=?
               AND kind='broadcast' AND status='sent'""",
            code,
            uid,
            row["chat"],
        )
    ):
        return None
    result = {"text": "" if part else body["text"]}
    if pictures:
        buffers = []
        for item in pictures:
            media = c.one(
                """SELECT picture,fingerprint FROM broadcast_media WHERE id=?
                   AND batch=? AND owner=? AND expires>?""",
                item["upload"],
                n,
                batch["actor"],
                c.now,
            )
            if not media or hashlib.sha256(media["picture"]).hexdigest() != media["fingerprint"]:
                return None
            buffers.append(media["picture"])
        if part or not split(body):
            result["pictures"] = buffers
    c.sql(
        """UPDATE talk_recipients SET attempts=attempts+1
           WHERE batch=? AND recipient=? AND delivered IS NULL""",
        n,
        uid,
    )
    return result


def acknowledge(c, row, data):
    """A long text and its photos have independent receipts, including on manual review."""
    n, uid = data["batch"], row["owner"]
    batch = c.one(
        """SELECT b.data,b.sent FROM talk_broadcasts b JOIN talk_recipients r ON r.batch=b.id
           WHERE b.id=? AND b.sent IS NOT NULL AND r.recipient=? AND r.delivered IS NULL""",
        n,
        uid,
    )
    if not batch:
        return
    if not data.get("part") and split(json.loads(batch["data"])):
        bot_queue.enqueue(
            c,
            f"broadcast:{n}:{uid}:photos",
            "broadcast",
            row["chat"],
            {"batch": n, "part": "photos"},
            owner=uid,
            gate="member",
            expires=batch["sent"] + talk_media.QUEUE_TTL,
        )
        return
    c.sql(
        """UPDATE talk_recipients SET delivered=?
           WHERE batch=? AND recipient=? AND delivered IS NULL""",
        c.now,
        n,
        uid,
    )
