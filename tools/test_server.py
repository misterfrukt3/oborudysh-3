"""Disposable real HTTP server per browser scenario. No external API or user database."""

import asyncio
import os
import signal
import tempfile
import time
from pathlib import Path

from aiohttp import web

from app.common import ROOT
from app.http import create_app


async def main():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as work:
        clock = time.time
        if os.environ.get("TEST_PILOT_CLOCK") == "fixed":

            def clock():
                return 1820000000

        if os.environ.get("TEST_BACKUPS") == "1":
            from tools import backup

            backup.VAR = Path(work)
        app = create_app(Path(work) / "test.sqlite", demo=True, clock=clock)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        print(f"http://127.0.0.1:{runner.addresses[0][1]}", flush=True)
        try:
            await stop.wait()
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
