"""Show one external support photo, only from the author's original private answer."""

import re

from aiogram.types import BufferedInputFile

from . import bot_queue, talk_channel, talk_delivery, talk_media
from .common import Problem, hidden, packed


def buttons(c, message):
    """An attachment may still be reaching the private store when its text is sent."""
    if not message or c.demo:
        return []
    photos = c.all(
        """SELECT p.slot,p.id AS photo,t.id,t.closed,t.related FROM talk_messages m
           JOIN talk_threads t ON t.id=m.thread AND t.anonymous=0 AND t.booking_id IS NULL
           JOIN talk_photos p ON p.message=m.id AND p.removed IS NULL AND p.sample IS NULL
               AND p.slot BETWEEN 1 AND 5
           JOIN talk_media a ON a.photo=p.id AND a.owner=m.sender AND a.thread=t.id
               AND a.booking IS NULL AND a.private=0 AND a.state!='lost'
           WHERE m.id=? AND m.private=0 AND m.sender!=t.owner ORDER BY p.slot""",
        message,
    )
    if photos and (expires := talk_delivery.expiration(c, photos[0], None)) and expires <= c.now:
        return []
    return [(f"Показать фото {row['slot']}", f"qh:picture:{row['photo']}") for row in photos]


def _source(c, tid, answer, picture):
    # A reply receipt alone establishes the thread, not which message contained
    # the particular attachment. Resolve the original delivery in the same chat.
    return c.one(
        """SELECT t.id AS thread,t.owner,p.slot FROM telegram_question_receipts r
           JOIN telegram_question_links l ON l.thread=r.thread AND l.telegram_id=r.telegram_id
           JOIN test_guests g ON g.telegram_id=r.telegram_id
           JOIN bot_delivery d ON d.message=r.message AND d.chat=r.telegram_id
               AND d.kind='question' AND d.status='sent'
           JOIN telegram_question_queue q ON q.id=json_extract(d.body,'$.id')
               AND q.telegram_id=r.telegram_id AND q.delivered IS NOT NULL AND q.discarded IS NULL
           JOIN talk_delivery a ON a.id=q.delivery AND a.thread=r.thread AND a.audience='author'
           JOIN talk_threads t ON t.id=a.thread AND t.owner=a.recipient
               AND t.booking_id IS NULL AND t.anonymous=0
           JOIN users u ON u.id=t.owner AND u.telegram_id=r.telegram_id
           JOIN talk_messages m ON m.id=a.message AND m.thread=t.id AND m.private=0 AND m.sender!=t.owner
           JOIN talk_photos p ON p.message=m.id AND p.slot BETWEEN 1 AND 5 AND p.sample IS NULL
           WHERE r.telegram_id=? AND r.message=? AND p.id=?""",
        tid,
        answer,
        picture,
    )


def request(c, query, update_id):
    match = re.fullmatch(r"qh:picture:([1-9][0-9]{0,15})", query.data)
    answer = getattr(query.message, "message_id", None)
    if c.demo or not match or type(answer) is not int or not 0 < answer < 2**53:
        return
    tid = query.from_user.id
    picture = int(match[1])
    if not _source(c, tid, answer, picture):
        return
    # A picture request neither owns a nonce nor replaces an unrelated draft.
    c.sql(
        """INSERT OR IGNORE INTO telegram_question_queue(telegram_id,update_id,prompt)
           VALUES(?,?,?)""",
        tid,
        update_id,
        packed({"picture": picture, "answer": answer}),
    )


def prompt(c, tid, request):
    row = _source(c, tid, request["answer"], request["picture"])
    if not row:
        return None
    return {
        **request,
        "thread": row["thread"],
        "message": f"Обращение №{row['thread']} · Фото {row['slot']}",
    }


def _read(c, item, bot_id, channel):
    tid = item["telegram_id"]
    if not bot_queue.linked(c, bot_id) or not c.one(
        """SELECT 1 FROM bot_delivery d
           JOIN telegram_question_queue q ON q.id=json_extract(d.body,'$.id') AND q.telegram_id=d.chat
           WHERE d.id=? AND d.attempts=? AND d.status='sending' AND d.kind='question' AND d.chat=?
             AND q.id=? AND q.discarded IS NULL AND q.delivered IS NULL
             AND json_extract(q.prompt,'$.answer')=? AND json_extract(q.prompt,'$.picture')=?""",
        item["claim"],
        item["attempt"],
        tid,
        item["id"],
        item["answer"],
        item["picture"],
    ):
        hidden()
    row = _source(c, tid, item["answer"], item["picture"])
    if not row or row["thread"] != item["thread"]:
        hidden()
    c.signed_in(row["owner"])
    try:
        source = talk_delivery.photo(c, item["picture"])
    except Problem as exc:
        if exc.status == 404:
            return None  # The original recipient may still ask for a new copy.
        raise
    if isinstance(source, talk_channel.Remote):
        if source.channel != channel or not talk_channel._channel_open(c, channel):
            hidden()
    elif c.links:
        hidden()  # No local fallback on a connected installation.
    return source


async def prepare(store, bot, gateway, item):
    """Never put a file, file_id, channel address or employee identity in either queue."""

    async def read():
        channel = gateway.talk_channel
        current = await store.call(_read, item, bot.id, channel)
        if (
            gateway.bot is not bot
            or not gateway.live
            or gateway.links != store.links
            or gateway.talk_channel != channel
        ):
            hidden()
        return current

    ref = await read()
    if isinstance(ref, talk_channel.Remote):
        try:
            image = await talk_channel.download(bot, ref)
        except Problem:
            image = None
        if await read() != ref:
            hidden()
    else:
        image = ref.get("image") if ref else None
    if not image:
        return None
    return BufferedInputFile(talk_media.decode(image), filename="photo.jpg")
