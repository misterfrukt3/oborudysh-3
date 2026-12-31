"""Локальный прогон 13.02–13.03 через собранный клиент и одноразовую БД."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def main():
    from test_reports import TestBed, at
    from test_staff_metrics import populate

    from app import http

    if os.getenv("REPORT_BUILD"):
        target = Path(os.environ["REPORT_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    assert (http.ROOT / "dist-pilot" / "index.html").is_file()
    os.umask(0o077)
    for engine in os.getenv("REPORT_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        with tempfile.TemporaryDirectory(
            dir=ROOT / "tmp", prefix="staff-metrics-browser-"
        ) as directory:
            path = Path(directory) / "fixture.sqlite"
            db = TestBed(path)
            try:
                booking, room, _, _ = populate(db)
                n = db.booking("628", status="approved", ref_no=222)
                db.change(
                    n,
                    status="closed",
                    closed_at=db.now,
                    data={
                        "actualOpener": db.ids["admin"],
                        "actualReceiver": db.ids["tech"],
                        "receivedAt": db.now,
                    },
                )
                n = db.booking(status="approved")
                db.request(
                    "senior",
                    f"/rental/booking/{n}",
                    {
                        "action": "cancel_staff",
                        "version": 1,
                        "reason": "Встреча не получится",
                        "teamUnavailable": True,
                    },
                )
            finally:
                db.store.close()
            app = http.create_app(path, demo=True, background=False, clock=lambda: at(9))
            async with TestServer(app, host="127.0.0.1") as server:
                env = dict(
                    os.environ,
                    BASE_URL=str(server.make_url("/")),
                    TEST_ENGINE=engine,
                    TEST_GEAR=str(booking),
                    TEST_ROOM=str(room),
                    TMPDIR=directory,
                )
                test = await asyncio.create_subprocess_exec(
                    "node", "tests/staff-metrics-ui.mjs", env=env, cwd=ROOT
                )
                code = await test.wait()
                if code:
                    raise SystemExit(code)


if __name__ == "__main__":
    asyncio.run(main())
