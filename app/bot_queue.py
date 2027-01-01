"""Small transactional outbox shared by private commands, cards, reports and conversations.

Only the worker touches Bot API. A timeout after a request has started is never
treated as a definite failure. The original source is checked again after retry.
"""

import json
import unicodedata
from dataclasses import dataclass

from . import access
from .common import Problem, digest, packed


@dataclass(frozen=True)
class Links:
    """Routing for a separately initialised instance. No credentials in SQL contexts."""

    bot_id: int
    work: int | None = None
    history: int | None = None
    media: int | None = None
    directory: bool = False
    reports: bool = False
    work_channels: tuple[tuple[int, str], ...] = ()

    def __post_init__(self):
        if not isinstance(self.work_channels, tuple) or len(self.work_channels) > 10:
            raise ValueError
        channels, names = set(), set()
        for option in self.work_channels:
            if not isinstance(option, tuple) or len(option) != 2:
                raise ValueError
            channel, name = option
            if (
                type(channel) is not int
                or not -(2**52) < channel < 0
                or channel in (self.history, self.media)
                or channel in channels
                or not isinstance(name, str)
                or not name
                or len(name.encode("utf-16-le")) > 160
                or not name.isprintable()
                or " ".join(name.split()) != name
            ):
                raise ValueError
            normalized = unicodedata.normalize("NFKC", name).casefold()
            if normalized in names:
                raise ValueError
            channels.add(channel)
            names.add(normalized)
        if channels and self.work not in channels:
            raise ValueError
        ids = [v for v in (self.work, self.history, self.media) if v is not None]
        if (
            type(self.bot_id) is not int
            or self.bot_id <= 0
            or self.bot_id >= 2**52
            or any(type(v) is not int or not -(2**52) < v < 0 for v in ids)
            or len(set(ids)) != len(ids)
            or type(self.directory) is not bool
            or type(self.reports) is not bool
        ):
            raise ValueError("Проверь бота и три отдельных закрытых канала.")


def target(c, uid):
    row = c.one(
        """SELECT g.telegram_id FROM users u JOIN test_guests g ON g.telegram_id=u.telegram_id
           WHERE u.id=?""",
        uid,
    )
    return row[0] if row else None


def linked(c, bot_id):
    if c.demo or not c.one("SELECT 1 FROM test_owner WHERE bot_id=?", bot_id):
        return False
    binding = c.one("SELECT bot_id,work,history,media FROM connected_instance")
    if not c.links:
        return not binding
    return bool(
        binding
        and bot_id == c.links.bot_id
        and tuple(binding) == (bot_id, c.links.work, c.links.history, c.links.media)
    )


def enqueue(c, code, kind, chat, data, *, owner=None, gate="guest", expires=None):
    if not chat or c.demo:
        return None
    c.sql(
        """INSERT OR IGNORE INTO bot_delivery(code,kind,chat,owner,gate,body,created,expires)
           VALUES(?,?,?,?,?,?,?,?)""",
        code,
        kind,
        chat,
        owner,
        gate,
        packed(data),
        c.now,
        expires,
    )
    return c.one("SELECT id FROM bot_delivery WHERE code=?", code)[0]


def valid(c, row):
    """Call on each send, not just when handling a command or creating a preview."""
    if row["expires"] is not None and row["expires"] <= c.now:
        return False
    if row["gate"] == "room":
        # The only operation explicitly allowed outside a private chat.
        return bool(c.links and row["kind"] == "chatid" and row["chat"] < 0)
    if row["chat"] > 0:
        if not c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", row["chat"]):
            return False
        if row["owner"] and target(c, row["owner"]) != row["chat"]:
            return False
    elif not c.links or row["chat"] not in (c.work_channel, c.links.history):
        return False
    if row["gate"] in ("guest", "channel"):
        return True
    if not row["owner"]:
        return False
    try:
        c.signed_in(row["owner"])
        access.allow(c, row["gate"])
    except Problem:
        return False
    return True


def close(c, row, state, *, message=None, error=None):
    c.sql(
        """UPDATE bot_delivery SET status=?,claimed=NULL,message=?,sent=?,error=?,
            body=CASE WHEN kind IN ('reply','chatid') AND ? IN ('sent','skipped') THEN '{}' ELSE body END
           WHERE id=?""",
        state,
        message,
        c.now if state == "sent" else None,
        error,
        state,
        row["id"],
    )


def acknowledge(c, row, sent, *, reason=None):
    """Reconcile the source at the same commit as the transport receipt."""
    kind = row["kind"]
    data = json.loads(row["body"])
    if kind == "report":
        from . import reports_delivery as delivery

        part = c.one("SELECT * FROM report_parts WHERE id=?", data["part"])
        if not part or part["state"] not in ("waiting", "check"):
            return
        if sent:
            delivery.confirm(c, part, json.loads(part["body"]))
        else:
            c.sql("UPDATE report_parts SET state='skipped',error=? WHERE id=?", reason, part["id"])
        delivery.finalize(c, part["run"])
    elif kind == "talk" and sent:
        c.sql(
            "UPDATE talk_delivery SET delivered=? WHERE id=? AND event_key=? AND recipient=? AND delivered IS NULL",
            c.now,
            data["id"],
            data["key"],
            row["owner"],
        )
    elif kind == "broadcast" and sent:
        from . import broadcast_media

        broadcast_media.acknowledge(c, row, data)
    elif kind == "history" and sent:
        c.sql("UPDATE channel_sim SET sent=? WHERE event_key=?", c.now, data["key"])
    elif kind == "notice":
        if reminder := data.get("reminder"):
            if sent:
                from .reports_delivery import confirm_direct

                confirm_direct(c, row, reminder)
            c.sql("UPDATE bot_delivery SET body=json_remove(body,'$.reminder') WHERE id=?", row["id"])
        if sent:
            c.sql(
                "UPDATE outbox SET delivered=? WHERE id=? AND event_key=? AND discarded IS NULL",
                c.now,
                data["id"],
                data["key"],
            )
        else:
            c.sql(
                "UPDATE outbox SET discarded=? WHERE id=? AND event_key=? AND delivered IS NULL",
                c.now,
                data["id"],
                data["key"],
            )
    c.changed()


def check(c, row, reason):
    close(c, row, "check", error=reason)
    if row["kind"] in ("welcome", "question"):
        from .bot_private import suspend

        suspend(c, row)
    if row["kind"] == "report":
        from .reports_delivery import close as finish

        part = json.loads(row["body"])["part"]
        p = c.one("SELECT run FROM report_parts WHERE id=? AND state='waiting'", part)
        if p:
            c.sql("UPDATE report_parts SET state='check',error=? WHERE id=?", reason, part)
            finish(c, p["run"])
    if row["kind"] != "notice":
        c.seniors(f"tg-review:{row['id']}", f"Доставка №{row['id']}. {reason}", "deliveries")
    c.changed()


def reclaim(c):
    # This database has one receiver/worker. This timeout exceeds the network deadline.
    for row in c.all("SELECT * FROM bot_delivery WHERE status='sending' AND claimed<=?", c.now - 90):
        check(c, row, "Связь прервалась. Проверь результат в Telegram.")
    c.sql("DELETE FROM bot_choices WHERE expires<=?", c.now)
    if not c.links:
        c.sql("""UPDATE bot_delivery SET status='skipped' WHERE status='waiting' AND kind='notice'
                 AND NOT EXISTS (SELECT 1 FROM outbox o WHERE o.id=json_extract(bot_delivery.body,'$.id')
                   AND o.event_key=json_extract(bot_delivery.body,'$.key') AND o.discarded IS NULL AND o.delivered IS NULL)""")
    c.sql(
        """UPDATE bot_delivery SET body='{}' WHERE kind='reply' AND status IN ('failed','check')
             AND created<? AND body!='{}'""",
        c.now - 86400,
    )


def failure(c, row, reason):
    close(c, row, "failed", error=reason)
    if row["kind"] == "report":
        acknowledge(c, row, False, reason=reason)
    elif row["kind"] == "notice":
        acknowledge(c, row, False, reason=reason)
    if row["kind"] not in ("reply", "notice", "chatid"):
        c.seniors(f"tg-error:{row['id']}", f"Доставка №{row['id']}. {reason}", "deliveries")
    c.changed()


def backoff(c, row, delay=0, reason="Повтор после временного отказа"):
    c.sql(
        """UPDATE bot_delivery SET status='waiting',claimed=NULL,not_before=?,error=? WHERE id=?""",
        c.now + max(1, int(delay) if delay else min(1800, 5 * 2 ** min(9, row["attempts"]))),
        reason,
        row["id"],
    )


def skip(c, row, reason="Срок или доступ изменён"):
    if row["kind"] == "notice" and not c.one("SELECT 1 FROM bot_delivery WHERE id=?", row["id"]):
        # A temporarily busy desk may withdraw the unsent notice and keep its subscription.
        return
    close(c, row, "skipped", error=reason)
    acknowledge(c, row, False, reason=reason)


def report(c, p, chunk, mode, uid, *, actor=None):
    """Mark prepared, not delivered. The part is immutable during a network call."""
    chat = target(c, uid) if uid else c.work_channel
    key = f"report:{p['id']}"
    if not chat:
        c.sql(
            "UPDATE report_parts SET state='skipped',error=? WHERE id=?",
            "Канал или адресат не подключён",
            p["id"],
        )
        return
    run = c.one("SELECT expires FROM report_runs WHERE key=?", p["run"])
    enqueue(
        c,
        key,
        "report",
        chat,
        {"part": p["id"]},
        owner=uid or actor,
        gate=p["audience"] if uid else "senior" if actor else "channel",
        expires=run["expires"],
    )
    if c.one("SELECT status FROM bot_delivery WHERE code=?", key)[0] == "waiting":
        c.sql(
            "UPDATE report_parts SET keys_json=?,body=? WHERE id=?",
            packed([{"id": x["key"], "events": x.get("events", [])} for x in chunk["items"]]),
            packed(chunk),
            p["id"],
        )


def conversation(c, row):
    chat = target(c, row["recipient"])
    if not chat:
        return False
    # A reply to a linked bot draft already has a private reply keyboard.
    if c.one("SELECT 1 FROM telegram_question_queue WHERE delivery=?", row["id"]):
        return True
    # A withdrawn invitation can free its SQLite rowid. Match the event and recipient too.
    address = digest(packed([row["event_key"], row["recipient"]]))
    enqueue(
        c,
        f"talk:{row['id']}:{address}",
        "talk",
        chat,
        {"id": row["id"], "key": row["event_key"]},
        owner=row["recipient"],
        gate="session",
    )
    return True


def notices(c):
    if not c.links or access.maintenance(c):
        return
    for row in c.all(
        """SELECT o.* FROM outbox o WHERE o.delivered IS NULL AND o.discarded IS NULL
           AND NOT EXISTS(SELECT 1 FROM bot_delivery d WHERE d.code='outbox:'||o.id)
           ORDER BY o.id LIMIT 200"""
    ):
        enqueue(
            c,
            f"outbox:{row['id']}",
            "notice",
            target(c, row["recipient"]),
            {"id": row["id"], "key": row["event_key"]},
            owner=row["recipient"],
            gate={0: "session", 1: "senior", 2: "admin"}[row["staff_only"]],
        )
