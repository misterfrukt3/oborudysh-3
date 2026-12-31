"""Functional delivery tests for the invitation gateway with an in-process bot."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from test_gateway import NOW, USER, simulate, update
from test_gateway import tg as tg
from test_gateway_reliability import grant, guest

from app import bot_private, bot_queue, bot_review, phone
from app.common import Problem


def notice(c, uid, key="a"):
    c.notify(key, uid, f"Сообщение {key}")


def decide(c, action, attempts=1, uid=None):
    senior = c.one("SELECT user_id FROM grants WHERE staff='senior'")[0]
    c.signed_in(uid or senior)
    item = c.one("SELECT id FROM bot_delivery WHERE kind='notice' ORDER BY id LIMIT 1")
    return bot_review.resolve(c, item[0], {"action": action, "attempts": attempts})


def state(c):
    return [
        tuple(x)
        for x in c.all("""SELECT d.status,d.attempts,d.message,o.delivered,o.discarded
      FROM outbox o JOIN bot_delivery d ON d.code='outbox:'||o.id ORDER BY o.id""")
    ]


@pytest.mark.parametrize(
    "reply",
    [
        None,
        NS(message_id=0, chat=NS(id=USER["id"])),
        NS(message_id=4, chat=NS(id=USER["id"] + 1)),
        TimeoutError(),
        OSError("no receipt"),
    ],
)
async def test_bad_or_missing_receipt_waits_for_review_and_does_not_block_new_notices(tg, reply):
    g, _, store, worker = tg
    uid = await guest(tg)
    await store.call(notice, uid)
    await store.call(notice, uid, "b")
    g.bot.send_message = AsyncMock(side_effect=[reply, NS(message_id=12, chat=NS(id=USER["id"]))])
    assert await worker.drain_once()
    assert await worker.drain_once()
    assert not await worker.drain_once()
    assert await store.call(state) == [("check", 1, None, None, None), ("sent", 1, 12, NOW, None)]
    with pytest.raises(Problem) as denied:
        await store.call(decide, "received", 1, uid)
    assert denied.value.status == 403
    await store.call(decide, "received")
    with pytest.raises(Problem) as done:
        await store.call(decide, "retry")
    assert done.value.status == 409
    assert not await worker.drain_once()
    assert g.bot.send_message.await_count == 2
    assert (await store.call(state))[0] == ("sent", 1, None, NOW, None)


async def test_delayed_response_can_only_acknowledge_its_own_attempt(tg):
    g, _, store, _ = tg
    await store.call(notice, await guest(tg))
    first = await store.call(bot_private.take_notice, g.bot.id)
    assert first and not await store.call(bot_private.take_notice, g.bot.id)
    store.clock = lambda: NOW + 90
    await store.call(bot_queue.reclaim)
    assert await store.call(state) == [("check", 1, None, None, None)]
    await store.call(decide, "retry")
    second = await store.call(bot_private.take_notice, g.bot.id)
    assert second and second["attempt"] == 2
    await store.call(bot_private.record_notice, first, "sent", 0, 16)
    assert await store.call(state) == [("sending", 2, None, None, None)]
    await store.call(bot_private.record_notice, second, "sent", 0, 17)
    assert await store.call(state) == [("sent", 2, 17, NOW + 90, None)]


async def test_no_staff_notice_from_preview_or_after_role_revocation(tg):
    g, _, store, worker = tg
    uid = await guest(tg)

    def create(c):
        grant(c, uid)
        c.signed_in(uid)
        phone.preview(c, "me-senior")
        c.notify("mock-only", uid, "Примерка", staff=True)

    await store.call(create)
    await worker.drain_once()
    assert not g.bot.messages
    await store.call(grant, uid, "admin")
    await store.call(lambda c: c.notify("staff", uid, "Подтверждение", staff="admin"))
    g.bot.send_message = AsyncMock(
        side_effect=TelegramRetryAfter(method=None, message="retry", retry_after=30)
    )
    assert await worker.drain_once()
    await store.call(grant, uid)
    await store.call(lambda c: c.notify("booking:7:1:update", uid, "Старая бронь", "booking/7"))
    store.clock = lambda: NOW + 30
    assert not await worker.drain_once()
    assert g.bot.send_message.await_count == 1
    assert (
        await store.call(lambda c: c.one("SELECT count(*) FROM outbox WHERE discarded IS NOT NULL")[0])
        == 3
    )


async def test_withdrawn_board_after_backoff_does_not_hide_next_notice(tg):
    g, _, store, worker = tg
    uid = await guest(tg)

    def queue(c):
        grant(c, uid)
        senior = c.one("SELECT user_id FROM grants WHERE staff='senior'")[0]
        c.sql("INSERT INTO desk_presence VALUES(?,1,?,?,NULL,1,1,'[]',0)", senior, c.now, c.now + 120)
        sub = c.sql("INSERT INTO desk_watch(user_id,created) VALUES(?,?)", uid, c.now).lastrowid
        c.notify("desk-board:" + str(sub), uid, "В рубке есть сотрудник", "board")

    await store.call(queue)
    send = g.bot.send_message
    g.bot.send_message = AsyncMock(
        side_effect=TelegramRetryAfter(method=None, message="later", retry_after=30)
    )
    assert await worker.drain_once()
    await store.call(lambda c: c.sql("UPDATE desk_presence SET visible=0").rowcount)
    store.clock = lambda: NOW + 30
    assert not await worker.drain_once()
    g.bot.send_message = send
    await store.call(notice, uid)
    assert await worker.drain_once()
    assert [m[1] for m in g.bot.messages] == ["Сообщение a"]


@pytest.mark.parametrize("kind", ["welcome", "question"])
async def test_incomplete_response_does_not_mark_greeting_or_keyboard_as_delivered(tg, kind):
    g, _, store, worker = tg
    await guest(tg)
    g.bot.send_message = AsyncMock(return_value=None)
    g.bot.send_photo = AsyncMock(return_value=None)
    await simulate(worker, update("/start" if kind == "welcome" else "/ask"))
    await worker.drain_once()
    assert (
        await store.call(lambda c: c.one("SELECT status FROM bot_delivery WHERE kind=?", kind)[0])
        == "check"
    )
    await worker.drain_once()
    assert g.bot.send_message.await_count + g.bot.send_photo.await_count == 1
