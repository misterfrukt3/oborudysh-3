"""Private gateway reliability. Only generated guests, a temporary store and fake Bot methods."""

from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramUnauthorizedError
from test_gateway import NOW, ORIGIN, USER, FakeBot, simulate, tg_login, update
from test_gateway import tg as tg

from app import reports_delivery, reports_digest, telegram
from app.common import packed
from app.store import Store
from app.telegram import Gateway, activate, admit, next_message, pending
from app.telegram import TestBot as BotAdapter


async def guest(tg, offset=0):
    g, client, store, _ = tg
    person = {**USER, "id": USER["id"] + offset}
    assert await store.call(admit, person, "manual")
    return (await tg_login(g, client, person))["account"]


async def start_bot(tg):
    g, _, _, bot = tg
    await simulate(bot, update("/start " + g.tickets()["manual"].split("=")[1]))


def grant(c, uid, staff="none"):
    c.sql(
        "UPDATE users SET verified=?,step='member',profile=? WHERE id=?",
        c.now,
        packed({"level": "Активист"}),
        uid,
    )
    c.sql("INSERT OR REPLACE INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    c.sql("UPDATE grants SET staff=? WHERE user_id=?", staff, uid)


async def test_restart_changes_menu_without_replaying_greeting_or_leaking_previous_url(tg):
    g, _, store, _ = tg
    await start_bot(tg)
    assert g.bot.menu[0][1].web_app.url == ORIGIN + "/"
    restarted = Store(store.path, demo=False, clock=lambda: NOW + 30)
    fake = FakeBot()
    live = Gateway(bot=fake, origin="https://replacement.invalid", live=True)
    adapter = BotAdapter(fake, restarted, live)
    try:
        await restarted.call(activate, fake.id)
        assert await restarted.call(pending) == {"greetings": 0, "menus": 1, "notifications": 0}
        assert await adapter.drain_once()
        assert not await adapter.drain_once()
        assert [x[0] for x in fake.menu] == [USER["id"]]
        assert fake.menu[0][1].web_app.url == live.origin + "/"
        assert not fake.messages
        rows = await restarted.call(lambda c: [dict(r) for r in c.all("SELECT * FROM telegram_menu")])
        assert ".invalid" not in repr(rows) and "https" not in repr(rows)
        await simulate(adapter, update("/start"))
        assert len(fake.messages) == 1 and len(fake.menu) == 2
        assert fake.messages[0][2].inline_keyboard[0][0].web_app.url == live.origin + "/"
        assert not await adapter.drain_once()
    finally:
        restarted.close()


@pytest.mark.parametrize("fail", [False, OSError("fake failure")])
async def test_menu_retries_independently_and_repeated_start_still_works(tg, fail):
    g, _, store, adapter = tg
    set_menu = AsyncMock(side_effect=[fail, True, True])
    g.bot.set_chat_menu_button = set_menu
    await start_bot(tg)
    assert set_menu.await_count == 1 and len(g.bot.messages) == 1
    assert (await store.call(pending))["menus"] == 1
    assert not await adapter.drain_once()
    store.clock = lambda: NOW + 5
    assert await adapter.drain_once()
    assert len(g.bot.messages) == 1 and set_menu.await_count == 2
    assert not any((await store.call(pending)).values())
    await simulate(adapter, update("/start"))
    assert len(g.bot.messages) == 2 and set_menu.await_count == 3
    assert (await store.call(lambda c: c.one("SELECT count(*) FROM test_guests")[0])) == 1


async def test_late_menu_success_does_not_consume_newer_request(tg):
    g, _, store, adapter = tg
    await start_bot(tg)
    await store.call(activate, g.bot.id)
    previous = await store.call(telegram.next_menu)
    await store.call(activate, g.bot.id)
    await store.call(telegram.menu_result, previous, "sent")
    assert (await store.call(pending))["menus"] == 1
    assert await adapter.menu()
    assert not await adapter.menu()


async def test_no_brand_assets_falls_back_to_private_text_without_file_or_network(
    tg, monkeypatch, tmp_path
):
    g, _, store, adapter = tg
    monkeypatch.setattr(telegram, "ROOT", tmp_path / "empty")
    g.bot.send_photo = AsyncMock(side_effect=AssertionError("Нельзя читать отсутствующий файл"))
    await start_bot(tg)
    g.bot.send_photo.assert_not_awaited()
    assert len(g.bot.messages) == 1 and len(g.bot.menu) == 1
    tid, text, keyboard = g.bot.messages[0]
    assert tid == USER["id"] and "Оборудыш" in text
    assert keyboard.inline_keyboard[0][0].web_app.url == ORIGIN + "/"
    assert not await adapter.drain_once()
    assert not any((await store.call(pending)).values())


async def test_greeting_backoff_per_guest_survives_restart_and_gates_notifications(
    tg, monkeypatch, tmp_path
):
    g, _, store, adapter = tg
    monkeypatch.setattr(telegram, "ROOT", tmp_path / "empty")
    first = await guest(tg)
    await guest(tg, 1)
    original = g.bot.send_message
    g.bot.send_message = AsyncMock(side_effect=ConnectionRefusedError("test"))
    await simulate(adapter, update("/start"))
    await store.call(lambda c: c.notify("after-greeting", first, "После входа"))
    assert await store.call(next_message) is None
    g.bot.send_message = original
    await simulate(adapter, update("/start", tid=USER["id"] + 1))
    assert [m[0] for m in g.bot.messages] == [USER["id"] + 1]
    await store.call(activate, g.bot.id)
    g.origin = "https://new.invalid"
    store.clock = lambda: NOW + 5
    assert await adapter.drain_once()
    assert [m[0] for m in g.bot.messages] == [USER["id"] + 1, USER["id"], USER["id"]]
    assert "Оборудыш" in g.bot.messages[1][1] and g.bot.messages[2][1] == "После входа"
    assert g.bot.messages[1][2].inline_keyboard[0][0].web_app.url == g.origin + "/"
    assert not any((await store.call(pending)).values())


async def test_burst_of_start_before_reply_has_one_current_button(tg):
    g, _, store, adapter = tg
    await guest(tg)
    batch = [update("/start"), update("/start"), update("/start")]
    for i, event in enumerate(batch, 1):
        event.update_id = i
    await adapter.accept(batch)
    assert (await store.call(pending))["greetings"] == 1
    assert await adapter.welcome()
    await adapter.accept(batch)
    assert not await adapter.welcome()
    assert len(g.bot.messages) == 1 and len(g.bot.menu) == 1
    await simulate(adapter, update("/start"))
    assert len(g.bot.messages) == 2


async def test_per_recipient_fifo_skips_only_blocked_guest_and_obeys_retry_after(tg):
    g, _, store, adapter = tg
    first = await guest(tg)
    second = await guest(tg, 1)

    def queue(c):
        c.notify("one", first, "Сначала")
        c.notify("two", first, "После")
        c.notify("three", second, "Другому")

    await store.call(queue)
    original = g.bot.send_message
    g.bot.send_message = AsyncMock(
        side_effect=TelegramRetryAfter(method=None, message="retry", retry_after=33)
    )
    assert await adapter.drain_once()
    g.bot.send_message = original
    assert await adapter.drain_once()
    assert [m[1] for m in g.bot.messages] == ["Другому"]
    store.clock = lambda: NOW + 32
    assert not await adapter.drain_once()
    store.clock = lambda: NOW + 33
    assert await adapter.drain_once()
    assert await adapter.drain_once()
    assert not await adapter.drain_once()
    assert [m[1] for m in g.bot.messages] == ["Другому", "Сначала", "После"]


async def test_recheck_staff_roles_after_defer_and_do_not_hold_next_valid_message(tg):
    g, _, store, adapter = tg
    uid = await guest(tg)

    def queue(c):
        grant(c, uid, "senior")
        c.notify("senior", uid, "Только старшему", staff=True)
        c.notify("admin", uid, "Сотруднику", staff="admin")
        c.notify("everyone", uid, "Автору")

    await store.call(queue)
    job = await store.call(next_message)
    assert job["staff_only"] == 1
    await store.call(telegram.sent, job["id"], False)
    await store.call(grant, uid, "admin")
    store.clock = lambda: NOW + 10
    job = await store.call(next_message)
    assert job["staff_only"] == 2
    await store.call(telegram.sent, job["id"], False)
    await store.call(grant, uid)
    store.clock = lambda: NOW + 20
    assert await adapter.drain_once()
    assert [m[1] for m in g.bot.messages] == ["Автору"]
    assert (
        await store.call(lambda c: c.one("SELECT count(*) FROM outbox WHERE discarded IS NOT NULL")[0])
        == 2
    )


async def test_board_notification_rechecks_availability_label_and_exact_route(tg):
    g, _, store, adapter = tg
    uid = await guest(tg)

    def queue(c):
        grant(c, uid)
        local = c.one("SELECT user_id FROM grants WHERE staff='senior'")[0]
        c.sql("INSERT INTO desk_presence VALUES(?,1,?,?,NULL,1,1,'[]',0)", local, c.now, c.now + 120)
        sub = c.sql("INSERT INTO desk_watch(user_id,created) VALUES(?,?)", uid, c.now).lastrowid
        c.notify("desk-board:" + str(sub), uid, "В рубке есть сотрудник", "board")

    await store.call(queue)
    first = await store.call(next_message)
    await store.call(telegram.sent, first["id"], False)
    await store.call(lambda c: c.sql("UPDATE desk_presence SET visible=0"))
    store.clock = lambda: NOW + 10
    assert not await adapter.drain_once()
    assert not g.bot.messages
    assert await store.call(lambda c: c.one("SELECT count(*) FROM desk_watch")[0]) == 1

    def restore(c):
        c.sql("UPDATE desk_presence SET visible=1")
        sub = c.one("SELECT id FROM desk_watch")[0]
        c.notify("desk-board:" + str(sub), uid, "В рубке есть сотрудник", "board")

    await store.call(restore)
    assert await adapter.drain_once()
    button = g.bot.messages[0][2].inline_keyboard[0][0]
    assert button.text == "Открыть доску" and button.web_app.url == ORIGIN + "/#board"
    assert await store.call(lambda c: c.one("SELECT count(*) FROM desk_watch")[0]) == 0


async def test_report_and_channel_simulation_are_not_private_bot_messages(tg):
    g, _, store, adapter = tg
    uid = await guest(tg)

    def simulate_report(c):
        grant(c, uid, "admin")
        body = reports_digest.doc("Сводка", c.now, "tasks", "Задачи")
        body["items"] = [reports_digest.entry("local", "Проверка", "Локальный отчёт")]
        for mode, recipient in (("personal", uid), ("channel", None)):
            assert reports_delivery.deliver(c, mode, recipient, body)["status"] == "sent"

    await store.call(simulate_report)
    assert not await adapter.drain_once()
    assert not g.bot.messages and not g.bot.menu
    assert not any((await store.call(pending)).values())


async def test_blocked_chat_is_discarded_and_bad_token_stops_without_private_error(tg):
    g, _, store, adapter = tg
    uid = await guest(tg)
    await store.call(lambda c: c.notify("first", uid, "Привет"))
    g.bot.send_message = AsyncMock(side_effect=TelegramForbiddenError(method=None, message="blocked"))
    assert await adapter.drain_once()
    assert not await adapter.drain_once()
    await store.call(lambda c: c.notify("second", uid, "Привет"))
    g.bot.send_message = AsyncMock(
        side_effect=TelegramUnauthorizedError(method=None, message=g.bot.token)
    )
    await adapter.drain()
    assert not g.live and g.fault and g.bot.token not in g.fault
    assert (await store.call(pending))["notifications"] == 1


async def test_blocked_welcome_skips_menu_until_explicit_restart(tg, monkeypatch, tmp_path):
    g, _, store, adapter = tg
    monkeypatch.setattr(telegram, "ROOT", tmp_path / "empty")
    sender = g.bot.send_message
    g.bot.send_message = AsyncMock(side_effect=TelegramForbiddenError(method=None, message="blocked"))
    await start_bot(tg)
    await store.call(activate, g.bot.id)
    assert not await adapter.drain_once()
    assert not g.bot.menu
    g.bot.send_message = sender
    await simulate(adapter, update("/start"))
    assert len(g.bot.messages) == len(g.bot.menu) == 1


async def test_repeat_start_cannot_ignore_deferred_greeting(tg, monkeypatch, tmp_path):
    g, _, store, adapter = tg
    monkeypatch.setattr(telegram, "ROOT", tmp_path / "empty")
    sender = g.bot.send_message
    g.bot.send_message = AsyncMock(
        side_effect=TelegramRetryAfter(method=None, message="test", retry_after=60)
    )
    await start_bot(tg)
    g.bot.send_message = sender
    await simulate(adapter, update("/start"))
    assert not g.bot.messages and not g.bot.menu
    store.clock = lambda: NOW + 60
    assert await adapter.drain_once()
    assert len(g.bot.messages) == len(g.bot.menu) == 1
    assert not await adapter.drain_once()


async def test_calendar_payload_is_never_an_invite_or_an_untrusted_route(tg):
    g, _, store, adapter = tg
    g.invites["booking_1"] = "match"
    await simulate(adapter, update("/start booking_1"))
    assert not g.bot.messages and not g.bot.menu
    assert not await store.call(lambda c: c.one("SELECT 1 FROM test_guests"))
    assert g.invites["booking_1"] == "match"
    await guest(tg)
    for code in (
        "booking_",
        "booking_0",
        "booking_01",
        "booking_-9",
        "booking_12345678901234567",
        "booking_1_x",
    ):
        await simulate(adapter, update("/start " + code))
    await simulate(adapter, update("/start booking_1", chat="group"))
    assert not g.bot.messages and not g.bot.menu
    assert not any((await store.call(pending)).values())


async def test_calendar_button_discloses_no_booking_and_checks_current_access_on_open(tg):
    from test_gateway import HEADERS

    g, client, store, adapter = tg
    owner = await guest(tg)
    foreign = await guest(tg, 1)

    def seed(c):
        grant(c, owner)
        grant(c, foreign)
        c.sql(
            """INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,
          title,org) VALUES(1,?,'equipment',?,?,?,'approved',?,?,'Событие только владельца','СО')""",
            owner,
            NOW + 3600,
            NOW + 7200,
            packed({"3": 1}),
            NOW,
            NOW,
        )

    await store.call(seed)
    for offset, number in [(0, 1), (1, 1), (1, 777)]:
        await simulate(adapter, update("/start booking_" + str(number), tid=USER["id"] + offset))
        tid, message, markup = g.bot.messages[-1]
        assert tid == USER["id"] + offset
        assert "владельца" not in message and "СО" not in message
        b = markup.inline_keyboard[0][0]
        assert b.text == "Открыть бронь"
        assert b.web_app.url == ORIGIN + "/#booking/" + str(number)
    assert len({m[1] for m in g.bot.messages}) == 1
    assert await store.call(lambda c: c.one("SELECT count(*) FROM telegram_booking_links")[0]) == 0
    for offset, number, status in [(0, 1, 200), (1, 1, 404), (1, 777, 404)]:
        session = await tg_login(g, client, {**USER, "id": USER["id"] + offset})
        response = await client.get(
            "/api/v3/rental/booking/" + str(number),
            headers={**HEADERS, "Authorization": "Bearer " + session["token"]},
        )
        assert response.status == status
        assert ("Событие только владельца" in await response.text()) == (status == 200)


async def test_calendar_routes_survive_restart_with_distinct_destinations_and_new_origin(tg):
    g, _, store, adapter = tg
    await guest(tg)
    g.bot.send_message = AsyncMock(side_effect=ConnectionRefusedError("test"))
    await simulate(adapter, update("/start booking_1"))
    await simulate(adapter, update("/start booking_1"))
    await simulate(adapter, update("/start booking_2"))
    assert (await store.call(pending))["greetings"] == 2
    assert await store.call(lambda c: c.one("SELECT count(*) FROM telegram_booking_links")[0]) == 2
    reopened = Store(store.path, demo=False, clock=lambda: NOW + 10, training_inventory=True)
    fake = FakeBot()
    live = Gateway(bot=fake, origin="https://new.invalid", live=True)
    resumed = BotAdapter(fake, reopened, live)
    try:
        await reopened.call(activate, fake.id)
        assert await resumed.drain_once()
        assert await resumed.drain_once()
        assert not await resumed.drain_once()
        assert [m[2].inline_keyboard[0][0].web_app.url for m in fake.messages] == [
            live.origin + "/#booking/1",
            live.origin + "/#booking/2",
        ]
        assert not await reopened.call(lambda c: c.one("SELECT 1 FROM telegram_booking_links"))
    finally:
        reopened.close()
