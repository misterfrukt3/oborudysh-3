"""End-to-end adapter tests. Real application, disposable SQLite and fake network boundaries."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiohttp.test_utils import TestClient, TestServer

from app import (
    access,
    auth,
    booking_core,
    bot_queue,
    bot_transport,
    connected,
    directory,
    http,
    reports,
    reports_channel,
    reports_delivery,
    talk,
    telegram,
)
from app.common import MB, Problem
from app.schedule import parse_day
from app.store import Store, create_user

NOW = parse_day("2027-01-19") + 8 * 3600
USER, ADMIN, SENIOR = 752001, 752002, 752003
BOTID = 742001
WORK, HISTORY, MEDIA = -10001001, -10001002, -10001003
ORIGIN = "https://test.invalid"
NAME = "lab_obot"


class Fake:
    id = BOTID

    def __init__(self):
        self.token = uuid4().hex
        self.messages = []
        self.number = 500
        self.get_me = AsyncMock(return_value=NS(id=self.id, username=NAME))
        self.get_webhook_info = AsyncMock(return_value=NS(url=""))
        self.get_updates = AsyncMock(return_value=[])
        self.get_chat = AsyncMock(side_effect=lambda n: NS(id=n, type="channel", username=None))
        self.get_chat_member = AsyncMock(return_value=NS(can_post_messages=True))
        self.answer_callback_query = AsyncMock()
        self.set_chat_menu_button = AsyncMock(return_value=True)
        self.send_message = AsyncMock(side_effect=self.sent)
        self.send_photo = AsyncMock(side_effect=self.sent)
        self.edit_message_text = AsyncMock(side_effect=self.edited)

    def sent(self, chat, text=None, **meta):
        self.number += 1
        self.messages.append((chat, meta.get("caption", text), meta))
        return NS(message_id=self.number, chat=NS(id=chat))

    def edited(self, chat_id, message_id, text, **meta):
        self.messages.append((chat_id, text, {**meta, "edit": message_id}))
        return NS(message_id=message_id, chat=NS(id=chat_id))


def actor(tid):
    return {"id": tid, "first_name": "Тест", "username": f"user{tid}"}


def provision(c, tid, staff):
    telegram.admit(c, actor(tid), None)
    uid = create_user(c.db, actor(tid), c.now)
    c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    directory.save_profile(
        c,
        c.user(uid),
        {"first": "Тест", "last": "Ветров", "org": [MB], "unit": ["Прод"], "level": "Активист"},
        source="manual",
    )
    c.sql("UPDATE grants SET staff=? WHERE user_id=?", staff, uid)
    return uid


def fixture_booking(c, uid):
    n = c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated)
                  VALUES(?,?,?,?,?,?,?,?)""",
        uid,
        "626",
        c.now + 3 * 3600,
        c.now + 6 * 3600,
        "Урок света",
        MB,
        c.now,
        c.now,
    ).lastrowid
    c.signed_in(uid)
    booking_core.record(c, c.one("SELECT * FROM bookings WHERE id=?", n), "Заявка отправлена", {})
    return n


class Lab:
    def __init__(self, path):
        self.now = NOW
        self.bot = Fake()
        self.links = bot_queue.Links(BOTID, WORK, HISTORY, MEDIA, True, True)
        self.store = Store(path, demo=False, clock=lambda: self.now)
        self.store.links = self.links
        self.store.run(connected.bind, self.links)
        self.gateway = telegram.Gateway(
            ORIGIN, self.bot, NAME, True, links=self.links, talk_channel=MEDIA
        )
        self.adapter = telegram.TestBot(self.bot, self.store, self.gateway)
        self.ids = {
            tid: self.store.run(provision, tid, staff)
            for tid, staff in ((USER, "none"), (ADMIN, "admin"), (SENIOR, "senior"))
        }
        self.index = 0

    def scalar(self, sql, *params):
        return self.store.run(lambda c: c.one(sql, *params)[0])

    def run(self, fn, *args):
        return self.store.run(fn, *args)

    def sql(self, sql, *params):
        return self.run(lambda c: c.sql(sql, *params).rowcount)

    def as_user(self, tid, fn, *params):
        def handle(c):
            c.signed_in(self.ids[tid])
            return fn(c, *params)

        return self.run(handle)

    def event(self, text, tid=SENIOR, *, chat="private", key=None, forward=None):
        self.index += 1
        sender = NS(id=tid, is_bot=False, username=f"user{tid}")
        dest = NS(id=tid if chat == "private" else -303, type=chat)
        m = NS(from_user=sender, text=text, chat=dest, forward_origin=forward)
        cb = None
        if key:
            m.from_user = NS(id=BOTID, is_bot=True)
            cb = NS(id=str(self.index), message=m, from_user=sender, data=key)
            m = None
        return NS(update_id=self.index, message=m, callback_query=cb)

    async def accept(self, *args, **kw):
        event = self.event(*args, **kw)
        await self.adapter.accept([event])
        return event

    async def deliver(self):
        return await bot_transport.deliver_one(self.store, self.bot, self.gateway)

    async def all(self):
        for _ in range(50):
            if not await self.deliver():
                return
        raise AssertionError("queue did not drain")


@pytest.fixture
def lab(tmp_path):
    instance = Lab(tmp_path / "telegram-test.sqlite")
    try:
        yield instance
    finally:
        instance.store.close()


def buttons(msg):
    kb = msg[2]["reply_markup"]
    return {b.text: b for row in kb.inline_keyboard for b in row} if kb else {}


@pytest.mark.parametrize(
    "override",
    [
        {"enabled": False},
        {"origin": "http://x.invalid"},
        {"origin": ORIGIN + "/inner"},
        {"origin": "https://test.invalid#info"},
        {"origin": "https://" + "test-stand.trycloudflare.com"},
        {"work": USER},
        {"history": WORK},
        {"port": 8845},
        {"media": 0},
        {"bot_id": False},
        {"bot_token": "forbidden"},
        {"roles": True},
    ],
)
def test_bad_routing_rejected(override):
    with pytest.raises(ValueError):
        connected.parse(
            {
                "enabled": True,
                "bot_id": BOTID,
                "bot_name": NAME,
                "origin": ORIGIN,
                "work": WORK,
                **override,
            }
        )


async def test_no_external_routing_on_invitation_or_demo_database(lab, tmp_path):
    with pytest.raises(Problem):
        lab.run(telegram.activate, BOTID)
    assert lab.gateway.tickets() == {}
    for demo in (True, False):
        other = Store(tmp_path / f"old-{demo}.sqlite", demo=demo)
        try:
            if not demo:
                other.run(telegram.activate, BOTID)
            other.links = lab.links
            with pytest.raises(ValueError):
                other.run(connected.bind, lab.links)
        finally:
            other.close()
    cfg = connected.parse(
        {"enabled": True, "bot_id": BOTID, "bot_name": NAME, "origin": ORIGIN, "work": WORK}
    )
    await connected.preflight(lab.bot, cfg)
    lab.bot.send_message.assert_not_called()
    lab.bot.get_chat.side_effect = lambda n: NS(id=n, type="channel", username="public")
    with pytest.raises(ValueError):
        await connected.preflight(lab.bot, cfg)
    lab.bot.get_webhook_info.return_value = NS(url="https://another.invalid")
    with pytest.raises(ValueError):
        await connected.preflight(lab.bot, cfg)


def test_one_time_operator_requires_exact_verified_id(lab):
    with pytest.raises(ValueError):
        lab.run(connected.first_senior, USER)
    lab.sql("UPDATE grants SET staff='none'")
    with pytest.raises(ValueError):
        lab.run(connected.first_senior, 123)
    lab.run(connected.first_senior, USER)
    assert lab.as_user(USER, access.rights)["senior"]
    lab.sql("UPDATE grants SET staff='none'")
    with pytest.raises(ValueError):
        lab.run(connected.first_senior, SENIOR)


async def test_signed_clean_first_launch_has_no_demo_data_no_role_switch_and_no_cookie_bypass(tmp_path):
    fake = Fake()
    links = bot_queue.Links(BOTID)
    gw = telegram.Gateway(ORIGIN, fake, NAME, True, links=links)
    path = tmp_path / "current.sqlite"
    with pytest.raises(ValueError):
        http.create_app(path, gateway=gw, phone=object())
    app = http.create_app(path, gateway=gw, background=False, clock=lambda: NOW)
    store = app[http.STORE]
    store.run(connected.bind, links)
    assert store.run(lambda c: c.one("SELECT count(*) FROM users")[0]) == 0
    assert store.run(lambda c: c.one("SELECT count(*) FROM models")[0]) == 0
    headers = {"Host": "test.invalid", "Origin": ORIGIN}
    async with TestClient(TestServer(app)) as client:
        page = await client.get("/", headers=headers)
        assert page.status == 200 and 'data-connected="true"' in await page.text()
        for delta, status in ((-301, 401), (0, 200)):
            token = auth.sign_fixture(fake.token, actor(USER), NOW + delta)
            api = await client.post(
                "/api/v3/session", headers=headers, json={"initData": token, "transport": "memory"}
            )
            assert api.status == status
            if status == 401:
                assert store.run(lambda c: c.one("SELECT count(*) FROM test_guests")[0]) == 0
        data = await api.json()
        h = {
            **headers,
            "Authorization": "Bearer " + data["token"],
            "X-CSRF-Token": data["csrf"],
            "Idempotency-Key": uuid4().hex,
        }
        boot = await (await client.get("/api/v3/bootstrap", headers=h)).json()
        assert boot["connected"] and not boot["demo"] and not boot["rights"]["admin"]
        assert boot["config"]["contacts"] == [] and not boot["config"]["fallback"]["username"]
        assert "integrations" not in boot
        for url in ("/local/launch", "/api/v3/test-roles"):
            assert (await client.post(url, headers=h, json={"actor": "senior"})).status == 404
        assert (await client.get("/api/v3/people", headers=h)).status in (403, 404)
        assert not (await (await client.get("/health", headers=h)).json())["test"]


async def test_private_examples_never_mutate_a_real_order_or_leak_after_revocation(lab):
    await lab.accept("/test", USER)
    await lab.accept("/test@another_bot", ADMIN)
    assert not await lab.deliver()
    event = await lab.accept("/test", ADMIN)
    await lab.adapter.accept([event])
    await lab.all()
    assert len(lab.bot.messages) == 1
    kb = buttons(lab.bot.messages[-1])
    assert len(kb) == 11
    key = kb["Личная сводка"].callback_data
    await lab.accept("", USER, key=key)
    assert not await lab.deliver()
    await lab.accept("", ADMIN, key=key)
    await lab.accept("", ADMIN, key=key)
    assert await lab.deliver()
    assert (
        "Пример" in lab.bot.messages[-1][1] and "Общая очередь старших" not in lab.bot.messages[-1][1]
    )
    await lab.accept("/test personal", SENIOR)
    await lab.deliver()
    assert "Общая очередь старших" in lab.bot.messages[-1][1]
    await lab.accept("/test new", ADMIN)
    lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[ADMIN])
    assert not await lab.deliver()
    assert [m[0] for m in lab.bot.messages] == [ADMIN, ADMIN, SENIOR]
    for table in ("bookings", "report_runs", "report_scores", "report_seen", "channel_sim"):
        assert not lab.scalar("SELECT count(*) FROM " + table)


async def test_chatid_and_forward_never_link_rooms_or_forwarded_commands(lab):
    await lab.accept("/chatid", USER)
    await lab.accept("/chatid@" + NAME, USER, chat="group")
    await lab.accept(
        "/membersync", SENIOR, forward=NS(type="channel", chat=NS(id=-606, type="channel"))
    )
    await lab.accept("secret", USER, forward=NS(type="hidden_user"))
    await lab.all()
    assert any("752001" in text for _, text, _ in lab.bot.messages)
    assert any(tid == -303 and "-303" in text for tid, text, _ in lab.bot.messages)
    assert any("-606" in text for _, text, _ in lab.bot.messages)
    assert any("скрыл" in text for _, text, _ in lab.bot.messages)
    assert lab.scalar("SELECT work FROM connected_instance") == WORK
    assert not lab.scalar("SELECT count(*) FROM bot_exchange")
    assert not lab.scalar("SELECT count(*) FROM talk_threads")


async def test_digest_requires_explicit_one_use_current_preview_and_preserves_daily_awards(lab):
    await lab.accept("/digest", SENIOR)
    await lab.all()
    kb = buttons(lab.bot.messages[-1])
    assert len(kb) == 5
    await lab.accept("", SENIOR, key=kb["Сегодня"].callback_data)
    await lab.all()
    msg = lab.bot.messages[-1]
    assert msg[0] == SENIOR and "Предпросмотр" in msg[1]
    key = buttons(msg)["Опубликовать в рабочий канал"].callback_data
    await lab.accept("", ADMIN, key=key)
    await lab.accept("", SENIOR, key=key)
    await lab.accept("", SENIOR, key=key)
    await lab.all()
    assert sum(tid == WORK for tid, _, _ in lab.bot.messages) == 1
    assert not lab.scalar("SELECT count(*) FROM report_daily")
    assert lab.scalar("SELECT count(*) FROM report_parts WHERE state='sent'") == 1
    await lab.accept("/digest 31.12.2026", ADMIN)
    await lab.all()
    assert "31.12.2026" in lab.bot.messages[-1][1]
    assert "Опубликовать в рабочий канал" not in buttons(lab.bot.messages[-1])
    await lab.accept("/digest 31.02.2027", ADMIN)
    await lab.all()
    assert "распознать дату" in lab.bot.messages[-1][1]


async def test_digest_refreshes_after_changes_and_close_cancels(lab):
    await lab.accept("/digest today")
    await lab.all()
    key = buttons(lab.bot.messages[-1])["Опубликовать в рабочий канал"].callback_data
    lab.run(fixture_booking, lab.ids[USER])
    await lab.accept("", key=key)
    await lab.all()
    assert "изменилась" in lab.bot.messages[-1][1]
    await lab.accept("/digest today")
    await lab.all()
    kb = buttons(lab.bot.messages[-1])
    await lab.accept("", key=kb["Закрыть"].callback_data)
    await lab.accept("", key=kb["Опубликовать в рабочий канал"].callback_data)
    await lab.all()
    assert all(tid == SENIOR for tid, _, _ in lab.bot.messages)
    assert not lab.scalar("SELECT count(*) FROM report_parts")


def card_version(c, n, *, photo=False):
    from hashlib import sha256

    from test_bot_images import image

    c.sql("UPDATE bookings SET version=version+1,title='Новый свет' WHERE id=?", n)
    b = c.one("SELECT * FROM bookings WHERE id=?", n)
    details = {"note": "Принят штатив"}
    if photo:
        c.sql(
            "INSERT INTO work_events VALUES(?,?,?,?,?,?)", n, b["version"], "Сдача", c.uid, c.now, "{}"
        )
        picture = image()
        details["photos"] = [
            c.sql(
                "INSERT INTO work_photos(booking_id,owner,purpose,added,fingerprint,picture,attached) VALUES(?,?,?,?,?,?,?)",
                n,
                c.uid,
                "studio",
                c.now,
                sha256(picture).hexdigest(),
                picture,
                b["version"],
            ).lastrowid
        ]
    booking_core.record(c, b, "Приём студии", details)


def booked(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.run(reports_channel.cards)
    return n


def msg(lab, chat, n):
    return lab.scalar("SELECT message FROM bot_cards WHERE chat=? AND booking=?", chat, n)


async def test_two_independent_editable_cards_immutable_history_and_photo(lab):
    n = booked(lab)
    lab.run(reports_channel.cards)
    assert lab.scalar("SELECT count(*) FROM bot_delivery WHERE kind='card'") == 2
    assert not lab.scalar("SELECT count(*) FROM report_cards")
    assert not lab.scalar("SELECT count(*) FROM channel_sim WHERE sent IS NOT NULL")
    await lab.all()
    first = msg(lab, WORK, n), msg(lab, HISTORY, n)
    assert first[0] != first[1]
    assert len(lab.bot.messages) == 3
    for chat, text, data in lab.bot.messages:
        assert "#Студия626_" in text and data["protect_content"]
        assert chat in (WORK, HISTORY) and all(
            t.url.startswith(f"https://t.me/{NAME}?start=")
            for t in buttons((chat, text, data)).values()
        )
    assert sum("#Создание" in text for _, text, _ in lab.bot.messages) == 1
    lab.as_user(ADMIN, lambda c: card_version(c, n, photo=True))
    for _ in range(3):
        lab.run(reports_channel.cards)
        await lab.all()
    assert first == (msg(lab, WORK, n), msg(lab, HISTORY, n))
    assert {m[2]["edit"] for m in lab.bot.messages if "edit" in m[2]} == set(first)
    assert lab.bot.send_photo.await_count == 1 and lab.bot.send_photo.await_args.args[0] == HISTORY
    assert "#Возврат" in lab.bot.send_photo.await_args.kwargs["caption"]
    assert lab.scalar("SELECT count(*) FROM channel_sim WHERE sent IS NULL") == 0
    assert lab.scalar("SELECT count(*) FROM report_cards WHERE version=2") == 1
    assert len(lab.bot.messages) == 7


@pytest.mark.parametrize(
    "reason,replace", [("message to edit not found", True), ("message is not modified", False)]
)
async def test_only_confirmed_missing_produces_another_card(lab, reason, replace):
    n = booked(lab)
    await lab.all()
    prev = msg(lab, WORK, n)
    lab.as_user(ADMIN, card_version, n)
    lab.run(reports_channel.cards)

    def edit(chat_id, **kw):
        if chat_id == WORK:
            raise TelegramBadRequest(method=None, message=reason)
        return lab.bot.edited(chat_id, **kw)

    lab.bot.edit_message_text.side_effect = edit
    await lab.all()
    lab.run(reports_channel.cards)
    await lab.all()
    assert lab.scalar("SELECT version FROM bot_cards WHERE chat=?", WORK) == 2
    assert lab.scalar("SELECT generation FROM bot_cards WHERE chat=?", WORK) == 1 + replace
    assert (prev != msg(lab, WORK, n)) == replace
    assert sum(t == WORK for t, _, _ in lab.bot.messages) == 1 + replace


def resolve(lab, n, action, attempts=1, tid=SENIOR, **kw):
    return lab.as_user(
        tid,
        reports.command,
        "POST",
        ["transport", str(n)],
        {"action": action, "attempts": attempts, **kw},
    )


@pytest.mark.parametrize("delivered", [True, False])
async def test_unknown_card_requires_senior_then_next_version_edits_or_recreates(lab, delivered):
    n = booked(lab)
    accepted = []

    def uncertain(chat, *args, **kw):
        if chat != WORK:
            return lab.bot.sent(chat, *args, **kw)
        if delivered:
            accepted.append(lab.bot.sent(chat, *args, **kw).message_id)
        raise TimeoutError

    lab.bot.send_message.side_effect = uncertain
    await lab.all()
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.as_user(ADMIN, card_version, n)
    other = booked(lab)
    await lab.all()
    assert msg(lab, WORK, other)
    assert lab.scalar("SELECT count(*) FROM bot_cards WHERE chat=? AND booking=?", WORK, n) == 0
    d = lab.as_user(SENIOR, reports.read, ["deliveries"])["transport"][0]
    assert d["needsNumber"] and d["state"] == "check" and d["target"] == "Рабочий канал"
    jid = d["id"]
    for lower in (USER, ADMIN):
        with pytest.raises(Problem):
            resolve(lab, jid, "retry", tid=lower)
    with pytest.raises(Problem):
        resolve(lab, jid, "discard")
    with pytest.raises(Problem):
        resolve(lab, jid, "received", message=msg(lab, WORK, other))
    with pytest.raises(Problem):
        resolve(lab, jid, "received", message=-1)
    if delivered:
        resolve(lab, jid, "received", message=accepted[0])
    else:
        resolve(lab, jid, "retry")
    with pytest.raises(Problem):
        resolve(lab, jid, "retry")
    await lab.all()
    lab.run(reports_channel.cards)
    await lab.all()
    assert lab.scalar("SELECT version FROM bot_cards WHERE chat=? AND booking=?", WORK, n) == 2
    if delivered:
        assert msg(lab, WORK, n) == accepted[0]
    assert sum(t == WORK and not data.get("edit") for t, _, data in lab.bot.messages) == 2


async def test_recheck_private_room_and_staff_on_api_delay(lab):
    n = booked(lab)

    def is_open(room):
        if room == WORK:
            lab.sql("UPDATE bookings SET title='Секрет',version=version+1 WHERE id=?", n)
        return NS(id=room, type="channel", username="unwanted" if room == HISTORY else None)

    lab.bot.get_chat.side_effect = is_open
    await lab.all()
    assert not lab.bot.messages and not lab.scalar("SELECT count(*) FROM bot_cards")
    lab.now += 3
    lab.bot.get_chat.side_effect = lambda n: NS(id=n, type="channel", username=None)
    await lab.all()
    lab.run(reports_channel.cards)
    await lab.all()
    assert sum(t == WORK for t, _, _ in lab.bot.messages) == 1 and "Секрет" in next(
        v for t, v, _ in lab.bot.messages if t == WORK
    )
    assert (
        lab.scalar(
            "SELECT count(*) FROM bot_delivery WHERE status='failed' AND kind='history' AND chat=?",
            HISTORY,
        )
        == 1
    )


async def test_retry_respects_flood_wait_and_records_receipt_only_on_success(lab):
    from app.reports_digest import doc, entry

    body = doc("Тест", NOW, "orders", "Заявки")
    body["items"] = [entry("v", "Камера", "Нужен администратор", events=["receipt-event"])]
    result = lab.as_user(ADMIN, reports_delivery.deliver, "manual", lab.ids[ADMIN], body)
    assert result == {"status": "waiting"}
    lab.bot.send_message.side_effect = TelegramRetryAfter(method=None, message="retry", retry_after=40)
    assert await lab.deliver()
    assert not lab.scalar("SELECT count(*) FROM report_seen")
    lab.now += 39
    lab.bot.send_message.side_effect = lab.bot.sent
    assert not await lab.deliver()
    lab.now += 1
    await lab.all()
    assert lab.scalar("SELECT count(*) FROM report_seen") == 1
    assert lab.scalar("SELECT attempts FROM report_parts") == 2
    assert len(lab.bot.messages) == 1


@pytest.mark.parametrize("received", [True, False])
async def test_unknown_report_no_replay_no_premature_event_ack(lab, received):
    from app.reports_digest import doc, entry

    body = doc("Проверка", NOW, "day", "Сегодня")
    body["items"] = [entry("hello", "", "Сегодня", events=["test-one"])]
    lab.as_user(ADMIN, reports_delivery.deliver, "manual", lab.ids[ADMIN], body)
    lab.bot.send_message.side_effect = TimeoutError
    await lab.all()
    lab.now += 120
    await lab.all()
    assert lab.bot.send_message.await_count == 1
    part = lab.scalar("SELECT id FROM report_parts WHERE state='check'")
    assert not lab.scalar("SELECT count(*) FROM report_seen")
    assert not lab.as_user(SENIOR, reports.read, ["deliveries"])["transport"]
    for tid in (ADMIN, USER):
        with pytest.raises(Problem):
            lab.as_user(
                tid, reports.command, "POST", ["deliveries", str(part)], {"delivered": received}
            )
    lab.as_user(SENIOR, reports.command, "POST", ["deliveries", str(part)], {"delivered": received})
    assert lab.scalar("SELECT count(*) FROM report_seen") == int(received)
    assert lab.scalar("SELECT count(*) FROM bot_delivery WHERE status='sent'") == int(received)


async def test_no_rerouting_jobs_after_stand_reconfiguration(lab):
    from dataclasses import replace

    booked(lab)
    lab.store.links = replace(lab.links, work=-12345)
    assert not await lab.deliver()
    assert not lab.bot.messages
    with pytest.raises(Problem):
        await lab.accept("/test")
    lab.store.links = lab.links
    await lab.all()
    assert len(lab.bot.messages) == 3


def prepare_broadcast(lab, count=2, length=80):
    from base64 import b64encode

    from test_bot_images import image

    photos = []
    for i in range(count):
        raw = "data:image/jpeg;base64," + b64encode(image((14 * i, 160, 20))).decode()
        upload = lab.as_user(
            SENIOR, talk.command, "POST", ["photos"], {"broadcast": True, "image": raw}
        )
        photos.append({"upload": upload["number"]})
    data = {
        "mode": "all",
        "photos": photos,
        "excluded": [lab.ids[ADMIN], lab.ids[SENIOR]],
        "text": "А" * length,
    }
    result = lab.as_user(SENIOR, talk.command, "POST", ["broadcasts"], data)
    n = result["number"]
    assert (
        lab.as_user(SENIOR, talk.read, ["broadcasts", str(n)])["delivered"] == 0
        and not lab.bot.messages
    )
    lab.as_user(
        SENIOR,
        talk.command,
        "POST",
        ["broadcasts", str(n)],
        {"version": result["version"], "action": "send", "confirm": True},
    )
    return n


def album(lab):
    def send(chat, media, protect_content):
        assert protect_content
        return [lab.bot.sent(chat, pic.caption, protect_content=protect_content) for pic in media]

    lab.bot.send_media_group = AsyncMock(side_effect=send)


@pytest.mark.parametrize(("photos", "length"), [(0, 100), (1, 1024), (2, 33), (3, 1025), (5, 1600)])
async def test_broadcast_real_media_explicit_recipient_and_one_receipt_per_step(lab, photos, length):
    album(lab)
    n = prepare_broadcast(lab, photos, length)
    split = photos and length > 1024
    if split:
        assert await lab.deliver()
        assert not lab.scalar("SELECT count(*) FROM talk_recipients WHERE delivered IS NOT NULL")
        assert lab.bot.messages[0][1] == "А" * length
    await lab.all()
    assert {tid for tid, _, _ in lab.bot.messages} == {USER}
    assert [v for _, v, _ in lab.bot.messages if v] == ["А" * length]
    assert len(lab.bot.messages) == max(1, photos) + int(split)
    assert all(meta["protect_content"] for _, _, meta in lab.bot.messages)
    assert lab.bot.send_media_group.await_count == int(photos > 1)
    assert lab.bot.send_photo.await_count == int(photos == 1)
    status = lab.as_user(SENIOR, talk.read, ["broadcasts", str(n)])
    assert status["delivered"] == 1 and not status["failed"] and not status["pending"]
    with pytest.raises(Problem):
        lab.as_user(
            SENIOR,
            talk.command,
            "POST",
            ["broadcasts", str(n)],
            {"action": "retry", "confirm": True, "version": status["version"]},
        )
    if photos:
        with pytest.raises(Problem):
            lab.as_user(USER, talk.read, ["photos", str(status["photos"][0]["upload"])])


@pytest.mark.parametrize("error", ["partial", "denied", "lost", "revoked"])
async def test_album_retry_never_sends_long_caption_twice(lab, error):
    album(lab)
    n = prepare_broadcast(lab, length=1030)
    await lab.deliver()
    if error == "partial":
        lab.bot.send_media_group.side_effect = lambda *a, **kw: [NS(message_id=55, chat=NS(id=USER))]
    if error == "denied":
        lab.bot.send_media_group.side_effect = TelegramForbiddenError(method=None, message="blocked")
    if error == "lost":
        lab.bot.send_media_group.side_effect = TimeoutError()
    if error == "revoked":
        lab.sql("DELETE FROM consents WHERE user_id=?", lab.ids[USER])
    await lab.all()
    state = lab.as_user(SENIOR, talk.read, ["broadcasts", str(n)])
    assert not state["delivered"] and not state["pending"]
    if error == "revoked":
        assert state["skipped"] == 1 and not state["retryable"]
        lab.bot.send_media_group.assert_not_awaited()
        return
    album(lab)
    if error == "denied":
        assert state["retryable"] == state["failed"] == 1
        lab.as_user(
            SENIOR,
            talk.command,
            "POST",
            ["broadcasts", str(n)],
            {"action": "retry", "confirm": True, "version": state["version"]},
        )
    else:
        assert state["check"] == 1 and not state["retryable"]
        with pytest.raises(Problem):
            lab.as_user(
                SENIOR,
                talk.command,
                "POST",
                ["broadcasts", str(n)],
                {"action": "retry", "confirm": True, "version": state["version"]},
            )
        jid = lab.scalar("SELECT id FROM bot_delivery WHERE status='check'")
        resolve(lab, jid, "received" if error == "lost" else "retry")
    await lab.all()
    assert lab.as_user(SENIOR, talk.read, ["broadcasts", str(n)])["delivered"] == 1
    assert lab.bot.send_message.await_count == 1 and lab.bot.send_media_group.await_count == int(
        error != "lost"
    )


async def test_worker_crash_after_claim_preserves_check_and_can_be_closed(lab):
    await lab.accept("/test", ADMIN)
    claim = lab.run(bot_transport.claim, BOTID)
    assert claim
    lab.now += 91
    await lab.all()
    item = lab.as_user(SENIOR, reports.read, ["deliveries"])["transport"][0]
    assert item["state"] == "check" and not item["retry"] and not item["needsNumber"]
    assert not lab.bot.messages
    with pytest.raises(Problem):
        resolve(lab, item["id"], "retry")
    resolve(lab, item["id"], "discard")
    assert not lab.as_user(SENIOR, reports.read, ["deliveries"])["transport"]
    lab.run(bot_transport.finish, *claim, "sent", 757)
    assert lab.scalar("SELECT status FROM bot_delivery WHERE id=?", item["id"]) == "skipped"


async def test_pending_staff_action_blocked_on_maintenance_then_revoked(lab):
    await lab.accept("/test", ADMIN)
    lab.sql("INSERT OR REPLACE INTO maintenance(id,message,until_at) VALUES(1,'Пауза',?)", lab.now + 10)
    assert not await lab.deliver()
    assert lab.scalar("SELECT status FROM bot_delivery WHERE kind='reply'") == "waiting"
    lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[ADMIN])
    lab.now += 20
    await lab.all()
    assert (
        not lab.bot.messages
        and lab.scalar("SELECT status FROM bot_delivery WHERE kind='reply'") == "skipped"
    )
