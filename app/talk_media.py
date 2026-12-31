"""Private, bounded photo drafts and JPEGs belonging to a single message.

The HTTP client gets opaque draft numbers, never filesystem names or Telegram references.
All helpers run inside the same Store transaction as the surrounding operation.
"""

import base64
import binascii
import hashlib
import io
import struct
import warnings

from PIL import Image, ImageOps

from .common import Problem, bad, conflict, hidden, only
from .talk_core import booking, closed_at, identifier, public_id, thread

DAY = 86400
DRAFT_TTL = DAY
QUEUE_TTL = 7 * DAY
RAW_LIMIT = 10 * 1024 * 1024
MAX_JPEG = 1_425_000
MAX_PIXELS = 20_000_000
PER_OWNER = 128 * 1024 * 1024
LOCAL_LIMIT = 2 * 1024**3
MAX_DRAFTS = 20


def _invalid():
    raise Problem(422, "PICTURE", "Снимок не читается. Выбери другое фото в формате JPEG или PNG.")


def _jpeg(image, max_edge, quality):
    image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    # Copy just the pixels. Strip original filename, comments, EXIF (including GPS), ICC and XMP.
    pixels = Image.new("RGB", image.size, "white")
    if image.has_transparency_data:
        rgba = image.convert("RGBA")
        pixels.paste(rgba, mask=rgba.getchannel("A"))
    else:
        pixels.paste(image.convert("RGB"))
    with io.BytesIO() as output:
        pixels.save(output, format="JPEG", quality=quality)
        return output.getvalue()


def normalize(raw: bytes) -> bytes:
    if type(raw) is not bytes or not raw or len(raw) > RAW_LIMIT:
        bad("Выбери фото размером до 10 МБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as source:
                if (
                    source.width * source.height > MAX_PIXELS
                    or max(source.size) > 10_000
                    or getattr(source, "is_animated", False)
                    or (source.format == "JPEG" and not raw.endswith(b"\xff\xd9"))
                    or (source.format == "PNG" and not raw.endswith(b"IEND\xaeB`\x82"))
                ):
                    _invalid()
                source.draft("RGB", (1600, 1600))
                source.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                image = ImageOps.exif_transpose(source)
                for edge, quality in ((1600, 88), (1280, 82), (960, 78)):
                    result = _jpeg(image, edge, quality)
                    if len(result) <= MAX_JPEG:
                        return result
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        struct.error,
        OverflowError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        _invalid()
    _invalid()


def check_picture(raw, fingerprint):
    """Used on recovery and after a download. Never load a provider-selected decoder."""
    if (
        not isinstance(raw, bytes)
        or not 0 < len(raw) <= MAX_JPEG
        or not raw.endswith(b"\xff\xd9")
        or hashlib.sha256(raw).hexdigest() != fingerprint
    ):
        _invalid()
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG",)) as img:
            if (
                max(img.size) > 1600
                or img.mode != "RGB"
                or set(img.info) - {"jfif", "jfif_version", "jfif_unit", "jfif_density"}
            ):
                _invalid()
            img.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        _invalid()


def data_uri(raw: bytes, preview=False):
    if preview:
        with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
            image.draft("RGB", (240, 240))
            raw = _jpeg(image, 240, 76)
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


def _target(c, book, number, private):
    if type(private) is not bool or (book is not None and number is not None):
        bad()
    if book is not None:
        b = booking(c, identifier(book))
        if closed_at(None, b):
            conflict("Бронь закрыта. Новые снимки можно отправить в поддержку.")
        if private and (
            b["user_id"] == c.uid or not c.one("SELECT 1 FROM talk_threads WHERE booking_id=?", book)
        ):
            hidden()
    elif number is not None:
        t = thread(c, identifier(number))
        if t["booking_id"] or (private and t["owner"] == c.uid):
            hidden()
        if t["anonymous"]:
            raise Problem(422, "ANONYMOUS", "В анонимной переписке нельзя отправлять фотографии.")
        if t["closed"] and t["owner"] != c.uid:
            conflict("Эта переписка закрыта.")
    elif private:
        bad()


def enabled(c):
    if not c.links:
        return True
    destination = c.links.media
    return bool(
        destination
        and c.one(
            "SELECT 1 FROM talk_media_route WHERE channel=?",
            destination,
        )
    )


def ensure_enabled(c):
    if not enabled(c):
        raise Problem(
            409, "PHOTO_CHANNEL", "Канал вложений отключён. Пока можно отправить только текст."
        )


def unresolved(c, booking_id):
    return bool(
        booking_id
        and c.one(
            """SELECT 1 FROM bookings b WHERE b.id=? AND (b.status='problem' OR EXISTS (
             SELECT 1 FROM work_cases own JOIN work_cases pending ON pending.id IN (own.id,own.related)
             WHERE own.booking_id=b.id AND pending.resolved IS NULL))""",
            booking_id,
        )
    )


def prepare(c, raw):
    from . import broadcast_media

    broadcast_media.prune(c)
    c.sql("DELETE FROM talk_media WHERE photo IS NULL AND added<=?", c.now - DRAFT_TTL)
    quota = c.one(
        """SELECT count(*) FILTER(WHERE owner=? AND draft),
           coalesce(sum(size) FILTER(WHERE owner=?),0),coalesce(sum(size),0)
           FROM (
             SELECT owner,photo IS NULL AS draft,length(picture) AS size
             FROM talk_media WHERE picture IS NOT NULL
             UNION ALL
             SELECT owner,batch IS NULL,length(picture) FROM broadcast_media
           )""",
        c.uid,
        c.uid,
    )
    if quota[0] >= MAX_DRAFTS:
        bad("Слишком много неотправленных фото. Убери лишние снимки в черновиках.")
    picture = normalize(raw)
    if quota[1] + len(picture) > PER_OWNER or quota[2] + len(picture) > LOCAL_LIMIT:
        raise Problem(
            409, "PHOTO_LIMIT", "Для новых снимков нет места. Отправь текст или повтори позже."
        )
    return picture


def _save(c, raw, book, number, private):
    ensure_enabled(c)
    picture = prepare(c, raw)
    n = public_id(c, "upload")
    c.sql(
        """INSERT INTO talk_media(id,owner,booking,thread,private,added,fingerprint,picture)
           VALUES(?,?,?,?,?,?,?,?)""",
        n,
        c.uid,
        book,
        number,
        private,
        c.now,
        hashlib.sha256(picture).hexdigest(),
        picture,
    )
    return n


def upload_bot(c, raw: bytes, *, number: int | None = None) -> int:
    """A private bot update passes the bytes, never a URL, a filename or a Telegram identifier."""
    _target(c, None, number, False)
    return _save(c, raw, None, number, False)


def discard(c, ids: list[int]) -> None:
    from . import broadcast_media

    for n in ids:
        if identifier(n) >= broadcast_media.FIRST_ID:
            broadcast_media.discard(c, n)
        else:
            c.sql("DELETE FROM talk_media WHERE id=? AND owner=? AND photo IS NULL", n, c.uid)


def stage(c, req):
    if "remove" in req:
        only(req, "remove")
        ids = req["remove"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 5:
            bad()
        discard(c, ids)
        return {}
    if req.get("broadcast") is True:
        from . import broadcast_media

        only(req, "broadcast", "image")
        return {"number": broadcast_media.stage(c, req.get("image"))}
    only(req, "booking", "thread", "private", "image")
    book, number, private = req.get("booking"), req.get("thread"), req.get("private", False)
    _target(c, book, number, private)
    return {"number": _save(c, decode(req.get("image")), book, number, private)}


def decode(image):
    if not isinstance(image, str) or len(image) > 1_900_000:
        bad("Уменьши фото перед отправкой.")
    header, _, payload = image.partition(",")
    if header not in ("data:image/jpeg;base64", "data:image/png;base64"):
        _invalid()
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        _invalid()
    if not raw.startswith(b"\xff\xd8" if "jpeg" in header else b"\x89PNG\r\n\x1a\n"):
        _invalid()
    return raw


def draft(c, n):
    from . import broadcast_media

    if n >= broadcast_media.FIRST_ID:
        return broadcast_media.thumbnail(c, n)
    item = c.one(
        "SELECT * FROM talk_media WHERE id=? AND owner=? AND photo IS NULL AND added>?",
        n,
        c.uid,
        c.now - DRAFT_TTL,
    )
    if not item:
        hidden()
    _target(c, item["booking"], item["thread"], bool(item["private"]))
    return {"image": data_uri(item["picture"], preview=True)}


def bind(c, n, photo, t, *, private, initial):
    # Recheck sender and purpose inside the message transaction. A draft can be consumed once.
    target = None if t["booking_id"] else t["id"]
    if not c.sql(
        """UPDATE talk_media SET photo=?,thread=?,channel=(SELECT channel FROM talk_media_route WHERE id=1)
           WHERE id=? AND owner=? AND photo IS NULL AND added>? AND private=?
           AND booking IS ? AND thread IS ?""",
        photo,
        target,
        n,
        c.uid,
        c.now - DRAFT_TTL,
        private,
        t["booking_id"],
        None if initial else target,
    ).rowcount:
        raise Problem(422, "PHOTO_DRAFT", "Фото больше недоступно. Убери его и выбери заново.")


def prune(c):
    from . import broadcast_media

    removed = broadcast_media.prune(c)
    c.sql("DELETE FROM talk_media WHERE photo IS NULL AND added<=?", c.now - DRAFT_TTL)
    # A worker may have died after Telegram accepted the document. Never resend blindly.
    changed = c.sql(
        "UPDATE talk_media SET state='review',started=NULL WHERE state='sending' AND started<=?",
        c.wall - 300,
    ).rowcount
    for row in c.all(
        """SELECT a.id,coalesce(t.booking_id,t.related) AS parent FROM talk_media a
           JOIN talk_photos p ON p.id=a.photo JOIN talk_messages m ON p.message=m.id
           JOIN talk_threads t ON t.id=m.thread
           WHERE a.channel IS NOT NULL AND a.state IN ('ready','review')
             AND p.delivered IS NULL AND m.at<=?""",
        c.now - QUEUE_TTL,
    ):
        if not unresolved(c, row["parent"]):
            c.sql("UPDATE talk_media SET state='lost',picture=NULL WHERE id=?", row["id"])
            changed = True
    return bool(changed or removed)
