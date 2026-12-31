"""Exercise local launch and cleanup without cloudflared or outbound bot traffic."""

import asyncio
import secrets
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramConflictError
from aiohttp import ClientSession

from app import stand
from app.http import STORE


@pytest.fixture
async def ready(tmp_path, monkeypatch):
    s = stand.Stand(tmp_path / "telegram-test.sqlite")
    s.g.origin = "https://test-stand.invalid"
    s.tunnel.ready.set()
    key = secrets.token_urlsafe(34)
    me = SimpleNamespace(id=90000000331, username="fake_inbox_test_bot")

    async def updates(timeout, **kwargs):
        if timeout == 0:
            return []
        await asyncio.Event().wait()

    fake = SimpleNamespace(
        id=me.id,
        token=key,
        get_me=AsyncMock(return_value=me),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")),
        get_updates=AsyncMock(side_effect=updates),
        session=SimpleNamespace(close=AsyncMock()),
    )
    monkeypatch.setattr(stand, "Bot", lambda token: fake)
    monkeypatch.setattr(stand, "validate_token", lambda value: True)
    monkeypatch.setattr(stand, "REVIEW_PORT", 0)
    try:
        yield s, fake, me.username
    finally:
        s.g.live = False
        for t in s.bot_tasks:
            t.cancel()
        await asyncio.gather(*s.bot_tasks, return_exceptions=True)
        if s.review:
            await s.review.cleanup()
        s.public[STORE].close()


async def test_real_private_http_socket_and_placeholder_bot(ready):
    s, fake, name = ready
    res = await s.configure(name, fake.token)
    assert res["live"] and set(res["links"]) == {"match", "nick", "manual"}
    assert res["build"] == stand.BUILD
    assert s.g.bot is fake
    assert fake.get_updates.await_args_list[0].kwargs["timeout"] == 0
    assert fake.token not in str(res)
    port = s.review.addresses[0][1]
    url = f"http://127.0.0.1:{port}"
    async with ClientSession() as c:
        home = await c.get(url + "/")
        assert (await c.get(url + "/guide/")).status == 404
        assert (await c.get(url + "/pilot/")).status == 404
        assert 'data-mode="reviewer"' in await home.text()
        h = {"Origin": url}
        assert (await c.post(url + "/local/launch", json={"actor": "member"}, headers=h)).status == 404
        assert (await c.post(url + "/local/launch", json={"actor": "senior"}, headers=h)).status == 200
    previous = set(s.g.invites)
    async with s.g.invite_lock:
        rotation = asyncio.create_task(s.g.rotate())
        await asyncio.sleep(0)
        assert not rotation.done()
    await rotation
    assert len(s.g.invites) == 3 and previous.isdisjoint(s.g.invites)
    assert "error" in await s.configure(name, fake.token)


@pytest.mark.parametrize(
    "kind", ["wrong_name", "webhook", "occupied", "timeout", "conflict", "offline"]
)
async def test_failed_connection_is_closed_without_bot_binding(ready, kind, monkeypatch):
    s, fake, name = ready
    with socket.socket() as check:
        if kind == "wrong_name":
            name = "not_this_bot"
        if kind == "webhook":
            fake.get_webhook_info.return_value.url = "https://example.invalid"
        if kind == "occupied":
            check.bind(("127.0.0.1", 0))
            check.listen()
            monkeypatch.setattr(stand, "REVIEW_PORT", check.getsockname()[1])
        if kind == "timeout":
            fake.get_updates.side_effect = TimeoutError(fake.token)
        if kind == "conflict":
            fake.get_updates.side_effect = TelegramConflictError(method=None, message="conflict")
        if kind == "offline":
            fake.get_me.side_effect = OSError(fake.token)
        result = await s.configure(name, fake.token)
    assert "error" in result and fake.token not in str(result)
    assert s.review is None and not s.g.invites and not s.g.live
    assert not await s.public[STORE].call(lambda c: c.one("SELECT 1 FROM test_owner"))
    fake.session.close.assert_awaited_once()
    if kind == "occupied":
        fake.get_me.assert_not_awaited()
    if kind in {"occupied", "wrong_name", "webhook"}:
        fake.get_updates.assert_not_awaited()
