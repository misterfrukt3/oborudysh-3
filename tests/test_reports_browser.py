"""Локальный прогон после сборки. Из корня «Основы» выполнить python tests/test_reports_browser.py."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sample(c):
    from app import booking_core, reports
    from app.common import packed
    from app.schedule import midnight

    start = midnight(c.now) + 14 * 3600
    admin, tech, senior, member = 3, 4, 1, 6
    c.signed_in(senior)
    for i, kind in enumerate(("equipment", "626", "628", "equipment")):
        n = c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,title,org,status,created,updated,
                     curator,opener,receiver,items,approved_by,approved_at)
                VALUES(?,?,?,?,?,?,'approved',?,?,?,?,?,?,?,?)""",
            member,
            kind,
            start + i * 1200,
            start + 7000 + i * 1200,
            "Учебная съёмка " + str(i + 1),
            "Media BMSTU",
            c.now,
            c.now,
            admin if kind == "equipment" else None,
            admin,
            tech,
            '{"1":1}' if kind == "equipment" else "{}",
            senior,
            c.now,
        ).lastrowid
        row = c.one("SELECT * FROM bookings WHERE id=?", n)
        booking_core.record(c, row, "Заявка согласована", {"approved": True})
        if kind == "628":
            booking_core.commit(
                c,
                row,
                "Приём студии",
                changes={
                    "status": "closed",
                    "closed_at": c.now,
                    "data": {"actualOpener": admin, "actualReceiver": tech, "receivedAt": c.now},
                },
            )
    c.sql("UPDATE bookings SET data=? WHERE id=1", packed({"units": ["Видео"]}))
    reports.tick(c)


async def main():
    from app import http
    from app.schedule import parse_day

    if os.getenv("REPORT_BUILD"):
        target = Path(os.environ["REPORT_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    os.umask(0o077)
    for name in ("reports-ui", "talk-ui"):
        if os.getenv("REPORT_ONLY") and name != os.environ["REPORT_ONLY"]:
            continue
        for engine in os.getenv("REPORT_ENGINES", "chromium webkit").split():
            with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="reports-browser-") as td:
                app = http.create_app(
                    Path(td) / "test.sqlite",
                    demo=True,
                    background=False,
                    clock=lambda: parse_day("2027-01-18") + 9 * 3600,
                )
                if name == "reports-ui":
                    await app[http.STORE].call(sample)
                async with TestServer(app, host="127.0.0.1") as server:
                    env = dict(
                        os.environ, BASE_URL=str(server.make_url("/")), TEST_ENGINE=engine, TMPDIR=td
                    )
                    test = await asyncio.create_subprocess_exec(
                        "node", "tests/" + name + ".mjs", env=env, cwd=ROOT
                    )
                    code = await test.wait()
                    if code:
                        raise SystemExit(code)


if __name__ == "__main__":
    asyncio.run(main())
