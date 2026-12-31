"""04.09 и Т20 через реальную сборку и одноразовую учебную базу."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def main():
    from test_order_priority import sample
    from test_reports import TestBed, at

    from app import http

    if os.getenv("ORDER_BUILD"):
        target = Path(os.environ["ORDER_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    assert (http.ROOT / "dist-pilot" / "index.html").is_file()
    os.umask(0o077)
    for engine in os.getenv("ORDER_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        with tempfile.TemporaryDirectory(
            dir=ROOT / "tmp", prefix="orders-priority-browser-"
        ) as directory:
            path = Path(directory) / "empty.sqlite"
            db = TestBed(path)
            try:
                _, _, urgent, _ = sample(db)
            finally:
                db.store.close()
            app = http.create_app(path, demo=True, background=False, clock=lambda: at(10))
            async with TestServer(app, host="127.0.0.1") as server:
                env = dict(
                    os.environ,
                    BASE_URL=str(server.make_url("/")),
                    TEST_ENGINE=engine,
                    TEST_URGENT=str(urgent),
                    TMPDIR=directory,
                )
                test = await asyncio.create_subprocess_exec(
                    "node", "tests/order-priority-ui.mjs", env=env, cwd=ROOT
                )
                code = await test.wait()
                if code:
                    raise SystemExit(code)


if __name__ == "__main__":
    asyncio.run(main())
