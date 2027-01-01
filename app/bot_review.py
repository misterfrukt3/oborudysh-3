"""Senior reconciliation of a lost receipt. No arbitrary destination, content or participant."""

import json

from . import access, bot_private, bot_queue
from .common import bad, conflict, iso, only, packed
from .reports_config import number

LABELS = {
    "card": "Карточка брони",
    "history": "История брони",
    "broadcast": "Рассылка",
    "talk": "Уведомление о переписке",
    "notice": "Уведомление",
    "question": "Личный ответ бота",
    "welcome": "Приветствие",
    "reply": "Ответ на команду",
    "chatid": "Номер чата",
}


def confirm_card(c, row, message, card=None):
    """Keep the original Telegram address even if the booking changed during the check."""
    data = json.loads(row["body"])
    n = data["number"]
    chat = row["chat"]
    if not c.links or chat not in (c.work_channel, c.links.history):
        return False
    if data.get("edit") and data["edit"] != message:
        return False
    if c.one(
        """SELECT 1 FROM bot_delivery WHERE chat=? AND message=? AND
          (kind!='card' OR json_extract(body,'$.number') IS NOT ?) LIMIT 1""",
        chat,
        message,
        n,
    ):
        return False
    if c.one(
        """SELECT 1 FROM bot_cards WHERE chat=? AND
                ((message=? AND booking!=?) OR (booking=? AND version>?))""",
        chat,
        message,
        n,
        n,
        data["version"],
    ):
        return False
    if chat == c.work_channel and not card:
        original = c.one(
            """SELECT body FROM channel_sim WHERE event_key=?
                         AND json_extract(body,'$.version')=?""",
            f"work:{n}",
            data["version"],
        )
        if not original:
            return False
        card = json.loads(original[0])
    gen = data["generation"]
    c.sql(
        """INSERT INTO bot_cards(chat,booking,message,version,generation) VALUES(?,?,?,?,?)
             ON CONFLICT(chat,booking) DO UPDATE SET message=excluded.message,
               version=excluded.version,generation=excluded.generation""",
        chat,
        n,
        message,
        data["version"],
        gen,
    )
    if chat == c.work_channel:
        if data.get("alert"):
            from .reports_alerts import posted

            posted(c, n, data["alert"])
        card["link"] = f"work:{n}:{gen}"
        c.sql(
            "INSERT OR REPLACE INTO report_cards VALUES(?,?,?,?,?)",
            n,
            data["version"],
            gen,
            packed(card),
            c.now,
        )
        c.sql(
            """UPDATE channel_sim SET sent=?,body=?,attempts=attempts+1 WHERE event_key=?
                 AND json_extract(body,'$.version')=?""",
            c.now,
            packed(card),
            f"work:{n}",
            data["version"],
        )
    return True


def describe(c, row):
    data = json.loads(row["body"])
    kind = row["kind"]
    dest = "Личное сообщение"
    if row["chat"] < 0:
        dest = "Чат"
        if c.links:
            if row["chat"] == c.work_channel:
                dest = "Рабочий канал"
            elif row["chat"] == c.links.history:
                dest = "Канал истории"
    label = LABELS[kind]
    if kind == "card":
        from .reports_channel import tags

        booking = c.one("SELECT kind,ref_no FROM bookings WHERE id=?", data["number"])
        if booking:
            label = f"{tags(booking)} · версия {data['version']}"
    if kind == "history":
        event = c.one("SELECT body FROM channel_sim WHERE event_key=?", data["key"])
        if event:
            event = json.loads(event[0])
            label = f"{event['tags']} · {event['event']}"
    if kind == "broadcast":
        label = f"Рассылка №{data['batch']}" + (" · фотографии" if data.get("part") else "")
    # Never reveal the recipient of an anonymous conversation, even to a senior.
    retry = kind in ("card", "history", "talk", "notice", "broadcast")
    if kind == "question":
        retry = bool(
            c.one(
                "SELECT 1 FROM telegram_question_queue WHERE id=? AND delivery IS NOT NULL", data["id"]
            )
        )
    if row["expires"] and row["expires"] <= c.now:
        retry = False
    return {
        "id": row["id"],
        "state": row["status"],
        "label": label,
        "target": dest,
        "at": iso(row["created"]),
        "attempts": row["attempts"],
        "error": row["error"],
        "needsNumber": kind == "card" and not data.get("edit"),
        "retry": retry,
        "discard": kind != "card" or row["status"] == "failed",
    }


def issues(c):
    access.allow(c, "senior")
    return [
        describe(c, row)
        for row in c.all("""SELECT * FROM bot_delivery
        WHERE status IN ('check','failed') AND kind!='report'
        ORDER BY status='check' DESC,id LIMIT 100""")
    ]


def resolve(c, n, b):
    access.allow(c, "senior")
    only(b, "action", "attempts", "message")
    action = b.get("action")
    if action not in ("received", "retry", "discard"):
        bad()
    attempts = number(b.get("attempts"), 0, 2**31 - 1)
    row = c.one(
        """SELECT * FROM bot_delivery WHERE id=? AND attempts=? AND kind!='report'
             AND status IN ('check','failed')""",
        n,
        attempts,
    )
    if not row:
        conflict("Эту отправку уже проверили. Обнови список.")
    if c.links and not bot_queue.linked(c, c.links.bot_id):
        conflict("Проверь подключение Telegram.")
    info = describe(c, row)
    data = json.loads(row["body"])
    if "message" in b and (not info["needsNumber"] or action != "received"):
        bad()
    private = row["kind"] in ("question", "welcome")
    if action == "received":
        if row["status"] != "check":
            conflict("Telegram отклонил сообщение.")
        mid = None
        if row["kind"] == "card":
            mid = data.get("edit") or number(b.get("message"), 1, 2**31 - 1)
            if not confirm_card(c, row, mid):
                conflict("Номер не подходит. Проверь сообщение в том же канале.")
        bot_queue.close(c, row, "sent", message=mid)
        if private:
            bot_private.settle(c, row, True)
        bot_queue.acknowledge(c, row, True)
    elif action == "retry":
        if not info["retry"]:
            conflict("Срок или доступ изменён. Повтор недоступен.")
        if private:
            bot_private.settle(c, row, False)
        if row["kind"] == "notice":
            c.sql(
                """UPDATE outbox SET discarded=NULL WHERE id=? AND event_key=?
                    AND recipient=? AND delivered IS NULL""",
                data["id"],
                data["key"],
                row["owner"],
            )
        c.sql("UPDATE bot_delivery SET status='waiting',not_before=0,error=NULL WHERE id=?", n)
    else:
        if not info["discard"]:
            conflict("Сначала сверь номер карточки или подтверди, что её нет в канале.")
        bot_queue.skip(c, row, "Закрыто после проверки")
    c.audit(
        None, "Проверена отправка Telegram", {"delivery": n, "action": action, "attempts": attempts}
    )
    c.changed()
    return {"status": {"received": "sent", "retry": "waiting", "discard": "skipped"}[action]}
