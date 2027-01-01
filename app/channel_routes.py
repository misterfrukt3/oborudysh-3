"""Смена рабочего канала без переноса чужой истории или прав."""

import asyncio
import json

from . import access, channel_cleanup
from .common import Problem, bad, conflict, deny, digest, only, packed, require_version

# Synthetic names and keys. These are never passed to a Telegram adapter.
DEMO = (("crew", "Команда · учебный"), ("desk", "Рубка · учебный"))


def saved(db):
    row = db.execute("SELECT version,body FROM report_settings WHERE scope='work-route'").fetchone()
    if not row:
        return 0, {}
    data = json.loads(row[1])
    if (
        row[0] < 1
        or not isinstance(data, dict)
        or set(data) != {"work", "after"}
        or type(data["after"]) is not int
        or data["after"] < 0
    ):
        raise ValueError
    return row[0], data


def resolve(db, links):
    # The physical installation and the list approved by the operator are
    # immutable. Never fall back to another destination after a config edit.
    version, data = saved(db)
    if not version:
        return links.work
    selected = data["work"]
    if type(selected) is not int or selected not in dict(links.work_channels):
        raise ValueError("Выбранный рабочий канал отсутствует в списке установки.")
    return selected


def cutover(c):
    version, data = saved(c.db)
    return version, data.get("after", 0)


async def check(bot, bot_id, channel):
    info = await bot.get_chat(channel)
    if (
        info.id != channel
        or info.type != "channel"
        or info.username
        or getattr(info, "active_usernames", None)
    ):
        raise ValueError
    membership = await bot.get_chat_member(chat_id=channel, user_id=bot_id)
    if not getattr(membership, "can_post_messages", False):
        raise ValueError


def choices(c):
    if c.links:
        return c.links.work_channels or (((c.links.work, "Рабочий канал"),) if c.links.work else ())
    if c.demo or c.preview_user:
        return DEMO
    return ()


def key(channel):
    return digest(packed(["work-route", channel]))[:24]


def state(c):
    access.allow(c, "senior")
    version, data = saved(c.db)
    available = choices(c)
    current = c.work_channel if c.links else data.get("work", DEMO[0][0] if available else None)
    if available and current not in dict(available):
        raise ValueError
    pending = reviews = 0
    if c.links and current:
        pending, reviews = c.one(
            """SELECT count(*) FILTER(WHERE status IN ('waiting','sending')),
                      count(*) FILTER(WHERE status='check' OR (status='failed' AND kind!='report'))
               FROM bot_delivery WHERE chat=? AND status IN ('waiting','sending','failed','check')""",
            current,
        )
    checks = c.one("SELECT count(*) FROM staff_channel_checks WHERE done IS NULL")[0]
    active = [
        tuple(row)
        for row in c.all("SELECT id,version FROM bookings WHERE closed_at IS NULL ORDER BY id")
    ]
    token = digest(packed([c.uid, current, version, available, active, checks, pending, reviews]))
    return {
        "version": version,
        "simulated": not bool(c.links),
        "current": key(current) if current else None,
        "options": [dict(key=key(channel), name=name) for channel, name in available],
        "active": len(active),
        "checks": checks,
        "pending": pending,
        "reviews": reviews,
        "token": token,
    }


class Probe(Exception):
    """Leave the transaction before asking Telegram to verify the destination."""

    def __init__(self, links, channel):
        self.links = links
        self.channel = channel


def change(c, body):
    only(body, "version", "token", "target", "confirm")
    info = state(c)
    require_version(body, info["version"])
    if not info["current"] or (c.preview_user and c.links):
        deny()
    if body.get("confirm") is not True:
        bad("Подтверди смену рабочего канала.")
    channel = next((v for v, _ in choices(c) if key(v) == body.get("target")), None)
    if channel is None or key(channel) == info["current"]:
        bad("Выбери другой канал из списка.")
    channel_cleanup.before_rebind(c)
    if info["pending"] or info["reviews"]:
        conflict("Дождись завершения отправки и проверь неясные доставки прежнего канала.")
    if body.get("token") != info["token"]:
        conflict("Список броней или каналов изменился. Проверь его ещё раз.")
    if c.links:
        from .bot_queue import linked

        if not linked(c, c.links.bot_id):
            deny()
        if getattr(c, "verified_work", None) != (c.links, channel):
            raise Probe(c.links, channel)
    version = info["version"] + 1
    last = c.one("SELECT coalesce(max(id),0) FROM booking_events")[0]
    c.sql(
        "INSERT OR REPLACE INTO report_settings VALUES('work-route',?,?,?)",
        version,
        c.now,
        packed({"work": channel, "after": last}),
    )
    if c.links:
        c._work_channel = channel
    # Only the read model belongs to the current channel. bot_cards preserves
    # the actual per-channel message addresses for a later edit on return.
    c.sql("DELETE FROM report_cards")
    c.sql("DELETE FROM channel_sim WHERE target='work'")
    before = next(item["name"] for item in info["options"] if item["key"] == info["current"])
    c.audit(
        None,
        "Смена рабочего канала",
        {"from": before, "to": dict(choices(c))[channel], "active": info["active"], "version": version},
    )
    return {"version": version, "current": key(channel), "active": info["active"]}


async def verify_and_commit(store, gateway, probe, params):
    from .service import execute

    def live():
        return bool(
            gateway
            and gateway.live
            and gateway.bot
            and gateway.links == store.links == probe.links
            and gateway.bot.id == probe.links.bot_id
            and probe.channel in dict(probe.links.work_channels)
        )

    def apply(c):
        if not live() or c.links != probe.links:
            conflict("Настройки бота изменились. Открой параметры заново.")
        c.verified_work = (probe.links, probe.channel)
        # Re-authenticate and re-evaluate the exact same request including its
        # idempotency key and preview in the transaction that changes the route.
        return execute(c, *params)

    try:
        if not live():
            raise ValueError
        async with asyncio.timeout(10):
            await check(gateway.bot, probe.links.bot_id, probe.channel)
    except Exception:
        raise Problem(
            503,
            "CHANNEL",
            "Не удалось подтвердить, что канал закрыт и бот может публиковать. Прежний канал сохранён.",
        ) from None
    return await store.call(apply)
