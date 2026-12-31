"""Boundary checks with generated keys and a recording Bot double. Never contacts Telegram."""

import json
import secrets
from types import SimpleNamespace
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app import auth
from app.common import Problem
from app.http import STORE, create_app
from app.telegram import (
    Gateway,
    activate,
    admit,
    finish_update,
    next_message,
    sent,
    start_update,
)
from app.telegram import TestBot as BotAdapter

NOW = 1_820_000_000
ORIGIN = "https://test-stand.invalid"
HEADERS = {"Host": "test-stand.invalid", "Origin": ORIGIN}
USER = {"id": 910000000001, "first_name": "Тест", "username": "guest_demo"}


class FakeBot:
    def __init__(self):
        self.id = 910000000009
        self.token = secrets.token_urlsafe(34)
        self.messages = []
        self.menu = []

    async def send_photo(self, tid, photo, caption, reply_markup):
        self.messages.append((tid, caption, reply_markup))
        return SimpleNamespace(message_id=len(self.messages), chat=SimpleNamespace(id=tid))

    async def set_chat_menu_button(self, *, chat_id, menu_button):
        self.menu.append((chat_id, menu_button))

    async def send_message(self, tid, message, reply_markup):
        self.messages.append((tid, message, reply_markup))
        return SimpleNamespace(message_id=len(self.messages), chat=SimpleNamespace(id=tid))


async def simulate(bot, event):
    from app.telegram import cursor

    event.update_id = (await bot.store.call(cursor, bot.bot.id)) or 1
    await bot.accept([event])
    await bot.welcome()


def update(cmd, tid=USER["id"], chat="private"):
    return SimpleNamespace(
        message=SimpleNamespace(
            text=cmd,
            chat=SimpleNamespace(id=tid, type=chat),
            from_user=SimpleNamespace(id=tid, is_bot=False, username=USER["username"]),
        )
    )


@pytest.fixture
async def tg(tmp_path):
    g = Gateway(origin=ORIGIN)
    path = tmp_path / "test.sqlite"
    app = create_app(path, gateway=g, background=False, clock=lambda: NOW)
    store = app[STORE]
    async with TestClient(TestServer(app)) as client:
        bot = FakeBot()
        await store.call(activate, bot.id)
        g.bot, g.bot_name, g.live = bot, "unit_test_bot", True
        yield g, client, store, BotAdapter(bot, store, g)


async def tg_login(g, c, actor=USER, status=200, transport="memory"):
    response = await c.post(
        "/api/v3/session",
        headers=HEADERS,
        json={"initData": auth.sign_fixture(g.bot.token, actor, NOW), "transport": transport},
    )
    assert response.status == status
    return await response.json()


def test_session_issuer_is_not_a_public_option(tmp_path):
    with pytest.raises(ValueError):
        create_app(tmp_path / "db.sqlite", gateway=Gateway(origin=ORIGIN), demo=True)


async def test_listener_closed_without_token_and_only_one_host(tmp_path):
    g = Gateway(origin=ORIGIN)
    app = create_app(tmp_path / "tg.sqlite", gateway=g, background=False)
    async with TestClient(TestServer(app)) as c:
        assert (await c.get("/", headers=HEADERS)).status == 503
        assert (await c.get("/api/v3/bootstrap", headers=HEADERS)).status == 503
        assert (await c.post("/local/launch", json={"actor": "senior"}, headers=HEADERS)).status == 503
        assert (await c.get("/")).status == 403
        assert not (await (await c.get("/health", headers=HEADERS)).json())["ready"]


async def test_mount_production_has_no_local_impersonation(tg):
    g, c, store, _ = tg
    response = await c.get("/?as=senior", headers=HEADERS)
    html = await response.text()
    assert response.status == 200 and 'data-mode="telegram"' in html
    assert "telegram-web-app.js" in html and "ALS-Sector-Preview" not in html
    assert g.bot.token not in html
    assert "local-fonts.css" not in html
    assert (await c.get("/art/local-fonts.css", headers=HEADERS)).status == 404
    assert (await c.get("/art/ALS-Sector-Preview.woff2", headers=HEADERS)).status == 404
    assert (await c.get("/guide/", headers=HEADERS)).status == 404
    assert (await c.get("/pilot/", headers=HEADERS)).status == 404
    assert (await c.get("/pilot/pilot-phone-01.png", headers=HEADERS)).status == 404
    assert (await c.get("/guide/phone-01.png", headers=HEADERS)).status == 404
    assert (await c.post("/local/launch", headers=HEADERS, json={"actor": "senior"})).status == 404
    assert (await c.get("/api/v3/bootstrap", headers=HEADERS)).status == 401
    await tg_login(g, c, status=403)
    assert await store.call(lambda x: x.one("SELECT count(*) FROM users")[0]) == 1


async def test_one_invite_one_account_and_only_private_chat(tg):
    g, c, store, bot = tg
    url = g.tickets()["match"]
    message = "/start " + url.split("=")[-1]
    await simulate(bot, update(message, chat="group"))
    assert not g.bot.messages and not g.bot.menu
    await simulate(bot, update(message))
    assert len(g.bot.messages) == len(g.bot.menu) == 1
    assert g.bot.messages[0][2].inline_keyboard[0][0].web_app.url == ORIGIN + "/"
    await simulate(bot, update(message, tid=USER["id"] + 1))
    assert len(g.bot.messages) == 1
    await tg_login(g, c, {**USER, "id": USER["id"] + 1}, 403)
    session = await tg_login(g, c)
    hdr = {**HEADERS, "Authorization": "Bearer " + session["token"], "X-CSRF-Token": session["csrf"]}
    resp = await c.get("/api/v3/bootstrap", headers=hdr)
    b = await resp.json()
    assert b["stage"] == "intro" and not b["demo"] and not b["me"]["verified"]
    assert not b["rights"]["admin"]
    for action in (
        {"action": "start"},
        {"action": "accept", "versions": {r["id"]: r["version"] for r in b["rules"]}},
    ):
        response = await c.post(
            "/api/v3/registration/actions",
            headers={**hdr, "Idempotency-Key": str(uuid4())},
            json={**action, "version": b["me"]["version"]},
        )
        assert response.status == 200
        b = await (await c.get("/api/v3/bootstrap", headers=hdr)).json()
    assert b["stage"] == "match" and b["match"]["data"]["first"] == "Анна"
    assert b["me"]["username"] == USER["username"]
    await simulate(bot, update("/membersync"))
    assert len(g.bot.messages) == 1


@pytest.mark.parametrize("scenario", ["manual", "nick"])
async def test_manual_invitation_does_not_confirm_identity(tg, scenario):
    g, c, store, bot = tg
    invitation = g.tickets()[scenario]
    await simulate(bot, update("/start " + invitation.split("=")[1]))
    session = await tg_login(g, c)
    from app.directory import lookup

    def check(ctx):
        ctx.signed_in(session["account"])
        return lookup(ctx)

    assert await store.call(check) == (None, "absent" if scenario == "manual" else "nick")


async def test_reviewer_and_guest_sessions_are_separate(tg):
    g, c, store, bot = tg
    await store.call(admit, USER, "manual")
    user = await tg_login(g, c)
    local = create_app(store.path, demo=True, background=False, reviewer=True)
    async with TestClient(TestServer(local)) as reviewer:
        origin = {"Origin": str(reviewer.make_url("/").origin())}
        assert (
            await reviewer.post("/local/launch", headers=origin, json={"actor": "head"})
        ).status == 404
        raw = await (
            await reviewer.post("/local/launch", headers=origin, json={"actor": "senior"})
        ).json()
        response = await reviewer.post(
            "/api/v3/session", headers=origin, json={**raw, "transport": "memory"}
        )
        staff = await response.json()

        def get_local(account):
            return {**origin, "Authorization": "Bearer " + account["token"]}

        def get_public(account):
            return {**HEADERS, "Authorization": "Bearer " + account["token"]}

        assert (await c.get("/api/v3/people", headers=get_public(staff))).status == 401
        assert (await reviewer.get("/api/v3/people", headers=get_local(user))).status == 401
        assert (await reviewer.get("/api/v3/people", headers=get_local(staff))).status == 200
        assert (await reviewer.get("/api/v3/test-table", headers=get_local(staff))).status == 404
        assert (await c.get("/api/v3/people", headers=get_public(user))).status == 403


async def test_only_confirmed_private_recipient_and_current_rights(tg):
    g, c, store, _ = tg
    await store.call(admit, USER, "manual")
    who = (await tg_login(g, c))["account"]

    def queue(ctx):
        ctx.notify("staff", who, "закрытая очередь", staff=True)
        ctx.notify("author", who, "изменения анкеты")
        ctx.notify("author", who, "повтор ответа")

    await store.call(queue)
    job = await store.call(next_message)
    assert job["message"] == "изменения анкеты" and job["telegram_id"] == USER["id"]
    await store.call(sent, job["id"], False)
    assert await store.call(next_message) is None
    await store.call(lambda ctx: ctx.sql("UPDATE outbox SET next_attempt=0"))
    again = await store.call(next_message)
    assert again["id"] == job["id"] and again["attempts"] == 1
    await store.call(sent, job["id"], True)
    assert await store.call(next_message) is None


async def test_ack_after_commit_and_bot_db_binding(tg):
    g, c, store, _ = tg
    assert await store.call(start_update, 1, 77)
    assert await store.call(start_update, 1, 77)
    await store.call(finish_update, 1, 77)
    assert not await store.call(start_update, 1, 77)
    with pytest.raises(Problem):
        await store.call(activate, g.bot.id + 1)


async def test_secure_cookie_header_with_fake_key(tg):
    g, c, store, _ = tg
    await store.call(admit, USER, "manual")
    init_data = auth.sign_fixture(g.bot.token, USER, NOW)
    res = await c.post("/api/v3/session", headers=HEADERS, json={"initData": init_data})
    cookie = res.cookies[auth.COOKIE]
    session = await res.json()
    assert cookie["secure"] and cookie["httponly"] and cookie["samesite"] == "None"
    assert cookie["path"] == "/" and "token" not in session
    saved = await store.call(lambda ctx: dict(ctx.one("SELECT * FROM sessions")))
    assert all(
        v not in json.dumps(saved) for v in (session["csrf"], cookie.value, init_data, g.bot.token)
    )
    assert (
        await c.get(
            "/api/v3/bootstrap",
            headers={
                **HEADERS,
                "Cookie": auth.COOKIE + "=" + cookie.value,
                "X-CSRF-Token": session["csrf"],
            },
        )
    ).status == 200


async def test_cookie_is_paired_to_the_open_screen_on_reads(tg):
    g, c, store, _ = tg
    await store.call(admit, USER, "manual")
    raw = auth.sign_fixture(g.bot.token, USER, NOW)
    r = await c.post("/api/v3/session", headers=HEADERS, json={"initData": raw})
    cookie = r.cookies[auth.COOKIE].value
    for extra in ({}, {"X-CSRF-Token": "a-different-tab"}):
        res = await c.get(
            "/api/v3/bootstrap", headers={**HEADERS, **extra, "Cookie": auth.COOKIE + "=" + cookie}
        )
        assert res.status == 403 and "me" not in await res.json()


async def test_username_comes_from_a_verified_private_id_only(tg):
    from unittest.mock import AsyncMock

    g, c, store, _ = tg
    user = {
        "id": USER["id"],
        "first_name": "Тест",
        "photo_url": "https://t.me/i/userpic/320/sample.jpg",
    }
    g.bot.get_chat = AsyncMock(
        return_value=SimpleNamespace(id=USER["id"] + 1, type="private", username="wrong_name")
    )
    await tg_login(g, c, user, status=403)
    g.bot.get_chat.assert_not_called()
    await store.call(admit, user, "manual")
    await tg_login(g, c, user)
    assert not await store.call(
        lambda x: x.one("SELECT username FROM users WHERE telegram_id=?", user["id"])[0]
    )
    g.bot.get_chat.return_value = SimpleNamespace(id=USER["id"], type="private", username="test_found")
    s = await tg_login(g, c, user)
    data = await (
        await c.get("/api/v3/bootstrap", headers={**HEADERS, "Authorization": "Bearer " + s["token"]})
    ).json()
    assert data["me"]["username"] == "test_found" and data["me"]["photo"] == user["photo_url"]
    assert g.bot.get_chat.await_count == 2


async def test_durable_batch_offset_duplicate_and_resume(tg):
    from app.telegram import cursor, dispatch_one, record_batch

    g, _, store, bot = tg
    code = g.tickets()["match"].split("=")[1]
    command = "/start " + code
    items = [update(command), update(command, tid=USER["id"] + 1), update("случайный текст")]
    for index, item in enumerate(items, 101):
        item.update_id = index
    used = await store.call(record_batch, g.bot.id, items, dict(g.invites))
    assert used == {code}
    assert await store.call(cursor, g.bot.id) == 104
    assert await store.call(lambda x: x.one("SELECT count(*) FROM test_guests")[0]) == 1
    assert (
        await store.call(lambda x: x.one("SELECT count(*) FROM telegram_inbox WHERE done IS NULL")[0])
        == 1
    )
    # Crash boundary after recording, before dispatch. A fresh process sees the durable cursor.
    from app.store import Store

    reopened = Store(store.path, demo=False, clock=lambda: NOW)
    try:
        assert await reopened.call(cursor, g.bot.id) == 104
        assert await reopened.call(dispatch_one, g.bot.id)
        assert not await reopened.call(dispatch_one, g.bot.id)
        rows = await reopened.call(lambda x: [dict(y) for y in x.all("SELECT * FROM telegram_inbox")])
        assert all(r["done"] == NOW for r in rows)
        assert code not in str(rows) and "случайный" not in str(rows)
        await reopened.call(record_batch, g.bot.id, items, {})
        assert not await reopened.call(dispatch_one, g.bot.id)
    finally:
        reopened.close()
    assert await bot.welcome()
    await bot.accept(items)
    assert not await bot.welcome()
    assert len(g.bot.messages) == 1


async def test_inbox_and_offset_rollback_together(tg):
    from app.telegram import cursor, record_batch

    g, _, store, _ = tg
    event = update("/start " + g.tickets()["manual"].split("=")[1])
    event.update_id = 47

    def fail(c):
        record_batch(c, g.bot.id, [event], g.invites)
        raise RuntimeError("прерванная запись")

    with pytest.raises(RuntimeError):
        await store.call(fail)
    assert await store.call(cursor, g.bot.id) is None
    assert not await store.call(lambda c: c.one("SELECT * FROM test_guests"))
    assert not await store.call(lambda c: c.one("SELECT * FROM telegram_inbox"))


async def test_welcome_photo_fallback_menu_failure_is_not_another_greeting(tg):
    from unittest.mock import AsyncMock

    from aiogram.exceptions import TelegramBadRequest

    g, _, _, bot = tg
    g.bot.send_photo = AsyncMock(
        side_effect=TelegramBadRequest(method=None, message="fake denied photo")
    )
    g.bot.set_chat_menu_button = AsyncMock(side_effect=OSError("test"))
    await simulate(bot, update("/start " + g.tickets()["match"].split("=")[1]))
    assert len(g.bot.messages) == 1
    assert not await bot.welcome()
    assert len(g.bot.messages) == 1


async def test_stops_on_conflicting_receiver(tg):
    from unittest.mock import AsyncMock

    from aiogram.exceptions import TelegramConflictError

    g, _, _, bot = tg
    g.bot.get_updates = AsyncMock(side_effect=TelegramConflictError(method=None, message="conflict"))
    await bot.poll()
    assert not g.live and g.fault and not g.bot.messages and g.bot.token not in g.fault
