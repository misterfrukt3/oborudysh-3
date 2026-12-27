"""Protected support threads through a private fake bot and the same stand's local HTTP API."""

from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramRetryAfter
from test_gateway import HEADERS, NOW, USER, tg_login, update
from test_gateway import tg as tg
from test_gateway_reliability import grant
from test_private_questions import chat as chat

from app import talk, telegram
from app.common import packed

TOPIC = "Жалоба на администратора"
SUBJECT = "Тестовый администратор"
QUESTION = "Закрытая проверка выдачи"
NOTE = "Внутренняя пометка проверяющего"
ANSWER = "Выдачу проверили, уточним состав"


async def request(chat, session, path, body=None, status=200):
    headers = {**HEADERS, "Authorization": "Bearer " + session["token"]}
    url = "/api/v3/talk/" + str(path)
    if body is None:
        response = await chat.http.get(url, headers=headers)
    else:
        headers.update({"X-CSRF-Token": session["csrf"], "Idempotency-Key": uuid4().hex})
        response = await chat.http.post(url, headers=headers, json=body)
    assert response.status == status, (path, response.status)
    return await response.json()


async def add_staff(chat, offset, name, role="admin"):
    person = {**USER, "id": USER["id"] + offset, "username": f"fixture_staff_{offset}"}
    assert await chat.store.call(telegram.admit, person, "manual")
    session = await tg_login(chat.g, chat.http, person)

    def seed(c):
        grant(c, session["account"], role)
        profile = packed({"first": name, "level": "Активист"})
        c.sql("UPDATE users SET profile=? WHERE id=?", profile, session["account"])

    await chat.store.call(seed)
    return session


async def change_role(chat, session, role):
    # Keep the same HTTP session, as in an already open Mini App.
    await chat.store.call(
        lambda c: c.sql("UPDATE grants SET staff=? WHERE user_id=?", role, session["account"])
    )


async def prepare_complaint(chat):
    await chat.say("/ask")
    await chat.tap(TOPIC)
    assert "только старшие" in chat.output
    assert set(chat.buttons) == {SUBJECT, "Отменить"}
    await chat.tap(SUBJECT)
    await chat.tap("Отправить анонимно")
    await chat.say(QUESTION)


@pytest.mark.parametrize("role", ["senior", "none"])
async def test_subject_must_still_be_an_ordinary_admin_at_private_confirmation(chat, role):
    subject = await add_staff(chat, 1, SUBJECT)
    await prepare_complaint(chat)
    await change_role(chat, subject, role)
    assert "не отправлен" in await chat.tap("Отправить вопрос")
    assert QUESTION not in chat.output
    for table in (
        "talk_threads",
        "talk_delivery",
        "telegram_question_links",
        "telegram_question_draft",
    ):
        assert not await chat.count(table)
    assert not await chat.adapter.question()


async def test_complaint_visibility_after_reclassification_promotion_closure_and_reopen(chat):
    subject = await add_staff(chat, 1, SUBJECT)
    invited_senior = await add_staff(chat, 2, "Второй проверяющий", "senior")
    await prepare_complaint(chat)
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    owner = await tg_login(chat.g, chat.http)
    first = await request(chat, invited_senior, n)
    assert first["confidential"] and first["anonymous"] and first["source"] == "bot"
    assert first["subject"]["id"] == subject["account"]
    assert first["author"] is None and QUESTION in str(first["messages"])
    assert USER["username"] not in packed(first) and str(USER["id"]) not in packed(first)
    await chat.store.call(talk.tick)
    assert any(i["number"] == n for i in (await request(chat, invited_senior, "bot"))["items"])
    await chat.staff(n, "category", topic="other")
    await chat.staff(n, "note", text=NOTE)
    await change_role(chat, subject, "senior")
    await change_role(chat, invited_senior, "admin")
    await chat.store.call(grant, owner["account"], "senior")
    await chat.staff(n, "close")
    assert "закрыто" in await chat.receive() and chat.to == USER["id"]
    closed = await request(chat, owner, n)
    assert closed["mine"] and closed["closed"] and closed["confidential"]
    assert NOTE not in packed(closed) and "team" not in closed
    for account in (subject, invited_senior):
        result = await request(chat, account, n, status=404)
        assert QUESTION not in packed(result) and NOTE not in packed(result)
        await request(
            chat, account, n, {"version": first["version"], "action": "send", "text": "Ответ"}, 404
        )
        assert not (await request(chat, account, "bot"))["items"]
        assert not (await request(chat, account, "counters"))["unread"]
    await chat.tap("Ответить")
    assert "Добавить учебный снимок" not in chat.buttons
    await chat.say("Проверьте ещё одну позицию")
    await chat.tap("Отправить ответ")
    reopened = await request(chat, owner, n)
    assert not reopened["closed"] and reopened["confidential"] and NOTE not in packed(reopened)
    await request(chat, subject, n, status=404)
    await request(chat, invited_senior, n, status=404)
    assert not await chat.adapter.question()


async def test_only_explicit_private_thread_has_a_target_when_same_owner_uses_mini_app(chat):
    owner = await tg_login(chat.g, chat.http)
    await chat.prompt()
    await chat.say("Начато в приватном чате")
    await chat.tap("Отправить вопрос")
    linked = await chat.question()
    chat.api.send_message.reset_mock()
    data = {"topic": "registration", "text": "Начато в приложении", "confirm": True}
    app = await request(chat, owner, "ask", data)
    simulated = await request(chat, owner, "bot", {"action": "ask", "data": data})
    assert (await request(chat, owner, simulated["number"]))["source"] == "bot"
    for entry in (app, simulated):
        n = entry["number"]
        await chat.staff(n, "send", text="Только в приложении")
        closed = await chat.staff(n, "close")
        await request(
            chat,
            owner,
            "bot",
            {
                "action": "reply",
                "number": n,
                "version": closed["version"],
                "text": "Ещё сообщение в имитации",
                "confirm": True,
            },
        )
        await chat.staff(n, "send", text="Тоже в приложении")
    await chat.store.call(talk.tick)
    items = (await request(chat, owner, "bot"))["items"]
    assert {i["number"] for i in items if "Тоже в приложении" in i["title"]} == {
        app["number"],
        simulated["number"],
    }
    assert await chat.count("telegram_question_links") == 1
    assert not await chat.count("outbox")
    assert not (await chat.store.call(telegram.pending))["notifications"]
    assert not await chat.adapter.question()
    chat.api.send_message.assert_not_awaited()
    await chat.staff(linked, "send", text=ANSWER)
    assert ANSWER in await chat.receive() and chat.to == USER["id"]
    assert chat.buttons["Ответить"] == f"qh:reply:{linked}"
    assert not await chat.adapter.question()


async def test_delayed_complaint_response_cannot_leak_into_another_guests_turn(chat):
    subject = await add_staff(chat, 1, SUBJECT)
    await prepare_complaint(chat)
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    await chat.staff(n, "send", text=ANSWER)
    chat.api.send_message.side_effect = TelegramRetryAfter(method=None, message="retry", retry_after=45)
    assert await chat.adapter.question()
    chat.api.send_message.side_effect = None
    chat.api.send_message.reset_mock()
    await chat.staff(n, "note", text=NOTE)
    await chat.staff(n, "close")
    await change_role(chat, subject, "senior")
    await chat.accept(update("/ask", tid=USER["id"] + 1))
    await chat.receive()
    assert chat.to == USER["id"] + 1
    assert all(x not in chat.output for x in (ANSWER, NOTE, QUESTION, str(n)))
    assert not await chat.adapter.question()
    chat.store.clock = lambda: NOW + 46
    assert ANSWER in await chat.receive() and chat.to == USER["id"]
    assert "закрыто" in await chat.receive() and chat.to == USER["id"]
    assert not await chat.adapter.question()
    calls = chat.api.send_message.await_args_list
    assert len(calls) == 3
    assert all(NOTE not in str(c) and QUESTION not in str(c) for c in calls)


async def test_retry_drops_an_answer_if_the_private_link_no_longer_matches(chat):
    await add_staff(chat, 1, SUBJECT)
    await prepare_complaint(chat)
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    await chat.staff(n, "send", text=ANSWER)
    chat.api.send_message.side_effect = TimeoutError()
    assert await chat.adapter.question()
    chat.api.send_message.side_effect = None
    chat.api.send_message.reset_mock()
    # Simulate a stale binding only in the disposable database. Neither account may get a retry.
    await chat.store.call(
        lambda c: c.sql(
            "UPDATE telegram_question_links SET telegram_id=? WHERE thread=?", USER["id"] + 1, n
        )
    )
    chat.store.clock = lambda: NOW + 30
    assert not await chat.adapter.question()
    chat.api.send_message.assert_not_awaited()
    assert not (await chat.store.call(telegram.pending))["notifications"]
    assert await chat.store.call(
        lambda c: c.one(
            "SELECT discarded IS NOT NULL FROM telegram_question_queue WHERE delivery IS NOT NULL"
        )[0]
    )


@pytest.mark.parametrize("source", ["ask", "bot"])
async def test_private_reply_button_cannot_attach_to_a_thread_started_only_in_mini_app(chat, source):
    owner = await tg_login(chat.g, chat.http)
    data = {"topic": "registration", "text": "Вопрос только из приложения", "confirm": True}
    body = {"action": "ask", "data": data} if source == "bot" else data
    number = (await request(chat, owner, source, body))["number"]
    assert not await chat.count("telegram_question_links")
    await chat.accept(chat.callback(f"qh:reply:{number}"))
    assert "недоступно" in await chat.receive()
    assert not await chat.count("telegram_question_draft")
    assert "не отправлено" in await chat.say("Этот текст не связан с обращением")
    assert await chat.count("talk_messages") == 1


async def test_confirmation_rechecks_the_private_link_after_owner_opens_the_reply_form(chat):
    await add_staff(chat, 1, SUBJECT)
    await prepare_complaint(chat)
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    await chat.staff(n, "close")
    await chat.receive()
    await chat.tap("Ответить")
    await chat.say("Не передавать после отзыва связи")
    await chat.store.call(lambda c: c.sql("DELETE FROM telegram_question_links WHERE thread=?", n))
    assert "недоступно" in await chat.tap("Отправить ответ")
    assert not await chat.count("telegram_question_draft")
    after = await chat.view(await chat.senior(), n)
    assert after["closed"] and len(after["messages"]) == 1
    assert not await chat.adapter.question()


async def test_retry_of_complaint_roster_excludes_a_former_administrator(chat):
    subject = await add_staff(chat, 1, SUBJECT)
    await chat.say("/ask")
    await chat.accept(chat.callback(chat.buttons[TOPIC]))
    chat.api.send_message.side_effect = TimeoutError()
    assert await chat.adapter.question()
    chat.api.send_message.side_effect = None
    chat.api.send_message.reset_mock()
    await change_role(chat, subject, "none")
    chat.store.clock = lambda: NOW + 30
    await chat.adapter.question()
    assert SUBJECT not in str(chat.api.send_message.await_args_list)
    assert not await chat.count("talk_threads")


async def test_next_complaint_page_does_not_disclose_a_subject_who_is_now_a_senior(chat):
    for index in range(8):
        await add_staff(chat, 20 + index, f"Участник списка {index}")
    last = await add_staff(chat, 28, SUBJECT)
    await chat.say("/ask")
    await chat.tap(TOPIC)
    assert "Далее" in chat.buttons and SUBJECT not in chat.buttons
    await change_role(chat, last, "senior")
    chat.api.send_message.reset_mock()
    await chat.accept(chat.callback(chat.buttons["Далее"]))
    await chat.adapter.question()
    assert SUBJECT not in str(chat.api.send_message.await_args_list)
    assert not await chat.count("talk_threads")
