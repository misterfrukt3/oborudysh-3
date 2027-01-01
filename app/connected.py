"""Opt-in runner for an independent, clean installation behind an HTTPS reverse proxy.

This module is never imported by the demo or the temporary test tunnel. Checking
configuration is offline. Serving requires an explicit command and hidden input.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import logging
import os
import re
import signal
import sqlite3
import sys
from contextlib import closing, contextmanager
from dataclasses import dataclass

from aiogram import Bot

from tools import gateway_recovery
from tools.telegram_cli import read_token

from . import (
    access,
    auth,
    bot_exchange,
    bot_ops,
    bot_queue,
    channel_cleanup,
    channel_routes,
    directory,
    schedule,
    sheets,
)
from .common import ROOT
from .http import STORE, create_app, worker
from .sheets_http import read_private
from .stand import bind_app
from .store import Store
from .telegram import Gateway, TestBot, enqueue_menu

HERE = ROOT / "var" / "connected"
FILE = "telegram-test.sqlite"
CONFIG = "connected.json"


@dataclass(frozen=True)
class Settings:
    name: str
    origin: str
    port: int
    links: bot_queue.Links


def parse(cfg, client=None):
    if not isinstance(cfg, dict) or cfg.keys() - {
        "enabled",
        "bot_id",
        "bot_name",
        "origin",
        "port",
        "work",
        "work_channels",
        "history",
        "media",
    }:
        raise ValueError
    name = cfg.get("bot_name")
    url = cfg.get("origin")
    port = cfg.get("port", 8846)
    if (
        cfg.get("enabled") is not True
        or not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_]{2,29}bot", name, re.I)
        or not isinstance(url, str)
        or len(url) > 250
        or not re.fullmatch(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", url)
        or url.endswith(".trycloudflare.com")
        or type(port) is not int
        or port < 1024
        or port > 65535
        or port in (8842, 8844, 8845)
        or url.startswith("https://127.")
    ):
        raise ValueError
    choices = cfg.get("work_channels", [])
    if not isinstance(choices, list) or any(
        not isinstance(entry, dict) or set(entry) != {"id", "name"} for entry in choices
    ):
        raise ValueError
    links = bot_queue.Links(
        cfg.get("bot_id"),
        cfg.get("work"),
        cfg.get("history"),
        cfg.get("media"),
        bool(client and client.directory_enabled),
        bool(client and client.reports_enabled),
        tuple((entry["id"], entry["name"]) for entry in choices),
    )
    return Settings(name, url, port, links)


def check_binding(c, links):
    """Refuse a test database even if the operator copied or renamed it."""
    from .directory import SOURCE_COLUMNS

    if c.demo or c.links != links or c.preview_user or c.training:
        raise ValueError
    if set(c.cfg["sync"]["columns"]) != set(SOURCE_COLUMNS):
        raise ValueError
    marker = c.one("SELECT * FROM connected_instance")
    owner = c.one("SELECT bot_id FROM test_owner")
    ids = (links.bot_id, links.work, links.history, links.media)
    if marker:
        if (
            not owner
            or owner[0] != links.bot_id
            or tuple(marker[k] for k in ("bot_id", "work", "history", "media")) != ids
        ):
            raise ValueError
    else:
        if owner or any(
            c.one(f"SELECT 1 FROM {table} LIMIT 1")
            for table in (
                "users",
                "test_guests",
                "bookings",
                "models",
                "units",
                "telegram_inbox",
                "bot_delivery",
                "report_parts",
                "talk_threads",
                "report_exports",
            )
        ):
            raise ValueError
    channel_routes.resolve(c.db, links)
    return bool(marker)


def bind(c, links):
    if not check_binding(c, links):
        c.sql(
            "INSERT INTO connected_instance VALUES(1,?,?,?,?,?)",
            links.bot_id,
            links.work,
            links.history,
            links.media,
            c.wall,
        )
        c.sql("INSERT INTO test_owner VALUES(1,?)", links.bot_id)
        schedule.prepare_first_opening(c)
    c.sql("DELETE FROM sessions")
    # No automatic nomination. The very first senior is appointed separately,
    # by verified Telegram ID, from the operator's terminal.
    c.sql("UPDATE sync_state SET next_check=?", c.now)
    # A cached directory must not confirm new accounts before the first successful
    # read of the current deployment. Existing profiles are unaffected.
    c.sql("UPDATE mock_sheet SET data=json_set(data,'$.available',json('false'))")
    enqueue_menu(c)
    c.changed()


def before_first_appointment(c):
    if (
        not c.links
        or c.demo
        or c.training
        or c.preview_user
        or not bot_queue.linked(c, c.links.bot_id)
        or c.one("SELECT 1 FROM grants WHERE staff!='none' LIMIT 1")
        or c.one("SELECT 1 FROM audit WHERE event='Первое назначение старшего оператором' LIMIT 1")
    ):
        raise ValueError


def first_senior(c, tid):
    before_first_appointment(c)
    user = c.one(
        """SELECT u.id FROM users u JOIN test_guests t ON t.telegram_id=u.telegram_id
                  WHERE u.telegram_id=? AND u.verified IS NOT NULL AND u.archived IS NULL""",
        tid,
    )
    if not user:
        raise ValueError
    uid = user[0]
    profile = c.user(uid)
    if (
        not access.rights(c, profile)["member"]
        or access.restrictions(c, uid)
        or access.needs_rules(c, uid)
        or c.one("SELECT 1 FROM discrepancies WHERE user_id=?", uid)
        or (
            profile["source"] == "sheet"
            and (not bot_exchange.enabled(c, "membersync") or not directory.current_binding(c, profile))
        )
    ):
        raise ValueError
    c.sql(
        "UPDATE grants SET staff='senior',reason=?,since=? WHERE user_id=?",
        "Первичное назначение оператором",
        c.now,
        uid,
    )
    c.sql("UPDATE users SET version=version+1 WHERE id=?", uid)
    c.audit(uid, "Первое назначение старшего оператором")
    c.notify("first-senior", uid, "Назначены права старшего администратора.", staff=True)


def _pending_first(c, tid):
    """Operator-only recovery of a manual form stalled before there was a reviewer."""
    before_first_appointment(c)
    if not bot_exchange.enabled(c, "membersync") or access.maintenance(c):
        raise ValueError
    row = c.one(
        """SELECT a.id,a.number,a.version,a.user_id,a.username,v.data
             FROM applications a JOIN users u ON u.id=a.user_id
             JOIN test_guests t ON t.telegram_id=u.telegram_id
             JOIN application_versions v ON v.application_id=a.id AND v.version=a.version
            WHERE u.telegram_id=? AND u.verified IS NULL AND u.archived IS NULL
              AND a.kind='registration' AND a.status='pending' AND a.scenario='manual'
              AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.application_id=a.id)""",
        tid,
    )
    if not row:
        raise ValueError
    uid = row["user_id"]
    c.signed_in(uid)
    # Read only the identity attested by the most recent signed Mini App login.
    # A cached username, a chat message or a typed nickname are not credentials.
    login = c.one(
        """SELECT signed_username FROM sessions WHERE user_id=?
             AND transport IN ('tg:cookie','tg:memory') AND expires BETWEEN ? AND ?
             ORDER BY expires DESC, rowid DESC LIMIT 1""",
        uid,
        c.wall + auth.SESSION_TTL - auth.INIT_TTL,
        c.wall + auth.SESSION_TTL,
    )
    if (
        not login
        or not login[0]
        or login[0].casefold() != row["username"].casefold()
        or login[0].casefold() != c.me["username"].casefold()
        or access.restrictions(c, uid)
        or access.needs_rules(c, uid)
        or not access.rights(c)["register"]
    ):
        raise ValueError
    c.signed_username = login[0]
    return row


def _recheck_input(c, tid):
    row = _pending_first(c, tid)
    return row["id"], row["version"], c.cfg["sync"]["columns"]


def _recheck_commit(c, tid, expected, raw):
    row = _pending_first(c, tid)
    if (row["id"], row["version"], c.cfg["sync"]["columns"]) != expected:
        raise ValueError
    # The import and confirmation roll back together if the new source is incomplete
    # or the identity is ambiguous. Never substitute a previously cached table.
    directory.import_sheet(c, raw)
    match = directory.initial_name_match(c, json.loads(row["data"]), operator_recheck=True)
    if not match:
        raise ValueError
    directory.accept_initial_match(c, match)
    c.sql("UPDATE applications SET status='approved',version=version+1 WHERE id=?", row["id"])
    c.sql(
        "DELETE FROM registration_drafts WHERE user_id=? AND scenario=?",
        row["user_id"],
        f"application-{row['number']}",
    )
    # Record an automatic match requested from the terminal, never a self-review.
    c.uid = None
    c.audit(
        row["user_id"],
        "Повторная сверка до первого назначения",
        {"number": row["number"], "version": row["version"], "level": match["data"]["level"]},
    )
    c.notify(
        f"first-recheck:{row['id']}",
        row["user_id"],
        "Регистрация подтверждена по справочнику.",
        "profile",
    )


async def recheck_first(store, client, tid):
    expected = await store.snapshot(_recheck_input, tid)
    raw = await client.read_directory(expected[2])
    await store.call(_recheck_commit, tid, expected, raw)


@contextmanager
def locked():
    if HERE.parent.resolve() != HERE.parent or HERE.is_symlink():
        raise ValueError
    HERE.mkdir(mode=0o700, parents=False, exist_ok=True)
    s = HERE.stat()
    if s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise ValueError
    with os.fdopen(
        os.open(HERE / "instance.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = HERE / FILE
        gateway_recovery._check_path(db)
        if db.exists():
            if db.stat().st_mode & 0o077 or db.stat().st_uid != os.getuid():
                raise ValueError
            gateway_recovery.bound_bot(db, connected=True, optional=True)
        yield db


async def preflight(bot, config):
    async with asyncio.timeout(30):
        me = await bot.get_me()
        if (
            me.id != config.links.bot_id
            or (me.username or "").casefold() != config.name.casefold()
            or (await bot.get_webhook_info()).url
        ):
            raise ValueError
        for channel in dict.fromkeys(
            (
                config.links.work,
                config.links.history,
                config.links.media,
                *dict(config.links.work_channels),
            )
        ):
            if channel is not None:
                await channel_routes.check(bot, me.id, channel)
        # Probe without changing the saved offset or consuming the batch.
        await bot.get_updates(timeout=0, allowed_updates=["message", "callback_query", "channel_post"])


def check_routes(path, links):
    """Validate persisted addresses before migration and any Bot API call."""
    if not path.exists():
        return
    gateway_recovery._check_path(path)
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        gateway_recovery.check_mode(db, version, True)
        binding = db.execute("SELECT bot_id,work,history,media FROM connected_instance").fetchone()
        if binding and binding != (links.bot_id, links.work, links.history, links.media):
            raise ValueError
        channel_routes.resolve(db, links)


async def serve(path, config, client, bot):
    with gateway_recovery.ownership(path, config.links.bot_id, connected=True):
        check_routes(path, config.links)
        gateway_recovery.prepare(path, connected=True)
        await preflight(bot, config)
        await serve_bound(path, config, client, bot)


async def serve_bound(path, config, client, bot):
    g = Gateway(
        origin=config.origin,
        bot=bot,
        bot_name=config.name,
        links=config.links,
        talk_channel=config.links.media,
        operations=True,
    )
    app = create_app(path, gateway=g, background=False)
    store = app[STORE]
    runner = None
    tasks = []
    try:
        await store.call(bind, config.links)
        adapter = TestBot(bot, store, g)
        adapter.ops = bot_ops.Config(
            enabled=True,
            bot_name=config.name,
            work_channel=True if config.links.work else None,
            history_channel=True if config.links.history else None,
        )
        runner = await bind_app(app, config.port)
        g.live = True
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        tasks = [
            asyncio.create_task(coro)
            for coro in (
                stop.wait(),
                adapter.poll(),
                adapter.drain(),
                adapter.services(),
                worker(store),
                bot_exchange.run(store, client, g),
                channel_cleanup.run(store, g),
            )
        ]
        print(f"Слушаю на 127.0.0.1:{config.port}. Для остановки нажми Ctrl+C.", flush=True)
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if not stop.is_set():
            raise RuntimeError
    finally:
        g.live = False
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if runner:
            await runner.cleanup()
        else:
            store.close()


async def launch(path, config, client):
    if not sys.stdin.isatty():
        raise ValueError
    async with Bot(read_token()).context(auto_close=True) as bot:
        await serve(path, config, client, bot)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "serve", "first-senior", "recheck-first"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    try:
        client = sheets.load()
        config = parse(read_private(CONFIG), client)
        if args.action == "check":
            gateway_recovery.bound_bot(HERE / FILE, connected=True, optional=True)
            check_routes(HERE / FILE, config.links)
            print("Формат настроек проверен локально. Запросов в Telegram и Google не было.")
            return
        with locked() as path:
            if args.action == "serve":
                asyncio.run(launch(path, config, client))
                return
            if not sys.stdin.isatty() or not path.exists():
                raise ValueError
            check_routes(path, config.links)
            tid = int(input("Проверенный Telegram ID первого старшего → "))
            recheck = args.action == "recheck-first"
            if recheck:
                print("Прочитаю справочник заново для сверки ФИО и ника. Права админа не изменятся.")
            confirmation = "СВЕРИТЬ" if recheck else "НАЗНАЧИТЬ"
            if input(f"Для подтверждения введи {confirmation} → ") != confirmation:
                return
            gateway_recovery.prepare(path, connected=True)
            store = Store(path, demo=False)
            try:
                store.links = config.links
                if recheck:
                    try:
                        asyncio.run(recheck_first(store, client, tid))
                    except Exception:
                        raise SystemExit(
                            "Профиль не подтверждён. Проверь ручную анкету, правила, справочник и точность ФИО и ника. "
                            "Для повторной сверки нужен новый вход в течение последних пяти минут."
                        ) from None
                    print(
                        "Профиль подтверждён по справочнику. Для назначения выполни first-senior отдельно."
                    )
                    return
                try:
                    store.run(first_senior, tid)
                except ValueError:
                    raise SystemExit(
                        "Назначение остановлено. Проверь подтверждение профиля, правила, ограничения "
                        "и расхождения со справочником. Первое назначение доступно только один раз."
                    ) from None
                print("Первый старший назначен. Дальнейшие назначения доступны только в приложении.")
            finally:
                store.close()
    except Exception:
        # Bot API exceptions can include a URL containing a secret; keep them out of logs.
        raise SystemExit(
            "Операция остановлена. Проверь закрытые настройки, права, свободный порт и привязку бота."
        ) from None


if __name__ == "__main__":
    main()
