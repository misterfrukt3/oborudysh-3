"""Private commands and one-use, account-bound Telegram keyboards."""

import json
import re
import secrets
from datetime import datetime

from . import access, bot_links, bot_queue, reports, reports_scores
from .common import Problem, packed
from .reports_delivery import splits

PERIODS = {
    "today": "Сегодня",
    "tomorrow": "Завтра",
    "open": "Незавершённые задачи",
    "late": "Просроченные возвраты",
    "unclaimed": "Без ответственного",
}
COMMAND = re.compile(r"/([a-z]+)(?:@([A-Za-z0-9_]{1,32}))?(?:\s+([^\n]{1,80}))?")
ADMIN = {"test", "digest"}
SENIOR = {"scorestatus", "membersync", "scoresync", "publish"}


def callback(update, bot_id):
    q = getattr(update, "callback_query", None)
    if not q or not isinstance(q.data, str) or not re.fullmatch(r"bc:[a-f0-9]{24}:\d{1,2}", q.data):
        return None
    m = getattr(q, "message", None)
    if (
        m
        and m.chat.type == "private"
        and q.from_user
        and not q.from_user.is_bot
        and m.chat.id == q.from_user.id
        and getattr(getattr(m, "from_user", None), "id", None) == bot_id
    ):
        return q
    return None


def source(m):
    """Report only a chat/channel origin. Never treat a forwarded person's ID as a chat."""
    origin = getattr(m, "forward_origin", None)
    if origin is not None:
        kind = getattr(origin, "type", None)
        chat = origin.chat if kind == "channel" else origin.sender_chat if kind == "chat" else None
    else:
        chat = getattr(m, "forward_from_chat", None)
    if (
        chat
        and chat.type in ("channel", "group", "supergroup")
        and type(chat.id) is int
        and chat.id < 0
    ):
        return chat.id
    return None


def keyboard(c, tid, options):
    if not options:
        return []
    token = secrets.token_hex(12)
    c.sql(
        "INSERT INTO bot_choices VALUES(?,?,?,?)",
        token,
        tid,
        packed([row[1:] for row in options]),
        c.now + 600,
    )
    return [[row[0], f"bc:{token}:{i}"] for i, row in enumerate(options)]


def choose(c, q):
    _, token, i = q.data.split(":")
    options = c.one(
        "SELECT options FROM bot_choices WHERE token=? AND telegram_id=? AND expires>?",
        token,
        q.from_user.id,
        c.now,
    )
    if not options:
        return None
    choices = json.loads(options[0])
    if int(i) >= len(choices):
        return None
    c.sql("DELETE FROM bot_choices WHERE token=?", token)
    return choices[int(i)]


def summary(body):
    """Report chunks share the same formatting in a preview and a scheduled delivery."""
    lines = [body["title"]]
    if body.get("day"):
        lines[0] += " · " + datetime.strptime(body["day"], "%Y-%m-%d").strftime("%d.%m.%Y")
    group = None
    for item in body["items"]:
        if item.get("group") and item["group"] != group:
            group = item["group"]
            lines.extend(("", group))
        lines.append(item["text"])
    if not body["items"]:
        lines.append(body.get("message") or "Задач нет.")
    return "\n".join(lines)


def _period(value):
    if value in PERIODS:
        return value
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
        return datetime.strptime(value, "%d.%m.%Y").date().isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    raise ValueError


def status(c):
    summary = ["Выгрузка в таблицы" if c.links and c.links.reports else "Внешняя выгрузка отключена"]
    for row in reports_scores.status(c):
        title = "Баллы" if row["kind"] == "points" else "Итоги заявок"
        summary.append(
            f"{title} · отправлено {row['sent']}, в очереди {row['waiting']}, ошибок {row['error']}."
        )
        if row["last"]:
            from .schedule import fmt

            summary.append(
                "Последний успех · " + fmt(int(datetime.fromisoformat(row["last"]).timestamp()))
            )
        if row["errors"]:
            summary.append(
                "Последняя ошибка · " + (row["errors"][0]["message"] or "Проверь выгрузку в админке.")
            )
    return "\n".join(summary)


def _handle(c, tid, code, name, arg="", token=None):
    if name not in ADMIN | SENIOR | {"close", "forward", "chatid"}:
        return False

    def send(text, *, options=(), route="", part=0, preview=None):
        data = {"text": text, "buttons": keyboard(c, tid, options), "route": route}
        if preview:
            data.update(bot_links.routes(c, preview, True))
            data["preview"] = [period, body["token"]]
        bot_queue.enqueue(
            c, f"{code}:{part}", "reply", tid, data, owner=owner, gate=gate, expires=c.now + 600
        )

    owner, gate = None, "guest"
    if name in ("chatid", "forward"):
        if name == "chatid":
            send(f"ID этого чата · {tid}")
        elif arg:
            send(f"ID исходного чата · {arg}")
        else:
            send("Telegram скрыл источник или у пересланного сообщения нет номера чата.")
        return True
    if name == "close":
        send("Предпросмотр закрыт. Публикации не было.")
        return True
    actor = c.one("SELECT id FROM users WHERE telegram_id=?", tid)
    if not actor:
        return True
    c.signed_in(actor["id"])
    required = "senior" if name in SENIOR else "admin"
    if not access.rights(c)[required] or c.preview_user:
        return True
    gate = required
    owner = c.uid
    if name == "test":
        if arg not in reports.SAMPLES:
            send(
                "Выбери пример. Его получишь только ты.",
                options=[(title, "test", sample) for sample, title in reports.SAMPLES.items()],
            )
        else:
            if arg == "personal" and access.rights(c)["senior"]:
                gate = "senior"
            send(summary(reports.sample(c, {"sample": arg})))
    elif name == "scorestatus":
        send(status(c), route="scores")
    elif name in ("membersync", "scoresync"):
        from .bot_exchange import request

        try:
            outcome = request(c, name, code)
        except Problem as exc:
            send(exc.message)
        else:
            send(f"Задание №{outcome['job']} принято. Сообщу результат отдельным сообщением.")
    elif name == "digest":
        if not arg:
            send(
                "Какую сводку показать? Для другого дня отправь /digest ДД.ММ.ГГГГ.",
                options=[(title, "digest", value) for value, title in PERIODS.items()],
            )
            return True
        try:
            period = _period(arg)
            body = reports.preview(c, period)
        except (Problem, ValueError, OverflowError, OSError):
            send("Не удалось распознать дату. Укажи её в формате /digest ДД.ММ.ГГГГ.")
            return True
        options = [("Закрыть", "close", "")]
        if access.rights(c)["senior"] and c.links and c.links.work:
            options.insert(0, ("Опубликовать в рабочий канал", "publish", period, body["token"]))
        parts = list(splits(body["items"])) or [[]]
        for i, chunk in enumerate(parts):
            send(
                "Предпросмотр\n" + summary({**body, "items": chunk}),
                options=options if i == len(parts) - 1 else (),
                route=body.get("route", ""),
                part=i,
                preview={**body, "items": chunk},
            )
    elif name == "publish":
        if not token or not c.links or not c.links.work:
            return True
        try:
            result = reports.command(
                c, "POST", ["publish"], {"period": arg, "token": token, "confirm": True}
            )
        except Problem:
            send("Сводка изменилась. Запроси /digest ещё раз и проверь новый вариант.")
        else:
            send(
                "Публикация поставлена в очередь."
                if result["status"] == "waiting"
                else "Нет данных для публикации."
            )
    return True


def receive(c, update, bot_id, bot_name=""):
    """Consumed even on denial. A forwarded command can never trigger an operation."""
    key = f"update:{bot_id}:{update.update_id}"
    q = callback(update, bot_id)
    if q:
        if c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", q.from_user.id):
            selection = choose(c, q)
            if selection:
                _handle(c, q.from_user.id, key, *selection)
        return True
    m = update.message or getattr(update, "channel_post", None)
    if not m:
        return False
    tid = m.chat.id
    text = (m.text or "").strip()
    match = COMMAND.fullmatch(text)
    if match and match[2] and match[2].casefold() != bot_name.casefold():
        return True
    forwarded = any(
        getattr(m, k, None)
        for k in (
            "forward_origin",
            "forward_from_chat",
            "forward_date",
            "forward_sender_name",
            "forward_from",
        )
    )
    if m.chat.type != "private":
        if (
            c.links
            and match
            and match[1] == "chatid"
            and not match[3]
            and not forwarded
            and m.chat.type in ("group", "supergroup", "channel")
            and tid < 0
        ):
            bot_queue.enqueue(c, key, "chatid", tid, {}, gate="room", expires=c.now + 300)
        return True
    if (
        not m.from_user
        or m.from_user.is_bot
        or m.from_user.id != tid
        or getattr(m, "sender_chat", None)
    ):
        return True
    if not c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", tid):
        return forwarded
    if forwarded:
        return _handle(c, tid, key, "forward", source(m))
    if not match:
        return False
    name = match[1]
    if name == "start" and (match[3] or "").startswith("go_"):
        page = bot_links.page(match[3][3:].replace("_", "/"))
        if c.links and page:
            bot_queue.enqueue(
                c,
                key,
                "reply",
                tid,
                {"text": "Открой раздел в приложении. При входе проверим доступ.", "route": page},
                expires=c.now + 600,
            )
        return True
    if name == "membersync" and not c.links:
        return False  # Existing test gateway can only synchronise the fictional directory.
    if name not in ADMIN | SENIOR | {"chatid"} or name == "publish":
        return False
    return _handle(c, tid, key, name, match[3] or "")
