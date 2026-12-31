"""Temporary HTTPS listener. The control socket is local, mode 0600, and never proxied."""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import re
import signal
import socket
import time
from contextlib import suppress
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramConflictError
from aiogram.utils.token import validate_token
from aiohttp import web

from tools.gateway_recovery import UpgradeError, ownership, prepare

from . import BUILD
from .common import ROOT, Problem
from .http import STORE, create_app
from .phone import PhoneRoles
from .telegram import Gateway, TestBot, activate, pending

PUBLIC_PORT = 8842
REVIEW_PORT = 8844
SOCKET = Path("var/control.sock")
BIN = ROOT / ".cache/tunnel/cloudflared"
URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
LOG = logging.getLogger("stand")


class Tunnel:
    def __init__(self, gateway):
        self.gateway = gateway
        self.proc = None
        self.ready = asyncio.Event()
        self.stopped = asyncio.Event()

    async def open(self):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(ROOT / ".cache/tunnel/home"),
            "TMPDIR": str(ROOT / "tmp"),
            "NO_AUTOUPDATE": "true",
        }
        Path(env["HOME"]).mkdir(exist_ok=True, parents=True)
        self.proc = await asyncio.create_subprocess_exec(
            str(BIN),
            "tunnel",
            "--no-autoupdate",
            "--metrics",
            "127.0.0.1:0",
            "--protocol",
            "http2",
            "--url",
            f"http://127.0.0.1:{PUBLIC_PORT}",
            cwd=env["HOME"],
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        registered = False
        assert self.proc.stdout
        try:
            async for raw in self.proc.stdout:
                line = raw.decode(errors="replace")
                url = URL.search(line)
                if url and not self.gateway.origin:
                    self.gateway.origin = url[0]
                if "Registered tunnel connection" in line:
                    registered = True
                if registered and self.gateway.origin and not self.ready.is_set():
                    self.ready.set()
                    print("Туннель готов", self.gateway.origin, flush=True)
                if "ERR " in line and not self.ready.is_set():
                    # Only the connector's startup diagnostics, never HTTP request data or API tokens.
                    LOG.warning("%s", line.split("ERR ", 1)[-1][:230].strip())
        finally:
            self.stopped.set()

    async def close(self):
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 6)
            except TimeoutError:
                self.proc.kill()
                await self.proc.wait()


async def bind_app(app, port, *, reserved=None):
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
    await runner.setup()
    try:
        if reserved is None:
            await web.TCPSite(runner, "127.0.0.1", port).start()
        else:
            await web.SockSite(runner, reserved).start()
    except Exception:
        await runner.cleanup()
        raise
    return runner


class Stand:
    def __init__(self, db: Path):
        self.db = db
        self.g = Gateway()
        self.tunnel = Tunnel(self.g)
        self.phone = PhoneRoles(db.parent)
        self.public = create_app(db, gateway=self.g, background=False, phone=self.phone)
        self.review = None
        self.bot_tasks = []
        self.exit = asyncio.Event()
        self.lock = asyncio.Lock()
        self.until = int(time.time()) + 12 * 3600

    def info(self):
        return {
            "build": BUILD,
            "ready": self.tunnel.ready.is_set() and not self.tunnel.stopped.is_set(),
            "origin": self.g.origin,
            "live": self.g.live,
            "name": self.g.bot_name,
            "fault": self.g.fault,
            "retrying": self.g.retrying,
            "until": self.until,
            "review": f"http://127.0.0.1:{REVIEW_PORT}/#queue" if self.g.live else None,
        }

    async def configure(self, name, token):
        if self.g.fault:
            return {"error": self.g.fault + " Останови стенд и запусти снова."}
        if self.g.live or not self.info()["ready"]:
            return {"error": "Туннель ещё не готов или бот уже подключён."}
        if not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", name):
            return {"error": "Нужно имя нового тестового бота без @."}
        try:
            validate_token(token)
            bot = Bot(token=token)
        except Exception:
            return {"error": "Проверь формат токена BotFather."}
        reserved = socket.socket()
        try:
            try:
                reserved.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                reserved.bind(("127.0.0.1", REVIEW_PORT))
            except OSError:
                return {"error": "Порт проверяющего 8844 занят. Бот не подключён."}
            async with asyncio.timeout(30):
                me = await bot.get_me()
                if name.casefold() != (me.username or "").casefold():
                    return {"error": "Токен принадлежит другому боту. Ничего не изменено."}
                previous = await self.public[STORE].call(
                    lambda c: c.one("SELECT bot_id FROM test_owner")
                )
                if previous and previous[0] != me.id:
                    return {"error": "К этой тестовой БД уже привязан другой бот."}
                hook = await bot.get_webhook_info()
                if hook.url:
                    return {"error": "У бота уже настроен webhook. Нужен отдельный новый тестовый бот."}
                with ownership(self.db, me.id, connected=False):
                    # The normal receiver acknowledges the batch after durable storage.
                    await bot.get_updates(timeout=0, allowed_updates=["message", "callback_query"])
                    if self.exit.is_set() or not self.info()["ready"]:
                        return {"error": "Туннель остановлен. Повтори запуск теста."}
                    await self.public[STORE].call(activate, me.id)
            self.review = await bind_app(
                create_app(self.db, demo=True, reviewer=True, background=False),
                REVIEW_PORT,
                reserved=reserved,
            )
            reserved = None
            self.g.bot = bot
            self.g.bot_name = me.username
            self.g.operations = True
            self.public[STORE].operations = True
            self.g.live = True
            adapter = TestBot(bot, self.public[STORE], self.g)
            from .http import worker

            self.bot_tasks = [
                asyncio.create_task(task)
                for task in (
                    adapter.poll(),
                    adapter.drain(),
                    adapter.services(),
                    worker(self.public[STORE]),
                )
            ]
            return {**self.info(), "links": await self.g.rotate()}
        except TelegramConflictError:
            return {"error": "У бота уже запущен получатель обновлений. Нужен отдельный тестовый бот."}
        except Problem as exc:
            return {"error": exc.message}
        except Exception:
            return {
                "error": "Не удалось подключить отдельного бота. Проверь токен, сеть и свободный порт 8844."
            }
        finally:
            if reserved is not None:
                reserved.close()
            if not self.g.live:
                await bot.session.close()

    async def control(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), 4)
            args = json.loads(raw)
            op = args.get("action")
            async with self.lock:
                if op == "activate":
                    result = await self.configure(args.get("name", ""), args.get("token", ""))
                elif op == "invite" and self.g.live:
                    result = {**self.info(), "links": await self.g.rotate()}
                elif op == "roles" and self.g.live:
                    target = args.get("target")
                    try:
                        if target == "off":
                            await self.phone.disable()
                        elif target != "status":
                            await self.phone.grant(self.public[STORE], target)
                        result = {"enabled": bool(self.phone.owner)}
                    except Problem as exc:
                        result = {"error": exc.message}
                    except OSError:
                        result = {"error": "Не удалось записать разрешение на Mac."}
                elif op == "stop":
                    self.exit.set()
                    result = {"stopped": True}
                elif op == "status":
                    result = self.info()
                    if self.g.live:
                        result["pending"] = await self.public[STORE].call(pending)
                else:
                    result = {"error": "Команда сейчас недоступна."}
            writer.write((json.dumps(result) + "\n").encode())
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

    async def run(self):
        listener = await bind_app(self.public, PUBLIC_PORT)
        SOCKET.unlink(missing_ok=True)
        private = await asyncio.start_unix_server(self.control, path=str(SOCKET), limit=4096)
        os.chmod(SOCKET, 0o600)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.exit.set)
        reader = asyncio.create_task(self.tunnel.open())
        stop = asyncio.create_task(self.exit.wait())
        limit = asyncio.create_task(asyncio.sleep(12 * 3600))
        try:
            done, _ = await asyncio.wait([reader, stop, limit], return_when=asyncio.FIRST_COMPLETED)
            if reader in done and not self.exit.is_set():
                print("Соединитель остановлен. Повтори запуск теста.", flush=True)
        finally:
            self.g.live = False
            private.close()
            await private.wait_closed()
            SOCKET.unlink(missing_ok=True)
            await self.tunnel.close()
            for t in [stop, reader, limit, *self.bot_tasks]:
                t.cancel()
            await asyncio.gather(stop, reader, limit, *self.bot_tasks, return_exceptions=True)
            if self.g.bot:
                await self.g.bot.session.close()
            if self.review:
                await self.review.cleanup()
            await listener.cleanup()


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    Path("var").mkdir(exist_ok=True)
    with Path("var/stand.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Локальный стенд уже запущен.")
            return
        try:
            db = ROOT / "var" / "telegram-test.sqlite"
            if prepare(db):
                print(
                    "Тестовая база обновлена. Проверенная копия перед обновлением сохранена локально.",
                    flush=True,
                )
            asyncio.run(Stand(db).run())
        except UpgradeError as exc:
            print(str(exc), flush=True)
            raise SystemExit(73) from None
        except OSError as exc:
            print("Не удалось запустить локальный стенд.", exc.errno, flush=True)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
