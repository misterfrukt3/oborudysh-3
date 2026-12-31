"""Локальная проверка передачи студий. Изолированные часы и вымышленные брони."""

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
    from test_studio_opening import visit

    from app import http

    if os.getenv("STUDIO_BUILD"):
        target = Path(os.environ["STUDIO_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    assert (http.ROOT / "dist-pilot" / "index.html").is_file()
    os.umask(0o077)
    for engine in os.getenv("STUDIO_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        with tempfile.TemporaryDirectory(
            dir=ROOT / "tmp", prefix="studio-opening-browser-"
        ) as directory:
            clock = Path(directory) / "studio.clock"
            clock.touch()
            os.utime(clock, (at(16, 15), at(16, 15)))
            path = Path(directory) / "fixture.sqlite"
            db = TestBed(path)
            try:
                first = visit(db, "626", ref_no=184, status="issued", issue_at=at(15))
                blocked = visit(db, "626", second=True)
                visit(
                    db,
                    "628",
                    ref_no=211,
                    status="closed",
                    closed_at=at(16, 10),
                    detail={"receivedAt": at(16, 10)},
                )
                preparing = visit(db, "628", second=True)
            finally:
                db.store.close()
            app = http.create_app(
                path,
                demo=True,
                background=False,
                clock=lambda marker=clock: int(marker.stat().st_mtime),
            )
            async with TestServer(app, host="127.0.0.1") as server:
                env = dict(
                    os.environ,
                    BASE_URL=str(server.make_url("/")),
                    TEST_ENGINE=engine,
                    TEST_CLOCK=str(clock),
                    TEST_FIRST=str(first),
                    TEST_BLOCKED=str(blocked),
                    TEST_PREPARING=str(preparing),
                    TMPDIR=directory,
                )
                test = await asyncio.create_subprocess_exec(
                    "node", "tests/studio-opening-ui.mjs", env=env, cwd=ROOT
                )
                code = await test.wait()
                if code:
                    raise SystemExit(code)


if __name__ == "__main__":
    asyncio.run(main())
