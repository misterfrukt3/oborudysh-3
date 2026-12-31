"""Один кадр за запрос. В канал попадают только проверенные пиксели без метаданных."""

import base64
import binascii
import hashlib
import json
import struct
import zlib

from . import access
from .common import bad, conflict, hidden, iso, only, packed, require_version
from .work_common import allowed, ids, nth, text

PNG = b"\x89PNG\r\n\x1a\n"
PURPOSES = ("submit", "receive", "exchange", "studio", "issue", "extra", "part")
YEAR = 365 * 86400


def png(value):
    """Принимается ровно один непрозрачный или RGBA PNG от canvas, 8 бит, без interlace."""
    if (
        not isinstance(value, str)
        or len(value) > 1_900_000
        or not value.startswith("data:image/png;base64,")
    ):
        bad("Выбери снимок в камере или галерее.")
    try:
        raw = base64.b64decode(value[22:], validate=True)
        if not raw.startswith(PNG):
            raise ValueError
        offset = 8
        head = None
        chunks = []
        compressed = bytearray()
        count = 0
        while offset < len(raw):
            size, tag = struct.unpack_from(">I4s", raw, offset)
            payload = raw[offset + 8 : offset + 8 + size]
            ending = offset + 12 + size
            count += 1
            if (
                count > 1024
                or ending > len(raw)
                or zlib.crc32(tag + payload) != struct.unpack_from(">I", raw, ending - 4)[0]
            ):
                raise ValueError
            if tag == b"IHDR":
                if offset != 8 or size != 13:
                    raise ValueError
                w, h, bits, color, compression, filtering, interlace = struct.unpack(
                    ">IIBBBBB", payload
                )
                if not (
                    1 <= w <= 1280
                    and 1 <= h <= 1280
                    and bits == 8
                    and color in (2, 6)
                    and compression == filtering == interlace == 0
                ):
                    raise ValueError
                head = (w * (3 if color == 2 else 4) + 1, h)
            elif head is None:
                raise ValueError
            elif tag == b"IDAT":
                compressed.extend(payload)
            elif tag == b"IEND":
                if size or ending != len(raw):
                    raise ValueError
                chunks.append(raw[offset:ending])
                break
            elif tag[0] & 32:
                offset = ending
                continue
            else:
                raise ValueError
            chunks.append(raw[offset:ending])
            offset = ending
        else:
            raise ValueError
        stride, height = head
        obj = zlib.decompressobj()
        decoded = obj.decompress(compressed, stride * height + 1)
        if (
            not obj.eof
            or obj.unused_data
            or len(decoded) != stride * height
            or max(decoded[::stride]) > 4
        ):
            raise ValueError
        return PNG + b"".join(chunks)
    except (ValueError, struct.error, zlib.error, binascii.Error) as exc:
        raise_invalid(exc)


def raise_invalid(exc):
    from .common import Problem

    raise Problem(422, "PICTURE", "Снимок не читается. Выбери другой кадр.") from exc


def config(c):
    row = c.one("SELECT * FROM work_config WHERE id=1")
    return {"version": row["version"], "maximum": row["maximum"], "places": json.loads(row["places"])}


def configure(c, b):
    access.allow(c, "senior")
    only(b, "version", "places", "maximum")
    require_version(b, config(c)["version"])
    places = b.get("places")
    limit = nth(b.get("maximum"))
    if limit > 10 or not isinstance(places, list) or not 1 <= len(places) <= 25:
        bad("Укажи от одного до десяти снимков и хотя бы одно место.")
    cleaned = []
    for item in places:
        only(item, "place", "instruction")
        cleaned.append(
            {
                "place": text(item.get("place"), 120, True),
                "instruction": text(item.get("instruction", "")),
            }
        )
    if len({x["place"].casefold() for x in cleaned}) != len(cleaned):
        bad("Места сдачи должны различаться.")
    c.sql(
        "UPDATE work_config SET places=?,maximum=?,version=version+1 WHERE id=1", packed(cleaned), limit
    )
    c.audit(None, "Изменены условия самостоятельной сдачи", {"places": cleaned, "maximum": limit})
    return {"version": b["version"] + 1}


def metadata(c, row, purpose, *, holding=None):
    if purpose == "exchange" and holding is None:
        return []
    return [
        r[0]
        for r in c.all(
            """SELECT id FROM work_photos WHERE booking_id=? AND owner=? AND purpose=?
        AND exchange_holding IS ? AND attached IS NULL ORDER BY id""",
            row["id"],
            c.uid,
            purpose,
            holding,
        )
    ]


def staged_exchanges(c, row):
    # Один и тот же номер может вернуться и быть выдан снова в той же заявке.
    # В интерфейсе выбирают номер, а снимок принадлежит именно текущей выдаче.
    staged = {}
    for p in c.all(
        """SELECT p.id,h.unit_id FROM work_photos p JOIN holdings h ON h.id=p.exchange_holding
           WHERE p.booking_id=? AND p.owner=? AND p.purpose='exchange' AND p.attached IS NULL
             AND h.booking_id=p.booking_id AND h.received IS NULL ORDER BY p.id""",
        row["id"],
        c.uid,
    ):
        staged.setdefault(f"exchange:{p['unit_id']}", []).append(p["id"])
    return staged


def stage(c, row, b):
    purpose = b.get("purpose")
    only(b, "image", "version", "purpose", "remove", *(("old",) if purpose == "exchange" else ()))
    if purpose not in PURPOSES:
        bad()
    allowed(c, row, purpose)
    holding = None
    if purpose == "exchange":
        if "old" not in b:
            bad("Выбери заменяемую вещь и добавь её снимок заново.")
        old = c.one(
            "SELECT id FROM holdings WHERE booking_id=? AND unit_id=? AND received IS NULL",
            row["id"],
            nth(b["old"]),
        )
        if not old:
            conflict("Сверь номер заменяемой вещи.")
        holding = old["id"]
    ids_now = metadata(c, row, purpose, holding=holding)
    if "remove" in b:
        no = nth(b["remove"])
        if no not in ids_now or "image" in b:
            hidden()
        c.sql("DELETE FROM work_photos WHERE id=? AND attached IS NULL", no)
    else:
        image = png(b.get("image"))
        fingerprint = hashlib.sha256(image).hexdigest()
        existing = c.one(
            """SELECT id FROM work_photos WHERE booking_id=? AND owner=? AND purpose=?
                     AND exchange_holding IS ? AND fingerprint=? AND attached IS NULL""",
            row["id"],
            c.uid,
            purpose,
            holding,
            fingerprint,
        )
        if existing:
            no = existing[0]
        else:
            limit = max(config(c)["maximum"], 2 if purpose in ("exchange", "receive") else 1)
            if len(ids_now) >= limit:
                bad("Достигнут предел снимков. Удали ненужный кадр.")
            no = c.sql(
                """INSERT INTO work_photos(booking_id,owner,purpose,added,fingerprint,picture,exchange_holding)
                    VALUES(?,?,?,?,?,?,?)""",
                row["id"],
                c.uid,
                purpose,
                c.now,
                fingerprint,
                image,
                holding,
            ).lastrowid
    return {"number": no, "version": row["version"]}


def photo(c, row, num):
    p = c.one("SELECT * FROM work_photos WHERE id=? AND booking_id=?", num, row["id"])
    if not p:
        hidden()
    if p["attached"] is None:
        if p["owner"] != c.uid:
            hidden()
        allowed(c, row, p["purpose"])
    elif not access.rights(c)["admin"]:
        if c.uid != row["user_id"] or p["purpose"] not in ("submit", "issue", "extra", "exchange"):
            hidden()
        if p["purpose"] != "submit":
            if not any(
                num in json.loads(x[0]).get("photos", [])
                for x in c.all(
                    "SELECT data FROM holdings WHERE booking_id=? AND received IS NULL", row["id"]
                )
            ):
                hidden()
    return {
        "id": num,
        "image": "data:image/png;base64," + base64.b64encode(p["picture"]).decode("ascii"),
        "at": iso(p["added"]),
    }


def selected(c, row, b, action, minimum=1, *, holding=None):
    chosen = ids(b.get("photos", []), allow_empty=True)
    if len(chosen) < minimum:
        bad(
            "Приложи общий снимок и крупный план повреждения."
            if minimum > 1
            else "Приложи хотя бы один снимок."
        )
    if len(chosen) > max(
        config(c)["maximum"], 2 if action in ("exchange", "receive") and minimum >= 2 else 1
    ):
        bad("Снимков больше установленного предела.")
    if set(chosen) - set(metadata(c, row, action, holding=holding)):
        bad("Снимок не относится к этой передаче. Заново выбери кадр.")
    return chosen


def evidence(c, row):
    batch = json.loads(row["data"]).get("submittedVersion")
    photos = c.all(
        """SELECT id FROM work_photos WHERE booking_id=? AND attached=? AND owner=? AND purpose='submit' ORDER BY id""",
        row["id"],
        batch,
        row["user_id"],
    )
    if not photos or not row["submitted_at"]:
        conflict("Ожидаем фото от автора брони.")
    return [p[0] for p in photos]


def tick(c):
    # Идентификаторы и факты передачи сохраняем. Срок очистки не должен затронуть открытую проблему.
    c.sql(
        """DELETE FROM work_photos WHERE (attached IS NULL AND added<=?)
         OR (attached IS NOT NULL AND added<=? AND booking_id IN (
          SELECT b.id FROM bookings b WHERE b.closed_at IS NOT NULL AND NOT EXISTS
          (SELECT 1 FROM work_cases p LEFT JOIN work_cases sibling ON sibling.id=p.related
             WHERE p.booking_id=b.id AND (p.resolved IS NULL OR (sibling.id IS NOT NULL AND sibling.resolved IS NULL)))))""",
        c.now - 7 * 86400,
        c.now - YEAR,
    )
