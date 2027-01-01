"""The private test bot, local reviewer and Mini App share a single fictional support queue."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from test_gateway import HEADERS, NOW, ORIGIN, USER, tg_login, update
from test_gateway import tg as tg
from test_gateway_reliability import guest

from app import auth, private_questions, talk, telegram
from app.common import Problem
from app.store import Store
from app.telegram import TestBot as BotAdapter


class Conversation:
    def __init__(self, tg):
        self.g, self.http, self.store, self.adapter = tg
        self.api = self.g.bot
        self.api.send_message = AsyncMock(side_effect=self.receipt)
        self.api.answer_callback_query = AsyncMock()
        self.output = ""
        self.buttons = {}
        self.to = None
        self.last = None

    def receipt(self, tid, text, **kwargs):
        return SimpleNamespace(
            message_id=self.api.send_message.await_count, chat=SimpleNamespace(id=tid)
        )

    def callback(self, key, tid=USER["id"], chat="private"):
        return SimpleNamespace(
            message=None,
            callback_query=SimpleNamespace(
                id=uuid4().hex,
                data=key,
                from_user=SimpleNamespace(id=tid, is_bot=False, username=USER["username"]),
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=tid, type=chat), from_user=SimpleNamespace(id=self.api.id)
                ),
            ),
        )

    async def accept(self, item):
        item.update_id = (await self.store.call(telegram.cursor, self.api.id)) or 1
        self.last = item
        await self.adapter.accept([item])

    async def receive(self):
        before = self.api.send_message.await_count
        assert await self.adapter.question()
        assert self.api.send_message.await_count == before + 1
        args, kw = self.api.send_message.call_args
        self.to, self.output = args
        assert kw["link_preview_options"].is_disabled
        mark = kw["reply_markup"]
        self.buttons = (
            {b.text: b.callback_data for row in mark.inline_keyboard for b in row} if mark else {}
        )
        assert all(not data or len(data.encode()) <= 64 for data in self.buttons.values())
        if mark:
            answer = self.buttons.get("Ответить") or ""
            expected = self.g.origin + "/"
            if answer.startswith("qh:reply:") and "Задать вопрос" not in self.buttons:
                number = answer.split(":")[-1]
                assert number.isdecimal() and f"Обращение №{number}" in self.output
                expected += "#talk/" + number
            assert all(
                b.web_app.url == expected for row in mark.inline_keyboard for b in row if b.web_app
            )
        return self.output

    async def say(self, text):
        await self.accept(update(text))
        return await self.receive()

    async def tap(self, key):
        await self.accept(self.callback(self.buttons[key]))
        return await self.receive()

    async def count(self, table):
        return await self.store.call(lambda c: c.one("SELECT count(*) FROM " + table)[0])

    async def prompt(self, anonymous=False):
        await self.say("/ask")
        await self.tap("Регистрация и доступ")
        await self.tap("Отправить анонимно" if anonymous else "От своего имени")

    async def owner(self):
        return (await tg_login(self.g, self.http))["account"]

    async def account(self):
        return await self.store.call(
            lambda c: c.one("SELECT id FROM users WHERE telegram_id=?", USER["id"])[0]
        )

    async def senior(self):
        return await self.store.call(
            lambda c: c.one("SELECT id FROM users WHERE telegram_id=?", auth.ACTORS["senior"]["id"])[0]
        )

    async def question(self):
        return await self.store.call(lambda c: c.one("SELECT id FROM talk_threads")[0])

    async def view(self, uid, n):
        def read(c):
            c.signed_in(uid)
            return talk.read(c, [str(n)])

        return await self.store.call(read)

    async def staff(self, n, action, **kw):
        uid = await self.senior()

        def execute(c):
            c.signed_in(uid)
            version = c.one("SELECT version FROM talk_threads WHERE id=?", n)[0]
            return talk.command(c, "POST", [str(n)], {"version": version, "action": action, **kw})

        return await self.store.call(execute)


@pytest.fixture
async def chat(tg):
    fixture = Conversation(tg)
    assert await fixture.store.call(telegram.admit, USER, "manual")
    return fixture


async def test_chat_before_registration_never_sends_plain_input_and_binds_the_original_id(chat):
    assert "не отправлено" in await chat.say("Обычный текст вне обращения")
    assert set(chat.buttons) == {"Открыть Оборудыш", "Задать вопрос"}
    assert await chat.count("users") == 1  # only the local reviewer
    assert await chat.count("telegram_question_draft") == 0
    assert await chat.count("talk_threads") == 0
    await chat.tap("Задать вопрос")
    assert await chat.count("users") == 2
    await chat.tap("Проблема с приложением")
    await chat.tap("От своего имени")
    await chat.say("Не открывается регистрация")
    assert await chat.count("talk_threads") == 0
    button = chat.buttons["Отправить вопрос"]
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    assert f"№{n}" in chat.output
    assert await chat.count("telegram_question_draft") == 0
    await chat.adapter.accept([chat.last])
    await chat.accept(chat.callback(button))
    assert not await chat.adapter.question()
    assert await chat.count("talk_threads") == await chat.count("talk_messages") == 1
    assert await chat.account() == await chat.owner()
    session = await tg_login(chat.g, chat.http)
    headers = {**HEADERS, "Authorization": "Bearer " + session["token"]}
    assert (await (await chat.http.get("/api/v3/bootstrap", headers=headers)).json())[
        "stage"
    ] == "intro"
    page = await chat.http.get(f"/api/v3/talk/{n}", headers=headers)
    assert page.status == 200
    view = await page.json()
    assert len(view["messages"]) == 1
    assert view["messages"][0]["text"] == "Не открывается регистрация"
    assert view["messages"][0]["source"] == "bot"
    assert "Обычный текст" not in str(await chat.view(await chat.senior(), n))
    assert not await chat.store.call(
        lambda c: c.one("SELECT prompt FROM telegram_question_queue WHERE prompt IS NOT NULL")
    )


async def test_anonymous_maintenance_reply_private_note_and_reopen_while_app_unavailable(chat):
    await chat.store.call(lambda c: c.sql("INSERT INTO maintenance VALUES(1,'Проверка',NULL)"))
    await chat.prompt(anonymous=True)
    assert "Сервис сохранит связь" in chat.output
    assert "Добавить учебный снимок" not in chat.buttons
    await chat.say("Вопрос без имени")
    await chat.tap("Отправить вопрос")
    assert await chat.count("talk_photos") == 0
    n = await chat.question()
    await chat.store.call(lambda c: c.sql("DELETE FROM maintenance"))
    view = await chat.view(await chat.senior(), n)
    assert not view["author"] and view["messages"][0]["name"] == "Анонимно"
    assert USER["username"] not in str(view) and str(USER["id"]) not in str(view)
    await chat.staff(n, "note", text="Только для сотрудников")
    assert not await chat.adapter.question()
    await chat.staff(n, "send", text="Ответ на вопрос")
    await chat.receive()
    assert (
        chat.to == USER["id"] and "Ответ на вопрос" in chat.output and "Только для" not in chat.output
    )
    reply = chat.buttons["Ответить"]
    assert reply == f"qh:reply:{n}"
    await chat.staff(n, "close")
    assert "закрыто" in await chat.receive()
    await chat.tap("Ответить")
    assert "Добавить учебный снимок" not in chat.buttons
    await chat.say("Ещё один вопрос")
    await chat.tap("Отправить ответ")
    assert await chat.count("talk_threads") == 1
    assert not await chat.adapter.question()
    messages = (await chat.view(await chat.account(), n))["messages"]
    assert [m["text"] for m in messages] == ["Вопрос без имени", "Ответ на вопрос", "Ещё один вопрос"]
    assert messages[-1]["source"] == "bot"


async def test_stale_buttons_and_different_chat_cannot_submit_or_read(chat, tg):
    other = await guest(tg, 1)
    await chat.prompt()
    await chat.say("Первый текст")
    key = chat.buttons["Отправить вопрос"]
    await chat.say("Исправление")
    current = chat.buttons["Отправить вопрос"]
    assert key != current
    for event in [
        chat.callback(key),
        chat.callback(current, tid=USER["id"] + 1),
        chat.callback(current, chat="group"),
        chat.callback(current, tid=USER["id"] + 3),
        update("/ask", chat="group"),
        update("/ask", tid=USER["id"] + 2),
    ]:
        await chat.accept(event)
        assert not await chat.adapter.question()
    assert await chat.count("talk_threads") == 0
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    with pytest.raises(Problem) as ex:
        await chat.view(other, n)
    assert ex.value.status == 404
    await chat.accept(chat.callback(chat.buttons["Ответить"], tid=USER["id"] + 1))
    assert "недоступно" in await chat.receive()
    assert "Исправление" not in chat.output
    assert await chat.count("telegram_question_draft") == 0


async def test_sixth_picture_anon_switch_utf16_and_draft_expiration(chat):
    await chat.prompt()
    for _ in range(5):
        await chat.tap("Добавить учебный снимок")
        await chat.tap("Камера")
    assert "Добавить учебный снимок" not in chat.buttons
    await chat.tap("Изменить анонимность")
    await chat.tap("Отправить анонимно")
    assert "снимки ·" not in chat.output
    assert "Отправить вопрос" not in chat.buttons
    value = "📷" * 800
    assert "1600 / 1600" in await chat.say(value)
    assert "сохранён" in await chat.say(value + "!")
    form = await chat.store.call(lambda c: c.one("SELECT data FROM telegram_question_draft")[0])
    assert value in form
    old = chat.buttons["Отправить вопрос"]
    chat.store.clock = lambda: NOW + private_questions.LIFETIME + 1
    await chat.accept(chat.callback(old))
    assert not await chat.adapter.question()
    assert not await chat.count("telegram_question_draft")
    assert not await chat.count("talk_threads")
    assert "не отправлено" in await chat.say("Текст после срока")


async def test_chat_writes_survive_retry_and_private_gateway_restart(chat):
    await chat.prompt()
    await chat.tap("Добавить учебный снимок")
    await chat.tap("Кабель")
    await chat.say("Разъём камеры")
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    assert await chat.count("talk_photos") == 1
    assert await chat.store.call(lambda c: c.one("SELECT sample FROM talk_photos")[0]) == 1
    await chat.staff(n, "send", text="Ответ с задержкой")
    chat.api.send_message.side_effect = TelegramRetryAfter(method=None, message="retry", retry_after=45)
    assert await chat.adapter.question()
    assert not await chat.adapter.question()
    assert (await chat.store.call(telegram.pending))["notifications"] == 1
    chat.api.send_message.side_effect = chat.receipt
    alt = Store(chat.store.path, demo=False, clock=lambda: NOW + 46)
    try:
        g = telegram.Gateway(origin=ORIGIN + "/stand", bot=chat.api, live=True)
        chat.g = g
        chat.adapter = BotAdapter(chat.api, alt, g)
        await chat.receive()
        assert "Ответ с задержкой" in chat.output
        assert not await chat.adapter.question()
        assert (await alt.call(telegram.pending))["notifications"] == 0
        await chat.staff(n, "send", text="Новый ответ")
        chat.api.send_message.side_effect = TelegramForbiddenError(method=None, message="blocked")
        assert await chat.adapter.question()
        assert not await chat.adapter.question()
        assert (
            await alt.call(
                lambda c: c.one(
                    "SELECT count(*) FROM telegram_question_queue WHERE discarded IS NOT NULL"
                )[0]
            )
            == 1
        )
    finally:
        alt.close()


async def test_changed_topic_config_preserves_text_but_requires_new_confirmation(chat):
    await chat.prompt(anonymous=True)
    await chat.say("Исправление уровня")
    stale = chat.buttons["Отправить вопрос"]
    await chat.store.call(lambda c: c.sql("UPDATE talk_config SET version=version+1"))
    assert "не отправлен" in await chat.tap("Отправить вопрос")
    assert not await chat.count("talk_threads")
    await chat.tap("Регистрация и доступ")
    await chat.tap("Отправить анонимно")
    await chat.accept(chat.callback(stale))
    assert not await chat.adapter.question()
    assert not await chat.count("talk_threads")
    await chat.tap("Отправить вопрос")
    view = await chat.view(await chat.senior(), await chat.question())
    assert view["anonymous"] and view["messages"][0]["text"] == "Исправление уровня"
