"""Приёмка 08.09, 12.01–12.19, В7. Отдельная временная база и поддельный транспорт."""

from contextlib import closing
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramRetryAfter
from test_connected import ADMIN, BOTID, HISTORY, SENIOR, USER, WORK, buttons, fixture_booking
from test_connected import lab as lab
from test_tasks import change, here, select

from app import (
    bot_queue,
    bot_transport,
    connected,
    jobs,
    private_questions,
    rental_actions,
    reports,
    reports_channel,
    reports_config,
    reports_notifications,
    schedule,
    talk,
    talk_delivery,
    tasks,
    tasks_board,
)
from app.common import packed
from app.store import Store


def messages(lab, tid):
    return [text for chat, text, _ in lab.bot.messages if chat == tid]


def lose_receipt(lab, recipient):
    """Получатель увидел сообщение, соединение оборвалось до ответа API."""

    def record(*args, **kwargs):
        result = lab.bot.sent(*args, **kwargs)
        if result.chat.id == recipient:
            raise TimeoutError
        return result

    lab.bot.send_message.side_effect = record


def rate_limit(lab, recipient, seconds=15):
    def send(chat, *args, **kwargs):
        if chat == recipient:
            raise TelegramRetryAfter(method=None, message="rate", retry_after=seconds)
        return lab.bot.sent(chat, *args, **kwargs)

    lab.bot.send_message.side_effect = send


def assigned_studio(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.sql("UPDATE bookings SET opener=?,status='approved' WHERE id=?", lab.ids[ADMIN], n)
    return n


async def test_unknown_first_card_never_causes_second_post_on_new_version(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.run(reports_channel.cards)
    lose_receipt(lab, WORK)
    await lab.all()
    assert len(messages(lab, WORK)) == 1
    assert lab.scalar("SELECT status FROM bot_delivery WHERE chat=?", WORK) == "check"
    assert not lab.scalar("SELECT count(*) FROM bot_cards WHERE chat=?", WORK)

    lab.bot.send_message.side_effect = lab.bot.sent
    lab.now += 15
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    other = lab.run(fixture_booking, lab.ids[USER])
    for _ in range(3):
        lab.run(reports_channel.cards)
        await lab.all()
    assert lab.scalar("SELECT version FROM bot_cards WHERE booking=? AND chat=?", n, HISTORY) == 2
    assert lab.scalar("SELECT version FROM bot_cards WHERE booking=? AND chat=?", other, WORK) == 1
    assert len(messages(lab, WORK)) == 2
    assert lab.scalar("SELECT count(*) FROM bot_cards WHERE chat=? AND booking=?", WORK, n) == 0


async def test_one_approval_and_assignment_is_one_owner_notification(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    for _ in range(2):
        lab.run(jobs.tick)
        await lab.all()
        lab.now += 15
    notices = messages(lab, USER)
    assert len(notices) == 1
    assert "согласован" in notices[0].lower() and "Тест Ветров" in notices[0]


def disable_morning(lab, target):
    uid = lab.ids[ADMIN] if target == ADMIN else None
    scope = "personal" if uid else "channel"
    path = "personal" if uid else "reminders"
    settings = lab.as_user(target, reports_config.options, scope, uid)
    lab.as_user(
        target,
        reports.command,
        "PUT",
        [path],
        {"version": settings["version"], "data": {**settings["data"], "morning": False}},
    )


@pytest.mark.parametrize("recipient", [ADMIN, WORK])
async def test_automatic_digest_rechecks_settings_between_scheduler_ticks(lab, recipient):
    assigned_studio(lab)
    lab.run(reports_notifications.tick)
    rate_limit(lab, recipient)
    await lab.all()
    assert (
        lab.scalar(
            "SELECT count(*) FROM bot_delivery WHERE chat=? AND status='waiting' AND attempts=1",
            recipient,
        )
        == 1
    )
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.now += 14
    await lab.all()
    assert not messages(lab, recipient)
    disable_morning(lab, ADMIN if recipient == ADMIN else SENIOR)
    lab.now += 1
    await lab.all()
    assert not any("на сегодня" in s for s in messages(lab, recipient))
    assert any("на сегодня" in s for s in messages(lab, WORK if recipient == ADMIN else ADMIN))


async def test_board_waits_for_staff_to_be_free_again(lab):
    lab.as_user(USER, tasks_board.watch, {"enabled": True})
    lab.sql(
        "INSERT INTO desk_presence VALUES(?,1,?,?,NULL,1,1,'[]',0)",
        lab.ids[ADMIN],
        lab.now,
        lab.now + 3600,
    )
    lab.run(tasks_board.tick)
    lab.run(bot_queue.notices)
    lab.sql("UPDATE desk_presence SET willing=0")
    await lab.all()
    assert not messages(lab, USER)
    assert lab.as_user(USER, tasks_board.board)["watching"]

    lab.sql("UPDATE desk_presence SET willing=1")
    for _ in range(3):
        lab.now += 60
        lab.run(tasks_board.tick)
        lab.run(bot_queue.notices)
        await lab.all()
    assert messages(lab, USER) == ["В рубке есть свободный администратор"]
    assert not lab.as_user(USER, tasks_board.board)["watching"]


async def test_uncertain_reply_from_staff_does_not_repeat(lab):
    async def say(text="", *, choice=None):
        key = buttons(lab.bot.messages[-1])[choice].callback_data if choice else None
        await lab.accept(text, USER, key=key)
        assert await lab.adapter.question()

    await say("/ask")
    await say(choice="Регистрация и доступ")
    await say(choice="От своего имени")
    await say("Сколько ждать?")
    await say(choice="Отправить вопрос")
    n = lab.scalar("SELECT id FROM talk_threads")
    lab.as_user(
        SENIOR,
        talk.command,
        "POST",
        [str(n)],
        {
            "version": lab.scalar("SELECT version FROM talk_threads"),
            "action": "send",
            "text": "До пятницы",
        },
    )
    lab.run(talk_delivery.tick)
    lose_receipt(lab, USER)
    await lab.adapter.question()
    await lab.all()
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.now += 300
    lab.run(talk_delivery.tick)
    await lab.adapter.question()
    await lab.all()
    answers = [m for m in messages(lab, USER) if "До пятницы" in m]
    assert sum("Вопрос зарегистрирован" in m for m in messages(lab, USER)) == 1
    assert len(answers) == 1
    assert str(n) in answers[0]
    assert (
        lab.scalar(
            "SELECT delivered FROM talk_delivery WHERE audience='author' AND message IS NOT NULL"
        )
        is None
    )


async def test_unknown_deep_link_welcome_does_not_repeat(lab):
    await lab.accept("/start booking_1", USER)
    lose_receipt(lab, USER)
    await lab.adapter.drain_once()
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.now += 60
    await lab.adapter.drain_once()
    assert len(messages(lab, USER)) == 1


async def test_retired_anonymous_invite_does_not_consume_later_reply(lab):
    result = lab.as_user(
        USER,
        talk.command,
        "POST",
        ["ask"],
        {"topic": "other", "anonymous": True, "text": "Вопрос о съёмке", "confirm": True},
    )
    n = result["number"]

    def manage(action, **kw):
        version = lab.scalar("SELECT version FROM talk_threads WHERE id=?", n)
        lab.as_user(
            SENIOR,
            talk.command,
            "POST",
            [str(n)],
            {"version": version, "action": action, **kw},
        )

    lab.run(talk_delivery.tick)
    await lab.all()
    assert sum("Вопрос зарегистрирован" in s for s in messages(lab, USER)) == 1
    manage("transfer", to=lab.ids[ADMIN])
    lab.run(talk_delivery.tick)
    manage("work")
    await lab.all()
    lab.now += 301
    lab.run(talk_delivery.tick)
    assert not lab.scalar("SELECT count(*) FROM talk_delivery WHERE event_key LIKE 'invite:%'")
    # Следующий ответ может получить освободившийся rowid.
    manage("close")
    lab.run(talk_delivery.tick)
    await lab.all()
    # Replies for linked questions are sent through the private dialogue queue.
    assert await lab.adapter.question()
    assert not await lab.adapter.question()
    assert sum("закрыто" in s for s in messages(lab, USER)) == 1
    assert not any("подключиться" in s for s in messages(lab, ADMIN))
    assert lab.scalar("SELECT delivered FROM talk_delivery WHERE event_key LIKE 'close:%'")


@pytest.mark.parametrize("outcome", ["sent", "check", "waiting"])
async def test_direct_delivery_has_priority_even_if_reports_tick_later(lab, outcome):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.run(bot_queue.notices)
    if outcome == "check":
        lose_receipt(lab, USER)
    if outcome == "waiting":
        rate_limit(lab, USER)
    await lab.all()
    assert lab.scalar("SELECT status FROM bot_delivery WHERE chat=?", USER) == outcome
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.run(jobs.tick)
    await lab.all()
    assert len(messages(lab, USER)) == int(outcome != "waiting")
    lab.now += 15
    lab.run(jobs.tick)
    await lab.all()
    assert len(messages(lab, USER)) == 1
    assert not lab.scalar("SELECT count(*) FROM bot_delivery WHERE chat=? AND kind='report'", USER)


async def test_last_hour_approval_and_reminder_are_one_delivery(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.now += 2 * 3600 + 5
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.run(jobs.tick)
    rate_limit(lab, USER)
    await lab.all()
    assert not messages(lab, USER)
    lab.now += 15
    lab.bot.send_message.side_effect = lab.bot.sent
    lab.run(jobs.tick)
    await lab.all()
    notices = messages(lab, USER)
    assert len(notices) == 1
    assert "Куратор — Тест Ветров" in notices[0]
    assert "11:00" in notices[0] and "Урок света" in notices[0]
    assert lab.scalar("SELECT count(*) FROM report_seen WHERE event LIKE 'owner:%:start:%'") == 1


async def test_read_only_probe_keeps_next_booking_and_preserves_correction(lab):
    def correction():
        n = lab.run(fixture_booking, lab.ids[USER])
        # A full eight-hour correction must finish before the booking starts.
        lab.sql("UPDATE bookings SET starts=starts+21600,ends=ends+21600 WHERE id=?", n)
        lab.as_user(
            SENIOR,
            rental_actions.act,
            n,
            {"action": "correct", "version": 1, "reason": "Уточни состав группы"},
        )
        return n

    original = correction()
    lab.run(reports_notifications.tick)
    next_booking = correction()

    def probe(c):
        part = c.one(
            """SELECT p.*,r.due,r.mode FROM report_parts p JOIN report_runs r ON r.key=p.run
                 WHERE r.mode='owner' AND r.uid=?""",
            lab.ids[USER],
        )
        return reports_notifications.current(c, part)

    result = await lab.store.snapshot(probe)
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["route"] == f"booking/{original}"
    assert "Уточни состав группы" in item["text"] and "8 часов" in item["text"]
    assert item["text"].count("Уточни состав группы") == 1
    assert lab.scalar("SELECT discarded FROM outbox WHERE route=?", f"booking/{next_booking}") is None
    await lab.all()
    lab.run(jobs.tick)
    await lab.all()
    assert len(messages(lab, USER)) == 2


@pytest.mark.parametrize("revoke", [False, True])
async def test_assignment_alert_tracks_staff_access_and_one_operation(lab, revoke):
    lab.now += 3600
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve", "version": 1})
    lab.run(jobs.tick)
    await lab.all()
    lab.bot.messages.clear()
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {"action": "assign", "slot": "receiver", "target": lab.ids[ADMIN], "version": 2},
    )
    lab.run(jobs.tick)
    if revoke:
        lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[ADMIN])
    await lab.all()
    assert len(messages(lab, USER)) == 1
    assert len(messages(lab, ADMIN)) == int(not revoke)


async def test_interrupted_claim_is_not_replayed_or_confirmed_by_delayed_worker(lab):
    await lab.accept("/test new", ADMIN)
    job, payload = lab.run(bot_transport.claim, BOTID)
    assert lab.run(bot_transport.claim, BOTID) is None
    lab.now += 91
    await lab.all()
    lab.run(bot_transport.finish, job, payload, "sent", 123)
    assert not lab.bot.messages
    assert lab.scalar("SELECT status FROM bot_delivery WHERE id=?", job["id"]) == "check"
    assert lab.scalar("SELECT message FROM bot_delivery WHERE id=?", job["id"]) is None


async def test_mismatched_sender_and_training_mode_cannot_claim_connected_delivery(lab):
    await lab.accept("/test new", ADMIN)
    assert not lab.run(bot_transport.claim, BOTID + 1)
    lab.store.links = None
    try:
        assert not lab.run(bot_transport.claim, BOTID)
        lab.store.links = bot_queue.Links(BOTID, HISTORY, WORK)
        assert not lab.run(bot_transport.claim, BOTID)
    finally:
        lab.store.links = lab.links
    assert lab.scalar("SELECT attempts FROM bot_delivery") == 0
    await lab.all()
    assert len(messages(lab, ADMIN)) == 1


@pytest.mark.parametrize("waiting", [False, True])
async def test_cancellation_retires_undelivered_approval(lab, waiting):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    if waiting:
        lab.run(bot_queue.notices)
        rate_limit(lab, USER)
        await lab.all()
        assert not messages(lab, USER)
        lab.bot.send_message.side_effect = lab.bot.sent
    lab.now += 1
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {"action": "cancel_staff", "version": 2, "reason": "Нет доступа к студии"},
    )
    for _ in range(3):
        lab.now += 15
        lab.run(jobs.tick)
        await lab.all()
    notices = messages(lab, USER)
    assert len(notices) == 1
    assert "отменена" in notices[0] and notices[0].count("Нет доступа к студии") == 1


@pytest.mark.parametrize("released", [False, True])
async def test_transfer_invitation_requires_live_transfer(lab, released):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {"action": "transfer", "version": 2, "target": lab.ids[ADMIN], "slot": "receiver"},
    )
    lab.run(bot_queue.notices)
    if released:
        lab.as_user(
            SENIOR,
            rental_actions.act,
            n,
            {"action": "release", "version": 3, "slot": "receiver"},
        )
    await lab.all()
    assert len(messages(lab, ADMIN)) == int(not released)
    if not released:
        assert "приём" in messages(lab, ADMIN)[0].lower()


async def test_queued_direct_approval_rechecks_owner_membership(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.run(bot_queue.notices)
    lab.sql("UPDATE users SET archived=? WHERE id=?", lab.now, lab.ids[USER])
    await lab.all()
    assert not messages(lab, USER)
    assert lab.scalar("SELECT discarded FROM outbox WHERE recipient=?", lab.ids[USER])


@pytest.mark.parametrize("end", ["retry", "expire", "revoke"])
async def test_only_remaining_digest_part_may_resume_after_restart(lab, end):
    for _ in range(18):
        lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(ADMIN, reports.command, "POST", ["digest"], {"period": "today"})
    assert lab.scalar("SELECT count(*) FROM report_parts") == 3
    assert await lab.deliver()
    assert await lab.deliver()
    rate_limit(lab, ADMIN, 45)
    assert await lab.deliver()
    delivered = messages(lab, ADMIN)
    assert len(delivered) == 2
    assert lab.scalar("SELECT count(*) FROM report_parts WHERE state='sent'") == 2
    lab.bot.send_message.side_effect = lab.bot.sent
    if end == "revoke":
        lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[ADMIN])
    lab.now += 3600 if end == "expire" else 45
    with closing(Store(lab.store.path, demo=False, clock=lambda: lab.now)) as resumed:
        resumed.links = lab.links
        resumed.run(connected.bind, lab.links)
        for _ in range(3):
            await bot_transport.deliver_one(resumed, lab.bot, lab.gateway)
    final = messages(lab, ADMIN)
    assert final[:2] == delivered and len(final) == 2 + int(end == "retry")
    assert len(set(final)) == len(final)
    assert lab.scalar("SELECT count(*) FROM report_parts WHERE state='sent'") == len(final)
    assert not lab.scalar("SELECT count(*) FROM report_daily")


async def test_publication_stops_if_senior_loses_right_during_channel_check(lab):
    lab.run(fixture_booking, lab.ids[USER])
    await lab.accept("/digest today", SENIOR)
    await lab.all()
    publish = buttons(lab.bot.messages[-1])["Опубликовать в рабочий канал"]
    await lab.accept("", SENIOR, key=publish.callback_data)

    def demote(chat):
        lab.sql("UPDATE grants SET staff='admin' WHERE user_id=?", lab.ids[SENIOR])
        return SimpleNamespace(id=chat, type="channel", username=None)

    lab.bot.get_chat.side_effect = demote
    await lab.all()
    lab.now += 15
    await lab.all()
    assert lab.bot.get_chat.await_count
    assert not messages(lab, WORK)
    assert not lab.scalar("SELECT count(*) FROM report_parts WHERE state='sent'")


@pytest.mark.parametrize("when", ["before", "after"])
async def test_direct_and_scheduled_assignment_obey_personal_event_choice(lab, when):
    lab.now += 3600
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve", "version": 1})

    def mute():
        prefs = lab.as_user(ADMIN, reports_config.options, "personal", lab.ids[ADMIN])
        settings = prefs["data"]
        settings["events"].remove("assign")
        lab.as_user(
            ADMIN, reports.command, "PUT", ["personal"], {"version": prefs["version"], "data": settings}
        )

    if when == "before":
        mute()
    lab.now += 1
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {
            "action": "assign",
            "slot": "receiver",
            "target": lab.ids[ADMIN],
            "version": 2,
        },
    )
    if when == "after":
        lab.run(bot_queue.notices)
        lab.now += 1
        mute()
    lab.run(jobs.tick)
    await lab.all()
    assert not messages(lab, ADMIN)
    assert len(messages(lab, USER)) == 1
    assert lab.scalar("SELECT receiver FROM bookings WHERE id=?", n) == lab.ids[ADMIN]


async def test_refused_transfer_only_notifies_sender_once(lab):
    lab.now += 3600
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {
            "action": "transfer",
            "target": lab.ids[ADMIN],
            "slot": "receiver",
            "version": 2,
        },
    )
    lab.run(jobs.tick)
    await lab.all()
    lab.bot.messages.clear()
    lab.now += 1
    lab.as_user(
        ADMIN,
        rental_actions.act,
        n,
        {
            "action": "answer_transfer",
            "invite": lab.scalar("SELECT id FROM transfers"),
            "accept": False,
            "version": 3,
        },
    )
    lab.run(jobs.tick)
    await lab.all()
    assert len(messages(lab, SENIOR)) == 1
    assert "Коллега отказался" in messages(lab, SENIOR)[0]


async def test_desk_previous_employee_receives_one_summary_for_both_visits(lab):
    lab.now += 3600
    lab.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated,status,curator)
           VALUES(?,'equipment',?,?,'Портретная съёмка','Media BMSTU',?,?,'approved',?)""",
        lab.ids[USER],
        lab.now + 3 * 3600,
        lab.now + 5 * 3600,
        lab.now,
        lab.now,
        lab.ids[ADMIN],
    )
    n = lab.scalar("SELECT id FROM bookings")
    lab.as_user(SENIOR, here)
    desk = lab.as_user(SENIOR, tasks.read, ["desk"])
    command = select(desk, n, confirm=True)
    assert len(command["visits"]) == 2
    lab.as_user(SENIOR, lambda c: change(c, **command))
    lab.run(jobs.tick)
    await lab.all()
    alert = messages(lab, ADMIN)
    assert len(alert) == 1
    assert "берёт визиты" in alert[0] and alert[0].count("Техника №") == 2


async def test_cancellation_retains_reason_once_for_both_sides(lab):
    lab.now += 3600
    n = assigned_studio(lab)
    reason = "На площадке меняют свет"
    lab.as_user(
        SENIOR,
        rental_actions.act,
        n,
        {"action": "cancel_staff", "version": 1, "reason": reason},
    )
    lab.run(jobs.tick)
    await lab.all()
    for person in (USER, ADMIN):
        notices = messages(lab, person)
        assert len(notices) == 1
        assert notices[0].count(reason) == 1


async def test_staff_template_is_filtered_if_sender_becomes_ordinary_admin(lab):
    await lab.accept("/test personal", SENIOR)
    lab.sql("UPDATE grants SET staff='admin' WHERE user_id=?", lab.ids[SENIOR])
    await lab.all()
    assert not any("Общая очередь старших" in s for s in messages(lab, SENIOR))
    await lab.accept("/test personal", SENIOR)
    await lab.all()
    assert "Пример" in messages(lab, SENIOR)[-1]
    assert "Общая очередь старших" not in messages(lab, SENIOR)[-1]


async def test_change_in_room_approval_rights_applies_before_direct_delivery(lab):
    policy = schedule.initial()
    policy["626"]["approval"] = "admin"
    lab.sql("INSERT OR REPLACE INTO rental_config VALUES(1,1,?)", packed(policy))
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.run(
        lambda c: rental_actions.alert_team(
            c, c.one("SELECT * FROM bookings WHERE id=?", n), "Нужен ответ"
        )
    )
    lab.run(bot_queue.notices)
    assert lab.scalar("SELECT count(*) FROM bot_delivery WHERE chat=?", ADMIN) == 1
    policy["626"]["approval"] = "senior"
    lab.sql("UPDATE rental_config SET version=2,data=?", packed(policy))
    await lab.all()
    assert not messages(lab, ADMIN)
    assert "Нужен ответ" in messages(lab, SENIOR)[0]


async def test_many_deferred_welcomes_do_not_block_other_people(lab):
    batch = []
    for tid in range(850000, 850030):
        batch.extend((lab.event("/start", tid), lab.event("/chatid", tid)))
    await lab.adapter.accept(batch)
    lab.sql("UPDATE telegram_welcome SET next_attempt=?", lab.now + 1800)
    await lab.accept("/test new", ADMIN)
    assert lab.scalar("SELECT count(*) FROM telegram_welcome WHERE delivered IS NULL") == 30
    assert await lab.deliver()
    assert [tid for tid, _, _ in lab.bot.messages] == [ADMIN]
    assert not await lab.deliver()
    assert lab.scalar("SELECT count(*) FROM bot_delivery WHERE status='waiting' AND attempts=0") == 30


@pytest.mark.parametrize("reason", ["cancel", "expire", "unknown"])
async def test_obsolete_question_keyboard_retires_deferred_job_but_preserves_uncertainty(lab, reason):
    await lab.accept("/ask", USER)
    if reason == "unknown":
        lose_receipt(lab, USER)
    else:
        rate_limit(lab, USER)
    assert await lab.adapter.question()
    first = lab.scalar("SELECT id FROM bot_delivery WHERE kind='question'")
    lab.bot.send_message.side_effect = lab.bot.sent
    if reason == "expire":
        lab.now += private_questions.LIFETIME + 1
        assert not await lab.adapter.question()
    else:
        await lab.accept("/cancel", USER)
        lab.now += 16
        assert await lab.adapter.question()
        assert "Черновик удалён" in messages(lab, USER)[-1]
    expected = "check" if reason == "unknown" else "skipped"
    assert lab.scalar("SELECT status FROM bot_delivery WHERE id=?", first) == expected
    assert not lab.scalar(
        "SELECT count(*) FROM bot_delivery WHERE kind='question' AND status='waiting'"
    )
    assert not lab.scalar("SELECT count(*) FROM talk_threads")
    assert not await lab.adapter.question()


async def test_staff_channel_hold_started_during_check_blocks_only_channels(lab):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.run(reports_channel.cards)

    def verify(chat):
        lab.sql(
            """INSERT OR IGNORE INTO staff_channel_checks(user_id,created,actor,generation)
               VALUES(?,?,?,1)""",
            lab.ids[ADMIN],
            lab.now,
            lab.ids[SENIOR],
        )
        return SimpleNamespace(id=chat, type="channel", username=None)

    lab.bot.get_chat.side_effect = verify
    assert await lab.deliver()
    await lab.accept("/test new", ADMIN)
    lab.now += 15
    await lab.all()
    assert [tid for tid, _, _ in lab.bot.messages] == [ADMIN]
    lab.bot.get_chat.side_effect = lambda chat: SimpleNamespace(id=chat, type="channel", username=None)
    lab.sql("UPDATE staff_channel_checks SET done=?,reviewer=?", lab.now, lab.ids[SENIOR])
    await lab.all()
    assert lab.scalar("SELECT count(*) FROM bot_cards WHERE booking=?", n) == 2
    assert len(messages(lab, WORK)) == 1
    assert len(messages(lab, HISTORY)) == 2
