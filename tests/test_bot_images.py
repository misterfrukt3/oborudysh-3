"""Private Telegram photos, tested at the Bot API boundary without an external account."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from test_gateway import NOW, update
from test_gateway import tg as tg
from test_private_questions import chat as chat

from app import private_questions, telegram
from app.talk_media import RAW_LIMIT


def image(content=(35, 92, 250)):
    with BytesIO() as data:
        Image.new("RGB", (192, 154), content).save(data, format="JPEG", comment=b"PRIVATE-METADATA")
        return data.getvalue()


def photo(caption="", *, size=None, tid=None):
    item = update("", **({"tid": tid} if tid else {}))
    item.message.photo = [SimpleNamespace(file_id="bot-input-only", file_size=size)]
    item.message.caption = caption
    return item


def install(chat, raw=None):
    def fetch(file_id, *, destination, timeout):
        assert file_id == "bot-input-only"
        destination.write(raw if raw is not None else image())

    chat.api.download = AsyncMock(side_effect=fetch)


async def test_real_private_photo_delivered_once_only_after_explicit_confirmation(chat):
    install(chat)
    await chat.prompt()
    event = photo("Освещение в студии")
    await chat.accept(event)
    assert "1 из 5" in await chat.receive()
    await chat.adapter.accept([event])
    chat.api.download.assert_awaited_once()
    assert await chat.count("talk_threads") == 0
    draft = await chat.store.call(lambda c: c.one("SELECT * FROM talk_media"))
    assert not draft["photo"] and b"PRIVATE-METADATA" not in draft["picture"]
    assert "bot-input-only" not in await chat.store.call(
        lambda c: c.one("SELECT data FROM telegram_question_draft")[0]
    )
    await chat.tap("Отправить вопрос")
    assert await chat.count("talk_photos") == await chat.count("talk_media") == 1
    assert await chat.store.call(lambda c: c.one("SELECT photo FROM talk_media")[0])
    number = await chat.question()
    first = (await chat.view(await chat.senior(), number))["messages"][0]
    assert first["text"] == "Освещение в студии"
    assert len(first["photos"]) == 1
    await chat.tap("Ответить")
    await chat.accept(photo())
    await chat.receive()
    await chat.tap("Отправить ответ")
    assert await chat.count("talk_threads") == 1 and await chat.count("talk_photos") == 2


async def test_private_photos_never_fetched_for_foreign_or_anonymous_or_expired_draft(chat):
    install(chat)
    await chat.accept(photo(tid=888800))
    await chat.accept(photo())
    await chat.receive()
    await chat.prompt(anonymous=True)
    await chat.accept(photo())
    assert "анонимной" in await chat.receive()
    await chat.say("/cancel")
    await chat.prompt()
    chat.store.clock = lambda: NOW + private_questions.LIFETIME + 1
    await chat.accept(photo())
    chat.api.download.assert_not_awaited()
    assert await chat.count("talk_media") == 0


@pytest.mark.parametrize("exit_mode", ["remove", "cancel", "anonymous", "expire"])
async def test_private_photo_discarded_in_all_exit_paths(chat, exit_mode):
    install(chat)
    await chat.prompt()
    await chat.accept(photo("Оставь текст"))
    await chat.receive()
    if exit_mode == "remove":
        await chat.tap("Убрать снимки")
    if exit_mode == "cancel":
        await chat.say("/cancel")
    if exit_mode == "anonymous":
        await chat.tap("Изменить анонимность")
        await chat.tap("Отправить анонимно")
        await chat.tap("Отправить вопрос")
        assert await chat.count("talk_photos") == 0
    if exit_mode == "expire":
        chat.store.clock = lambda: NOW + private_questions.LIFETIME + 1
        await chat.adapter.question()
    assert await chat.count("talk_media") == 0


async def test_private_album_limit_preserves_order_and_last_caption(chat):
    install(chat)
    await chat.prompt()
    start = await chat.store.call(telegram.cursor, chat.api.id)
    album = [photo("Ручка" if not i else "") for i in range(6)]
    for i, event in enumerate(album):
        event.update_id = start + i
    await chat.adapter.accept(album)
    assert "пять" in await chat.receive()
    assert chat.api.download.await_count == 5
    await chat.tap("Отправить вопрос")
    assert await chat.count("talk_photos") == 5
    assert await chat.store.call(lambda c: c.one("SELECT body FROM talk_messages")[0]) == "Ручка"


async def test_invalid_images_and_loss_keep_draft(chat):
    install(chat, b"wrong type")
    await chat.prompt()
    await chat.say("Исходный текст")
    await chat.accept(photo("Новая подпись", size=RAW_LIMIT + 1))
    await chat.receive()
    chat.api.download.assert_not_awaited()
    await chat.accept(photo("Новая подпись"))
    assert "не добавлен" in await chat.receive()
    chat.api.download.side_effect = TimeoutError("do not echo")
    await chat.accept(photo())
    assert "do not echo" not in await chat.receive()
    assert await chat.count("talk_media") == 0
    await chat.tap("Отправить вопрос")
    assert (
        await chat.store.call(lambda c: c.one("SELECT body FROM talk_messages")[0]) == "Исходный текст"
    )
