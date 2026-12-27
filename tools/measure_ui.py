"""Fresh loopback-only browser fixture. Run via node tests/measure-ui.mjs."""

import asyncio
import json
import platform
import signal
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web

from app import http
from app.common import ROOT, iso
from tools.benchmark_pilot import NOW, OWNERS, seed, source_id

HISTORY = 1000


def prepare(c):
    active = seed(c, HISTORY, chats=True)
    counts = [
        row[0]
        for row in c.all("SELECT count(*) FROM bookings WHERE closed_at IS NOT NULL GROUP BY user_id")
    ]
    if counts != [HISTORY] * len(OWNERS):
        raise RuntimeError("Неполный набор учебных заявок")
    return {
        "closed": sum(counts),
        "closedPerUser": HISTORY,
        "active": active,
        "threads": c.one("SELECT count(*) FROM talk_threads")[0],
        "schema": c.one("PRAGMA user_version")[0],
        "clock": iso(c.now),
    }


async def main():
    tmp = ROOT / "tmp"
    if not tmp.is_dir() or tmp.is_symlink():
        raise RuntimeError("Нужен собственный каталог tmp")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    with TemporaryDirectory(dir=tmp, prefix="measure-ui-data-") as work:
        app = http.create_app(Path(work) / "study.db", demo=True, clock=lambda: NOW, background=False)
        runner = web.AppRunner(app, access_log=None, handle_signals=False)
        await runner.setup()
        try:
            profile = await app[http.STORE].call(prepare)
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            print(
                json.dumps(
                    {
                        "origin": f"http://127.0.0.1:{runner.addresses[0][1]}",
                        "python": platform.python_version(),
                        "sqlite": sqlite3.sqlite_version,
                        "source": source_id(),
                        **profile,
                    }
                ),
                flush=True,
            )
            await stop.wait()
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
