"""Private, opt-in operations. Network transport belongs exclusively to the gateway."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import secrets
import sqlite3
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from tools import gateway_recovery as gateway
from tools import recovery

from . import access, bot_ops_backup, directory
from .common import ROOT, Problem, packed, timestamp
from .store import Context, Store


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    bot_name: str = ""
    mini_app: bool | None = None
    work_channel: bool | None = None
    history_channel: bool | None = None
    directory: bool | None = None


def _positive(value):
    return type(value) is int and 0 < value < 2**63


def _author(c, bot_id, tid):
    if c.demo or c.preview_user is not None or not _positive(bot_id) or not _positive(tid):
        return None
    binding = bot_ops_backup.binding(c)
    if not binding or binding[1] != bot_id:
        return None
    row = c.one(
        """SELECT u.id FROM users u JOIN test_guests g ON g.telegram_id=u.telegram_id
           WHERE u.telegram_id=?""",
        tid,
    )
    if row and access.rights(c, c.user(row[0]))["senior"]:
        return row[0]
    return None


def _private_sender(msg):
    sender = getattr(msg, "from_user", None)
    chat = getattr(msg, "chat", None)
    tid = getattr(sender, "id", None)
    if (
        _positive(tid)
        and getattr(sender, "is_bot", None) is False
        and getattr(chat, "type", None) == "private"
        and _positive(getattr(chat, "id", None))
        and chat.id == tid
        and not any(
            getattr(msg, attr, None)
            for attr in (
                "forward_origin",
                "forward_date",
                "forward_from",
                "forward_from_chat",
                "forward_sender_name",
                "guest_query_id",
                "is_automatic_forward",
                "sender_chat",
                "via_bot",
                "business_connection_id",
                "sender_business_bot",
                "edit_date",
            )
        )
    ):
        return tid
    return None


def receive(c: Context, update, bot_id, config=Config()) -> bool:
    """Reserve a command inside record_batch. True also consumes rejected commands."""
    msg = getattr(update, "message", None)
    text = getattr(msg, "text", None)
    if not isinstance(text, str) or not re.match(r"^/(backup|checks)(?!\w)", text, re.I | re.ASCII):
        return False
    match = re.fullmatch(r"/(backup|checks)(?:@([A-Za-z0-9_]{1,32}))?", text.rstrip(), re.I | re.ASCII)
    number = getattr(update, "update_id", None)
    if (
        config.enabled is not True
        or not match
        or (match[2] and match[2].lower() != config.bot_name.lstrip("@").lower())
        or type(number) is not int
        or not 0 <= number < 2**63
    ):
        return True
    tid = _private_sender(msg)
    uid = _author(c, bot_id, tid)
    if uid is None:
        return True
    # This namespace cannot be used by a public operation (KEY_PATTERN excludes ':').
    prefix = f"ops:{bot_id}:"
    key = prefix + str(number)
    message = getattr(msg, "message_id", None)
    if message is not None and not _positive(message):
        return True
    if c.one(
        """SELECT 1 FROM operation_results WHERE user_id=? AND key GLOB ?
           AND (key=? OR json_extract(result,'$.message')=?)""",
        uid,
        prefix + "*",
        key,
        message,
    ):
        return True
    if not c.sql(
        """UPDATE telegram_inbox SET telegram_id=? WHERE bot_id=? AND update_id=?
           AND done IS NULL AND intent IS NULL AND telegram_id IS NULL""",
        tid,
        bot_id,
        number,
    ).rowcount:
        return True
    kind = match[1].lower()
    # A preceding update in the same batch may have selected a different actor.
    actor = Context(c.db, c.wall, False)
    actor.signed_in(uid)
    receipt = actor.audit(uid, "Принята команда обслуживания", {"command": kind})
    job = {"number": receipt, "command": kind, "message": message, "state": "queued"}
    c.sql(
        """INSERT INTO operation_results(user_id,key,fingerprint,gate,result,at)
           VALUES(?,?,?,'senior',?,?)""",
        uid,
        key,
        secrets.token_hex(16),
        packed(job),
        c.wall,
    )
    c.notify(key + ":queued", uid, f"Задание №{receipt} принято. /{kind}", staff=True)
    return True


def _date(value):
    if type(value) is not int:
        return "нет данных"
    try:
        return datetime.fromtimestamp(value, ZoneInfo("Europe/Moscow")).strftime(
            "%d.%m.%Y %H:%M:%S МСК"
        )
    except (ValueError, OverflowError, OSError):
        return "нет данных"


def _last_backup(c):
    try:
        raw = c.one("SELECT last_manual FROM safety_state WHERE id=1")[0]
        if raw is None:
            return "нет данных"
        return _date(timestamp(json.loads(raw)["at"]))
    except (Problem, ValueError, TypeError, KeyError):
        return "нет данных"


def _fact(value):
    if value is True:
        return "доступно"
    return "недоступно" if value is False else "не проверено"


def _build():
    root = ROOT / "dist-pilot"
    page = root / "index.html"
    try:
        if root.is_symlink() or page.is_symlink() or not page.is_file():
            return False
        html = page.read_text(encoding="utf-8")
        scripts = re.findall(r"""<script\b[^>]*\bsrc=["'](?:\.?/)?assets/([\w.-]+\.js)["']""", html)
        assets = root / "assets"
        return bool(
            scripts
            and not assets.is_symlink()
            and all(
                not (assets / name).is_symlink()
                and (assets / name).is_file()
                and (assets / name).stat().st_size
                for name in scripts
            )
        )
    except (OSError, UnicodeError):
        return False


def _checks(c, config):
    try:
        scripts = recovery.migrations()
        checked = bot_ops_backup.report(c.db, scripts, sealed=False)
        health = "проверка пройдена" if checked["version"] == len(scripts) else "нужна миграция"
        photos = checked["photos"]
        if photos.get("talkLost"):
            health += f", утрачено внешних фото {photos['talkLost']}"
    except (ValueError, sqlite3.Error, TypeError, OSError):
        health = "проверка не пройдена"
    try:
        directory.read_sheet(c)
        local = "прочитана"
    except (directory.SheetUnavailable, ValueError, KeyError, TypeError, Problem):
        local = "ошибка чтения"
    sync = c.one("SELECT last_success,error FROM sync_state")
    tick = c.one("SELECT tick FROM report_health")[0]
    last_sync = _date(sync["last_success"])
    if sync["error"]:
        last_sync += ", зарегистрирована ошибка"
    lines = [
        f"Mini App — {_fact(config.mini_app)}, локальная сборка — {_fact(_build())}.",
        f"База — {health}.",
        f"Таблица организаций — {_fact(config.directory)}, локальная копия — {local}.",
        f"Последняя успешная синхронизация — {last_sync}.",
        f"Напоминания, последний проход — {_date(tick)}.",
    ]
    linked = c.one("SELECT work,history FROM connected_instance")
    if linked and c.one("SELECT 1 FROM staff_channel_checks WHERE done IS NULL LIMIT 1"):
        lines.append("Публикации приостановлены до проверки доступа сотрудников.")
    for field, label, status in (
        ("work", "Рабочий канал", config.work_channel),
        ("history", "Канал истории", config.history_channel),
    ):
        if linked and linked[field] is not None:
            last = c.one(
                "SELECT max(sent) FROM bot_delivery WHERE chat=? AND status='sent'", linked[field]
            )[0]
            info = f"последняя отправка — {_date(last)}"
            checked_at_start = f"при запуске {_fact(status)}" if type(status) is bool else _fact(None)
        else:
            checked_at_start, info = _fact(None), "нет привязки"
        lines.append(f"{label} — {checked_at_start}, {info}.")
    counts = c.one("""
        WITH delivery AS (
          SELECT d.status FROM bot_delivery d WHERE NOT EXISTS (
            SELECT 1 FROM outbox o WHERE d.kind='notice' AND o.id=CAST(substr(d.code,8) AS INTEGER)
            AND d.code='outbox:'||o.id AND o.event_key GLOB 'ops:*'
          )
        ) SELECT
          (SELECT count(*) FROM outbox WHERE delivered IS NULL AND discarded IS NULL
            AND event_key NOT GLOB 'ops:*') AS personal,
          (SELECT count(*) FROM telegram_welcome WHERE delivered IS NULL AND discarded IS NULL)
            + (SELECT count(*) FROM telegram_question_queue WHERE delivered IS NULL AND discarded IS NULL) AS replies,
          (SELECT count(*) FROM delivery WHERE status IN ('waiting','sending')) AS sending,
          (SELECT count(*) FROM delivery WHERE status IN ('check','failed')) AS problems,
          (SELECT count(*) FROM report_parts WHERE state IN ('waiting','check')) AS reports,
          (SELECT count(*) FROM channel_sim WHERE sent IS NULL AND target IN ('work','history')) AS channels
        """)
    lines.extend(
        (
            "Без подтверждения отправки по очередям",
            f"Личные — {counts['personal']}, приветствия и обращения — {counts['replies']}.",
            f"Доставка — {counts['sending']}, требуют проверки — {counts['problems']}.",
            f"Сводки — {counts['reports']}, имитация каналов — {counts['channels']}.",
        )
    )
    return "\n".join(lines)


def _pending(c, bot_id):
    row = c.one(
        """SELECT o.user_id,o.key,o.fingerprint,o.result,i.telegram_id
           FROM operation_results o JOIN telegram_inbox i
             ON i.bot_id=? AND i.update_id=CAST(substr(o.key,?) AS INTEGER)
               AND o.key='ops:'||i.bot_id||':'||i.update_id
           WHERE o.key GLOB ? AND o.gate='senior' AND i.done IS NOT NULL AND i.intent IS NULL
             AND json_extract(o.result,'$.state')='queued'
           ORDER BY o.at,o.rowid LIMIT 1""",
        bot_id,
        len(f"ops:{bot_id}:") + 1,
        f"ops:{bot_id}:*",
    )
    if not row:
        return None
    return dict(
        bot=bot_id,
        user=row["user_id"],
        key=row["key"],
        nonce=row["fingerprint"],
        tid=row["telegram_id"],
        data=json.loads(row["result"]),
    )


def _allowed(c, bot_id, job):
    return (
        job["data"]["command"] in ("checks", "backup")
        and _positive(job["data"]["number"])
        and _author(c, bot_id, job["tid"]) == job["user"]
    )


def _finish(c, bot_id, job, authorised, result):
    if _pending(c, bot_id) != job:
        return False
    data = job["data"]
    uid, key = job["user"], job["key"]
    if not authorised or not _allowed(c, bot_id, job):
        state = "cancelled"
        c.sql(
            """UPDATE outbox SET discarded=? WHERE event_key=? AND recipient=?
               AND delivered IS NULL AND discarded IS NULL""",
            c.wall,
            key + ":queued",
            uid,
        )
    else:
        c.signed_in(uid)
        state = "failed" if result is None else "done"
        if data["command"] == "backup":
            if result is not None:
                result.publish()
                # A Mini App backup may have committed a more recent snapshot while we read WAL.
                c.sql(
                    """UPDATE safety_state SET last_manual=? WHERE id=1 AND
                       CASE WHEN json_valid(last_manual)
                         THEN coalesce(json_extract(last_manual,'$.at'),'') <= ? ELSE 1 END""",
                    packed(result.record),
                    result.record["at"],
                )
                message = "Копия сохранена локально. Проверка и пробное восстановление пройдены."
            else:
                message = "Не удалось создать или проверить копию. Предыдущие копии сохранены."
            message += "\nПоследнее успешное сохранение — " + _last_backup(c) + "."
        else:
            message = result or "Не удалось завершить диагностику."
        c.notify(key + ":result", uid, f"Задание №{data['number']}. {message}", staff=True)
    data = {**data, "state": state}
    c.sql(
        "UPDATE operation_results SET result=? WHERE user_id=? AND key=?",
        packed(data),
        uid,
        key,
    )
    c.audit(
        uid,
        "Команда обслуживания завершена",
        {
            "command": data["command"],
            "number": data["number"],
            "state": state,
        },
    )
    return True


def _work(store, bot_id, config, path, stack):
    # Hold the read transaction through the entire copy. WAL writers remain free.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        c = Context(db, int(store.clock()), False)
        c.links = store.links
        job = _pending(c, bot_id)
        if not job:
            return False
        authorised = _allowed(c, bot_id, job)
        result = None
        if authorised:
            try:
                if job["data"]["command"] == "checks":
                    result = _checks(c, config)
                else:
                    folder = bot_ops_backup.directory(path)
                    scratch = stack.enter_context(TemporaryDirectory(dir=folder, prefix=".ops-"))
                    result = bot_ops_backup.prepare(c, job, Path(scratch))
            except Exception:
                # The only public error is a fixed message. Never persist an exception or path.
                result = None
    gateway._check_path(path)
    if not path.is_file():
        return False
    try:
        return store.run(_finish, bot_id, job, authorised, result)
    except (OSError, ValueError):
        # A failed publication must leave the previous successful receipt intact.
        return store.run(_finish, bot_id, job, authorised, None)


def _run(store, bot_id, config):
    path = store.path.absolute()
    gateway._check_path(path)
    if not path.is_file():
        return False
    # Advisory directory lock across workers and restarts. No persisted "running"
    # state or time-based retries that might duplicate a slow job.
    with ExitStack() as stack:
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return _work(store, bot_id, config, path, stack)


async def run_once(store: Store, bot_id, config=Config()) -> bool:
    """Finish at most one queued command off the event loop, with no network I/O."""
    if config.enabled is not True or store.demo or not _positive(bot_id):
        return False
    try:
        return await asyncio.to_thread(_run, store, bot_id, config)
    except (OSError, sqlite3.Error, ValueError):
        # No safe writable gateway. A later pass may retry the durable receipt.
        return False
