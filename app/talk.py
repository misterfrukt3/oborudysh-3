"""Support requests and chat projections. Telegram I/O runs outside database transactions."""

from . import access, talk_actions, talk_broadcast, talk_media
from .common import bad, hidden, only, units
from .talk_core import booking, config, configure, number, staff, targets, thread, topics
from .talk_delivery import inbox, photo, tick
from .talk_views import counters, detail, listing, stats

__all__ = ["read", "command", "gate", "tick", "counters", "bot"]


def gate(parts, b):
    if parts == ["photos"] and b.get("broadcast") is True:
        return "senior"
    if parts and parts[0] in ("settings", "broadcasts", "stats"):
        return "senior"
    if parts and parts[0] == "chat":
        return "member"
    if b.get("action") in ("note", "transfer", "category", "work", "skip", "close"):
        return "admin"
    # Login is still mandatory. Access to an appeal does not require member permissions.
    return "session"


def read(c, parts):
    access.allow(c, "session")
    match parts:
        case []:
            return listing(c)
        case ["counters"]:
            return counters(c)
        case ["settings"]:
            access.allow(c, "senior")
            return {**config(c), "team": staff(c)}
        case ["stats"]:
            return stats(c)
        case ["ask"]:
            bookings = []
            if access.rights(c)["member"]:
                bookings = [
                    dict(r)
                    for r in c.all(
                        "SELECT id,title,kind,ref_no AS displayNo FROM bookings WHERE user_id=? ORDER BY id DESC",
                        c.uid,
                    )
                ]
            return {
                "topics": topics(c),
                "targets": targets(c),
                "bookings": bookings,
                "photosEnabled": talk_media.enabled(c),
                "privateReplies": talk_actions.private_replies(c),
            }
        case ["bot"]:
            if c.links:
                hidden()
            return inbox(c)
        case ["broadcasts"]:
            return talk_broadcast.read(c)
        case ["broadcasts", "find", value]:
            return talk_broadcast.references(c, display_no=number(value))
        case ["broadcasts", "selected", ids]:
            return talk_broadcast.references(c, selected=ids)
        case ["broadcasts", n]:
            return talk_broadcast.read(c, number(n))
        case ["find", encoded]:
            try:
                if len(encoded) > 800:
                    bad()
                query = bytes.fromhex(encoded).decode()
            except (TypeError, ValueError):
                bad("Проверь поисковый запрос.")
            if units(query) > 100:
                bad("Сократи запрос до 100 символов.")
            return listing(c, query.strip().casefold())
        case ["photos", n]:
            return talk_media.draft(c, number(n))
        case ["photo", n, "preview"]:
            return photo(c, number(n), preview=True)
        case ["photo", n]:
            return photo(c, number(n))
        case ["chat", n, *page]:
            b = booking(c, number(n))
            t = c.one("SELECT * FROM talk_threads WHERE booking_id=?", b["id"])
            return detail(c, t, b, page)
        case [n, *page]:
            return detail(c, thread(c, number(n)), None, page)
    hidden()


def bot(c, req):
    """Test adapter for a private conversation. Plain input never enters the shared queue."""
    access.allow(c, "session")
    match req.get("action"):
        case "open":
            only(req, "action", "text")
            return {"status": "choose"}
        case "ask":
            only(req, "action", "data")
            data = req.get("data")
            only(data, "topic", "text", "photos", "anonymous", "subject", "confirm")
            return talk_actions.ask(c, {**data, "source": "bot"})
        case "reply":
            only(req, "action", "number", "version", "text", "photos", "reply", "confirm")
            if req.get("confirm") is not True:
                bad("Подтверди отправку ответа.")
            from .talk_core import identifier

            t = thread(c, identifier(req.get("number")))
            if t["owner"] != c.uid or t["booking_id"]:
                hidden()
            return talk_actions.apply(
                c,
                t,
                {
                    "action": "continue" if t["closed"] else "send",
                    "version": req.get("version"),
                    "text": req.get("text", ""),
                    "photos": req.get("photos", []),
                    "reply": req.get("reply"),
                    "source": "bot",
                },
            )
    bad()


def command(c, method, parts, b):
    access.allow(c, gate(parts, b))
    # Only the private Telegram adapter may attribute a connected message to the bot.
    if c.links and (parts == ["bot"] or "source" in b):
        hidden()
    match method, parts:
        case "POST", ["photos"]:
            return talk_media.stage(c, b)
        case "POST", ["ask"]:
            only(
                b, "topic", "text", "photos", "anonymous", "subject", "related", "confirm", "replyInBot"
            )
            return talk_actions.ask(c, b)
        case "POST", ["bot"]:
            return bot(c, b)
        case "PUT", ["settings"]:
            return configure(c, b)
        case "POST", ["broadcasts"]:
            return talk_broadcast.preview(c, b)
        case "POST", ["broadcasts", n]:
            return talk_broadcast.send(c, number(n), b)
        case "POST", ["chat", n]:
            return talk_actions.chat(c, number(n), b)
        case "POST", [n]:
            return talk_actions.apply(c, thread(c, number(n)), b)
    hidden()
