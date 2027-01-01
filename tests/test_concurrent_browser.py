"""One disposable HTTP server per scenario, shared by concurrent Chromium and WebKit pages."""

import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def last_camera(c):
    assert not c.one("SELECT 1 FROM bookings")
    assert c.sql("UPDATE units SET state='repair' WHERE model_id=1 AND number=2").rowcount == 1


def confirm_cart(c):
    rows = c.all("SELECT ref_no,status,user_id,items FROM bookings ORDER BY id")
    assert [r["status"] for r in rows] == ["cancelled", "pending"]
    assert rows[0]["user_id"] != rows[1]["user_id"]
    assert not c.one("SELECT 1 FROM rental_drafts WHERE data IS NOT NULL")
    assert json.loads(rows[-1]["items"]) == {"1": 1, "2": 1}


def confirm_review(c):
    assert c.one("SELECT count(*) FROM applications")[0] == 1
    assert [tuple(row) for row in c.all("SELECT version,action FROM reviews ORDER BY version")] == [
        (1, "return"),
        (3, "approve"),
    ]


def confirm_reports(c):
    assert [tuple(row) for row in c.all("SELECT uid,state FROM report_runs WHERE mode='manual'")] == [
        (3, "sent")
    ]


async def run():
    from test_reports_browser import sample

    from app.http import STORE, create_app
    from app.schedule import parse_day
    from tools import backup

    index = ROOT / "dist-pilot/index.html"
    html = index.read_text()
    asset = re.search(r"/assets/index-[\w-]+\.js", html)[0]
    now = parse_day("2027-01-18") + 9 * 3600
    cases = [
        ("cart", last_camera, confirm_cart, {"FIRST": "member"}),
        ("cart", last_camera, confirm_cart, {"FIRST": "head"}),
        ("review", None, confirm_review, {"TEST_ENGINE": "webkit"}),
        ("review", None, confirm_review, {"TEST_ENGINE": "chromium"}),
        ("reports", sample, confirm_reports, {}),
    ]
    for name, setup, verify, settings in cases:
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as work:
            backup.VAR = Path(work)
            app = create_app(
                Path(work) / "shared.sqlite", demo=True, background=False, clock=lambda: now
            )
            if setup:
                await app[STORE].call(setup)
            async with TestServer(app, host="127.0.0.1") as server:
                env = dict(
                    os.environ, TMPDIR=work, BASE_URL=str(server.make_url("/")), ASSET=asset, **settings
                )
                proc = await asyncio.create_subprocess_exec(
                    "node", f"tests/dual-{name}-ui.mjs", env=env
                )
                if code := await proc.wait():
                    raise SystemExit(code)
                assert index.read_text() == html
                await app[STORE].call(verify)


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(run())
