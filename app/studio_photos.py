"""Published room photos, separate from the schedule, reservations and handovers."""

import hashlib

from . import access, talk_media
from .common import bad, conflict, hidden, only, require_version
from .schedule import ROOMS


def overview(c):
    photos = {room: {"version": 0, "available": False} for room in ROOMS}
    for room, version, present in c.all("SELECT room,version,picture IS NOT NULL FROM studio_photos"):
        photos[room] = {"version": version, "available": bool(present)}
    return photos


def read(c, room, version):
    access.allow(c, "member")
    if room not in ROOMS:
        hidden()
    row = c.one(
        "SELECT picture,fingerprint FROM studio_photos WHERE room=? AND version=? AND picture IS NOT NULL",
        room,
        version,
    )
    if not row:
        hidden()
    talk_media.check_picture(*row)
    return {"image": talk_media.data_uri(row["picture"])}


def publish(c, room, b):
    access.allow(c, "senior")
    if room not in ROOMS:
        hidden()
    only(b, "version", "image")
    current = overview(c)[room]
    require_version(b, current["version"])
    if "image" not in b:
        bad("Выбери фото студии.")
    if b["image"] is None:
        if not current["available"]:
            conflict("Фото уже удалено.")
        picture = fingerprint = None
        event = "Удалено фото студии "
    else:
        picture = talk_media.normalize(talk_media.decode(b["image"]))
        fingerprint = hashlib.sha256(picture).hexdigest()
        event = "Заменено фото студии " if current["available"] else "Добавлено фото студии "
    version = current["version"] + 1
    c.sql(
        """INSERT INTO studio_photos(room,version,picture,fingerprint) VALUES(?,?,?,?)
           ON CONFLICT(room) DO UPDATE SET version=excluded.version,
               picture=excluded.picture,fingerprint=excluded.fingerprint""",
        room,
        version,
        picture,
        fingerprint,
    )
    c.audit(None, event + room, {"version": version})
    return {"version": version}
