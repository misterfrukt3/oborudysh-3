"""Один кадр за запрос. В канал попадают только проверенные пиксели без метаданных."""

import base64
import binascii
import hashlib
import json
import struct
import zlib

from . import access, stock, work_retention
from .common import bad, conflict, hidden, iso, only, packed, require_version
from .work_common import allowed, holds, ids, items_of, nth, text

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
    return {
        "version": row["version"],
        "maximum": row["maximum"],
        "places": json.loads(row["places"]),
        "retentionMonths": work_retention.months(c),
    }


def configure(c, b):
    access.allow(c, "senior")
    only(b, "version", "places", "maximum", "retentionMonths", "confirmShortening")
    current = config(c)
    require_version(b, current["version"])
    previous = current["retentionMonths"]
    # Клиент предыдущего выпуска может обновить места, не меняя срок хранения.
    months = b.get("retentionMonths", previous)
    confirm = b.get("confirmShortening", False)
    if type(months) is not int or not 1 <= months <= 120:
        bad("Срок хранения фото — от 1 до 120 целых месяцев.")
    if type(confirm) is not bool or (months < previous and not confirm):
        bad("Подтверди сокращение срока для новых и уже принятых сдач.")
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
    details = {"places": cleaned, "maximum": limit}
    if months != previous:
        c.sql("UPDATE work_retention SET months=? WHERE id=1", months)
        details.update(previousRetentionMonths=previous, retentionMonths=months)
    c.audit(None, "Изменены условия самостоятельной сдачи", details)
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


def staging_limit(c, row, b):
    """До подтверждения известны только потенциальные обязательные кадры."""
    limit = config(c)["maximum"]
    purpose = b["purpose"]
    if purpose == "exchange":
        # Общий план, повреждение возвращаемой вещи и состояние выдаваемой.
        return max(limit, 3)
    if purpose == "receive":
        count = c.one(
            "SELECT count(*) FROM holdings WHERE booking_id=? AND received IS NULL", row["id"]
        )[0]
        return max(limit, count + int(row["status"] != "returned"))
    if "conditionUnits" in b:
        # Состав можно менять в самом чек-листе. Сверх настройки допускаем по
        # одному снимку на реально доступный экземпляр с отметкой о состоянии.
        requested = set(ids(b["conditionUnits"]))
        models = {
            u[0]
            for u in c.all(
                "SELECT DISTINCT model_id FROM units WHERE id IN (SELECT value FROM json_each(?))",
                packed(b["conditionUnits"]),
            )
        }
        inventory = stock.issue_inventory(c, row["id"], selected=models)
        chosen = [u for m in inventory.values() for u in m["units"] if u["id"] in requested]
        if len(chosen) != len(requested):
            conflict("Сверь номера вещей с замечаниями. Один из них уже недоступен.")
        quantities = items_of(chosen + (holds(c, row["id"]) if purpose == "extra" else []))
        if any(quantities[str(mid)] > inventory[mid]["available"] for mid in models):
            conflict("Проверь количество вещей с замечаниями. Столько экземпляров уже недоступно.")
        return max(limit, len(requested))
    return limit


def stage(c, row, b):
    purpose = b.get("purpose")
    keys = ()
    if purpose == "exchange":
        keys = ("old",)
    elif purpose in ("issue", "extra") and "remove" not in b:
        keys = ("conditionUnits",)
    only(b, "image", "version", "purpose", "remove", *keys)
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
        limit = staging_limit(c, row, b)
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
    elif work_retention.expired(c, row["id"], num):
        hidden()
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
    # Считаем заново по фактическим отметкам. Загрузка сама по себе не даёт
    # права приложить сверх лимита произвольное число снимков.
    limit = max(config(c)["maximum"], minimum)
    photos = b.get("photos", [])
    if isinstance(photos, list) and len(photos) > limit:
        bad(f"Для этой операции можно приложить до {limit} фото. Убери лишние кадры.")
    chosen = ids(photos, allow_empty=True, maximum=limit)
    if len(chosen) < minimum:
        if action in ("issue", "extra"):
            bad("Приложи отдельный снимок каждой вещи с новым замечанием.")
        if action == "exchange":
            if minimum == 1:
                bad("Сделай общий снимок возвращаемой вещи.")
            shots = ["возвращаемую вещь целиком"]
            if b.get("damage", "").strip():
                shots.append("повреждение крупным планом")
            if minimum > len(shots):
                shots.append("новую вещь")
            bad(
                "Для обмена нужны отдельные снимки. Сними "
                + ", ".join(shots[:-1])
                + " и "
                + shots[-1]
                + "."
            )
        if action == "receive":
            if row["status"] == "returned":
                bad("Добавь отдельный крупный план каждой повреждённой вещи.")
            if minimum > 1:
                bad("Приложи общий снимок и отдельный крупный план каждой повреждённой вещи.")
            bad("Приложи общий снимок возвращаемых вещей.")
        bad("Приложи хотя бы один снимок.")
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
    work_retention.expire(c)
