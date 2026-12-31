"""Подключённый Mini App на локальном HTTPS. Без внешнего транспорта и учебного режима."""

import asyncio
import json
import os
import secrets
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

USERS = {
    "reviewer": {"id": 830001, "first_name": "Проверяющий", "username": "review_fixture"},
    "unique": {"id": 830002, "first_name": "Абонент", "username": "Unique_Fixture"},
    "disputed": {"id": 830003, "first_name": "Участник", "username": "shared_fixture"},
}


def prepare(c, links):
    from app import connected, directory, schedule, telegram
    from app.common import MB
    from app.store import create_user

    connected.bind(c, links)
    # Только старший подготовлен заранее. Двум заявителям достаточно подписанного первого входа.
    reviewer = USERS["reviewer"]
    telegram.admit(c, reviewer, None)
    uid = create_user(c.db, reviewer, c.now)
    c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    directory.save_profile(
        c,
        c.user(uid),
        {"first": "Лев", "last": "Примеров", "org": [MB], "unit": ["Видеоотдел"], "level": "Активист"},
        source="manual",
    )
    connected.first_senior(c, reviewer["id"])
    # Open only 626. Keep the initial pause in 628 and the equipment catalog.
    c.signed_in(uid)
    policy = deepcopy(schedule.settings(c))
    policy["626"].update(
        mode="open", reason="", location="Корпус", equipment="Фон", instructions="Убери фон"
    )
    schedule.save(c, {"version": c.schedule_version, "data": policy})
    profiles = [
        ("one", "unique_fixture", "Речная", "Ольга", "Ивановна"),
        ("two", "shared_fixture", "Полянский", "Павел", "Олегович"),
        ("three", "SHARED_fixture", "Образцова", "Светлана", "Петровна"),
    ]
    sheet = {
        "available": True,
        "complete": True,
        "header": [c.cfg["sync"]["columns"][key] for key in directory.SOURCE_COLUMNS],
        "rows": [
            [key, None, username, last, first, middle, [MB], ["Прод"], "Активист", "", ""]
            for key, username, last, first, middle in profiles
        ],
    }
    assert directory.import_sheet(c, sheet) == 3
    assert c.one("SELECT count(*) FROM users")[0] == 1
    assert not c.one("SELECT 1 FROM directory_links")


def verify(c):
    unique, disputed = (USERS[actor]["id"] for actor in ("unique", "disputed"))
    assert not c.demo and c.links
    assert c.one("SELECT count(*) FROM users")[0] == 3
    assert [tuple(r) for r in c.all("SELECT sheet_key,telegram_id FROM directory_links")] == [
        ("one", unique)
    ]
    assert c.one("SELECT count(*) FROM grants WHERE staff='senior'")[0] == 1
    for tid, source, unit in ((unique, "sheet", "Прод"), (disputed, "manual", "Фотоотдел")):
        row = c.one(
            """SELECT u.*,g.staff,g.head FROM users u JOIN grants g ON u.id=g.user_id
               WHERE u.telegram_id=?""",
            tid,
        )
        assert row["source"] == source and row["verified"]
        assert row["staff"] == "none" and not row["head"]
        data = json.loads(row["profile"])
        assert data["level"] == "Активист" and data["unit"] == [unit]
        assert row["sheet_key"] == ("one" if tid == unique else None)
    decisions = c.all(
        """SELECT u.telegram_id,a.status FROM applications a JOIN users u ON a.user_id=u.id"""
    )
    assert [tuple(r) for r in decisions] == [(disputed, "approved")]
    assert not c.one("SELECT 1 FROM bookings")


async def scenario(engine, width, theme, directory):
    from app import auth, bot_queue, http, telegram
    from app.schedule import parse_day
    from tools.browser_suite import ephemeral_tls

    now = parse_day("2027-01-19") + 10 * 3600
    bot = SimpleNamespace(id=830000, token=secrets.token_urlsafe(34))
    links = bot_queue.Links(bot.id, -10083001, -10083002, -10083003, True, True)
    gateway = telegram.Gateway(
        bot=bot, bot_name="connected_fixture_bot", live=True, links=links, talk_channel=links.media
    )
    app = http.create_app(
        directory / "connected.sqlite", gateway=gateway, background=False, clock=lambda: now
    )
    store = app[http.STORE]
    server = TestServer(app, host="127.0.0.1")
    try:
        await server.start_server(ssl=ephemeral_tls(directory))
        gateway.origin = str(server.make_url("/")).rstrip("/")
        assert gateway.origin.startswith("https://127.0.0.1:")
        await store.call(prepare, links)
        signatures = {k: auth.sign_fixture(bot.token, person, now) for k, person in USERS.items()}
        env = dict(
            os.environ,
            TEST_ORIGIN=gateway.origin,
            TEST_ENGINE=engine,
            TEST_WIDTH=str(width),
            TEST_THEME=theme,
            FIXTURE_INIT=json.dumps(signatures),
            TMPDIR=str(directory),
        )
        process = await asyncio.create_subprocess_exec(
            "node", "tests/connected-ui.mjs", env=env, cwd=ROOT
        )
        status = await process.wait()
        if status:
            raise SystemExit(status)
        await store.call(verify)
    finally:
        await server.close()
    print(
        engine, width, theme, "Саморегистрация, привязка без ID и ручное решение проверены", flush=True
    )


async def main():
    from app import http

    os.umask(0o077)
    if os.getenv("CONNECTED_BUILD"):
        target = Path(os.environ["CONNECTED_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    assert (http.ROOT / "dist-pilot" / "index.html").is_file()
    base = ROOT / "tmp" / "pilot13-connected-browser"
    base.mkdir(exist_ok=True, parents=True)
    for engine in os.getenv("CONNECTED_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        for width, theme in ((320, "dark"), (390, "light"), (1366, "dark"), (1366, "light")):
            with tempfile.TemporaryDirectory(dir=base, prefix="case-") as directory:
                await scenario(engine, width, theme, Path(directory))


if __name__ == "__main__":
    asyncio.run(main())
