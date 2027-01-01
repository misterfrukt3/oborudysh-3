"""01.09. Publish local photos atomically with answers. Never request a third-party URL."""

import hashlib
import json
import re
import sqlite3
import unicodedata
from copy import deepcopy

from . import talk_media
from .common import Problem, bad, clean, conflict, field_errors, hidden, only, units
from .help_hints import validate_hints

MAX_MATERIALS = 6
# Each JPEG is at most 1,425,000 bytes after normalization. The entire library stays under 44 MiB.
MAX_PHOTOS = 32
AUTHORITY = re.compile(r"https://([a-z0-9А-Яа-яЁё.-]+)(?=[/?#]|$)", re.ASCII | re.IGNORECASE)
HOST = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:[a-z]{2,63}|xn--[a-z0-9-]{1,58}[a-z0-9])"
)
NON_PUBLIC = {
    "arpa",
    "example",
    "home",
    "internal",
    "invalid",
    "lan",
    "local",
    "localhost",
    "localdomain",
    "test",
}


def allowed_url(value):
    """HTTPS with a DNS name. Never accept credentials, ports or literal addresses."""
    if not isinstance(value, str) or units(value) > 2048:
        return False
    authority = AUTHORITY.match(value)
    if not authority:
        return False
    try:
        # Match the browser's ASCII form for Russian DNS labels; reject malformed punycode.
        name = authority[1].lower().encode("idna")
        name.decode("idna")
        host = name.decode("ascii")
    except UnicodeError:
        return False
    return bool(
        len(host) <= 253
        and HOST.fullmatch(host)
        and host.split(".")[-1] not in NON_PUBLIC
        and not any(
            ch.isspace() or ch in '\\<>"' or unicodedata.category(ch) in {"Cf", "Cc"} for ch in value
        )
        and not re.search(r"%(?![0-9a-fA-F]{2})|%(?:0[0-9a-f]|1[0-9a-f]|7f)", value, re.I)
    )


def validate_help(items, *, uploads=False):
    if not isinstance(items, list) or len(items) > 80:
        bad("В помощи может быть до 80 вопросов.")
    count = 0
    photos = set()
    for i, item in enumerate(items, 1):
        only(item, "category", "question", "answer", "materials")
        if any(
            not clean(item.get(k)) or units(item[k]) > 1500 for k in ("category", "question", "answer")
        ):
            field_errors(
                {
                    "help": f"Вопрос {i}. Заполни категорию, вопрос и ответ. До 1500 символов в каждом поле."
                }
            )
        materials = item.get("materials", [])
        if not isinstance(materials, list) or len(materials) > MAX_MATERIALS:
            bad(f"Вопрос {i}. К ответу можно добавить до {MAX_MATERIALS} материалов.")
        for n, material in enumerate(materials, 1):
            only(material, "kind", "title", "url", "photo", "image")
            kind = material.get("kind")
            label = f"Вопрос {i}, материал {n}."
            if not clean(material.get("title")) or units(material["title"]) > 120:
                field_errors({"help": f"{label} Введи подпись до 120 символов."})
            if kind in ("link", "video"):
                only(material, "kind", "title", "url")
                if not allowed_url(material.get("url")):
                    field_errors({"help": f"{label} Укажи HTTPS-ссылку на внешний сайт."})
            elif kind == "photo":
                count += 1
                if uploads and "image" in material:
                    only(material, "kind", "title", "image")
                    continue
                only(material, "kind", "title", "photo")
                photo = material.get("photo")
                if type(photo) is not int or not 1 <= photo < 10**16 or photo in photos:
                    bad(f"{label} Убери повтор или выбери фото заново.")
                photos.add(photo)
            else:
                bad(f"{label} Выбери фото, видео или ссылку.")
    if count > MAX_PHOTOS:
        bad(f"В помощи можно разместить до {MAX_PHOTOS} фотографий.")
    return photos


def published(items):
    return {
        material["photo"]
        for item in items
        for material in item.get("materials", [])
        if material["kind"] == "photo"
    }


def publish(c, items):
    """Called after validation, in the same version-checked transaction as the settings update."""
    result = deepcopy(items)
    uploaded = []
    remaining = published(c.cfg["help"])
    existing = {row[0] for row in c.all("SELECT id FROM help_photos")}
    for item in result:
        for material in item.get("materials", []):
            if material["kind"] != "photo":
                continue
            if "image" not in material:
                n = material["photo"]
                if n not in remaining or n not in existing:
                    conflict("Фото уже недоступно. Обнови настройки и выбери его заново.")
                remaining.remove(n)
                continue
            picture = talk_media.normalize(talk_media.decode(material.pop("image")))
            n = c.sql(
                "INSERT INTO help_photos(picture,fingerprint) VALUES(?,?)",
                picture,
                hashlib.sha256(picture).hexdigest(),
            ).lastrowid
            uploaded.append(n)
            material["photo"] = n
    for n in remaining:
        c.sql("DELETE FROM help_photos WHERE id=?", n)
    return result, uploaded


def photo(c, n):
    # The same audience as bootstrap.config.help, including the first sign-in before registration.
    if n not in published(c.cfg["help"]):
        hidden()
    row = c.one("SELECT picture,fingerprint FROM help_photos WHERE id=?", n)
    if not row:
        hidden()
    talk_media.check_picture(*row)
    return {"image": talk_media.data_uri(row[0])}


def validate_photos(db: sqlite3.Connection):
    """Read-only backup check. Neither the file's contents nor URLs belong in error messages."""
    try:
        cfg = json.loads(db.execute("SELECT data FROM settings").fetchone()[0])
        expected = validate_help(cfg["help"])
        validate_hints(cfg.get("bookingHints", {}))
        for n, picture, checksum in db.execute("SELECT id,picture,fingerprint FROM help_photos"):
            expected.remove(n)
            talk_media.check_picture(picture, checksum)
        if expected:
            bad()
    except (Problem, sqlite3.Error, KeyError, TypeError, ValueError, IndexError, RecursionError):
        raise ValueError("Не удалось проверить материалы помощи.") from None
