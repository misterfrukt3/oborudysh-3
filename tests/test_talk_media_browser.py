"""Run directly after a build. A disposable loopback HTTP app, synthetic bookings and no bot."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def seed(c):
    from app.auth import ACTORS

    owner = c.one("SELECT id FROM users WHERE telegram_id=?", ACTORS["member"]["id"])[0]
    c.sql("INSERT INTO talk_faults VALUES('broadcast',?)", owner)
    for kind in ("equipment", "626", "628"):
        c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated)
                  VALUES(?,?,?,?,?,?,?,?)""",
            owner,
            kind,
            c.now + 3600,
            c.now + 7200,
            "Учебная съёмка",
            "Media BMSTU",
            c.now,
            c.now,
        )


def tick(c):
    from app import talk

    talk.tick(c)
    # The first simulated delivery fails for exactly one recipient, then recovers.
    c.sql("""DELETE FROM talk_faults WHERE channel='broadcast' AND EXISTS (
             SELECT 1 FROM talk_recipients WHERE recipient=target AND attempts>=1
           )""")


async def main():
    from app import http
    from app.bot_queue import Links

    os.umask(0o077)
    if os.getenv("TALK_MEDIA_BUILD"):
        target = Path(os.environ["TALK_MEDIA_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    for engine in os.getenv("TALK_MEDIA_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="talk-media-ui-") as work:
            app = http.create_app(
                Path(work) / "test.sqlite", demo=True, background=False, clock=lambda: 1820000000
            )
            await app[http.STORE].call(seed)
            # Exercise the connected UI with a second private test store. It has no bot,
            # network credentials, channel or delivery worker.
            linked = http.create_app(
                Path(work) / "control.sqlite", demo=True, background=False, clock=lambda: 1820000000
            )
            linked[http.STORE].links = Links(bot_id=1234)
            async with (
                TestServer(app, host="127.0.0.1") as server,
                TestServer(linked, host="127.0.0.1") as control,
            ):
                env = dict(
                    os.environ,
                    BASE_URL=str(server.make_url("/")),
                    TALK_CONTROL=str(control.make_url("/")),
                    TEST_ENGINE=engine,
                    TMPDIR=work,
                )
                proc = await asyncio.create_subprocess_exec(
                    "node", "tests/talk-media-ui.mjs", env=env, cwd=ROOT
                )
                while proc.returncode is None:
                    await app[http.STORE].call(tick)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=0.25)
                    except TimeoutError:
                        pass
                if proc.returncode:
                    raise SystemExit(proc.returncode)
                assert (
                    await app[http.STORE].call(
                        lambda c: c.one("SELECT count(*) FROM talk_media WHERE photo IS NULL")[0]
                    )
                    == 0
                )
                assert (
                    await app[http.STORE].call(
                        lambda c: c.one("SELECT count(*) FROM broadcast_media WHERE batch IS NOT NULL")[
                            0
                        ]
                    )
                    == 1
                )
                assert (
                    await app[http.STORE].call(
                        lambda c: c.one(
                            "SELECT count(*) FROM talk_recipients WHERE delivered IS NOT NULL AND attempts=2"
                        )[0]
                    )
                    == 1
                )
                assert (
                    await linked[http.STORE].call(
                        lambda c: c.one("SELECT count(*) FROM talk_recipients")[0]
                    )
                    == 0
                )


if __name__ == "__main__":
    asyncio.run(main())
