"""A reply in Telegram is a draft for one verified support conversation."""

import re


def receipt(c, item, message_id):
    if type(message_id) is not int or message_id <= 0:
        return
    tid = item["telegram_id"]
    for _, action in item.get("buttons", ()):
        if match := re.fullmatch(r"qh:reply:([1-9]\d{0,7})", action):
            c.sql(
                """INSERT OR IGNORE INTO telegram_question_receipts(telegram_id,message,thread)
                   SELECT l.telegram_id,?,l.thread FROM telegram_question_links l
                   JOIN talk_threads t ON t.id=l.thread AND t.booking_id IS NULL
                   JOIN users u ON u.id=t.owner AND u.telegram_id=l.telegram_id
                   WHERE l.telegram_id=? AND l.thread=?""",
                message_id,
                tid,
                int(match[1]),
            )


def target(c, m, bot_id):
    parent = getattr(m, "reply_to_message", None)
    if not parent:
        return None
    tid = m.chat.id
    if (
        getattr(getattr(parent, "chat", None), "id", None) != tid
        or getattr(getattr(parent, "from_user", None), "id", None) != bot_id
        or type(getattr(parent, "message_id", None)) is not int
        or any(
            getattr(m, k, None)
            for k in (
                "forward_origin",
                "forward_from",
                "forward_date",
                "forward_sender_name",
                "forward_from_chat",
                "sender_chat",
            )
        )
    ):
        return None
    return c.one(
        """SELECT t.id,t.anonymous,t.version FROM telegram_question_receipts r
            JOIN telegram_question_links l ON l.thread=r.thread AND l.telegram_id=r.telegram_id
            JOIN talk_threads t ON t.id=r.thread AND t.booking_id IS NULL
            JOIN users u ON u.id=t.owner AND u.telegram_id=r.telegram_id
            WHERE r.telegram_id=? AND r.message=?""",
        tid,
        parent.message_id,
    )


def stamp(thread):
    return f"reply:{thread['id']}:{thread['version']}"
