"""09.13. Only the connected runner supplies the channel adapter."""

from __future__ import annotations

import asyncio
import logging

from . import bot_queue
from .booking_core import name
from .common import conflict

LABELS = {"work": "рабочий канал", "history": "история", "media": "вложения"}
TIMEOUT = 10
# Longer than both the mutation and the subsequent verification. A recovered
# mutation is only ever inspected; its outcome is not inferred from a timeout.
GRACE = 60


def before_rebind(c):
    if c.one("SELECT 1 FROM staff_channel_checks WHERE done IS NULL LIMIT 1"):
        conflict("Сначала заверши проверку доступа бывших администраторов к каналам.")


def review(c, uid):
    """The card and the confirmation transaction use the same live state."""
    row = c.one(
        """SELECT t.id, EXISTS (
               SELECT 1 FROM staff_channel_cleanup q
               WHERE q.check_id=t.id AND q.state IN ('pending','removing')
           ) AS automatic
           FROM staff_channel_checks t WHERE t.user_id=? AND t.done IS NULL""",
        uid,
    )
    if not row:
        return None, None
    # Checks from earlier versions have no channel snapshot and remain manual.
    return row["id"], "automatic" if row["automatic"] else "manual"


def ensure_idle(c, check):
    if c.one(
        """SELECT 1 FROM staff_channel_cleanup
           WHERE check_id=? AND state='removing' AND started>?""",
        check,
        c.wall - GRACE,
    ):
        conflict("Бот проверяет исключение из канала. Повтори действие через минуту.")


def _channels(links):
    # The current choice may be in the allowed set already. Never use a
    # channel name to address a request, or accept a destination from a client.
    work = dict.fromkeys(channel for channel, _ in getattr(links, "work_channels", ()))
    if links.work is not None:
        work[links.work] = None
    channels = {("work" if i == 1 else f"work:{i}"): channel for i, channel in enumerate(work, 1)}
    for slot in ("history", "media"):
        channel = getattr(links, slot)
        if channel is not None and channel not in channels.values():
            channels[slot] = channel
    return channels


def _label(slot):
    if slot.startswith("work:"):
        return f"рабочий канал №{slot.split(':')[1]}"
    return LABELS[slot]


def _manual(c, uid, check, channels=""):
    c.seniors(
        f"channel-check:{check}",
        f"Проверь доступ к служебным каналам · {name(c, uid)}.{channels} "
        "Если полномочия сняты, исключи бывшего администратора и подтверди проверку в карточке.",
        f"people/{uid}",
    )


def schedule(c, user, action):
    """Called before the grant change, in the same writer transaction."""
    uid = user["id"]
    row = c.sql(
        "INSERT OR IGNORE INTO staff_channel_checks(user_id,created,actor,generation) VALUES(?,?,?,?)",
        uid,
        c.now,
        c.uid,
        user["version"] + 1,
    )
    if not row.rowcount:
        # A previous manual task has no trustworthy list of historical channels.
        return
    check = row.lastrowid
    links = c.links
    member = user["telegram_id"]
    if (
        action not in ("rights", "archive")
        or c.demo
        or c.preview_user is not None
        or not links
        or not bot_queue.linked(c, links.bot_id)
        or not 0 < member < 2**52
        or member == links.bot_id
        or bot_queue.target(c, uid) != member
    ):
        _manual(c, uid, check)
        return
    channels = _channels(links)
    if any(type(n) is not int or not -(2**52) < n < 0 for n in channels.values()):
        _manual(c, uid, check)
        return
    if not channels:
        c.sql("UPDATE staff_channel_checks SET done=? WHERE id=?", c.now, check)
        c.audit(uid, "Служебные каналы не подключены")
        return
    for slot, channel in channels.items():
        c.sql(
            """INSERT INTO staff_channel_cleanup(check_id,slot,channel,bot_id,member)
               VALUES(?,?,?,?,?)""",
            check,
            slot,
            channel,
            links.bot_id,
            member,
        )


def _active(g, links):
    return bool(
        links
        and g.live
        and g.links == links
        and g.bot
        and type(g.bot.id) is int
        and g.bot.id == links.bot_id
    )


def _next(c, links):
    if c.demo or c.links != links or not bot_queue.linked(c, links.bot_id):
        return None
    row = c.one(
        """SELECT q.*, t.user_id, t.generation FROM staff_channel_cleanup q
           JOIN staff_channel_checks t ON t.id=q.check_id
           WHERE t.done IS NULL AND q.state IN ('pending','removing')
           AND (q.started IS NULL OR q.started<=?) ORDER BY q.check_id,q.slot LIMIT 1""",
        c.wall - GRACE,
    )
    if not row:
        return None
    job = dict(row)
    return job, _eligible(c, job, links)


def _current(c, job):
    return c.one(
        """SELECT 1 FROM staff_channel_cleanup q JOIN staff_channel_checks t ON t.id=q.check_id
           WHERE q.check_id=? AND q.slot=? AND q.state=? AND q.channel=? AND q.member=?
           AND q.bot_id=? AND t.done IS NULL AND t.user_id=? AND t.generation=?""",
        job["check_id"],
        job["slot"],
        job["state"],
        job["channel"],
        job["member"],
        job["bot_id"],
        job["user_id"],
        job["generation"],
    )


def _eligible(c, job, links):
    if c.demo or not c.links or c.links != links or not bot_queue.linked(c, job["bot_id"]):
        return False
    saved = dict(
        c.all("SELECT slot,channel FROM staff_channel_cleanup WHERE check_id=?", job["check_id"])
    )
    user = c.user(job["user_id"])
    return bool(
        saved == _channels(links)
        and user
        and user["staff"] == "none"
        and user["version"] >= job["generation"]
        and 0 < job["member"] < 2**52
        and job["member"] != job["bot_id"]
        and bot_queue.target(c, job["user_id"]) == job["member"]
    )


def _start(c, job, links):
    """One durable claim immediately before the single external side effect."""
    if job["state"] != "pending" or not _current(c, job) or not _eligible(c, job, links):
        return None
    c.sql(
        """UPDATE staff_channel_cleanup SET state='removing',started=?
           WHERE check_id=? AND slot=?""",
        c.wall,
        job["check_id"],
        job["slot"],
    )
    return c.wall


def _record(c, job, links, reason):
    if not _current(c, job):
        return
    uid, check = job["user_id"], job["check_id"]
    if not _eligible(c, job, links):
        reason = "changed"
    state = "clear" if reason == "absent" else "manual"
    c.sql(
        "UPDATE staff_channel_cleanup SET state=?,result=? WHERE check_id=? AND slot=?",
        state,
        reason,
        check,
        job["slot"],
    )
    c.audit(uid, "Проверка служебного канала", {"channel": _label(job["slot"]), "result": reason})
    rows = c.all("SELECT slot,state FROM staff_channel_cleanup WHERE check_id=?", check)
    if any(r["state"] in ("pending", "removing") for r in rows):
        return
    manual = [_label(r["slot"]) for r in rows if r["state"] == "manual"]
    if manual:
        _manual(c, uid, check, " Нужна ручная проверка — " + ", ".join(manual) + ".")
    else:
        c.sql("UPDATE staff_channel_checks SET done=? WHERE id=? AND done IS NULL", c.now, check)
        c.audit(uid, "Подтверждено отсутствие в служебных каналах")


async def _inspect(bot, job):
    channel, member = job["channel"], job["member"]
    try:
        async with asyncio.timeout(TIMEOUT):
            chat = await bot.get_chat(chat_id=channel)
            if (
                chat.id != channel
                or chat.type != "channel"
                or chat.username
                or getattr(chat, "active_usernames", None)
            ):
                return "channel"
            me = await bot.get_chat_member(chat_id=channel, user_id=job["bot_id"])
            if (
                me.user.id != job["bot_id"]
                or me.user.is_bot is not True
                or me.status != "administrator"
            ):
                return "permissions"
            target = await bot.get_chat_member(chat_id=channel, user_id=member)
            if target.user.id != member or target.user.is_bot is not False:
                return "identity"
            if target.status in ("left", "kicked"):
                return "absent"
            if target.status != "member":
                return "protected"
            if me.can_restrict_members is not True:
                return "permissions"
            return "member"
    except Exception:
        # Transport exceptions may contain credentials or private channel details.
        return "unavailable"


async def run_once(store, g):
    """Inspect one channel. No write transaction spans an await of the adapter."""
    links = store.links
    if store.demo or not _active(g, links):
        return False
    candidate = await store.snapshot(_next, links)
    if not candidate:
        return False
    job, eligible = candidate
    if not eligible:
        await store.call(_record, job, links, "changed")
        return True
    if not _active(g, links):
        return False
    bot = g.bot
    result = await _inspect(bot, job)
    if result == "member" and job["state"] == "pending":
        if not _active(g, links) or g.bot is not bot:
            return False
        started = await store.call(_start, job, links)
        if started is None:
            await store.call(_record, job, links, "changed")
            return True
        job["state"] = "removing"
        # A suspended worker must never act on an expired claim. The senior
        # can restore the grant or close the check once the grace period ends.
        if (
            not _active(g, links)
            or g.bot is not bot
            or store.links != links
            or not 0 <= int(store.clock()) - started < GRACE - TIMEOUT
        ):
            return False
        try:
            async with asyncio.timeout(TIMEOUT):
                # Bot API unbanChatMember with only_if_banned=False removes a
                # present member in one call, without leaving a permanent ban.
                await bot.unban_chat_member(
                    chat_id=job["channel"], user_id=job["member"], only_if_banned=False
                )
        except Exception:
            pass  # The request may have succeeded. Confirm actual membership below.
        if not _active(g, links) or g.bot is not bot:
            return False
        result = await _inspect(bot, job)
    await store.call(_record, job, links, result)
    return True


async def run(store, g):
    warned = False
    while g.live:
        try:
            processed = await run_once(store, g)
            warned = False
            if processed:
                continue
        except Exception:
            # Retry local failures from persistent state without logging the payload.
            if not warned:
                logging.getLogger(__name__).error("Не удалось обработать очередь проверки каналов.")
                warned = True
        if g.live:
            await asyncio.sleep(2)
