"""01.09 and 02.03. Public help and senior-only editing on disposable SQLite databases."""

import base64
import io
import sqlite3
from uuid import uuid4

import pytest
from PIL import Image, PngImagePlugin
from test_foundation import env as env
from test_recipient import views
from test_rental import change, order, reserve, see

from app.help_content import allowed_url, validate_photos
from app.http import STORE


def picture():
    # An uncompressed, synthetic PNG exceeds the default 128 KiB HTTP request limit.
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "sample-metadata")
    raw = io.BytesIO()
    Image.new("RGB", (240, 240), "#537cb3").save(raw, "PNG", pnginfo=info, compress_level=0)
    return {
        "kind": "photo",
        "title": "Вход в студию",
        "image": "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode(),
    }


def article(*materials):
    return {
        "category": "Студия 626",
        "question": "Где вход?",
        "answer": "Смотри на снимке.",
        "materials": list(materials),
    }


LINK = {"kind": "link", "title": "План этажа", "url": "https://example.org/план?этаж=6#626"}
VIDEO = {"kind": "video", "title": "Обзор площадки", "url": "https://video.example.org/watch/1"}


async def test_publish_read_update_remove_and_replay(env):
    senior, new, admin = await env.actor("senior"), await env.actor(), await env.actor("admin")
    cfg = await senior.get("/settings")
    body = {"version": cfg["version"], "data": {"help": [article(picture(), VIDEO, LINK)]}}
    for viewer in (new, admin):
        await viewer.cmd("/settings", body, 403, method="PUT")
    key = uuid4().hex
    receipt = await senior.cmd("/settings", body, key=key, method="PUT")
    assert await senior.cmd("/settings", body, key=key, method="PUT") == receipt
    (n,) = receipt["helpPhotoIds"]
    path = f"/help/photos/{n}"
    await env.req("GET", path, status=401)
    await senior.cmd("/settings", body, 409, method="PUT")
    assert await env.scalar("SELECT count(*) FROM help_photos") == 1
    published = {"kind": "photo", "title": "Вход в студию", "photo": n}
    saved = [article(published, VIDEO, LINK)]
    assert (await new.get())["config"]["help"] == saved
    assert (await senior.get("/settings"))["data"]["help"] == saved
    assert "data:image" not in await env.scalar("SELECT data FROM settings")
    assert "data:image" not in await env.scalar("SELECT result FROM operation_results WHERE key=?", key)
    data = (await new.get(path))["image"]
    assert data.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(data.split(",")[1])
    assert b"sample-metadata" not in raw
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (240, 240) and image.format == "JPEG"
    saved[0]["materials"][0]["title"] = "Новая подпись"
    await senior.settings({"help": saved})
    await senior.settings({"reminderMinutes": 45})
    assert (await new.get())["config"]["help"] == saved
    assert await admin.get(path) == {"image": data}
    await senior.settings({"help": []})
    await new.get(path, 404)
    assert await env.scalar("SELECT count(*) FROM help_photos") == 0
    await senior.settings({"help": saved}, 409)
    newer = await senior.settings({"help": [article(picture())]})
    assert newer["helpPhotoIds"] != [n]
    await new.get(path, 404)


async def test_transaction_rolls_back_invalid_picture_and_body_limit(env):
    senior = await env.actor("senior")
    previous = await senior.get("/settings")
    invalid = {**picture(), "image": "data:image/png;base64,dGVzdA=="}
    await senior.settings({"help": [article(picture(), invalid)]}, 422)
    await senior.settings({"help": [article({**invalid, "image": "x" * (4 * 1024**2)})]}, 413)
    assert await env.scalar("SELECT count(*) FROM help_photos") == 0
    assert await senior.get("/settings") == previous


@pytest.mark.parametrize(
    "material",
    [
        {**LINK, "title": "  "},
        {**LINK, "title": "📷" * 61},
        {**VIDEO, "url": "https://example.org/" + "a" * 2030},
        {**LINK, "kind": "iframe"},
        {**VIDEO, "photo": 1},
        {**LINK, "kind": "photo", "photo": 1},
        {"kind": "photo", "photo": True, "title": "Фото"},
        {"kind": "photo", "image": "data:image/jpeg;base64,AA==", "photo": 1, "title": "Фото"},
        {"kind": "photo", "image": "https://example.org/photo", "title": "Фото"},
    ],
)
async def test_invalid_material(env, material):
    await (await env.actor("senior")).settings({"help": [article(material)]}, 422)


async def test_limit_materials_per_question_and_library(env):
    senior = await env.actor("senior")
    await senior.settings({"help": [article(*([LINK] * 7))]}, 422)
    too_many = [article({"kind": "photo", "photo": n, "title": "Фото"}) for n in range(1, 34)]
    await senior.settings({"help": too_many}, 422)
    await senior.settings({"help": [article({**LINK, "title": "📷" * 60})]})


@pytest.mark.parametrize(
    "url",
    [
        None,
        [],
        {},
        "http://example.org",
        "//example.org",
        "javascript:void(0)",
        "data:text/html,test",
        "https://localhost",
        "https://home.arpa",
        "https://xn--1.ru",
        "https://a.internal",
        "https://localhost.localdomain",
        "https://127.0.0.1",
        "https://[::1]",
        "https://example.org:123",
        "https://user@example.org",
        "https://a.b\\@c.ru",
        "https://example.org/\n",
        "https://example.org/\u202e",
        "https://example.org/%0a",
        "https://example.org/with space",
        "https://example.org/%xy",
        "https://.example.org",
    ],
)
def test_external_url_policy(url):
    assert not allowed_url(url)


@pytest.mark.parametrize(
    "url", ["https://пример.рф/вход", "https://xn--e1afmkfd.xn--p1ai/626", "https://t.me/album"]
)
def test_public_https_links(url):
    assert allowed_url(url)


async def test_backup_check_requires_every_referenced_photo_and_its_bytes(env):
    s = await env.actor("senior")
    await s.settings({"help": [article(picture())]})
    await env.app[STORE].snapshot(lambda c: validate_photos(c.db))
    with sqlite3.connect(env.app[STORE].path) as db:
        validate_photos(db)
        assert not db.total_changes
        for sql in (
            "UPDATE help_photos SET picture=X'00'",
            "UPDATE help_photos SET fingerprint='changed'",
            "DELETE FROM help_photos",
            "UPDATE settings SET data=json_set(data,'$.help',json('[]'))",
        ):
            db.execute(sql)
            with pytest.raises(ValueError, match="материалы помощи"):
                validate_photos(db)
            db.rollback()


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_next_message_does_not_change_role_or_booking_state(env, kind):
    senior, member = await env.actor("senior"), await env.actor("member")
    r = await reserve(member, order(kind))
    old = await views(member, r)
    cfg = await senior.get("/settings")
    templates = {row["key"]: row["text"] for row in cfg["hintTemplates"]}
    assert "{кто}" in templates["pending"]
    overrides = {
        "pending": "Ожидаем решения {кто}. Срок ответа пока неизвестен.",
        "collect": "Техника будет готова {время}.",
        "enter": "Начало съёмки {время}.",
    }
    await senior.settings({"bookingHints": overrides})
    await senior.settings({"reminderMinutes": 30})
    assert (await senior.get("/settings"))["data"]["bookingHints"] == overrides
    assert "bookingHints" not in (await member.get())["config"]
    updated = await views(member, r)
    assert updated["next"].startswith("Ожидаем решения ") and "администратора" in updated["next"]
    assert "{" not in updated["next"]
    assert {**old, "next": updated["next"]} == updated
    await change(member, r, "approve", 403)
    confirmed = await change(senior, r, "approve_take")
    approved = await see(member, confirmed)
    assert approved["next"].startswith("Техника" if kind == "equipment" else "Начало")
    assert "14:00" in approved["next"]
    await senior.settings({"bookingHints": {}})
    assert (await see(member, confirmed))["next"] != approved["next"]


async def test_deadline_and_authorization(env):
    senior, member = await env.actor("senior"), await env.actor("member")
    booking = await change(senior, await reserve(member), "correct", reason="Уточни свет")
    old = await views(member, booking)
    patch = {"bookingHints": {"correction": "Внеси изменения до {срок}."}}
    await member.cmd("/settings", {"version": 1, "data": patch}, 403, method="PUT")
    await senior.settings(patch)
    updated = await views(member, booking)
    assert updated["next"].startswith("Внеси изменения до ")
    assert updated["next"].removeprefix("Внеси изменения до ").strip(".") in old["next"]
    assert old["reason"] == updated["reason"]


@pytest.mark.parametrize(
    "mapping",
    [
        None,
        [],
        {"pending": ""},
        {"unknown": "Текст"},
        {"pending": "Нужна роль."},
        {"pending": "{кто} {кто}"},
        {"correction": "{время}"},
        {"collect": "{время} {команда}"},
        {"enter": True},
        {"studioPhotos": "📷" * 201},
        {"closed": "  "},
        {"problem": "{"},
    ],
)
async def test_hint_fields_reject_invalid_substitutions(env, mapping):
    await (await env.actor("senior")).settings({"bookingHints": mapping}, 422)
