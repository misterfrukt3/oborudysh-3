"""Telegram replies and photos share just one explicitly linked app question."""

from types import SimpleNamespace

import pytest
from test_bot_images import install, photo
from test_gateway import USER, tg_login, update
from test_gateway import tg as tg
from test_private_questions import chat as chat
from test_question_privacy import request

from app import talk


async def ask(chat, anonymous=False):
    session = await tg_login(chat.g, chat.http)
    assert (await request(chat, session, "ask"))["privateReplies"]
    row = await request(
        chat,
        session,
        "ask",
        {
            "topic": "registration",
            "text": "Как выбрать отдел?",
            "confirm": True,
            "anonymous": anonymous,
            "replyInBot": True,
        },
    )
    return row["number"]


def direct(chat, event, message, *, tid=None):
    event.message.reply_to_message = SimpleNamespace(
        chat=SimpleNamespace(id=tid or USER["id"]),
        from_user=SimpleNamespace(id=chat.api.id),
        message_id=message,
    )
    return event


@pytest.mark.parametrize("anonymous", [False, True])
async def test_invited_mini_app_question_can_continue_in_private_chat(chat, anonymous):
    n = await ask(chat, anonymous)
    await chat.staff(n, "note", text="Запись для команды")
    assert not await chat.adapter.question()
    await chat.staff(n, "send", text="Выбери отдел в профиле")
    await chat.store.call(talk.tick)
    assert await chat.adapter.question()
    tid, body = chat.api.send_message.call_args.args
    assert tid == USER["id"] and str(n) in body and "Запись для команды" not in body
    markup = chat.api.send_message.call_args.kwargs["reply_markup"].inline_keyboard
    assert markup[1][0].web_app.url.endswith(f"/#talk/{n}")
    await chat.accept(chat.callback(markup[0][0].callback_data))
    assert str(n) in await chat.receive()
    await chat.say("Нашла, спасибо!")
    assert await chat.count("talk_messages") == 3
    await chat.tap("Отправить ответ")
    assert await chat.count("talk_threads") == 1
    entry = (await chat.view(await chat.senior(), n))["messages"][-1]
    assert entry["text"] == "Нашла, спасибо!" and entry["source"] == "bot"


async def test_direct_reply_with_photo_keeps_number_and_only_sends_on_confirmation(chat):
    install(chat)
    n = await ask(chat)
    other = await ask(chat)
    for number in [n, other]:
        await chat.staff(number, "send", text="Пришли пример")
        await chat.receive()
    await chat.accept(direct(chat, photo("Вот пример"), 1))
    preview = await chat.receive()
    assert str(n) in preview and "1 из 5" in preview
    assert await chat.count("talk_photos") == 0
    # A reply to another staff answer must not replace a draft in progress.
    await chat.accept(direct(chat, update("Сообщение для другого диалога"), 2))
    assert "другой черновик" in await chat.receive()
    await chat.say("Пример для первого вопроса")
    await chat.tap("Отправить ответ")
    first = (await chat.view(await chat.senior(), n))["messages"][-1]
    second = (await chat.view(await chat.senior(), other))["messages"][-1]
    assert first["text"] == "Пример для первого вопроса" and len(first["photos"]) == 1
    assert second["text"] == "Пришли пример" and not second["photos"]


async def test_closed_question_accepts_explicit_reply_but_not_unbound_photos(chat):
    install(chat)
    n = await ask(chat, anonymous=True)
    await chat.staff(n, "close")
    assert "закрыто" in await chat.receive()
    for tid, receipt in [(USER["id"] + 1, 1), (USER["id"], 991)]:
        await chat.accept(direct(chat, photo(), receipt, tid=tid))
        assert "Ничего не отправлено" in await chat.receive()
        assert not await chat.count("telegram_question_draft")
    await chat.accept(direct(chat, photo(), 1))
    assert "анонимной" in await chat.receive()
    chat.api.download.assert_not_awaited()
    await chat.accept(direct(chat, update("Уточните, пожалуйста"), 1))
    assert str(n) in await chat.receive()
    await chat.tap("Отправить ответ")
    assert await chat.count("talk_threads") == 1
    assert not await chat.store.call(lambda c: c.one("SELECT closed FROM talk_threads")[0])
    assert await chat.count("talk_messages") == 2
