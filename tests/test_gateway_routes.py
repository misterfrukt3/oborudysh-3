"""Private test gateway only, with an in-process fake Telegram and local HTTP sessions."""

from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from test_gateway import HEADERS, NOW, ORIGIN, USER, FakeBot, simulate, tg_login, update
from test_gateway import tg as tg
from test_gateway_recovery import build, connect
from test_gateway_reliability import grant, guest

from app import telegram
from app.store import Store
from tools import gateway_recovery

LINKS = (
    "booking_17",
    "model_1",
    "studio_626",
    "studio_628",
    "chat_3",
    "talk_4",
    "work_5",
    "review_6",
    "people_7",
    "problems_8",
    "amend_9",
)


def counts(c):
    return tuple(
        c.one(f"SELECT count(*) FROM {table}")[0]
        for table in ("telegram_booking_links", "telegram_route_kinds", "telegram_link_targets")
    )


def urls(bot):
    return [m[2].inline_keyboard[0][0].web_app.url for m in bot.messages]


@pytest.mark.parametrize("target", LINKS)
async def test_typed_reference_is_never_an_invite_or_an_access_grant(tg, target):
    gateway, _, store, bot = tg
    gateway.invites[target] = "match"
    await simulate(bot, update("/start " + target))
    assert gateway.invites[target] == "match"
    assert not await store.call(lambda c: c.one("SELECT 1 FROM test_guests"))
    uid = await guest(tg)
    await simulate(bot, update("/start " + target, chat="group"))
    automated = update("/start " + target)
    automated.message.from_user.is_bot = True
    await simulate(bot, automated)
    foreign = update("/start " + target)
    foreign.message.chat.id += 1
    await simulate(bot, foreign)
    assert not gateway.bot.messages and not gateway.bot.menu
    await simulate(bot, update("/start@unit_test_bot " + target))
    assert urls(gateway.bot) == [ORIGIN + "/#" + target.replace("_", "/")]
    assert "проверим доступ" in gateway.bot.messages[0][1]
    assert gateway.bot.menu[0][1].web_app.url == ORIGIN + "/"
    assert await store.call(counts) == (0, 0, 0)
    assert gateway.invites[target] == "match"
    assert await store.call(
        lambda c: tuple(
            c.one(
                "SELECT u.verified,g.staff FROM users u JOIN grants g ON u.id=g.user_id WHERE u.id=?",
                uid,
            )
        )
    ) == (None, "none")


async def test_untrusted_or_invalid_parameters_never_become_buttons(tg):
    gateway, _, store, bot = tg
    await guest(tg)
    bad = {"studio_627", "studio_1", "model_1/2", "talk_5#home", "chat_1?as=admin", "work_1%23admin"}
    for kind in {s.partition("_")[0] for s in LINKS}:
        bad.update(kind + "_" + v for v in ("", "01", "0", "-1", "1__2", "a", "12345678901234567"))
    batch = []
    for number, payload in enumerate(sorted(bad), 1):
        event = update("/start " + payload)
        event.update_id = number
        gateway.invites[payload] = "manual"
        batch.append(event)
    await bot.accept(batch)
    assert not await bot.welcome() and not gateway.bot.messages and not gateway.bot.menu
    assert len(gateway.invites) == len(bad)
    assert await store.call(counts) == (0, 0, 0)
    assert not any((await store.call(telegram.pending)).values())


async def test_type_number_and_plain_start_keep_fifo_across_restart_and_new_address(tg):
    gateway, _, store, bot = tg
    await guest(tg)
    await guest(tg, 1)
    original = gateway.bot.send_message
    gateway.bot.send_message = AsyncMock(
        side_effect=TelegramRetryAfter(method=None, message="test", retry_after=60)
    )
    for payload in ("model_626", "model_626", "booking_626", "studio_626", "chat_626", "talk_626", ""):
        await simulate(bot, update("/start " + payload))
    assert gateway.bot.send_message.await_count == 1
    assert await store.call(counts) == (5, 4, 5)
    gateway.bot.send_message = original
    await simulate(bot, update("/start model_626", tid=USER["id"] + 1))
    assert urls(gateway.bot) == [ORIGIN + "/#model/626"]
    assert (await store.call(telegram.pending))["greetings"] == 6
    new = Store(store.path, demo=False, clock=lambda: NOW + 59, training_inventory=True)
    fake = FakeBot()
    live = telegram.Gateway(bot=fake, origin="https://restart.invalid", live=True)
    resumed = telegram.TestBot(fake, new, live)
    try:
        await new.call(telegram.activate, fake.id)
        assert not await resumed.welcome()
        new.clock = lambda: NOW + 60
        for _ in range(6):
            assert await resumed.welcome()
        assert not await resumed.welcome()
        assert urls(fake) == [
            live.origin + "/" + suffix
            for suffix in ("#model/626", "#booking/626", "#studio/626", "#chat/626", "#talk/626", "")
        ]
        assert await new.call(counts) == (0, 0, 0)
    finally:
        new.close()


async def test_commit_before_dispatch_duplicate_update_and_blocked_chat_destroy_route(tg):
    gateway, _, store, bot = tg
    await guest(tg)
    event = update("/start review_1")
    event.update_id = 5
    await store.call(telegram.record_batch, gateway.bot.id, [event, event], {})
    assert await store.call(counts) == (1, 1, 1)
    assert (await store.call(telegram.cursor, gateway.bot.id)) == 6
    await bot.accept([event])
    assert (await store.call(telegram.pending))["greetings"] == 1
    gateway.bot.send_message = AsyncMock(
        side_effect=TelegramForbiddenError(method=None, message="test")
    )
    assert await bot.welcome()
    assert await store.call(counts) == (0, 0, 0)
    await bot.accept([event])
    assert not await bot.welcome() and not gateway.bot.menu


@pytest.mark.parametrize("version", [13, 14])
async def test_prior_calendar_link_survives_verified_upgrade_and_uses_current_origin(tmp_path, version):
    path = build(tmp_path, version)
    fake = FakeBot()
    with connect(path) as db:
        db.execute("UPDATE telegram_inbox SET intent='start',telegram_id=?,done=?", (USER["id"], NOW))
        db.execute("INSERT INTO telegram_booking_links VALUES(?,?,?)", (fake.id, 39, 626))
        db.commit()
    backup = gateway_recovery.prepare(path)
    assert backup
    with connect(backup) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (version,)
        assert db.execute("SELECT booking FROM telegram_booking_links").fetchone() == (626,)
    with connect(path) as db:
        assert db.execute("SELECT kind,object_no FROM telegram_link_targets").fetchone() == (
            "booking",
            626,
        )
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    store = Store(path, demo=False, clock=lambda: NOW, training_inventory=True)
    live = telegram.Gateway(bot=fake, origin=ORIGIN, live=True)
    try:
        await store.call(telegram.activate, fake.id)
        bot = telegram.TestBot(fake, store, live)
        assert await bot.welcome() and urls(fake) == [ORIGIN + "/#booking/626"]
        assert await store.call(counts) == (0, 0, 0)
    finally:
        store.close()


async def test_gateway_does_not_confirm_existence_and_card_access_is_rechecked_after_revocation(tg):
    gateway, client, store, bot = tg
    owner = await guest(tg)
    employee = await guest(tg, 1)

    def seed(c):
        grant(c, owner)
        grant(c, employee, "senior")
        c.sql(
            """INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,title,org)
            VALUES(1,?,'equipment',?,?,?,'approved',?,?,'Закрытая тема','СО')""",
            owner,
            NOW + 3600,
            NOW + 7200,
            '{"3":1}',
            NOW,
            NOW,
        )
        c.sql(
            """INSERT INTO talk_threads(id,owner,topic,title,anonymous,origin,created,waiting)
            VALUES(1,?,'equipment','Закрытая тема',1,'app',?,?)""",
            owner,
            NOW,
            NOW,
        )
        c.sql(
            """INSERT INTO work_cases(id,booking_id,version,reported,reporter,kind,description)
            VALUES(1,1,1,?,?,'other','Закрытая тема')""",
            NOW,
            owner,
        )
        c.sql(
            """INSERT INTO applications(number,user_id,kind,scenario,status,version,submitted,due,
            base_version,username) VALUES(1,?,'change','manual','pending',1,?,?,1,'example')""",
            owner,
            NOW,
            NOW + 86400,
        )
        c.sql(
            """INSERT INTO application_versions(application_id,version,data,explanation,submitted,due)
            SELECT id,1,'{}','Закрытая тема',?,? FROM applications WHERE number=1""",
            NOW,
            NOW + 86400,
        )

    await store.call(seed)
    tid = USER["id"] + 1
    session = await tg_login(gateway, client, {**USER, "id": tid})
    headers = {**HEADERS, "Authorization": "Bearer " + session["token"]}
    destinations = {
        "booking_1": ("/rental/booking/1", 404),
        "amend_1": ("/rental/booking/1", 404),
        "work_1": ("/work/1", 404),
        "chat_1": ("/talk/chat/1", 404),
        "talk_1": ("/talk/1", 404),
        "review_1": ("/applications/1", 404),
        "people_" + str(owner): ("/people/" + str(owner), 404),
        "problems_1": ("/work/problems/1", 403),
    }
    for payload, (path, _) in destinations.items():
        await simulate(bot, update("/start " + payload, tid=tid))
        assert urls(gateway.bot)[-1] == ORIGIN + "/#" + payload.replace("_", "/")
        response = await client.get("/api/v3" + path, headers=headers)
        assert response.status == 200, path
        await response.read()
    await store.call(lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", employee))
    for payload, (path, denied) in destinations.items():
        for code in (payload, payload.partition("_")[0] + "_999999"):
            await simulate(bot, update("/start " + code, tid=tid))
            assert urls(gateway.bot)[-1] == ORIGIN + "/#" + code.replace("_", "/")
        response = await client.get("/api/v3" + path, headers=headers)
        assert response.status == denied, path
        assert "Закрытая тема" not in await response.text()
    assert len({message for _, message, _ in gateway.bot.messages}) == 1
    assert "Закрытая тема" not in gateway.bot.messages[0][1]
    assert await store.call(counts) == (0, 0, 0)
