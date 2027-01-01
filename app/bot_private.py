"""Durable claims for the existing welcome and private-question keyboards."""

import json

from . import bot_queue, private_questions, question_replies


def _hold(item, cursor, claim):
    row = cursor.fetchone()
    return {**item, "claim": claim, "attempt": row[0]} if row else None


def _pending(c, item):
    # A late callback must never settle a later attempt, even if a reviewer
    # requested a retry while the original worker was being shut down.
    return c.one(
        "SELECT * FROM bot_delivery WHERE id=? AND status='sending' AND attempts=? AND chat=?",
        item["claim"],
        item["attempt"],
        item["telegram_id"],
    )


def take(c, bot_id, kind):
    from .telegram import next_welcome

    if not bot_queue.linked(c, bot_id):
        return None
    bot_queue.reclaim(c)
    item = next_welcome(c) if kind == "welcome" else private_questions.next_prompt(c)
    if not item:
        return None
    n = item["id"]
    # Do not duplicate the message body, the sender or the current tunnel URL in the ledger.
    code = f"{kind}:{n}"
    claim = bot_queue.enqueue(c, code, kind, item["telegram_id"], {"id": n})
    change = c.sql(
        """UPDATE bot_delivery SET status='sending',claimed=?,attempts=attempts+1
                     WHERE id=? AND status='waiting' AND not_before<=? RETURNING attempts""",
        c.now,
        claim,
        c.now,
    )
    return _hold(item, change, claim)


def take_notice(c, bot_id):
    """The invitation-only gateway uses the same durable boundary as the connected one."""
    from .telegram import next_message

    if c.links or not bot_queue.linked(c, bot_id):
        return None
    bot_queue.reclaim(c)
    item = next_message(c)
    if not item:
        return None
    n = item["id"]
    jid = bot_queue.enqueue(
        c,
        f"outbox:{n}",
        "notice",
        item["telegram_id"],
        {"id": n, "key": item["event_key"]},
        owner=item["recipient"],
        gate={0: "session", 1: "senior", 2: "admin"}[item["staff_only"]],
    )
    changed = c.sql(
        """UPDATE bot_delivery SET status='sending',claimed=?,attempts=attempts+1
            WHERE id=? AND status='waiting' AND owner=? AND chat=? AND json_extract(body,'$.key')=?
            RETURNING attempts""",
        c.now,
        jid,
        item["recipient"],
        item["telegram_id"],
        item["event_key"],
    )
    if chosen := _hold(item, changed, jid):
        from .bot_links import direct

        if payload := direct(c, item):
            chosen["actions"] = payload
        return chosen
    return None


def record_notice(c, item, state, delay=0, receipt=None):
    from .telegram import sent

    job = _pending(c, item)
    if not job:
        return
    if state == "check":
        bot_queue.check(
            c, job, "Ответ Telegram потерян. Приостановлена повторная отправка уведомления."
        )
    elif state == "retry":
        sent(c, item["id"], False, item["event_key"], delay)
        c.sql("UPDATE bot_delivery SET status='waiting',claimed=NULL WHERE id=?", job["id"])
    else:
        delivered = state == "sent"
        bot_queue.close(c, job, "sent" if delivered else "skipped", message=receipt)
        bot_queue.acknowledge(c, job, delivered)


def record(c, item, state, delay=0, receipt=None):
    from .telegram import welcome_sent

    job = _pending(c, item)
    if not job:
        return False
    n = item["id"]
    if state == "check":
        bot_queue.check(c, job, "Ответ Telegram потерян. Сверь отправку без повторной рассылки.")
        return False
    if job["kind"] == "welcome":
        welcome_sent(c, n, "blocked" if state == "discard" else state, delay)
    else:
        if state == "sent":
            question_replies.receipt(c, item, receipt)
        private_questions.result(c, n, state, delay)
    if state == "retry":
        # Backoff and order are handled by the original source queue.
        c.sql("UPDATE bot_delivery SET status='waiting',claimed=NULL WHERE id=?", job["id"])
    else:
        bot_queue.close(c, job, "sent" if state == "sent" else "skipped", message=receipt)
    return state == "sent"


def suspend(c, job):
    """Unblock fresh commands after a lost response. Never replay a stale keyboard."""
    from .telegram import enqueue_menu

    n = json.loads(job["body"])["id"]
    if job["kind"] == "welcome":
        c.sql("UPDATE telegram_welcome SET discarded=? WHERE id=? AND delivered IS NULL", c.now, n)
        enqueue_menu(c, job["chat"])
    else:
        private_questions.result(c, n, "discard")


def settle(c, job, received):
    n = json.loads(job["body"])["id"]
    if job["kind"] == "welcome":
        if received:
            c.sql("UPDATE telegram_welcome SET discarded=NULL,delivered=? WHERE id=?", c.now, n)
        return
    if received:
        c.sql("UPDATE telegram_question_queue SET delivered=?,discarded=NULL WHERE id=?", c.wall, n)
        private_questions.result(c, n, "sent")
    elif c.one("SELECT 1 FROM telegram_question_queue WHERE id=? AND delivery IS NOT NULL", n):
        # Authorization and thread ownership are checked again by next_prompt.
        c.sql("UPDATE telegram_question_queue SET discarded=NULL,next_attempt=0 WHERE id=?", n)
