"""Offline checks for 09.13. No Bot, HTTP client, polling or real destination."""

import asyncio
import shutil
from types import SimpleNamespace as Obj

import pytest
from aiogram.methods import UnbanChatMember
from test_talk_media import FakeBot, picture

from app import (
    bot_queue,
    bot_transport,
    channel_cleanup,
    channel_routes,
    connected,
    people,
    store,
    talk,
    talk_channel,
    talk_delivery,
    talk_media,
)
from app.common import Problem, packed
from app.store import Store, create_user

BOT, PERSON, LEAD = 51, 11, 12
WORK, HISTORY, MEDIA, OTHER = -11, -12, -13, -14


DEFAULT = bot_queue.Links(BOT, WORK)


class Fake:
    id = BOT
    can_remove = True
    bot_status = "administrator"
    kind = "channel"
    username = None
    aliases = None
    wrong_user = False
    mode = "normal"
    before = during = None

    def __init__(self):
        self.status = {}
        self.reads = []
        self.calls = []

    async def get_chat(self, *, chat_id):
        self.reads.append(chat_id)
        if self.mode == "offline" or self.mode == "lost" and self.calls:
            raise OSError("private-error")
        return Obj(id=chat_id, type=self.kind, username=self.username, active_usernames=self.aliases)

    async def get_chat_member(self, *, chat_id, user_id):
        if user_id == self.id:
            return Obj(
                user=Obj(id=self.id, is_bot=True),
                status=self.bot_status,
                can_restrict_members=self.can_remove,
            )
        if self.before:
            await self.before()
        return Obj(
            user=Obj(id=LEAD if self.wrong_user else user_id, is_bot=False),
            status=self.status.get(chat_id, "member"),
        )

    async def unban_chat_member(self, *, chat_id, user_id, only_if_banned):
        self.calls.append((chat_id, user_id, only_if_banned))
        # Also validate the method against the installed library, entirely offline.
        UnbanChatMember(chat_id=chat_id, user_id=user_id, only_if_banned=only_if_banned)
        if self.during:
            await self.during()
        if self.mode not in ("unchanged", "refused", "interrupted"):
            self.status[chat_id] = "left"
        if self.mode in ("interrupted", "interrupted-after"):
            raise asyncio.CancelledError
        if self.mode in ("refused", "timeout"):
            raise TimeoutError("private-error")
        return True


def seed(c):
    ids = []
    for member, role in [(LEAD, "senior"), (PERSON, "admin")]:
        uid = create_user(c.db, {"id": member, "first_name": "Тест"}, c.now)
        ids.append(uid)
        c.sql("INSERT INTO test_guests VALUES(?,?,'manual')", member, c.now)
        c.sql(
            """UPDATE users SET profile=?,verified=?,source='manual',step='member'
                 WHERE id=?""",
            packed({"first": "Тест", "org": ["СО"], "level": "СО/ССФ"}),
            c.now,
            uid,
        )
        c.sql("UPDATE grants SET staff=? WHERE user_id=?", role, uid)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    return ids


class Lab:
    now = 1_900_000_000

    def __init__(self, path, links, *, demo=False):
        self.store = Store(path, demo=demo, clock=lambda: self.now)
        self.bot = Fake()
        self.g = Obj(live=True, bot=self.bot, links=links)
        self.store.links = links
        if links and not demo:
            self.store.run(connected.bind, links)
        self.lead, self.uid = self.store.run(seed)

    def restart(self):
        self.store.close()
        self.store = Store(self.store.path, demo=False, clock=lambda: self.now)
        self.store.links = self.g.links

    def rows(self, sql, *params):
        return self.store.run(lambda c: [tuple(r) for r in c.all(sql, *params)])

    def manage(self, role="none", *, action="rights", **kwargs):
        def change(c):
            c.signed_in(self.lead)
            body = {"action": action, "version": c.user(self.uid)["version"], **kwargs}
            if action == "rights":
                body.update(staff=role, head=False)
            if action != "channel_check":
                body["reason"] = "Проверка"
            return people.manage(c, self.uid, body)

        return self.store.run(change)

    def notices(self):
        return self.rows("""SELECT recipient,staff_only FROM outbox
                            WHERE event_key LIKE 'channel-check:%' AND discarded IS NULL""")

    def open(self):
        return self.rows("SELECT id FROM staff_channel_checks WHERE done IS NULL")

    async def tick(self):
        return await channel_cleanup.run_once(self.store, self.g)

    async def drain(self):
        for _ in range(12):
            if not await self.tick():
                return
        pytest.fail("Unexpected retries")


@pytest.fixture
def make_lab(tmp_path):
    labs = []

    def create(links=DEFAULT, *, demo=False):
        lab = Lab(tmp_path / str(len(labs)) / "telegram-test.sqlite", links, demo=demo)
        labs.append(lab)
        return lab

    yield create
    for lab in labs:
        lab.store.close()


def queued(c):
    number = c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated)
                  VALUES((SELECT id FROM users WHERE telegram_id=?),'626',?,?,'Тест','СО',?,?)""",
        PERSON,
        c.now + 120,
        c.now + 300,
        c.now,
        c.now,
    ).lastrowid
    c.sql(
        """INSERT INTO booking_events(booking_id,version,at,event,detail)
          VALUES(?,1,?,'Создание','{}')""",
        number,
        c.now,
    )
    c.sql(
        """INSERT INTO channel_sim(event_key,target,created,body) VALUES('sample','history',?,?)""",
        c.now,
        packed({"number": number, "tags": "Тест", "event": "Создание"}),
    )
    return bot_queue.enqueue(c, "sample", "history", HISTORY, {"key": "sample"}, gate="channel")


@pytest.mark.parametrize("action", ["rights", "archive"])
async def test_verified_removal_preserves_booking_and_resumes_queue(make_lab, action):
    lab = make_lab(bot_queue.Links(BOT, WORK, HISTORY, MEDIA))
    delivery = lab.store.run(queued)

    def personal():
        return (
            lab.rows("SELECT * FROM bookings"),
            lab.rows("SELECT * FROM booking_events"),
            lab.rows("SELECT profile FROM users WHERE id=?", lab.uid),
        )

    original = personal()
    lab.bot.status = {HISTORY: "left", MEDIA: "kicked"}
    lab.manage(action=action)
    assert lab.open() and lab.store.run(bot_transport.claim, BOT) is None
    with pytest.raises(Problem):
        lab.store.run(channel_cleanup.before_rebind)
    await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert sorted(lab.bot.reads) == sorted([WORK, WORK, HISTORY, MEDIA])
    assert not lab.open() and not lab.notices()
    assert lab.rows("SELECT state,result FROM staff_channel_cleanup") == [("clear", "absent")] * 3
    assert lab.rows("SELECT reviewer,superseded FROM staff_channel_checks") == [(None, 0)]
    lab.store.run(channel_cleanup.before_rebind)
    assert lab.store.run(bot_transport.claim, BOT)[0]["id"] == delivery
    assert personal() == original
    assert not lab.rows("PRAGMA foreign_key_check")


@pytest.mark.parametrize(
    ("field", "value", "result"),
    [
        ("bot_status", "member", "permissions"),
        ("can_remove", False, "permissions"),
        ("kind", "supergroup", "channel"),
        ("username", "public", "channel"),
        ("aliases", ["public"], "channel"),
        ("wrong_user", True, "identity"),
        ("status", {WORK: "creator"}, "protected"),
        ("status", {WORK: "administrator"}, "protected"),
        ("mode", "offline", "unavailable"),
        ("mode", "lost", "unavailable"),
        ("mode", "unchanged", "member"),
        ("mode", "refused", "member"),
    ],
)
async def test_manual_review_only_once(make_lab, field, value, result):
    lab = make_lab()
    setattr(lab.bot, field, value)
    lab.manage()
    await lab.drain()
    assert lab.bot.calls == (
        [(WORK, PERSON, False)] if value in ("lost", "unchanged", "refused") else []
    )
    assert lab.rows("SELECT state,result FROM staff_channel_cleanup") == [("manual", result)]
    assert lab.notices() == [(lab.lead, 1)]
    assert "private-error" not in repr(
        lab.rows("SELECT message FROM outbox") + lab.rows("SELECT detail FROM audit")
    )
    check = lab.open()[0][0]
    lab.manage(action="channel_check", check=check)
    assert not lab.open() and not lab.notices()
    with pytest.raises(Problem):
        lab.manage(action="channel_check", check=check)
    assert lab.rows("SELECT reviewer FROM staff_channel_checks") == [(lab.lead,)]
    assert not await lab.tick()


async def test_actual_absence_wins_over_timeout(make_lab):
    lab = make_lab()
    lab.bot.mode = "timeout"
    lab.manage()
    await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert lab.bot.reads == [WORK, WORK]
    assert not lab.open() and not lab.notices()


def working_set():
    channels = ((OTHER, "Запасной"), (WORK, "Основной"))
    return bot_queue.Links(BOT, WORK, HISTORY, MEDIA, work_channels=channels)


async def test_all_allowed_channels_once_and_resume_only_after_last_review(make_lab):
    lab = make_lab(working_set())
    delivery = lab.store.run(queued)
    lab.bot.status = {OTHER: "creator", HISTORY: "administrator"}
    lab.manage()
    assert await lab.tick()
    assert lab.store.run(bot_transport.claim, BOT) is None
    await lab.drain()
    assert sorted(lab.bot.calls) == sorted([(WORK, PERSON, False), (MEDIA, PERSON, False)])
    assert sorted(lab.bot.reads) == sorted([WORK, WORK, HISTORY, MEDIA, MEDIA, OTHER])
    assert lab.notices() == [(lab.lead, 1)]
    assert lab.store.run(bot_transport.claim, BOT) is None
    lab.manage(action="channel_check", check=lab.open()[0][0])
    assert lab.store.run(bot_transport.claim, BOT)[0]["id"] == delivery


def test_destinations_include_selected_even_if_not_in_list_and_deduplicate():
    links = Obj(
        work=WORK,
        history=HISTORY,
        media=MEDIA,
        work_channels=((OTHER, "А"), (OTHER, "Б"), (MEDIA, "В")),
    )
    assert sorted(channel_cleanup._channels(links).values()) == sorted([OTHER, WORK, HISTORY, MEDIA])


@pytest.mark.parametrize("when", ["pending", "inspecting", "manual"])
async def test_regrant_then_fresh_withdrawal(make_lab, when):
    lab = make_lab()
    lab.manage()
    old = lab.open()[0][0]

    async def restore():
        lab.bot.before = None
        lab.manage("admin")

    if when == "inspecting":
        lab.bot.before = restore
    else:
        if when == "manual":
            lab.bot.can_remove = False
            await lab.drain()
            assert lab.notices()
            lab.bot.can_remove = True
        await restore()
    await lab.drain()
    assert not lab.bot.calls and not lab.open() and not lab.notices()
    assert lab.rows("SELECT superseded FROM staff_channel_checks") == [(1,)]
    lab.manage()
    assert lab.open()[0][0] > old
    with pytest.raises(Problem):
        lab.manage(action="channel_check", check=old)
    await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert not lab.open()


async def test_downgrade_and_temporary_restriction_do_not_remove(make_lab):
    lab = make_lab()
    lab.manage("senior")
    lab.manage("admin")
    assert not lab.open()
    lab.manage(action="restrict", scopes=["account"])
    assert lab.open() and lab.notices()
    rid = lab.rows("SELECT id FROM restrictions")[0][0]
    lab.manage(action="lift", restriction=rid)
    await lab.drain()
    assert not lab.bot.reads and not lab.open() and not lab.notices()


def card_check(lab):
    def read(c):
        c.signed_in(lab.lead)
        view = people.detail(c, lab.uid)["impact"]
        return view["check"], view["checkState"]

    return lab.store.run(read)


def reject_early_review(lab, check):
    assert card_check(lab) == (check, "automatic")
    with pytest.raises(Problem) as e:
        lab.manage(action="channel_check", check=check)
    assert e.value.status == 409
    assert lab.open() == [(check,)]
    assert lab.rows("SELECT reviewer FROM staff_channel_checks WHERE id=?", check) == [(None,)]


async def test_confirmation_cannot_bypass_pending_inspection_or_unlock_queue(make_lab):
    lab = make_lab(bot_queue.Links(BOT, WORK, HISTORY, MEDIA))
    assert card_check(lab) == (None, None)
    delivery = lab.store.run(queued)
    lab.manage()
    check = lab.open()[0][0]
    reject_early_review(lab, check)
    assert not lab.bot.reads and lab.store.run(bot_transport.claim, BOT) is None
    blocked = []

    async def reviewed():
        lab.bot.before = None
        reject_early_review(lab, check)
        blocked.append(True)

    lab.bot.before = reviewed
    await lab.drain()
    assert blocked == [True]
    assert sorted(lab.bot.calls) == sorted((n, PERSON, False) for n in (WORK, HISTORY, MEDIA))
    assert card_check(lab) == (None, None)
    assert lab.store.run(bot_transport.claim, BOT)[0]["id"] == delivery


async def test_partial_failure_waits_for_last_channel_before_manual_review(make_lab):
    lab = make_lab(working_set())
    lab.manage()
    check = lab.open()[0][0]
    lab.bot.mode = "offline"
    assert await lab.tick()
    assert (
        sorted(lab.rows("SELECT state FROM staff_channel_cleanup"))
        == [("manual",)] + [("pending",)] * 3
    )
    assert not lab.notices()
    reject_early_review(lab, check)
    lab.bot.mode = "normal"
    await lab.drain()
    assert len(lab.bot.calls) == 3 and lab.notices() == [(lab.lead, 1)]
    assert card_check(lab) == (check, "manual")
    lab.manage(action="channel_check", check=check)
    assert card_check(lab) == (None, None)


async def test_stalled_verification_enters_manual_review_after_timeout(make_lab, monkeypatch):
    lab = make_lab()
    lab.manage()
    check = lab.open()[0][0]
    original = lab.bot.get_chat

    async def slow(**kwargs):
        if lab.bot.calls:
            await asyncio.Event().wait()
        return await original(**kwargs)

    monkeypatch.setattr(lab.bot, "get_chat", slow)
    monkeypatch.setattr(channel_cleanup, "TIMEOUT", 0.1)
    async with asyncio.timeout(3):
        await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert card_check(lab) == (check, "manual") and lab.notices()
    lab.manage(action="channel_check", check=check)
    assert not lab.open() and not await lab.tick()


async def test_legacy_manual_task_in_demo_has_no_automatic_stage(make_lab):
    lab = make_lab(None, demo=True)
    lab.manage()
    check = lab.open()[0][0]
    assert card_check(lab) == (check, "manual")
    lab.manage(action="channel_check", check=check)
    assert card_check(lab) == (None, None) and not await lab.tick()


async def test_changes_during_mutation_are_serialized(make_lab):
    lab = make_lab()
    lab.manage()
    blocked = []

    async def attempt():
        for args in ({"role": "admin"}, {"action": "channel_check", "check": lab.open()[0][0]}):
            with pytest.raises(Problem) as e:
                lab.manage(**args)
            blocked.append(e.value.status)

    lab.bot.during = attempt
    await lab.drain()
    assert blocked == [409, 409]
    assert not lab.open()
    lab.manage("admin")
    assert lab.rows("SELECT staff FROM grants WHERE user_id=?", lab.uid) == [("admin",)]


@pytest.mark.parametrize("after", [False, True])
async def test_restart_after_unknown_outcome_inspects_without_retry(make_lab, after):
    lab = make_lab()
    lab.manage()
    lab.bot.mode = "interrupted-after" if after else "interrupted"
    with pytest.raises(asyncio.CancelledError):
        await lab.tick()
    assert lab.rows("SELECT state FROM staff_channel_cleanup") == [("removing",)]
    lab.restart()
    lab.now += channel_cleanup.GRACE - 1
    assert not await lab.tick() and lab.open()
    lab.now += 1
    # The grace period permits reinspection, not blind closure by a senior.
    reject_early_review(lab, lab.open()[0][0])
    lab.bot.mode = "normal"
    await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert lab.bot.reads == [WORK, WORK]
    assert bool(lab.open()) == bool(lab.notices()) == (not after)


async def test_parallel_inspections_have_only_one_claim(make_lab):
    lab = make_lab()
    lab.manage()
    rendezvous = asyncio.Barrier(2)

    async def meet():
        await rendezvous.wait()
        lab.bot.before = None

    lab.bot.before = meet
    async with asyncio.timeout(4):
        await asyncio.gather(lab.tick(), lab.tick())
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert not lab.open() and not lab.notices()


@pytest.mark.parametrize(
    "mode", ["demo", "unbound", "owner", "binding", "guest", "bot", "live", "links"]
)
async def test_only_connected_instance_can_call_adapter(make_lab, mode):
    lab = make_lab(None if mode == "unbound" else bot_queue.Links(BOT, WORK), demo=mode == "demo")
    if mode == "unbound":
        lab.rows("INSERT INTO test_owner VALUES(1,?)", BOT)
    if mode == "guest":
        lab.rows("DELETE FROM test_guests WHERE telegram_id=?", PERSON)
    lab.manage()
    if mode == "owner":
        lab.rows("UPDATE test_owner SET bot_id=bot_id+1")
    if mode == "binding":
        lab.rows("DELETE FROM connected_instance")
    if mode == "bot":
        lab.bot.id += 1
    if mode == "live":
        lab.g.live = False
    if mode == "links":
        lab.g.links = bot_queue.Links(BOT, OTHER)
    await lab.drain()
    assert not lab.bot.reads and not lab.bot.calls and lab.open()
    if mode in ("demo", "unbound", "guest"):
        assert not lab.rows("SELECT * FROM staff_channel_cleanup") and lab.notices()


@pytest.mark.parametrize("change", ["member", "channels", "staff"])
async def test_snapshot_invalidated_by_change_before_mutation(make_lab, change):
    lab = make_lab()
    lab.manage()

    async def drift():
        if change == "member":
            lab.rows("UPDATE users SET telegram_id=? WHERE id=?", PERSON + 5, lab.uid)
        if change == "channels":
            lab.rows("UPDATE connected_instance SET work=?", OTHER)
            lab.store.links = lab.g.links = bot_queue.Links(BOT, OTHER)
        if change == "staff":
            lab.rows("UPDATE grants SET staff='admin' WHERE user_id=?", lab.uid)

    lab.bot.before = drift
    await lab.tick()
    # A changed gateway stops the old iteration. The next one reads the new binding.
    await lab.drain()
    assert not lab.bot.calls and lab.open() and lab.notices()
    assert lab.bot.reads == [WORK]


async def test_no_channels_no_external_check(make_lab):
    lab = make_lab(bot_queue.Links(BOT))
    lab.manage()
    assert not await lab.tick()
    assert not lab.bot.reads and not lab.open() and not lab.notices()


async def test_v26_manual_check_stays_manual_across_upgrade(tmp_path, monkeypatch):
    folder = tmp_path / "old" / "app" / "migrations"
    folder.mkdir(parents=True)
    for script in (store.ROOT / "app" / "migrations").glob("[0-9]*.sql"):
        if int(script.name[:3]) <= 26:
            shutil.copyfile(script, folder / script.name)
    path = tmp_path / "upgrade.sqlite"

    def old_task(c):
        assert c.one("PRAGMA user_version")[0] == 26
        lead, uid = seed(c)
        c.sql("INSERT INTO test_owner VALUES(1,?)", BOT)
        c.sql("INSERT INTO connected_instance VALUES(1,?,?,NULL,NULL,?)", BOT, WORK, c.now)
        c.sql("UPDATE grants SET staff='none' WHERE user_id=?", uid)
        c.sql(
            "INSERT INTO staff_channel_checks(user_id,created,actor,generation) VALUES(?,?,?,1)",
            uid,
            c.now,
            lead,
        )
        return lead, uid

    with monkeypatch.context() as m:
        m.setattr(store, "ROOT", tmp_path / "old")
        previous = Store(path, demo=False)
        try:
            lead, uid = previous.run(old_task)
        finally:
            previous.close()
    current = Store(path, demo=False)
    current.links = DEFAULT
    gateway = Obj(links=DEFAULT, bot=Fake(), live=True)
    try:
        assert not await channel_cleanup.run_once(current, gateway)
        assert not gateway.bot.reads

        def confirm(c):
            assert c.one("PRAGMA user_version")[0] >= 27
            assert not c.all("SELECT * FROM staff_channel_cleanup")
            check = c.one("SELECT id FROM staff_channel_checks WHERE done IS NULL")[0]
            c.signed_in(lead)
            return people.manage(c, uid, {"action": "channel_check", "version": 1, "check": check})

        assert current.run(confirm) == {"done": True}
    finally:
        current.close()


async def test_background_loop_stops_if_gateway_stops_during_claim(make_lab):
    lab = make_lab()
    lab.manage()

    async def stop():
        lab.g.live = False

    lab.bot.during = stop
    async with asyncio.timeout(4):
        await channel_cleanup.run(lab.store, lab.g)
    assert lab.bot.reads == [WORK] and lab.open()
    lab.now += channel_cleanup.GRACE
    lab.g.live = True
    await lab.drain()
    assert lab.bot.calls == [(WORK, PERSON, False)]
    assert not lab.open()


async def test_withdrawal_is_atomic_and_requires_senior(make_lab):
    lab = make_lab()

    def apply(c, senior):
        c.signed_in(lab.lead if senior else lab.uid)
        people.manage(
            c,
            lab.uid,
            {"action": "rights", "staff": "none", "head": False, "reason": "Тест", "version": 1},
        )
        raise RuntimeError("Rollback")

    with pytest.raises(Problem) as e:
        lab.store.run(apply, False)
    assert e.value.status == 403
    with pytest.raises(RuntimeError, match="Rollback"):
        lab.store.run(apply, True)
    assert not await lab.tick()
    assert not lab.open() and not lab.bot.reads and not lab.rows("SELECT * FROM staff_channel_cleanup")
    assert lab.rows("SELECT staff FROM grants WHERE user_id=?", lab.uid) == [("admin",)]


async def test_worker_waking_after_grace_cannot_remove_reappointed_admin(make_lab, monkeypatch):
    lab = make_lab()
    lab.manage()
    call = lab.store.call

    async def delayed(func, *args):
        result = await call(func, *args)
        if func is channel_cleanup._start:
            lab.now += channel_cleanup.GRACE
            lab.manage("admin")
        return result

    monkeypatch.setattr(lab.store, "call", delayed)
    await lab.drain()
    assert not lab.bot.calls and not lab.open()
    assert lab.rows("SELECT superseded FROM staff_channel_checks") == [(1,)]


async def test_urgent_release_before_adapter_keeps_previous_issuer(make_lab):
    lab = make_lab()

    def issue(c):
        number = c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated,
                   status,issue_at,opener,receiver,curator)
               VALUES(?,'equipment',?,?,'Тест','СО',?,?,'issued',?,?,?,?)""",
            lab.lead,
            c.now - 20,
            c.now + 86400,
            c.now - 50,
            c.now - 10,
            c.now - 10,
            lab.uid,
            lab.uid,
            lab.uid,
        ).lastrowid
        c.sql(
            """INSERT INTO booking_events(booking_id,version,actor,at,event,detail)
               VALUES(?,1,?,?,'Выдача','{}')""",
            number,
            lab.uid,
            c.now - 10,
        )
        c.notify("queued-staff", lab.uid, "Задача", staff="admin")
        return number

    number = lab.store.run(issue)
    lab.manage(plan={"urgent": True})
    assert lab.rows("SELECT opener,receiver,curator,status FROM bookings WHERE id=?", number) == [
        (lab.uid, None, None, "issued")
    ]
    assert lab.rows("SELECT discarded IS NOT NULL FROM outbox WHERE event_key='queued-staff'") == [(1,)]
    assert not lab.bot.reads and lab.open()
    lab.bot.mode = "offline"
    await lab.drain()
    assert lab.open() and lab.notices()
    assert lab.rows(
        "SELECT actor FROM booking_events WHERE booking_id=? AND event='Выдача'", number
    ) == [(lab.uid,)]
    assert lab.rows("SELECT staff FROM grants WHERE user_id=?", lab.uid) == [("none",)]


def queue_attachment(lab):
    def stage(c):
        talk_channel.configure(c, MEDIA)
        c.signed_in(lab.uid)
        upload = talk_media.upload_bot(c, picture())
        talk.bot(
            c,
            {
                "action": "ask",
                "data": {"topic": "other", "confirm": True, "photos": [{"upload": upload}]},
            },
        )
        c.sql("UPDATE talk_photos SET attempts=2,next_attempt=?", c.now - 7)
        return c.one("SELECT picture FROM talk_media")[0]

    return lab.store.run(stage)


def attachment_state(lab):
    return lab.rows("""SELECT a.state,a.started,a.picture,p.attempts,p.next_attempt,p.delivered
                       FROM talk_media a JOIN talk_photos p ON p.id=a.photo""")


@pytest.mark.parametrize("when", ["early", "preparing", "route"])
async def test_paused_attachment_resumes_once_with_original_contents(make_lab, monkeypatch, when):
    lab = make_lab(working_set())
    bot = FakeBot()
    original = queue_attachment(lab)
    pending = attachment_state(lab)
    assert pending == [("ready", None, original, 2, lab.now - 7, None)]
    get_chat = bot.get_chat
    reads = []

    async def inspect(channel):
        reads.append(channel)
        if when == "preparing":
            lab.manage()
        elif when == "route":
            lab.store.run(talk_channel.configure, OTHER)
        return await get_chat(channel)

    monkeypatch.setattr(bot, "get_chat", inspect)
    if when == "early":
        lab.manage()
    assert await talk_channel.deliver_one(lab.store, bot, MEDIA) is (when != "early")
    assert not await talk_channel.deliver_one(lab.store, bot, MEDIA)
    assert reads == ([] if when == "early" else [MEDIA])
    assert not bot.payloads and attachment_state(lab) == pending
    monkeypatch.setattr(bot, "get_chat", get_chat)
    lab.restart()
    if when == "route":
        lab.store.run(talk_channel.configure, MEDIA)
    else:
        if when == "preparing":
            lab.bot.can_remove = False
        await lab.drain()
        if when == "preparing":
            assert lab.open() and lab.notices()
            assert not await talk_channel.deliver_one(lab.store, bot, MEDIA)
            assert attachment_state(lab) == pending
            lab.manage(action="channel_check", check=lab.open()[0][0])
        assert not lab.open()
    sent = await asyncio.gather(*(talk_channel.deliver_one(lab.store, bot, MEDIA) for _ in range(2)))
    assert sent.count(True) == 1
    assert len(bot.payloads) == 1 and original not in bot.payloads[0]
    assert attachment_state(lab) == [("stored", None, None, 3, lab.now - 7, lab.now)]

    def read(c):
        c.signed_in(lab.uid)
        return talk_delivery.photo(c, c.one("SELECT photo FROM talk_media")[0])

    remote = lab.store.run(read)
    assert talk_channel._unpack(remote, bot.payloads[0]) == talk_media.data_uri(original)
    assert not await talk_channel.deliver_one(lab.store, bot, MEDIA)


@pytest.mark.parametrize("timeout", [False, True])
async def test_attachment_already_submitted_is_never_replayed_on_resume(make_lab, monkeypatch, timeout):
    lab = make_lab(working_set())
    original = queue_attachment(lab)
    bot = FakeBot()
    if timeout:
        bot.fail = "timeout"
    send = bot.send_document

    async def in_flight(**kwargs):
        lab.manage()
        return await send(**kwargs)

    monkeypatch.setattr(bot, "send_document", in_flight)
    assert await talk_channel.deliver_one(lab.store, bot, MEDIA)
    assert lab.open() and len(bot.payloads) == 1
    await lab.drain()
    lab.now += 3600
    assert not await talk_channel.deliver_one(lab.store, bot, MEDIA)
    assert len(bot.payloads) == 1
    if timeout:
        assert lab.rows("SELECT state,picture FROM talk_media") == [("review", original)]
    else:
        assert lab.rows("SELECT state,picture FROM talk_media") == [("stored", None)]


async def test_revoked_staff_answer_is_held_even_if_cleanup_already_finished(make_lab, monkeypatch):
    lab = make_lab(working_set())
    bot = FakeBot()

    def stage(c):
        talk_channel.configure(c, MEDIA)
        c.signed_in(lab.lead)
        thread = talk.bot(
            c, {"action": "ask", "data": {"topic": "other", "confirm": True, "text": "Вопрос"}}
        )["number"]
        c.signed_in(lab.uid)
        upload = talk_media.upload_bot(c, picture(), number=thread)
        talk.command(
            c, "POST", [str(thread)], {"action": "send", "version": 1, "photos": [{"upload": upload}]}
        )
        return c.one("SELECT picture FROM talk_media")[0]

    original = lab.store.run(stage)
    get_chat = bot.get_chat

    async def inspect(channel):
        lab.manage()
        await lab.drain()
        return await get_chat(channel)

    monkeypatch.setattr(bot, "get_chat", inspect)
    assert await talk_channel.deliver_one(lab.store, bot, MEDIA)
    assert not lab.open() and not bot.payloads
    assert attachment_state(lab) == [("ready", None, original, 0, lab.now + 300, None)]
    assert not await talk_channel.deliver_one(lab.store, bot, MEDIA)


async def test_actual_selected_work_channel_and_original_are_both_checked(make_lab):
    lab = make_lab(working_set())
    lab.rows(
        "INSERT INTO report_settings VALUES('work-route',1,?,?)",
        lab.now,
        packed({"work": OTHER, "after": 0}),
    )
    assert lab.store.run(lambda c: c.work_channel) == OTHER
    lab.manage()

    def switch_back(c):
        c.signed_in(lab.lead)
        data = channel_routes.state(c)
        assert data["checks"] == 1
        channel_routes.change(
            c,
            {
                "version": data["version"],
                "token": data["token"],
                "target": channel_routes.key(WORK),
                "confirm": True,
            },
        )

    with pytest.raises(Problem) as e:
        lab.store.run(switch_back)
    assert e.value.status == 409
    await lab.drain()
    assert sorted(lab.bot.calls) == sorted((n, PERSON, False) for n in (WORK, OTHER, HISTORY, MEDIA))
    assert not lab.open()
