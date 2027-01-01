"""Telegram receiver. The test gateway cannot opt into external channels or directories."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramConflictError,
    TelegramForbiddenError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    MenuButtonWebApp,
    WebAppInfo,
)
from aiogram.types.input_file import FSInputFile

from . import (
    auth,
    bot_commands,
    bot_ops,
    bot_private,
    bot_queue,
    bot_transport,
    jobs,
    private_questions,
    question_images,
    talk_channel,
    tasks,
)
from .access import maintenance, rights
from .common import ROOT, Problem, fixture, packed
from .directory import sync
from .store import Context, Store, create_user

# A typed reference is not an invitation. Its number conveys no authority, and
# the gateway must never look up the object or reveal its state in the reply.
ROUTE_LABELS = {
    "booking": "Открыть бронь",
    "model": "Открыть модель",
    "studio": "Открыть студию",
    "chat": "Открыть чат",
    "talk": "Открыть обращение",
    "work": "Открыть передачу",
    "review": "Открыть анкету",
    "people": "Открыть профиль",
    "problems": "Открыть проблему",
    "amend": "Открыть изменение",
}


def link_target(kind, raw):
    if kind not in ROUTE_LABELS or not re.fullmatch(r"[1-9][0-9]{0,15}", raw):
        return None
    if kind == "studio" and raw not in ("626", "628"):
        return None
    return int(raw)


@dataclass
class Gateway:
    origin: str = ""
    bot: Bot | None = field(default=None, repr=False)
    bot_name: str = ""
    live: bool = False
    fault: str = ""
    retrying: bool = False
    talk_channel: int | None = None
    links: bot_queue.Links | None = None
    operations: bool = False
    invite_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    invites: dict[str, str] = field(default_factory=dict, repr=False)

    async def rotate(self):
        async with self.invite_lock:
            return self.tickets()

    def tickets(self):
        if not self.bot or not self.live or self.links:
            return {}
        self.invites = {"i-" + secrets.token_urlsafe(27): name for name in ("match", "manual", "nick")}
        return {
            name: f"https://t.me/{self.bot_name}?start={token}" for token, name in self.invites.items()
        }


def enqueue_menu(c: Context, tid=None):
    """Schedule an idempotent update for invited private chats. Never persist an origin."""
    c.sql(
        """INSERT INTO telegram_menu(telegram_id)
           SELECT telegram_id FROM test_guests WHERE (? IS NULL OR telegram_id=?)
           ON CONFLICT(telegram_id) DO UPDATE SET generation=generation+1,attempts=0,
           next_attempt=0,delivered=NULL,discarded=NULL
           WHERE telegram_menu.discarded IS NULL OR ? IS NOT NULL""",
        tid,
        tid,
        tid,
    )


def activate(c: Context, bot_id: int):
    if c.links or c.one("SELECT 1 FROM connected_instance"):
        raise Problem(409, "WRONG_BOT", "Для примерки ролей нужна отдельная тестовая база.")
    owner = c.one("SELECT bot_id FROM test_owner")
    if owner and owner[0] != bot_id:
        raise Problem(409, "WRONG_BOT", "В этом экземпляре уже был другой тестовый бот.")
    if not owner:
        if c.one("SELECT 1 FROM users LIMIT 1"):
            raise Problem(409, "DB", "Для Telegram нужен отдельный чистый экземпляр.")
        c.sql("INSERT INTO test_owner VALUES(1,?)", bot_id)
        actor = auth.ACTORS["senior"]
        uid = create_user(c.db, actor, c.now)
        p = {
            "last": "Ветрова",
            "first": "Ирина",
            "org": ["Media BMSTU"],
            "unit": ["Прод"],
            "level": "Активист",
        }
        c.sql(
            """UPDATE users SET profile=?,profile_version=1,verified=?,step='member',source='manual' WHERE id=?""",
            packed(p),
            c.now,
            uid,
        )
        c.sql("UPDATE grants SET staff='senior',reason='Локальный проверяющий' WHERE user_id=?", uid)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
        # Exclude unbound demo IDs from the Telegram table. An invitation creates at most one row.
        sheet = fixture("organization")
        sheet["rows"] = [r for r in sheet["rows"] if r[0] in ("r07", "r08", "r09")]
        c.sql("UPDATE mock_sheet SET data=?", packed(sheet))
        c.sql("UPDATE sync_state SET snapshot=?,last_success=?", packed(sheet["rows"]), c.now)
    # The public origin can change on each restart, including after a clean shutdown.
    enqueue_menu(c)
    # A previous run's cookies and local reviewer keys cannot be used after the listener restarts.
    c.sql("DELETE FROM sessions")
    c.changed()


def admit(c: Context, person: dict, scenario):
    tid = person["id"]
    if c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", tid):
        return True
    if c.links:
        # Connected instances only remember who initiated a private chat. No fictional
        # identity, directory row, consent or staff role is created by /start.
        c.sql("INSERT INTO test_guests VALUES(?,?,'manual')", tid, c.now)
        return True
    if scenario not in ("manual", "match", "nick") or any(a["id"] == tid for a in auth.ACTORS.values()):
        return False
    c.sql("INSERT INTO test_guests VALUES(?,?,?)", tid, c.now, scenario)
    if scenario != "manual":
        sheet = json.loads(c.one("SELECT data FROM mock_sheet")[0])
        key = f"t{len(sheet['rows']) + 1}"
        sheet["rows"].append(
            [
                key,
                tid if scenario == "match" else None,
                person.get("username") or "",
                "Смирнова" if scenario == "match" else "Чужакова",
                "Анна" if scenario == "match" else "Ева",
                "",
                ["Media BMSTU"],
                ["Видеоотдел"],
                "Стажёр",
                *([""] * (len(sheet["header"]) - 9)),
            ]
        )
        c.sql("UPDATE mock_sheet SET data=?", packed(sheet))
    c.changed()
    return True


def start_update(c: Context, bot_id, update_id):
    c.sql(
        "INSERT OR IGNORE INTO telegram_inbox(bot_id,update_id,received,done) VALUES (?,?,?,NULL)",
        bot_id,
        update_id,
        c.now,
    )
    return (
        c.one("SELECT done FROM telegram_inbox WHERE bot_id=? AND update_id=?", bot_id, update_id)[0]
        is None
    )


def finish_update(c: Context, bot_id, update_id):
    c.sql("UPDATE telegram_inbox SET done=? WHERE bot_id=? AND update_id=?", c.now, bot_id, update_id)


def staff_sync(c: Context, tid):
    user = c.one("SELECT id FROM users WHERE telegram_id=?", tid)
    if not user:
        return None
    c.signed_in(user[0])
    if not rights(c)["senior"]:
        return None
    return sync(c)


def next_message(c: Context):
    from .booking_core import current_notice

    if maintenance(c):
        return None
    # Only the head of each recipient's queue may be sent. A deferred attempt for
    # one guest must neither overtake a greeting nor stall unrelated recipients.
    for _ in range(40):
        job = c.one(
            """SELECT o.*,u.telegram_id FROM outbox o JOIN users u ON u.id=o.recipient
               JOIN test_guests g ON g.telegram_id=u.telegram_id
               WHERE o.delivered IS NULL AND o.discarded IS NULL AND o.next_attempt<=?
               AND NOT EXISTS (SELECT 1 FROM bot_delivery d WHERE d.code='outbox:'||o.id
                              AND d.status IN ('sending','check'))
               AND NOT EXISTS (SELECT 1 FROM outbox p WHERE p.recipient=o.recipient AND p.id<o.id
                              AND p.delivered IS NULL AND p.discarded IS NULL AND NOT EXISTS
                              (SELECT 1 FROM bot_delivery d WHERE d.code='outbox:'||p.id AND d.status='check'))
               AND NOT EXISTS (SELECT 1 FROM telegram_welcome w WHERE w.telegram_id=g.telegram_id
                              AND w.delivered IS NULL AND w.discarded IS NULL)
               AND NOT EXISTS (SELECT 1 FROM telegram_inbox i WHERE i.telegram_id=g.telegram_id
                              AND i.intent='start' AND i.done IS NULL)
               ORDER BY o.id LIMIT 1""",
            c.now,
        )
        if job is None:
            return None
        if not tasks.before_delivery(c, job):
            continue
        c.signed_in(job["recipient"])
        # Re-evaluate the *current* permission for every attempt, including deferred ones.
        if not current_notice(c, job) or (
            job["staff_only"] and not rights(c)["admin" if job["staff_only"] == 2 else "senior"]
        ):
            c.sql("UPDATE outbox SET discarded=? WHERE id=?", c.now, job["id"])
            continue
        return dict(job)
    return None


def sent(c: Context, jid, success, key=None, delay=0):
    # A board notification may be withdrawn while the request is in flight.
    where = " WHERE id=? AND (? IS NULL OR event_key=?) AND delivered IS NULL AND discarded IS NULL"
    if success:
        if c.sql("UPDATE outbox SET delivered=?" + where, c.now, jid, key, key).rowcount:
            c.changed()
    else:
        c.sql(
            "UPDATE outbox SET attempts=attempts+1,next_attempt=?+max(?,min(900,10*(1<<min(attempts,6))))"
            + where,
            c.now,
            delay,
            jid,
            key,
            key,
        )


def local_delivery(c):
    # The sole local reviewer has no Telegram recipient.
    uid = c.one("SELECT id FROM users WHERE telegram_id=?", auth.ACTORS["senior"]["id"])
    if uid:
        jobs.deliver(c, local_reviewer=uid[0])


def discard(c, jid, key):
    if c.sql(
        "UPDATE outbox SET discarded=? WHERE id=? AND event_key=? AND delivered IS NULL AND discarded IS NULL",
        c.now,
        jid,
        key,
    ).rowcount:
        c.changed()


def for_private_user(update):
    """Handle only the entry and directory commands here. Drafts have their own private-chat checks."""
    m = update.message
    if (
        not m
        or not m.from_user
        or m.from_user.is_bot
        or m.chat.type != "private"
        or m.chat.id != m.from_user.id
    ):
        return None
    text = (m.text or "").strip()
    match = re.fullmatch(r"/start(?:@[A-Za-z0-9_]+)?(?: ([a-zA-Z0-9_-]{1,64}))?", text)
    if not match and text != "/membersync":
        return None
    return (
        "start" if match else "membersync",
        {"id": m.from_user.id, "username": m.from_user.username},
        match.group(1) if match else None,
    )


def cursor(c, bot_id):
    r = c.one(
        "SELECT next_offset FROM telegram_cursor WHERE bot_id=? AND recorded>?", bot_id, c.now - 604800
    )
    return r[0] if r else None


def record_batch(c: Context, bot_id, updates, invitations, photo=None, operations=None):
    operations = operations or bot_ops.Config()
    # This transaction also consumes each invitation at most once within the batch.
    # A crash invalidates all volatile invitations but leaves admitted guests and work intact.
    if not bot_queue.linked(c, bot_id):
        raise Problem(409, "WRONG_BOT", "Запущен другой тестовый бот.")
    consumed = set()
    last = cursor(c, bot_id) or 0
    for update in updates:
        number = update.update_id
        last = max(last, number + 1)
        if c.one("SELECT 1 FROM telegram_inbox WHERE bot_id=? AND update_id=?", bot_id, number):
            continue
        start_update(c, bot_id, number)
        message = update.message
        if message and any(
            getattr(message, key, None)
            for key in (
                "business_connection_id",
                "sender_business_bot",
                "via_bot",
                "edit_date",
                "guest_query_id",
            )
        ):
            finish_update(c, bot_id, number)
            continue
        if (
            c.links
            and message
            and message.chat.type == "private"
            and message.from_user
            and not message.from_user.is_bot
            and message.from_user.id == message.chat.id
        ):
            admit(c, {"id": message.chat.id}, None)
        if bot_commands.receive(c, update, bot_id, operations.bot_name) or bot_ops.receive(
            c, update, bot_id, operations
        ):
            finish_update(c, bot_id, number)
            continue
        intent = for_private_user(update)
        if not intent:
            private_questions.receive(c, update, bot_id, photo, examples=not c.links)
        if intent:
            op, person, code = intent
            scenario = invitations.get(code) if code not in consumed else None
            previous = c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", person["id"])
            kind, _, raw = (code or "").partition("_")
            target = link_target(kind, raw)
            if kind in ROUTE_LABELS:
                if not previous or target is None:
                    finish_update(c, bot_id, number)
                    continue
                scenario = None
            if admit(c, person, scenario):
                if not previous and scenario:
                    consumed.add(code)
                c.sql(
                    "UPDATE telegram_inbox SET intent=?,telegram_id=? WHERE bot_id=? AND update_id=?",
                    op,
                    person["id"],
                    bot_id,
                    number,
                )
                if target is not None:
                    c.sql("INSERT INTO telegram_booking_links VALUES(?,?,?)", bot_id, number, target)
                    if kind != "booking":
                        c.sql("INSERT INTO telegram_route_kinds VALUES(?,?,?)", bot_id, number, kind)
                continue
        finish_update(c, bot_id, number)
    if updates:
        c.sql("INSERT OR REPLACE INTO telegram_cursor VALUES(?,?,?)", bot_id, last, c.now)
    return consumed


def dispatch_one(c: Context, bot_id):
    # Provisioning a reply, applying any local effect and marking the update are atomic.
    item = c.one(
        """SELECT i.*,l.kind,l.object_no FROM telegram_inbox i
            LEFT JOIN telegram_link_targets l USING(bot_id,update_id)
            WHERE i.bot_id=? AND i.done IS NULL ORDER BY i.update_id LIMIT 1""",
        bot_id,
    )
    if not item:
        return False
    tid = item["telegram_id"]
    number = item["update_id"]
    if item["intent"] == "start":
        # Multiple /start commands before a successful greeting need one fresh
        # reply. A new /start after delivery is a deliberate request for a new button.
        waiting = c.one(
            """SELECT w.id FROM telegram_welcome w LEFT JOIN telegram_link_targets l USING(bot_id,update_id)
             WHERE w.bot_id=? AND w.telegram_id=? AND l.kind IS ? AND l.object_no IS ?
               AND w.delivered IS NULL AND w.discarded IS NULL ORDER BY w.id LIMIT 1""",
            bot_id,
            tid,
            item["kind"],
            item["object_no"],
        )
        # A second command cannot bypass the Bot API retry interval.
        if waiting:
            c.sql("DELETE FROM telegram_booking_links WHERE bot_id=? AND update_id=?", bot_id, number)
        else:
            c.sql(
                "INSERT OR IGNORE INTO telegram_welcome(bot_id,update_id,telegram_id) VALUES(?,?,?)",
                bot_id,
                number,
                tid,
            )
    elif item["intent"] == "membersync":
        result = staff_sync(c, tid)
        if result:
            message = (
                result["error"]
                or f"Сверка завершена. Изменений — {result['changed']}. Расхождений — {result['issues']}."
            )
            c.notify(f"membersync:{bot_id}:{number}", c.uid, message, "sync", staff=True)
    finish_update(c, bot_id, number)
    return True


def next_welcome(c: Context):
    item = c.one(
        """SELECT w.*,l.kind,l.object_no FROM telegram_welcome w
                LEFT JOIN telegram_link_targets l USING(bot_id,update_id)
                WHERE delivered IS NULL AND discarded IS NULL AND next_attempt<=?
                 AND NOT EXISTS(SELECT 1 FROM telegram_welcome p WHERE p.telegram_id=w.telegram_id
                  AND p.delivered IS NULL AND p.discarded IS NULL AND p.id<w.id)
                ORDER BY id LIMIT 1""",
        c.now,
    )
    return dict(item) if item else None


def welcome_sent(c: Context, jid, state, delay=0):
    if state in ("sent", "blocked"):
        c.sql(
            """DELETE FROM telegram_booking_links WHERE (bot_id,update_id) IN
                (SELECT bot_id,update_id FROM telegram_welcome WHERE id=?)""",
            jid,
        )
    if state == "sent":
        c.sql("UPDATE telegram_welcome SET delivered=? WHERE id=?", c.now, jid)
        enqueue_menu(c, c.one("SELECT telegram_id FROM telegram_welcome WHERE id=?", jid)[0])
    elif state == "blocked":
        c.sql("UPDATE telegram_welcome SET discarded=? WHERE id=?", c.now, jid)
        tid = c.one("SELECT telegram_id FROM telegram_welcome WHERE id=?", jid)[0]
        enqueue_menu(c, tid)
        c.sql("UPDATE telegram_menu SET discarded=? WHERE telegram_id=?", c.now, tid)
    else:
        c.sql(
            """UPDATE telegram_welcome SET attempts=attempts+1,next_attempt=?+max(?,min(900,5*(1<<min(attempts,7))))
                 WHERE id=?""",
            c.now,
            delay,
            jid,
        )


def next_menu(c: Context, tid=None):
    item = c.one(
        """SELECT * FROM telegram_menu m WHERE (? IS NULL OR m.telegram_id=?)
         AND delivered IS NULL AND discarded IS NULL AND next_attempt<=?
         AND NOT EXISTS(SELECT 1 FROM telegram_welcome p WHERE p.telegram_id=m.telegram_id
             AND p.delivered IS NULL AND p.discarded IS NULL)
         ORDER BY next_attempt,telegram_id LIMIT 1""",
        tid,
        tid,
        c.now,
    )
    return dict(item) if item else None


def menu_result(c: Context, item, state, delay=0):
    params = (item["telegram_id"], item["generation"])
    if state == "sent":
        c.sql(
            "UPDATE telegram_menu SET delivered=? WHERE telegram_id=? AND generation=?", c.now, *params
        )
    elif state == "blocked":
        c.sql(
            "UPDATE telegram_menu SET discarded=? WHERE telegram_id=? AND generation=?", c.now, *params
        )
    else:
        c.sql(
            """UPDATE telegram_menu SET attempts=attempts+1,next_attempt=?+max(?,min(900,5*(1<<min(attempts,7))))
          WHERE telegram_id=? AND generation=?""",
            c.now,
            delay,
            *params,
        )


def pending(c: Context):
    """Only aggregate counts are returned to the local status command."""
    return dict(
        c.one("""SELECT
         (SELECT count(*) FROM telegram_menu WHERE delivered IS NULL AND discarded IS NULL) AS menus,
         (SELECT count(*) FROM telegram_welcome WHERE delivered IS NULL AND discarded IS NULL) AS greetings,
         (SELECT count(*) FROM outbox o JOIN users u ON u.id=o.recipient
           JOIN test_guests g ON g.telegram_id=u.telegram_id
           WHERE o.delivered IS NULL AND o.discarded IS NULL)
          + (SELECT count(*) FROM telegram_question_queue
             WHERE delivered IS NULL AND discarded IS NULL) AS notifications""")
    )


def retry_delay(exc):
    return int(exc.retry_after) if isinstance(exc, TelegramRetryAfter) else 0


class TestBot:
    def __init__(self, bot: Bot, store: Store, gateway: Gateway):
        self.bot, self.store, self.gateway = bot, store, gateway
        if store.links != gateway.links or (store.links and store.links.bot_id != bot.id):
            raise ValueError("Шлюз и экземпляр не совпадают.")
        self.ops = bot_ops.Config(enabled=gateway.operations, bot_name=gateway.bot_name)

    def button(self, route="", *, help_button=False):
        url = self.gateway.origin + "/" + ("#" + route if route else "")
        label = "Открыть доску" if route == "board" else "Открыть Оборудыш"
        kind, _, raw = route.partition("/")
        if link_target(kind, raw) is not None:
            label = ROUTE_LABELS[kind]
        rows = [[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))]]
        if help_button:
            title, action = private_questions.ASK
            rows.append([InlineKeyboardButton(text=title, callback_data=action)])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def accept(self, updates):
        async with self.gateway.invite_lock:

            async def commit(batch, photo=None):
                used = await self.store.call(
                    record_batch, self.bot.id, batch, dict(self.gateway.invites), photo, self.ops
                )
                for code in used:
                    self.gateway.invites.pop(code, None)

            # A caption and its photo are one update. Flush earlier choices first, so
            # an album and a /cancel in one long-poll response follow the user's order.
            batch = []
            for item in updates:
                if getattr(item.message, "photo", None):
                    if batch:
                        await commit(batch)
                        batch = []
                    photo = await private_questions.download(self.bot, self.store, item)
                    await commit([item], photo)
                else:
                    batch.append(item)
            if batch:
                await commit(batch)
        for update in updates:
            q = private_questions.callback(update, self.bot.id) or bot_commands.callback(
                update, self.bot.id
            )
            if q:
                try:
                    await self.bot.answer_callback_query(callback_query_id=q.id)
                except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter, TimeoutError):
                    # An expired spinner cannot invalidate an already committed action.
                    pass
        while await self.store.call(dispatch_one, self.bot.id):
            pass

    async def question(self):
        item = await self.store.call(bot_private.take, self.bot.id, "question")
        if not item:
            return False
        destination = self.gateway.origin + "/"
        if item.get("thread"):
            destination += f"#talk/{item['thread']}"
        rows = [
            [InlineKeyboardButton(text=label, web_app=WebAppInfo(url=destination))]
            if action == "app"
            else [InlineKeyboardButton(text=label, callback_data=action)]
            for label, action in item["buttons"]
        ]
        markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        try:
            image = None
            text = item["message"]
            if "picture" in item:
                image = await question_images.prepare(self.store, self.bot, self.gateway, item)
                if image is None:
                    text += " недоступно. Попробуй позже или попроси команду прислать снимок ещё раз."
            if image is not None:
                result = await self.bot.send_photo(
                    item["telegram_id"], image, caption=text, reply_markup=markup, protect_content=True
                )
            else:
                result = await self.bot.send_message(
                    item["telegram_id"],
                    text,
                    reply_markup=markup,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
        except (Problem, TelegramForbiddenError, TelegramBadRequest):
            await self.store.call(bot_private.record, item, "discard")
        except TelegramUnauthorizedError:
            await self.store.call(bot_private.record, item, "retry", 60)
            raise
        except Exception as exc:
            await self.store.call(bot_private.record, item, self.failure(exc), retry_delay(exc))
        else:
            await self.record_reply(item, result)
        return True

    def failure(self, exc):
        if isinstance(exc, TelegramRetryAfter):
            return "retry"
        if isinstance(exc, ConnectionRefusedError):
            return "retry"
        return "check"

    async def record_reply(self, item, response):
        receipt = getattr(response, "message_id", None)
        valid = (
            type(receipt) is int
            and receipt > 0
            and getattr(getattr(response, "chat", None), "id", None) == item["telegram_id"]
        )
        return await self.store.call(
            bot_private.record,
            item,
            "sent" if valid else "check",
            0,
            receipt if valid else None,
        )

    async def welcome(self):
        item = await self.store.call(bot_private.take, self.bot.id, "welcome")
        if not item:
            return False
        tid = item["telegram_id"]
        msg = (
            "Привет! Я Оборудыш. Здесь можно забронировать съёмочную технику и студии 626 и 628 Media BMSTU.\n\n"
            "Это тестовая версия. Используй вымышленные данные. Открой приложение и проверь свой профиль."
        )
        if self.store.links:
            msg = "Привет! Я Оборудыш. Здесь можно забронировать технику и студии 626 и 628 Media BMSTU. Открой приложение или задай вопрос команде."
        route = ""
        if item["kind"]:
            # Always construct from the current origin and the stored typed reference.
            route = f"{item['kind']}/{item['object_no']}"
            msg = "Открой ссылку в приложении. При входе мы проверим доступ."
        try:
            image = ROOT / "fixtures/welcome.png"
            text_only = bool(route) or not image.is_file()
            if not text_only:
                try:
                    result = await self.bot.send_photo(
                        tid, FSInputFile(image), caption=msg, reply_markup=self.button(help_button=True)
                    )
                except (TelegramBadRequest, FileNotFoundError, PermissionError):
                    text_only = True
            if text_only:
                result = await self.bot.send_message(
                    tid, msg, reply_markup=self.button(route, help_button=not route)
                )
        except (TelegramForbiddenError, TelegramBadRequest):
            await self.store.call(bot_private.record, item, "discard")
        except TelegramUnauthorizedError:
            await self.store.call(bot_private.record, item, "retry", 60)
            raise
        except Exception as exc:
            await self.store.call(bot_private.record, item, self.failure(exc), retry_delay(exc))
        else:
            # Successful greeting and queued menu refresh commit together.
            if await self.record_reply(item, result):
                await self.menu(tid)
        return True

    async def menu(self, tid=None):
        item = await self.store.call(next_menu, tid)
        if not item:
            return False
        try:
            result = await self.bot.set_chat_menu_button(
                chat_id=item["telegram_id"],
                menu_button=MenuButtonWebApp(
                    text="Оборудыш", web_app=WebAppInfo(url=self.gateway.origin + "/")
                ),
            )
            state = "retry" if result is False else "sent"
        except TelegramForbiddenError:
            state = "blocked"
        except TelegramUnauthorizedError:
            raise
        except Exception as exc:
            await self.store.call(menu_result, item, "retry", retry_delay(exc))
            return True
        await self.store.call(menu_result, item, state)
        return True

    async def poll(self):
        while self.gateway.live:
            try:
                while await self.store.call(dispatch_one, self.bot.id):
                    pass
                offset = await self.store.call(cursor, self.bot.id)
                updates = await self.bot.get_updates(
                    offset=offset,
                    timeout=22,
                    allowed_updates=["message", "callback_query"]
                    + (["channel_post"] if self.store.links else []),
                )
                if updates:
                    await self.accept(updates)
                self.gateway.retrying = False
            except (TelegramConflictError, TelegramUnauthorizedError):
                self.gateway.fault = (
                    "Получатель остановлен. Проверь токен и закрой другие запуски тестового бота."
                )
                self.gateway.live = False
                return
            except Exception:
                # A Bot API exception may contain a request URL with credentials. Never log it.
                self.gateway.retrying = True
                await asyncio.sleep(4)

    async def drain_once(self):
        if not self.store.links:
            await self.store.call(local_delivery)
        greeted = await self.welcome()
        refreshed = await self.menu()
        answered = await self.question()
        delivered = await bot_transport.deliver_one(self.store, self.bot, self.gateway)
        if self.store.links:
            return greeted or refreshed or answered or delivered
        job = await self.store.call(bot_private.take_notice, self.bot.id)
        if not job:
            return greeted or refreshed or answered or delivered
        try:
            payload = job.get("actions")
            result = await self.bot.send_message(
                job["telegram_id"],
                payload["text"] if payload else job["message"],
                reply_markup=bot_transport.markup(payload, self.gateway, private=True)
                if payload
                else self.button(job["route"]),
            )
        except (TelegramForbiddenError, TelegramBadRequest):
            await self.store.call(bot_private.record_notice, job, "discard")
        except TelegramUnauthorizedError:
            await self.store.call(bot_private.record_notice, job, "retry", 60)
            raise
        except Exception as exc:
            await self.store.call(bot_private.record_notice, job, self.failure(exc), retry_delay(exc))
        else:
            receipt = getattr(result, "message_id", None)
            valid = (
                type(receipt) is int
                and receipt > 0
                and getattr(getattr(result, "chat", None), "id", None) == job["telegram_id"]
            )
            await self.store.call(
                bot_private.record_notice,
                job,
                "sent" if valid else "check",
                0,
                receipt if valid else None,
            )
        return True

    async def services(self):
        while self.gateway.live:
            try:
                active = False
                if self.gateway.operations:
                    active = await bot_ops.run_once(self.store, self.bot.id, self.ops)
                if self.gateway.talk_channel and self.store.links:
                    active |= await talk_channel.deliver_one(
                        self.store, self.bot, self.gateway.talk_channel
                    )
                if not active:
                    await asyncio.sleep(2)
            except TelegramUnauthorizedError:
                self.gateway.fault = "Подключение бота потеряно."
                self.gateway.live = False
                return
            except Exception:
                await asyncio.sleep(3)

    async def drain(self):
        while self.gateway.live:
            try:
                if not await self.drain_once():
                    await asyncio.sleep(1)
            except TelegramUnauthorizedError:
                self.gateway.fault = "Отправка остановлена. Проверь токен отдельного тестового бота."
                self.gateway.live = False
                return
            except Exception:
                await asyncio.sleep(3)
