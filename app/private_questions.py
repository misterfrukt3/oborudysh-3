"""Invited private chats only. Nothing typed outside an explicit draft enters the staff inbox."""

import asyncio
import io
import json
import re
import secrets

from . import question_images, question_replies, talk, talk_core, talk_media
from .common import Problem, fixture, limited, packed, units
from .store import create_user

LIFETIME = 30 * 60
SAMPLES = fixture("talk_samples")
ASK = ("Задать вопрос", "qh:ask")
OPEN = ("Открыть Оборудыш", "app")
CANCEL = ("Отменить", "cancel")
ROSTER_CHANGED = "Список администраторов изменился. Вопрос не отправлен. Начни заново через /ask."
ANON = (
    "Команда не увидит имя, профиль или аккаунт. Сервис сохранит связь с тобой для ответов. "
    "Не указывай в тексте сведения, по которым тебя можно узнать. Фотографии недоступны."
)


def callback(update, bot_id):
    q = getattr(update, "callback_query", None)
    if not q or not isinstance(q.data, str) or not q.data.startswith("qh:"):
        return None
    m = getattr(q, "message", None)
    if (
        not m
        or m.chat.type != "private"
        or not q.from_user
        or q.from_user.is_bot
        or m.chat.id != q.from_user.id
        or getattr(getattr(m, "from_user", None), "id", None) != bot_id
    ):
        return None
    return q


def _discard_photos(c, data, tid):
    ids = [p["upload"] for p in data.get("photos", []) if isinstance(p, dict)]
    if ids:
        c.sql(
            """DELETE FROM talk_media WHERE photo IS NULL AND
               owner=(SELECT id FROM users WHERE telegram_id=?)
               AND id IN (SELECT value FROM json_each(?))""",
            tid,
            packed(ids),
        )
    data["photos"] = []


def retire_discarded(c):
    # A previous attempt can be awaiting retry when the draft is cancelled or
    # the conversation becomes inaccessible. Keep uncertain receipts for review.
    if c.sql(
        """UPDATE bot_delivery AS d SET status='skipped',error='Ответ больше не требуется'
           WHERE d.status='waiting' AND d.kind='question' AND EXISTS (
               SELECT 1 FROM telegram_question_queue q
               WHERE q.id=json_extract(d.body,'$.id') AND q.telegram_id=d.chat
                 AND q.discarded IS NOT NULL AND q.delivered IS NULL)"""
    ).rowcount:
        c.changed()


def expire(c):
    for row in c.all("SELECT telegram_id,data FROM telegram_question_draft WHERE expires<=?", c.wall):
        _discard_photos(c, json.loads(row["data"]), row["telegram_id"])
    c.sql("DELETE FROM telegram_question_draft WHERE expires<=?", c.wall)
    # A newer form invalidates pending buttons and keeps them out of the way of final answers.
    c.sql(
        """UPDATE telegram_question_queue AS q SET prompt=NULL,discarded=?
           WHERE delivered IS NULL AND discarded IS NULL AND nonce IS NOT NULL AND NOT EXISTS
             (SELECT 1 FROM telegram_question_draft d WHERE d.telegram_id=q.telegram_id AND d.nonce=q.nonce)""",
        c.wall,
    )
    retire_discarded(c)


def photo_intent(c, update, bot_id):
    """Only download for a live, named private draft. Recheck its nonce on commit."""
    m = update.message
    if (
        not m
        or not getattr(m, "photo", None)
        or not m.from_user
        or m.from_user.is_bot
        or m.chat.type != "private"
        or m.from_user.id != m.chat.id
        or not talk_media.enabled(c)
        or any(
            getattr(m, k, None)
            for k in (
                "forward_origin",
                "forward_from_chat",
                "forward_date",
                "forward_sender_name",
                "forward_from",
                "sender_chat",
                "business_connection_id",
                "sender_business_bot",
                "via_bot",
                "edit_date",
                "guest_query_id",
            )
        )
        or c.one(
            "SELECT 1 FROM telegram_inbox WHERE bot_id=? AND update_id=?", bot_id, update.update_id
        )
        or not c.one("SELECT 1 FROM test_owner WHERE bot_id=?", bot_id)
    ):
        return None
    row = c.one(
        """SELECT d.nonce,d.data FROM telegram_question_draft d JOIN test_guests USING(telegram_id)
           WHERE d.telegram_id=? AND d.expires>?""",
        m.chat.id,
        c.wall,
    )
    direct = question_replies.target(c, m, bot_id)
    if not row:
        return question_replies.stamp(direct) if direct and not direct["anonymous"] else None
    data = json.loads(row["data"])
    if getattr(m, "reply_to_message", None) and (not direct or data.get("reply") != direct["id"]):
        return None
    if (
        data["step"] != "write"
        or data.get("anonymous") is not False
        or len(data.get("photos", [])) >= 5
    ):
        return None
    return row["nonce"]


class _PhotoBuffer(io.BytesIO):
    def write(self, block):
        if self.tell() + len(block) > talk_media.RAW_LIMIT:
            raise ValueError("Photo limit")
        return super().write(block)


async def download(bot, store, update):
    nonce = await store.snapshot(photo_intent, update, bot.id)
    if not nonce:
        return None
    photo = update.message.photo[-1]
    if (getattr(photo, "file_size", None) or 0) > talk_media.RAW_LIMIT:
        return nonce, b""
    try:
        with _PhotoBuffer() as buf:
            async with asyncio.timeout(12):
                await bot.download(photo.file_id, destination=buf, timeout=10)
            return nonce, buf.getvalue()
    except Exception:
        # Never put a Bot API exception, URL or file identifier in a reply or the database.
        return nonce, b""


def receive(c, update, bot_id, photo=None, *, examples=True):
    """Run in the update/offset transaction. Keep neither the SDK object nor the chat transcript."""
    q = callback(update, bot_id)
    m = update.message
    if not q and (
        not m
        or not m.from_user
        or m.from_user.is_bot
        or m.chat.type != "private"
        or m.from_user.id != m.chat.id
    ):
        return
    sender = q.from_user if q else m.from_user
    tid = sender.id
    if not c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", tid):
        return
    text = "" if q else (m.text or "")
    command = text.strip()
    if not q and command.startswith("/") and command not in ("/ask", "/cancel"):
        return
    expire(c)
    if q and q.data.startswith("qh:picture:"):
        question_images.request(c, q, update.update_id)
        return
    saved = c.one("SELECT * FROM telegram_question_draft WHERE telegram_id=?", tid)
    data = json.loads(saved["data"]) if saved else {}
    action = q.data if q else {"/ask": "qh:ask", "/cancel": "cancel"}.get(command, "")
    direct = question_replies.target(c, m, bot_id) if not q and not action else None
    expected_photo = saved["nonce"] if saved else None
    if action.startswith("qh:") and not (
        action == "qh:ask" or re.fullmatch(r"qh:reply:[1-9]\d{0,7}", action)
    ):
        parts = action.split(":")
        # Only a one-time button actually shown to this invited account may select or send a draft.
        if (
            not saved
            or len(parts) != 3
            or parts[1] != saved["nonce"]
            or not re.fullmatch(r"[0-9]{1,3}", parts[2])
            or int(parts[2]) >= len(data["choices"])
        ):
            return
        action = data["choices"][int(parts[2])]

    def queue(message, buttons, nonce=None):
        c.sql(
            """INSERT INTO telegram_question_queue(telegram_id,update_id,prompt,nonce)
               VALUES(?,?,?,?)""",
            tid,
            update.update_id,
            packed({"message": message, "buttons": buttons}),
            nonce,
        )

    def clear(message, buttons=(OPEN, ASK)):
        _discard_photos(c, data, tid)
        c.sql("DELETE FROM telegram_question_draft WHERE telegram_id=?", tid)
        queue(message, buttons)

    def form(step, message, choices):
        nonce = secrets.token_hex(8)
        options = [*choices, CANCEL]
        data.update(step=step, choices=[item[1] for item in options])
        c.sql(
            """INSERT OR REPLACE INTO telegram_question_draft(telegram_id,nonce,data,expires)
               VALUES(?,?,?,?)""",
            tid,
            nonce,
            packed(data),
            c.wall + LIFETIME,
        )
        queue(message, [(item[0], f"qh:{nonce}:{i}") for i, item in enumerate(options)], nonce)

    if action == "cancel":
        clear("Черновик удалён. Вопрос не отправлен." if saved else "Сейчас нет черновика.")
        return
    if not action and getattr(m, "reply_to_message", None):
        if not direct:
            queue(
                "Не удалось определить обращение. Ничего не отправлено. Открой нужное сообщение и нажми «Ответить».",
                [OPEN, ASK],
            )
            return
        if saved and data.get("reply") != direct["id"]:
            queue(
                "Открыт другой черновик. Сообщение не добавлено. Заверши его или отправь /cancel.",
                [],
                saved["nonce"],
            )
            return
        if not saved:
            data.update(
                step="write",
                reply=direct["id"],
                version=direct["version"],
                anonymous=bool(direct["anonymous"]),
            )
            expected_photo = question_replies.stamp(direct)
    if not action and not saved and not direct:
        # A stray message only gets navigation choices. Do not retain it or create a user.
        queue(
            "Открыть приложение или задать вопрос команде? Сообщение не отправлено команде.",
            [OPEN, ASK],
        )
        return
    user = c.one("SELECT id FROM users WHERE telegram_id=?", tid)
    if not user:
        person = {
            "id": tid,
            "first_name": getattr(sender, "first_name", None) or "Участник",
            "username": getattr(sender, "username", None),
        }
        uid = create_user(c.db, person, c.wall)
        c.changed()
    else:
        uid = user["id"]
    c.signed_in(uid)
    if action.startswith("qh:") and saved:
        # Following an old message must not silently overwrite the current draft.
        queue(
            "Уже есть черновик. Продолжи его или отправь /cancel и выбери действие ещё раз.",
            [],
            saved["nonce"],
        )
        return

    def choose_topic(*, reset=False):
        retained = {k: data[k] for k in ("text", "photos") if k in data} if reset else {}
        data.clear()
        data.update(retained)
        categories = talk_core.topics(c)
        data["topics"] = [t["key"] for t in categories]
        data["config"] = talk_core.config(c)["version"]
        form(
            "topic",
            (
                "Список тем или получатели изменились. Вопрос не отправлен. "
                "Текст и снимки остаются в черновике. Выбери тему и способ отправки заново."
                if reset
                else "Выбери тему вопроса."
                + (" В тесте используй только вымышленные данные." if examples else "")
            ),
            [(t["title"], f"topic:{i}") for i, t in enumerate(categories)],
        )

    def identity():
        form(
            "identity",
            "Как отправить вопрос?\n\nАнонимно. " + ANON,
            [("От своего имени", "named"), ("Отправить анонимно", "anonymous")],
        )

    def preview(info=""):
        reply = data.get("reply")
        anonymous = data["anonymous"]
        pictures = data.setdefault("photos", [])
        body = data.get("text", "")
        lines = [info] if info else []
        if reply:
            lines.append(f"Ответ в обращении №{reply}.")
        else:
            lines.append("Тема — " + data["title"] + ".")
        lines.append("Анонимно. " + ANON if anonymous else "От своего имени.")
        lines.append(f"Текст · {units(body)} / 1600.")
        options = []
        if pictures:
            lines.append(f"Прикреплено фото · {len(pictures)} из 5.")
        if body or pictures:
            lines.append("Проверь последнее сообщение. Новое сообщение заменит текст черновика.")
            options.append(("Отправить ответ" if reply else "Отправить вопрос", "send"))
        else:
            lines.append("Напиши сообщение одним текстом. Для выхода отправь /cancel.")
        if not anonymous:
            if len(pictures) < 5:
                lines.append("Фото можно отправить прямо сюда. До 5 снимков, каждый до 10 МБ.")
            if examples and len(pictures) < 5:
                options.append(("Добавить учебный снимок", "photos"))
            if pictures:
                options.append(("Убрать снимки", "remove"))
        if not reply:
            options.append(("Изменить анонимность", "privacy"))
        form("write", "\n".join(lines), options)

    if action == "qh:ask":
        choose_topic()
        return
    if action.startswith("qh:reply:"):
        n = int(action.split(":")[-1])
        row = own_question(c, n)
        if not row:
            clear("Обращение недоступно.")
            return
        data.update(reply=n, version=row["version"], anonymous=bool(row["anonymous"]))
        preview()
        return
    if not action and data["step"] != "write":
        queue("Заверши выбор с помощью кнопок. Для выхода отправь /cancel.", [], saved["nonce"])
        return
    if action.startswith(("topic:", "page:", "subject:")) or (
        action == "send" and not data.get("reply")
    ):
        if data["config"] != talk_core.config(c)["version"]:
            choose_topic(reset=True)
            return
    if action.startswith(("page:", "subject:")) and data["people"] != talk_core.targets(c):
        clear(ROSTER_CHANGED)
        return
    if action.startswith("topic:"):
        key = data["topics"][int(action.split(":")[1])]
        data.update(topic=key, title=talk_core.category(c, key)["title"])
        if key == talk_core.COMPLAINT:
            people = talk_core.targets(c)
            if not people:
                clear("Сейчас нет администратора для выбора. На старшего подать жалобу нельзя.")
                return
            # A bounded page avoids oversized keyboards, even in a large invited test.
            data["people"] = people
            action = "page:0"
        else:
            identity()
            return
    if action.startswith("page:"):
        people = data["people"]
        start = int(action.split(":")[1])
        options = [(person["name"], f"subject:{person['id']}") for person in people[start : start + 8]]
        if start:
            options.append(("Назад", f"page:{max(0, start - 8)}"))
        if start + 8 < len(people):
            options.append(("Далее", f"page:{start + 8}"))
        form("subject", "Выбери администратора. Это обращение увидят только старшие.", options)
        return
    if action.startswith("subject:"):
        data["subject"] = int(action.split(":")[1])
        data.pop("people", None)
        identity()
        return
    if action == "privacy":
        identity()
        return
    if action in ("named", "anonymous"):
        data["anonymous"] = action == "anonymous"
        if data["anonymous"]:
            _discard_photos(c, data, tid)
        preview()
        return
    if examples and action == "photos":
        form(
            "photos",
            "Выбери вымышленный снимок вместо личной фотографии.",
            [(name, f"sample:{i}") for i, name in enumerate(SAMPLES, 1)] + [("Назад", "back")],
        )
        return
    if examples and action.startswith("sample:"):
        data["photos"].append(int(action.split(":")[1]))
        preview()
        return
    if action in ("remove", "back"):
        if action == "remove":
            _discard_photos(c, data, tid)
        preview()
        return
    if action == "send":
        submit(c, data, clear, preview)
        return
    if m and getattr(m, "photo", None):
        if data["anonymous"]:
            preview("В анонимной переписке нельзя прикладывать фото.")
            return
        if not talk_media.enabled(c):
            preview("Канал вложений отключён. Пока можно отправить только текст.")
            return
        if len(data.get("photos", [])) >= 5:
            preview("Уже прикреплено пять снимков. Новый снимок не добавлен.")
            return
        if not photo or photo[0] != expected_photo or not photo[1]:
            preview("Не удалось получить фото. Проверь размер и пришли снимок ещё раз.")
            return
        body = getattr(m, "caption", None)
        try:
            if body:
                body = limited(body, 1600, "text", required=True, multiline=True)
            upload = talk_media.upload_bot(c, photo[1], number=data.get("reply"))
        except Problem as exc:
            preview(next(iter((exc.fields or {}).values()), exc.message) + " Снимок не добавлен.")
            return
        if body:
            data["text"] = body
        data.setdefault("photos", []).append({"upload": upload})
        preview()
        return
    if not text:
        preview(
            "В анонимной переписке нельзя прикладывать фото."
            if data["anonymous"]
            else "Пришли текст или изображение как фото, без файла."
        )
        return
    try:
        body = limited(text, 1600, "text", required=True, multiline=True)
    except Problem:
        preview("Нужен непустой текст до 1600 символов. Текущий черновик сохранён.")
        return
    data["text"] = body
    preview()


def own_question(c, n):
    return c.one(
        """SELECT t.* FROM talk_threads t
           JOIN telegram_question_links link ON link.thread=t.id
           WHERE t.id=? AND t.owner=? AND t.booking_id IS NULL
             AND link.telegram_id=?""",
        n,
        c.uid,
        c.me["telegram_id"],
    )


def submit(c, data, clear, preview):
    fields = {"text": data.get("text", ""), "photos": data["photos"], "confirm": True}
    if n := data.get("reply"):
        row = own_question(c, n)
        if not row or bool(row["anonymous"]) != data["anonymous"]:
            clear("Обращение недоступно.")
            return
        if row["version"] != data["version"]:
            data["version"] = row["version"]
            preview("Диалог изменился. Проверь последние сообщения и подтверди ответ ещё раз.")
            return
        req = {"action": "reply", "number": n, "version": row["version"], **fields}
    else:
        req = {
            "action": "ask",
            "data": {
                **fields,
                "topic": data["topic"],
                "subject": data.get("subject"),
                "anonymous": data["anonymous"],
            },
        }
    # Validation failures must not leave a partial thread or prevent acknowledgment of the batch.
    c.sql("SAVEPOINT question")
    try:
        result = talk.bot(c, req)
    except Problem as exc:
        c.sql("ROLLBACK TO question")
        clear(next(iter((exc.fields or {}).values()), exc.message) + " Вопрос не отправлен.")
        return
    finally:
        c.sql("RELEASE question")
    number = result["number"]
    if not n:
        c.sql("INSERT INTO telegram_question_links VALUES(?,?)", number, c.me["telegram_id"])
    clear(
        f"Обращение №{number}. " + ("Ответ отправлен." if n else "Вопрос зарегистрирован."),
        [("Ответить", f"qh:reply:{number}"), OPEN, ASK],
    )


def recheck_roster(c, row, content):
    """Do not reveal names from an obsolete complaint keyboard after a network failure."""
    if not row["nonce"]:
        return content
    tid = row["telegram_id"]
    draft = c.one(
        """SELECT d.data, u.id AS author FROM telegram_question_draft d
           JOIN users u ON u.telegram_id=d.telegram_id
           WHERE d.telegram_id=? AND d.nonce=?""",
        tid,
        row["nonce"],
    )
    if not draft:
        return None
    data = json.loads(draft["data"])
    if data["step"] != "subject" or (
        data["config"] == talk_core.config(c)["version"]
        and data["people"] == talk_core.targets(c, author=draft["author"])
    ):
        return content
    content = {"message": ROSTER_CHANGED, "buttons": [OPEN, ASK]}
    _discard_photos(c, data, tid)
    c.sql("DELETE FROM telegram_question_draft WHERE telegram_id=?", tid)
    c.sql(
        "UPDATE telegram_question_queue SET prompt=?,nonce=NULL WHERE id=?", packed(content), row["id"]
    )
    expire(c)
    return content


def next_prompt(c):
    """Retry in order per private recipient, without blocking other guests."""
    expire(c)
    for _ in range(32):
        row = c.one(
            """SELECT q.* FROM telegram_question_queue q
             JOIN test_guests g ON g.telegram_id=q.telegram_id
             WHERE q.delivered IS NULL AND q.discarded IS NULL AND q.next_attempt<=?
               AND NOT EXISTS (SELECT 1 FROM telegram_question_queue previous
                  WHERE previous.telegram_id=q.telegram_id AND previous.id<q.id
                  AND previous.delivered IS NULL AND previous.discarded IS NULL)
               AND NOT EXISTS (SELECT 1 FROM telegram_welcome w WHERE w.telegram_id=g.telegram_id
                                AND w.delivered IS NULL AND w.discarded IS NULL)
               AND NOT EXISTS (SELECT 1 FROM telegram_inbox i WHERE i.telegram_id=g.telegram_id
                                AND i.intent='start' AND i.done IS NULL)
             ORDER BY q.id LIMIT 1""",
            c.wall,
        )
        if not row:
            return None
        tid = row["telegram_id"]
        pictures = []
        if row["prompt"]:
            content = recheck_roster(c, row, json.loads(row["prompt"]))
            if content and "picture" in content:
                content = question_images.prompt(c, tid, content)
            if content is None:
                result(c, row["id"], "discard")
                continue
        else:
            # Fetch the authorized external answer at the time of each attempt.
            # Internal notes and a different account's threads can never be selected.
            event = c.one(
                """SELECT d.body,d.thread,d.message FROM talk_delivery d
                JOIN talk_threads t ON t.id=d.thread AND t.owner=d.recipient
                JOIN telegram_question_links link ON link.thread=t.id
                JOIN users u ON u.id=t.owner AND u.telegram_id=link.telegram_id
                LEFT JOIN talk_messages m ON m.id=d.message AND m.thread=t.id
                WHERE d.id=? AND d.audience='author' AND link.telegram_id=?
                  AND t.booking_id IS NULL
                  AND ((m.private=0 AND m.sender!=t.owner) OR
                       (d.message IS NULL AND d.event_key LIKE 'close:%'))""",
                row["delivery"],
                tid,
            )
            if not event:
                result(c, row["id"], "discard")
                continue
            content = {"message": event["body"], "thread": event["thread"]}
            pictures = question_images.buttons(c, event["message"])
        if "thread" in content:
            content["buttons"] = [("Ответить", f"qh:reply:{content['thread']}"), OPEN, *pictures]
        return {"id": row["id"], "telegram_id": tid, **content}
    return None


def result(c, jid, state, delay=0):
    if state == "sent" and c.links:
        c.sql(
            """UPDATE talk_delivery SET delivered=? WHERE id=(
              SELECT delivery FROM telegram_question_queue WHERE id=?) AND delivered IS NULL""",
            c.now,
            jid,
        )
        c.changed()
    if state == "retry":
        c.sql(
            """UPDATE telegram_question_queue
             SET attempts=attempts+1,next_attempt=?+max(?,min(900,10*(1<<min(attempts,6))))
             WHERE id=? AND delivered IS NULL AND discarded IS NULL""",
            c.wall,
            delay,
            jid,
        )
    else:
        c.sql(
            """UPDATE telegram_question_queue SET delivered=?,discarded=?,prompt=NULL,nonce=NULL
            WHERE id=? AND delivered IS NULL AND discarded IS NULL""",
            c.wall if state == "sent" else None,
            None if state == "sent" else c.wall,
            jid,
        )
        if state == "discard":
            retire_discarded(c)
