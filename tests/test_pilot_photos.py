"""Staff portraits and published room photos. Fake Telegram, generated pixels, temporary databases."""

import io
import json
import random
from contextlib import asynccontextmanager, closing
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from PIL import Image
from test_foundation import env as env
from test_gateway import HEADERS, USER, tg_login
from test_gateway import tg as tg
from test_talk_media import check, picture, uri

from app import participant_photo, store, studio_photos, talk_media
from app.common import packed
from app.http import STORE
from app.telegram import admit
from tools import backup, recovery

PORTRAIT = "https://t.me/i/userpic/320/sample.jpg"
CDN = "https://cdn4.telegram-cdn.org/file/portrait_01.jpg"


async def participant(tg, n, role="none", photo=None, verified=True):
    g, browser, store, _ = tg
    fields = {**USER, "id": USER["id"] + n, "username": f"test_photo_{n}"}
    if photo:
        fields["photo_url"] = photo
    await store.call(admit, fields, "manual")
    session = await tg_login(g, browser, fields)
    uid = session["account"]

    def confirm(c):
        data = {"first": "Света", "last": "Тестова", "org": ["ССК"], "level": "СО/ССФ"}
        c.sql(
            """UPDATE users SET profile=?,profile_version=1,verified=?,step='member',
               source='manual' WHERE id=?""",
            packed(data),
            c.now,
            uid,
        )
        c.sql("UPDATE grants SET staff=? WHERE user_id=?", role, uid)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)

    if verified:
        await store.call(confirm)

    async def get(path, status=200):
        response = await browser.get(
            "/api/v3/" + path,
            headers={**HEADERS, "Authorization": "Bearer " + session["token"]},
        )
        assert response.status == status
        assert response.headers["Cache-Control"] == "no-store"
        result = await response.json()
        if path != "bootstrap":
            assert PORTRAIT not in str(result) and CDN not in str(result)
        return result

    return SimpleNamespace(uid=uid, get=get, fields=fields)


async def test_portrait_requires_card_access_and_never_appears_in_list(tg, monkeypatch):
    g, client, store, _ = tg
    fetch = AsyncMock(return_value=picture())
    monkeypatch.setattr(participant_photo, "_fetch", fetch)
    admin = await participant(tg, 1, "admin")
    senior = await participant(tg, 2, "senior")
    member = await participant(tg, 3, photo=PORTRAIT)
    other = await participant(tg, 4)
    pending = await participant(tg, 5, photo=PORTRAIT, verified=False)
    assert (await member.get("bootstrap"))["me"]["photo"] == PORTRAIT
    path = f"people/{member.uid}"
    for staff in (admin, senior):
        directory = (await staff.get("people"))["items"]
        assert all(not row.get("photo") and "hasTelegramPhoto" not in row for row in directory)
        card = await staff.get(path)
        assert card["hasTelegramPhoto"] and card["photo"] is None
        assert not (await staff.get(f"people/{other.uid}"))["hasTelegramPhoto"]
        await staff.get(f"people/{pending.uid}/photo/1", 404)
        await staff.get(f"people/{other.uid}/photo/1", 404)
    link = path + "/photo/" + str(card["version"])
    await other.get(link, 404)
    await member.get(link, 404)
    await admin.get(link + "0", 404)
    first = await client.get("/api/v3/" + link, headers=HEADERS)
    assert first.status == 401
    fetch.assert_not_awaited()
    check(await admin.get(link), (160, 240))
    check(await senior.get(link), (160, 240))
    assert fetch.await_count == 2 and fetch.await_args.args[1] == PORTRAIT
    fetch.return_value = b"\xff\xd8broken"
    assert await admin.get(link) == {"image": None}
    fetch.side_effect = TimeoutError()
    assert await admin.get(link) == {"image": None}

    await store.call(lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", admin.uid))
    await admin.get(path, 404)
    await admin.get(link, 404)
    await tg_login(g, client, {**member.fields, "photo_url": ""})
    await senior.get(link, 404)
    assert not (await senior.get(path))["hasTelegramPhoto"]
    assert fetch.await_count == 4


@pytest.mark.parametrize("change", ["viewer", "profile", "session"])
async def test_no_portrait_if_authority_changes_during_download(tg, monkeypatch, change):
    g, client, store, _ = tg
    viewer = await participant(tg, 1, "admin")
    owner = await participant(tg, 2, photo=PORTRAIT)

    async def race(session, url):
        assert url == PORTRAIT
        if change == "viewer":
            await store.call(
                lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", viewer.uid)
            )
        elif change == "session":
            await store.call(lambda c: c.sql("DELETE FROM sessions WHERE user_id=?", viewer.uid))
        else:
            await tg_login(g, client, {**owner.fields, "photo_url": ""})
        return picture()

    monkeypatch.setattr(participant_photo, "_fetch", race)
    path = f"people/{owner.uid}"
    version = (await viewer.get(path))["version"]
    reply = await viewer.get(path + f"/photo/{version}", 401 if change == "session" else 404)
    assert "image" not in reply


async def test_only_telegram_userpics_and_no_remote_traffic_in_demo(tg, env, monkeypatch):
    fetch = AsyncMock(return_value=picture())
    monkeypatch.setattr(participant_photo, "_fetch", fetch)
    viewer = await participant(tg, 1, "admin")
    for i, url in enumerate(
        ["https://example.invalid/x.jpg", PORTRAIT + "?to=other", PORTRAIT + "/../x", CDN], 2
    ):
        subject = await participant(tg, i, photo=url)
        assert not (await viewer.get(f"people/{subject.uid}"))["hasTelegramPhoto"]
        await viewer.get(f"people/{subject.uid}/photo/1", 404)
    subject = await env.actor("member", photo_url=PORTRAIT)
    staff = await env.actor("admin")
    card = await staff.get(f"/people/{subject.uid}")
    assert not card["hasTelegramPhoto"] and card["photo"] is None
    await staff.get(f"/people/{subject.uid}/photo/{card['version']}", 404)
    fetch.assert_not_awaited()


async def test_one_cdn_redirect_and_size_checks_without_network():
    raw = picture()

    async def run(location="", *, length=None, body=raw, mime="image/jpeg", redirect_twice=False):
        seen = []

        async def chunks(size):
            for offset in range(0, len(body), size):
                yield body[offset : offset + size]

        @asynccontextmanager
        async def get(url, allow_redirects):
            assert not allow_redirects
            seen.append(url)
            assert len(seen) <= 2
            yield SimpleNamespace(
                status=302 if location and (len(seen) == 1 or redirect_twice) else 200,
                headers={"Location": location},
                content_length=length,
                content_type=mime,
                content=SimpleNamespace(iter_chunked=chunks),
            )

        result = await participant_photo._fetch(SimpleNamespace(get=get), PORTRAIT)
        return result, seen

    assert await run() == (raw, [PORTRAIT])
    assert await run(CDN) == (raw, [PORTRAIT, CDN])
    for location in ("https://example.invalid/file/a.jpg", CDN + "?x=y", "//example.invalid"):
        assert await run(location) == (None, [PORTRAIT])
    assert await run(CDN, redirect_twice=True) == (None, [PORTRAIT, CDN])
    assert await run(mime="image/png") == (None, [PORTRAIT])
    assert await run(mime="text/html") == (None, [PORTRAIT])
    assert await run(length=talk_media.MAX_JPEG + 1) == (None, [PORTRAIT])
    assert await run(body=b"x" * (talk_media.MAX_JPEG + 1)) == (None, [PORTRAIT])


ROOM = "/rental/studios/626/photo"
OTHER = "/rental/studios/628/photo"


async def test_room_pictures_are_independent_versioned_and_private(env):
    senior, admin = await env.actor("senior"), await env.actor("admin")
    user, new = await env.actor("member"), await env.actor("new")
    before = await senior.get("/rental/config")
    assert before["photos"] == {r: {"available": False, "version": 0} for r in ("626", "628")}
    photo = {"version": 0, "image": uri(picture())}
    for person in (user, new, admin):
        await person.cmd(ROOM, photo, 403, method="PUT")
    await senior.cmd("/rental/studios/625/photo", photo, 404, method="PUT")
    await user.get(ROOM + "/1", 404)
    key = uuid4().hex
    saved = await senior.cmd(ROOM, photo, key=key, method="PUT")
    assert saved == {"ok": True, "version": 1}
    assert await senior.cmd(ROOM, photo, key=key, method="PUT") == saved
    await senior.cmd(ROOM, photo, 409, method="PUT")
    await new.get(ROOM + "/1", 403)
    await user.get(OTHER + "/1", 404)
    first = await user.get(ROOM + "/1")
    check(first)
    second = {"version": 0, "image": uri(picture("PNG", color="orange"), "png")}
    await senior.cmd(OTHER, second, method="PUT")
    other = await admin.get(OTHER + "/1")
    check(other)
    assert first != other
    after = await senior.get("/rental/config")
    policy = await user.get("/rental/policy")
    assert after["version"] == before["version"] and after["data"] == before["data"]
    assert (
        after["photos"]
        == policy["photos"]
        == {r: {"available": True, "version": 1} for r in ("626", "628")}
    )
    assert "base64" not in json.dumps([after, policy, await user.get("/rental")])
    assert await env.scalar("SELECT count(*) FROM work_photos") == 0
    assert await env.scalar("SELECT count(*) FROM talk_media") == 0
    assert await env.scalar("SELECT count(*) FROM operation_results WHERE result LIKE '%base64%'") == 0
    assert await env.scalar("SELECT count(*) FROM audit WHERE detail LIKE '%base64%'") == 0

    await senior.cmd(ROOM, {**second, "version": 1}, method="PUT")
    await user.get(ROOM + "/1", 404)
    assert await user.get(ROOM + "/2") == other
    await senior.cmd(ROOM, {"version": 2, "image": None}, method="PUT")
    await user.get(ROOM + "/2", 404)
    assert await user.get(OTHER + "/1") == other
    assert (await user.get("/rental/policy"))["photos"]["626"] == {"version": 3, "available": False}
    await senior.cmd(ROOM, {**photo, "version": 3}, method="PUT")
    assert await user.get(ROOM + "/4") == first
    await user.get(ROOM + "/1", 404)
    await senior.manage(user, {"action": "restrict", "scopes": ["account"], "until": None})
    await user.get(ROOM + "/4", 403)
    other_senior = await env.actor("second")
    await other_senior.manage(senior, {"action": "rights", "staff": "none", "head": False})
    await senior.cmd(ROOM, photo, 403, key=key, method="PUT")
    await senior.get("/operations/" + key, 404)


async def test_room_upload_validates_decoded_image_and_preserves_previous_photo(env):
    senior = await env.actor("senior")
    buf = io.BytesIO()
    Image.frombytes("RGB", (250, 250), random.Random(12).randbytes(250 * 250 * 3)).save(buf, "PNG")
    large = uri(buf.getvalue(), "png")
    assert len(large) > 128 * 1024
    await senior.cmd(ROOM, {"version": 0, "image": large}, method="PUT")
    link = ROOM + "/1"
    valid = await senior.get(link)
    check(valid, (250, 250))
    for invalid in (
        "",
        False,
        "https://example.invalid/studio.png",
        "data:image/svg+xml;base64,PFNWRy8+",
        uri(b"\xff\xd8broken"),
        uri(picture(), "png"),
        uri(picture(size=(10001, 2))),
        "a" * 1_900_001,
    ):
        await senior.cmd(ROOM, {"version": 1, "image": invalid}, 422, method="PUT")
    await senior.cmd(ROOM, {"version": 1}, 422, method="PUT")
    await senior.cmd(ROOM, {"version": 1, "room": "628", "image": None}, 422, method="PUT")
    await senior.cmd(ROOM, {"version": 1, "image": "x" * (2 * 1024**2)}, 413, method="PUT")
    assert await senior.get(link) == valid
    await env.app[STORE].call(lambda c: c.sql("UPDATE studio_photos SET fingerprint=?", "0" * 64))
    await senior.get(link, 422)


async def test_room_backup_restores_photo_and_removed_version_but_refuses_damage(env, monkeypatch):
    source = env.app[STORE].path
    monkeypatch.setattr(backup, "VAR", source.parent)
    monkeypatch.setattr(recovery, "time", lambda: env.now)
    senior = await env.actor("senior")
    member = await env.actor("member")
    await senior.cmd(ROOM, {"version": 0, "image": uri(picture())}, method="PUT")
    await senior.cmd(ROOM, {"version": 1, "image": None}, method="PUT")
    await senior.cmd(OTHER, {"version": 0, "image": uri(picture(color="red"))}, method="PUT")
    photo = await member.get(OTHER + "/1")
    state = (await member.get("/rental/policy"))["photos"]
    backup.copy(source.stem, "rooms")
    assert backup.verify("rooms")["report"]["photos"]["studios"] == 1
    await env.app[STORE].call(
        lambda c: c.sql("UPDATE studio_photos SET picture=x'00' WHERE room='628'")
    )
    with pytest.raises(ValueError, match="фото студии"):
        backup.copy(source.stem, "damaged")
    assert not (source.parent / "backups" / "damaged.sqlite").exists()
    restored = backup.copy("rooms", "restored", restore=True)
    with closing(store.connect(restored)) as db:
        ctx = store.Context(db, env.now, demo=True)
        ctx.signed_in(member.uid)
        assert studio_photos.overview(ctx) == state
        assert studio_photos.read(ctx, "628", 1) == photo
        ctx.signed_in(senior.uid)
        result = studio_photos.publish(ctx, "626", {"version": 2, "image": uri(picture())})
        assert result["version"] == 3
