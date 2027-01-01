"""08.07, 08.09, 08.11. Real queue and synthetic images, no external bot or channel."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import test_connected as connected
from aiogram.exceptions import TelegramRetryAfter
from test_connected import lab as lab
from test_gateway import NOW, USER, tg_login, update
from test_gateway import tg as tg
from test_private_questions import chat as chat
from test_question_privacy import request
from test_question_replies import ask, direct
from test_talk_media import CHANNEL, FakeBot, picture, uri

from app import talk, talk_channel, talk_media, telegram


def install(chat):
    def receipt(tid, photo, **kwargs):
        return SimpleNamespace(
            message_id=1000 + chat.api.send_photo.await_count, chat=SimpleNamespace(id=tid)
        )

    chat.api.send_photo = AsyncMock(side_effect=receipt)
    chat.api.download = AsyncMock()


async def attach(chat, n, *, count=1, private=False, text=""):
    employee = await chat.senior()
    images = [picture(color=(35, 40 + i * 30, 200)) for i in range(count)]

    def stage(c):
        c.signed_in(employee)
        return [
            {
                "upload": talk_media.stage(c, {"thread": n, "private": private, "image": uri(raw)})[
                    "number"
                ]
            }
            for raw in images
        ]

    photos = await chat.store.call(stage)
    await chat.staff(n, "note" if private else "send", text=text, photos=photos)
    await chat.store.call(talk.tick)
    return [talk_media.normalize(raw) for raw in images]


def click(conversation, value, message=1, **kwargs):
    event = conversation.callback(value, **kwargs)
    event.callback_query.message.message_id = message
    return event


async def queued(chat):
    return await chat.store.call(
        lambda c: c.all(
            "SELECT prompt FROM telegram_question_queue WHERE delivered IS NULL AND discarded IS NULL"
        )
    )


async def test_one_of_five_only_on_author_click_and_direct_reply_to_the_image(chat):
    install(chat)
    n = await ask(chat)
    photos = await attach(chat, n, count=5)
    assert "Получена фотография" in await chat.receive()
    assert list(chat.buttons) == [
        "Ответить",
        "Открыть Оборудыш",
        *(f"Показать фото {i}" for i in range(1, 6)),
    ]
    assert not await chat.adapter.question()
    chat.api.send_photo.assert_not_awaited()
    choice = chat.buttons["Показать фото 4"]
    await chat.accept(click(chat, choice))
    await chat.adapter.accept([chat.last])
    pending = await queued(chat)
    assert len(pending) == 1
    assert json.loads(pending[0][0]) == {"picture": int(choice.split(":")[2]), "answer": 1}
    assert await chat.adapter.question()
    await chat.adapter.accept([chat.last])
    assert not await chat.adapter.question()
    chat.api.send_photo.assert_awaited_once()
    chat.api.download.assert_not_awaited()
    (tid, file), options = chat.api.send_photo.call_args
    assert tid == USER["id"] and file.data == photos[3]
    assert file.filename == "photo.jpg" and b"TEST-CAMERA-SECRET" not in file.data
    assert options["protect_content"] is True
    assert options["caption"] == f"Обращение №{n} · Фото 4"
    buttons = options["reply_markup"].inline_keyboard
    assert buttons[0][0].text == "Ответить" and buttons[0][0].callback_data == f"qh:reply:{n}"
    assert buttons[1][0].web_app.url == f"{chat.g.origin}/#talk/{n}"
    assert await chat.count("talk_media") == 5
    assert await chat.count("telegram_question_receipts") == 2
    await chat.accept(direct(chat, update("Это четвёртая фотография"), 1001))
    assert str(n) in await chat.receive()
    await chat.tap("Отправить ответ")
    assert (await chat.view(await chat.senior(), n))["messages"][-1][
        "text"
    ] == "Это четвёртая фотография"
    assert await chat.count("talk_threads") == 1


async def test_bot_question_photo_does_not_replace_another_draft(chat):
    install(chat)
    await chat.prompt()
    await chat.say("Как открыть заявку?")
    await chat.tap("Отправить вопрос")
    n = await chat.question()
    await attach(chat, n, text="Вот пример")
    assert "Вот пример" in await chat.receive()
    answer = chat.api.send_message.await_count
    choice = chat.buttons["Показать фото 1"]
    await chat.prompt()
    await chat.say("Второй вопрос")
    confirm = chat.buttons["Отправить вопрос"]

    async def draft():
        return await chat.store.call(lambda c: tuple(c.one("SELECT * FROM telegram_question_draft")))

    before = await draft()
    await chat.accept(click(chat, choice, answer))
    assert await chat.adapter.question()
    chat.api.send_photo.assert_awaited_once()
    assert await draft() == before
    await chat.accept(chat.callback(confirm))
    await chat.receive()
    assert await chat.count("talk_threads") == 2


async def test_only_exact_private_answer_and_recipient_can_request_its_photo(chat):
    install(chat)
    first, other = await ask(chat), await ask(chat)
    await attach(chat, first, private=True, text="Для сотрудников")
    hidden = await chat.store.call(lambda c: c.one("SELECT id FROM talk_photos")[0])
    assert not await chat.adapter.question()
    await attach(chat, first)
    await chat.receive()
    first_choice = chat.buttons["Показать фото 1"]
    await attach(chat, first)
    await chat.receive()
    second_choice = chat.buttons["Показать фото 1"]
    await attach(chat, other)
    await chat.receive()
    other_choice = chat.buttons["Показать фото 1"]
    stranger = USER["id"] + 20
    await chat.store.call(telegram.admit, {**USER, "id": stranger}, "manual")
    for event in (
        click(chat, first_choice, 2),  # another answer in the same thread
        click(chat, second_choice, 1),
        click(chat, other_choice, 1),
        click(chat, first_choice, 3),
        click(chat, f"qh:picture:{hidden}"),
        click(chat, first_choice, 9999),
        click(chat, first_choice, tid=stranger),
        click(chat, first_choice, chat="group"),
        click(chat, "qh:picture:0"),
        click(chat, "qh:picture:" + "1" * 25),
        chat.callback(first_choice),
    ):
        await chat.accept(event)
    assert not await queued(chat)
    assert not await chat.adapter.question()
    chat.api.send_photo.assert_not_awaited()
    assert await chat.count("telegram_question_draft") == 0


async def test_unlinked_simulation_and_anonymous_answer_have_no_picture_actions(chat):
    install(chat)
    session = await tg_login(chat.g, chat.http)
    data = {"topic": "other", "text": "Тестовая тема", "confirm": True}
    ordinary = await request(chat, session, "ask", data)
    simulated = await request(chat, session, "bot", {"action": "ask", "data": data})
    for row in (ordinary, simulated):
        await attach(chat, row["number"])
    assert not await chat.count("telegram_question_links")
    assert not await chat.adapter.question()
    n = await ask(chat, anonymous=True)
    await chat.staff(n, "send", text="Только текст")
    await chat.receive()
    assert list(chat.buttons) == ["Ответить", "Открыть Оборудыш"]
    pic = await chat.store.call(lambda c: c.one("SELECT id FROM talk_photos")[0])
    await chat.accept(click(chat, f"qh:picture:{pic}"))
    assert not await chat.adapter.question()
    chat.api.send_photo.assert_not_awaited()


@pytest.mark.parametrize("reason", ["expired", "removed", "unlinked", "private", "anonymous"])
async def test_pending_photo_rechecks_retention_and_visibility(chat, reason):
    install(chat)
    n = await ask(chat)
    await attach(chat, n)
    await chat.receive()
    choice = chat.buttons["Показать фото 1"]
    if reason == "expired":
        await chat.staff(n, "close")
        await chat.receive()
    await chat.accept(click(chat, choice))
    if reason == "expired":
        chat.store.clock = lambda: NOW + 370 * 86400 * 5
    else:
        sql = {
            "removed": f"UPDATE talk_photos SET removed={NOW}",
            "unlinked": "DELETE FROM telegram_question_links",
            "private": "UPDATE talk_messages SET private=1",
            "anonymous": "UPDATE talk_threads SET anonymous=1",
        }[reason]
        await chat.store.call(lambda c: c.sql(sql))
    if reason in ("expired", "removed"):
        assert "недоступно" in await chat.receive()
    else:
        assert not await chat.adapter.question()
    assert not await queued(chat)
    chat.api.send_photo.assert_not_awaited()
    chat.api.download.assert_not_awaited()


async def test_connected_store_sends_only_one_protected_copy_to_the_author_on_request(lab):
    archive = FakeBot()
    lab.run(talk_channel.configure, connected.MEDIA)
    lab.bot.download = AsyncMock(side_effect=archive.download)
    req = {"topic": "registration", "text": "Где выбрать отдел?", "confirm": True}
    n = lab.as_user(connected.USER, talk.command, "POST", ["ask"], req)["number"]
    raw = picture()
    attachment = lab.as_user(connected.SENIOR, talk_media.stage, {"thread": n, "image": uri(raw)})
    reply = {
        "version": lab.scalar("SELECT version FROM talk_threads WHERE id=?", n),
        "action": "send",
        "photos": [{"upload": attachment["number"]}],
    }
    lab.as_user(connected.SENIOR, talk.command, "POST", [str(n)], reply)
    assert await talk_channel.deliver_one(lab.store, archive, connected.MEDIA)
    lab.run(talk.tick)
    await lab.all()
    assert await lab.adapter.question()
    assert not await lab.adapter.question()
    lab.bot.send_photo.assert_not_awaited()
    lab.bot.download.assert_not_awaited()
    answer = lab.bot.messages[-1]
    assert answer[0] == connected.USER and "Получена фотография" in answer[1]
    action = connected.buttons(answer)["Показать фото 1"].callback_data
    click = lab.event("", connected.USER, key=action)
    click.callback_query.message.message_id = lab.bot.number
    await lab.adapter.accept([click])
    assert await lab.adapter.question()
    lab.run(talk.tick)
    await lab.all()
    assert not await lab.adapter.question()
    lab.bot.download.assert_awaited_once()
    lab.bot.send_photo.assert_awaited_once()
    (recipient, file), options = lab.bot.send_photo.call_args
    assert recipient == connected.USER and file.data == talk_media.normalize(raw)
    assert options["protect_content"] and options["caption"] == f"Обращение №{n} · Фото 1"
    assert lab.scalar("SELECT picture FROM talk_media") is None


async def test_expired_before_notice_does_not_offer_an_unavailable_picture(chat):
    install(chat)
    n = await ask(chat)
    await attach(chat, n)
    await chat.staff(n, "close")
    chat.store.clock = lambda: NOW + 370 * 86400 * 5
    assert "Получена фотография" in await chat.receive()
    assert set(chat.buttons) == {"Ответить", "Открыть Оборудыш"}
    chat.api.send_photo.assert_not_awaited()


@pytest.mark.parametrize(
    "change", ["none", "unlink", "remove", "channel", "gateway", "stop", "download_error"]
)
async def test_remote_photo_rechecks_recipient_and_channel_after_download(chat, change):
    install(chat)
    n = await ask(chat)
    archive = FakeBot()
    await chat.store.call(talk_channel.configure, CHANNEL)
    chat.g.talk_channel = CHANNEL
    expected = await attach(chat, n)
    # Text can reach the recipient before the separate upload to the private store.
    await chat.receive()
    choice = chat.buttons["Показать фото 1"]
    await chat.accept(click(chat, choice))
    assert "недоступно" in await chat.receive()
    chat.api.download.assert_not_awaited()
    chat.api.send_photo.assert_not_awaited()
    assert await talk_channel.deliver_one(chat.store, archive, CHANNEL)
    assert await chat.store.call(lambda c: c.one("SELECT picture FROM talk_media")[0]) is None

    async def download(*args, **kwargs):
        if change == "download_error":
            raise TimeoutError("provider details should stay private")
        await archive.download(*args, **kwargs)
        if change == "unlink":
            await chat.store.call(lambda c: c.sql("DELETE FROM telegram_question_links"))
        elif change == "remove":
            await chat.store.call(lambda c: c.sql("UPDATE talk_photos SET removed=?", c.now))
        elif change == "channel":
            await chat.store.call(talk_channel.configure, None)
        elif change == "gateway":
            chat.g.talk_channel = None
        elif change == "stop":
            chat.g.live = False

    chat.api.download.side_effect = download
    await chat.accept(click(chat, choice))
    assert await chat.adapter.question()
    chat.api.download.assert_awaited_once()
    assert not await queued(chat)
    assert not await chat.adapter.question()
    if change == "none":
        chat.api.send_photo.assert_awaited_once()
        (tid, file), options = chat.api.send_photo.call_args
        assert tid == USER["id"] and file.data == expected[0]
        assert options["protect_content"] and options["caption"] == f"Обращение №{n} · Фото 1"
    else:
        chat.api.send_photo.assert_not_awaited()
    if change == "download_error":
        assert "недоступно" in chat.api.send_message.call_args.args[1]
        assert "provider" not in chat.api.send_message.call_args.args[1]
    else:
        assert chat.api.send_message.await_count == 2
    rows = await chat.store.call(lambda c: c.all("SELECT body FROM bot_delivery WHERE kind='question'"))
    assert all(set(json.loads(row[0])) == {"id"} for row in rows)


@pytest.mark.parametrize("retry", ["success", "revoke", "uncertain"])
async def test_failed_send_uses_existing_delivery_rules_and_checks_again(chat, retry):
    install(chat)
    n = await ask(chat)
    await attach(chat, n)
    await chat.receive()
    await chat.accept(click(chat, chat.buttons["Показать фото 1"]))
    send = chat.api.send_photo
    receipt = send.side_effect
    send.side_effect = (
        TimeoutError()
        if retry == "uncertain"
        else TelegramRetryAfter(method=None, message="slow", retry_after=45)
    )
    assert await chat.adapter.question()
    assert not await chat.adapter.question()
    send.assert_awaited_once()
    send.side_effect = receipt
    if retry == "revoke":
        await chat.store.call(lambda c: c.sql("DELETE FROM telegram_question_links"))
    chat.store.clock = lambda: NOW + 60
    assert await chat.adapter.question() is (retry == "success")
    assert not await chat.adapter.question()
    assert send.await_count == (2 if retry == "success" else 1)
    state = await chat.store.call(
        lambda c: c.one("SELECT status FROM bot_delivery WHERE kind='question' ORDER BY id DESC")[0]
    )
    assert state == {"success": "sent", "revoke": "skipped", "uncertain": "check"}[retry]
