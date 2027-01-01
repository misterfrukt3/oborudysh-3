"""Optional Telegram attachment store. Only encrypted documents leave the server.

No environment or network initialization. A caller supplies the configured Bot and
a numeric channel. Local, unconfigured and phone-role stores never send to it.
"""

import asyncio
import io
import os
from dataclasses import dataclass

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import access, bot_queue, service, talk_media
from .common import Problem, hidden
from .talk_core import staff_access
from .talk_delivery import expire_media

ENVELOPE = 12 + 16  # nonce and GCM tag


def configure(c, channel):
    if channel is not None and (type(channel) is not int or not -(2**52) < channel < 0 or c.demo):
        raise ValueError("Нужен идентификатор отдельного закрытого канала вложений.")
    if channel is None:
        c.sql("DELETE FROM talk_media_route")
    else:
        c.sql("INSERT OR REPLACE INTO talk_media_route(id,channel) VALUES(1,?)", channel)


def _aad(channel, photo, fingerprint):
    return f"talk/v1/{channel}/{photo}/{fingerprint}".encode("ascii")


@dataclass(frozen=True, repr=False)
class Remote:
    """An internal authorization result. Never serialize this object as an HTTP response."""

    channel: int
    photo: int
    file_id: str
    secret: str
    fingerprint: str
    preview: bool
    meta: dict

    @classmethod
    def from_row(cls, row, preview, meta):
        return cls(
            row["channel"],
            row["photo"],
            row["remote_file"],
            row["secret"],
            row["fingerprint"],
            preview,
            meta,
        )


class _Bounded(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > talk_media.MAX_JPEG + ENVELOPE:
            raise ValueError("Превышен размер файла.")
        return super().write(data)


def _unpack(ref, data):
    raw = AESGCM(bytes.fromhex(ref.secret)).decrypt(
        data[:12], data[12:], _aad(ref.channel, ref.photo, ref.fingerprint)
    )
    talk_media.check_picture(raw, ref.fingerprint)
    return talk_media.data_uri(raw, ref.preview)


async def download(bot, ref):
    """Read one bounded, validated attachment. Callers must recheck access after I/O."""
    try:
        async with asyncio.timeout(10):
            with _Bounded() as buffer:
                await bot.download(ref.file_id, destination=buffer, timeout=9)
                return await asyncio.to_thread(_unpack, ref, buffer.getvalue())
    except Exception:
        raise Problem(503, "ATTACHMENT", "Сейчас снимок недоступен. Попробуй позже.") from None


async def retrieve(store, params, bot, channel, ref):
    if not bot or channel != ref.channel or store.demo:
        hidden()
    result = await download(bot, ref)
    # The session, current privileges, topic, problem status or retention may have changed.
    current = await store.call(service.execute, *params)
    if not isinstance(current, Remote) or current != ref:
        hidden()
    return {**current.meta, "image": result}


def _channel_open(c, channel):
    return bool(
        not c.demo
        and not c.one("SELECT 1 FROM staff_channel_checks WHERE done IS NULL LIMIT 1")
        and c.one("SELECT 1 FROM talk_media_route WHERE channel=?", channel)
        and (not c.links or (c.links.media == channel and bot_queue.linked(c, c.links.bot_id)))
    )


def _claim(c, channel):
    if not _channel_open(c, channel):
        return
    if talk_media.prune(c):
        c.changed()
    item = c.one(
        """SELECT a.photo,a.picture,a.fingerprint,m.thread,m.sender,p.attempts
           FROM talk_media a JOIN talk_photos p ON p.id=a.photo
           JOIN talk_messages m ON m.id=p.message
           WHERE a.channel=? AND a.state='ready' AND p.delivered IS NULL AND p.removed IS NULL
           AND p.next_attempt<=? ORDER BY p.next_attempt,p.id LIMIT 1""",
        channel,
        c.now,
    )
    if not item or not _permitted(c, item):
        return
    n = item["photo"]
    c.sql("UPDATE talk_media SET state='sending',started=? WHERE photo=?", c.wall, n)
    c.sql("UPDATE talk_photos SET attempts=attempts+1 WHERE id=?", n)
    return dict(item, started=c.wall)


def _permitted(c, item):
    t = c.one("SELECT * FROM talk_threads WHERE id=?", item["thread"])
    b = c.one("SELECT * FROM bookings WHERE id=?", t["booking_id"]) if t["booking_id"] else None
    if expire_media(c, t, b):
        c.changed()
        return
    uid = item["sender"]
    authorized = (
        (not b or access.rights(c, c.user(uid))["member"])
        if uid == t["owner"]
        else staff_access(c, t, uid)
    )
    n = item["photo"]
    if t["anonymous"] or not authorized:
        c.sql("UPDATE talk_photos SET next_attempt=? WHERE id=?", c.now + 300, n)
        return
    return True


def _before_send(c, item, channel):
    """Revalidate after preparing the file. No request has left the worker yet."""
    n = item["photo"]
    if not c.one(
        """SELECT 1 FROM talk_media a JOIN talk_photos p ON p.id=a.photo
           JOIN talk_messages m ON m.id=p.message
           WHERE a.photo=? AND a.channel=? AND a.fingerprint=? AND a.state='sending'
           AND a.started=? AND p.attempts=? AND p.delivered IS NULL AND p.removed IS NULL
           AND m.thread=? AND m.sender=?""",
        n,
        channel,
        item["fingerprint"],
        item["started"],
        item["attempts"] + 1,
        item["thread"],
        item["sender"],
    ):
        return False
    if _channel_open(c, channel) and _permitted(c, item):
        return True
    # Undo the claim atomically. Preserve the bytes and original due time on
    # a channel pause. A sender who lost access keeps the separate rights delay.
    if c.sql("UPDATE talk_media SET state='ready',started=NULL WHERE photo=?", n).rowcount:
        c.sql("UPDATE talk_photos SET attempts=? WHERE id=?", item["attempts"], n)
        c.changed()
    return False


def _finish(c, item, channel, state, receipt, delay):
    n = item["photo"]
    if not c.one(
        "SELECT 1 FROM talk_media WHERE photo=? AND state='sending' AND channel=? AND fingerprint=?",
        n,
        channel,
        item["fingerprint"],
    ):
        if receipt:
            c.sql("INSERT OR IGNORE INTO talk_media_cleanup VALUES(?,?,?)", channel, receipt[0], c.now)
        return
    if receipt:
        c.sql(
            """UPDATE talk_media SET state='stored',picture=NULL,started=NULL,remote_id=?,
               remote_file=?,secret=? WHERE photo=?""",
            *receipt,
            n,
        )
        c.sql("UPDATE talk_photos SET delivered=? WHERE id=?", c.now, n)
    else:
        c.sql("UPDATE talk_media SET state=?,started=NULL WHERE photo=?", state, n)
        c.sql("UPDATE talk_photos SET next_attempt=? WHERE id=?", c.now + delay, n)
    c.changed()


async def deliver_one(store, bot, channel: int | None) -> bool:
    """Send at most one file. Claim is committed before I/O, only a definite failure is retried."""
    if not bot or type(channel) is not int or channel >= 0 or store.demo:
        return False
    item = await store.call(_claim, channel)
    if not item:
        return False
    submitted = False
    receipt = None
    delay = min(3600, 15 * (2 ** min(8, item["attempts"])))
    state = "review"
    try:
        async with asyncio.timeout(25):
            chat = await bot.get_chat(channel)
            if (
                chat.id != channel
                or chat.type != "channel"
                or chat.username
                or getattr(chat, "active_usernames", None)
            ):
                raise ValueError("Хранилище должно быть закрытым каналом.")
            raw = item["picture"]
            await asyncio.to_thread(talk_media.check_picture, raw, item["fingerprint"])
            key = AESGCM.generate_key(bit_length=256)
            nonce = os.urandom(12)
            document = nonce + AESGCM(key).encrypt(
                nonce, raw, _aad(channel, item["photo"], item["fingerprint"])
            )
            if not await store.call(_before_send, item, channel):
                return True
            submitted = True
            response = await bot.send_document(
                chat_id=channel,
                document=BufferedInputFile(document, filename="attachment.bin"),
                disable_notification=True,
                protect_content=True,
            )
            if (
                response.chat.id != channel
                or not response.document
                or not response.document.file_id
                or not response.message_id
                or response.document.file_size != len(document)
            ):
                raise ValueError("Не удалось подтвердить загрузку.")
            receipt = (response.message_id, response.document.file_id, key.hex())
    except TelegramRetryAfter as exc:
        delay = max(delay, int(exc.retry_after))
        state = "ready"
    except (TelegramBadRequest, TelegramForbiddenError, ValueError, Problem):
        pass
    except Exception:
        if not submitted:
            state = "ready"
    await store.call(_finish, item, channel, state, receipt, delay)
    return True
