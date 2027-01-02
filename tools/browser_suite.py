"""Disposable localhost fixtures for the independent and Telegram-bridge browser checks."""

import argparse
import asyncio
import json
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
from contextlib import AsyncExitStack
from itertools import product
from pathlib import Path
from types import SimpleNamespace

from aiohttp.test_utils import TestServer

from app import auth
from app.common import ROOT
from app.http import STORE, create_app
from app.telegram import Gateway, activate, admit


def ephemeral_tls(directory: Path):
    # Only for a loopback test server. No import to the system keychain.
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("Для локальной проверки Telegram по HTTPS нужна команда openssl в PATH.")
    key, cert = directory / "key.pem", directory / "cert.pem"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


def check_returned_cameras(c):
    """Check persisted model and number, including two distinct cameras numbered 1."""
    assert not c.all("PRAGMA foreign_key_check")
    assert [row[0] for row in c.all("SELECT status FROM bookings")] == ["closed"]
    assert [row[0] for row in c.all("SELECT state FROM work_reviews")] == ["approved"]
    records = c.all("""SELECT h.id,m.name,u.number,u.state,h.received FROM holdings h
          JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id ORDER BY h.id""")
    assert len(records) == 3 and all(row["received"] is not None for row in records)
    assert {(r["name"], r["number"], r["state"]) for r in records} == {
        ("Sony α7 IV", 1, "ready"),
        ("Sony α7 IV", 2, "ready"),
        ("Sony α7S III", 1, "repair"),
    }
    old = next(r["id"] for r in records if r["name"] == "Sony α7 IV" and r["number"] == 1)
    new = next(r["id"] for r in records if r["name"] == "Sony α7S III")
    cases = c.all("""SELECT x.holding_id,x.kind,x.version,d.verdict FROM work_cases x
           JOIN work_decisions d ON d.case_id=x.id
           JOIN holdings h ON h.id=x.holding_id AND h.unit_id=x.unit_id
           WHERE x.resolved IS NOT NULL""")
    assert len(cases) == 1
    case = cases[0]
    assert (case["holding_id"], case["kind"], case["verdict"]) == (new, "damage", "repair")
    pictures = c.all(
        "SELECT purpose,attached,exchange_holding FROM work_photos WHERE length(picture)>0 ORDER BY id"
    )
    assert len(pictures) == 3 and all(p["attached"] is not None for p in pictures)
    assert (pictures[0]["purpose"], pictures[0]["exchange_holding"]) == ("exchange", old)
    assert all(
        p["purpose"] == "receive" and p["exchange_holding"] is None and p["attached"] == case["version"]
        for p in pictures[1:]
    )


async def run(name):
    os.umask(0o077)
    async with AsyncExitStack() as stack:
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT / "tmp")))
        db = directory / "ui.sqlite"

        async def start(app, **kwargs):
            s = TestServer(app, host="127.0.0.1")
            await s.start_server(**kwargs)
            stack.push_async_callback(s.close)
            return str(s.make_url("/"))

        env = os.environ.copy()
        if name in {
            "kits-ui",
            "model-contents-ui",
            "cart-alternatives-ui",
            "studio-early-ui",
            "pilot-photos",
            "kit-refresh-ui",
            "own-ui",
            "clock-ui",
            "dates-ui",
            "affiliations-ui",
            "roles-directory-ui",
            "people-impact-ui",
            "fresh-review-ui",
            "channel-routes-ui",
            "booking-access-changes-ui",
            "event-organizations-ui",
            "manual-profile-ui",
            "draft-review-ui",
            "settings-ui",
            "layout-ui",
            "work-settings-ui",
            "work-retention-ui",
            "work-exchange-ui",
            "photos-policy-ui",
            "help-ui",
            "dashboard-ui",
            "cart-preview-ui",
            "cart-race-ui",
            "cart-replies-ui",
            "cart-reopen-ui",
            "schedule-ui",
            "resilience-ui",
            "receipts-ui",
            "recipient-ui",
            "recipient-history-ui",
            "catalog-ui",
            "booking-motion-ui",
            "motion-ui",
            "live-stock-ui",
            "studio-refresh-ui",
            "booking-offers-ui",
            "visit-actions-ui",
            "time-rollover-ui",
            "notice-links-ui",
            "gear-refresh-ui",
        }:
            from app.schedule import parse_day

            # These scenarios mutate shared state (new models, privileges or a shorter
            # retention period). Each colour scheme starts on a separate database.
            themed = {"pilot-photos", "work-retention-ui", "model-contents-ui"}
            schemes = ("light", "dark") if name in themed else ("",)
            for engine, scheme in product(("chromium", "webkit"), schemes):
                env["TEST_SCHEME"] = scheme
                now = parse_day("2027-01-25" if name == "dates-ui" else "2027-01-18") + 9 * 3600
                control = None
                if name in {
                    "time-rollover-ui",
                    "studio-early-ui",
                    "notice-links-ui",
                    "draft-review-ui",
                    "recipient-history-ui",
                }:
                    # The time source is private to this process and browser test.
                    # Neither the public API nor the host clock has a test override.
                    control = directory / f"{engine}.clock"
                    control.touch(exist_ok=False)
                    env["TEST_CLOCK"] = str(control)
                    if name == "time-rollover-ui":
                        now += 6 * 3600
                    os.utime(control, (now, now))

                def clock(marker=control, fixed=now):
                    return int(marker.stat().st_mtime) if marker else fixed

                local = create_app(
                    directory / f"{engine}{scheme}.sqlite",
                    demo=True,
                    background=False,
                    clock=clock,
                )
                env.update(BASE_URL=await start(local), TEST_ENGINE=engine)
                if name == "own-ui":
                    # The current API cannot create an ambiguous choice. Exercise what an
                    # earlier version wrote, then save an explicit choice in the browser.
                    member = json.loads((ROOT / "fixtures/actors.json").read_text())["member"]
                    draft = {
                        "items": {"1": 1, "4": 1},
                        "own": ["lens"],
                        "title": "Две камеры на съёмке",
                        "org": "Media BMSTU",
                        "start": "2027-01-19T14:00:00+03:00",
                        "end": "2027-01-19T16:00:00+03:00",
                    }
                    await local[STORE].call(
                        lambda c, draft=draft, member=member: c.sql(
                            """INSERT INTO rental_drafts(user_id,data,version,updated)
                               SELECT id,?,1,? FROM users WHERE telegram_id=?""",
                            json.dumps(draft),
                            c.now,
                            member["id"],
                        )
                    )
                command = await asyncio.create_subprocess_exec("node", f"tests/{name}.mjs", env=env)
                status = await command.wait()
                if status:
                    return status
            return 0
        if name in {
            "phone-roles-ui",
            "phone-roles-race",
            "phone-equipment-ui",
            "phone-incident-ui",
            "phone-try-ui",
            "phone-question-retry",
            "phone-offline-ui",
        }:
            from app.phone import PhoneRoles
            from app.schedule import parse_day
            from tools import backup

            now = parse_day("2027-01-18") + 9 * 3600
            tls = ephemeral_tls(directory)
            for engine in ("chromium", "webkit"):
                room = directory / engine
                room.mkdir()
                backup.VAR = room
                phone = PhoneRoles(room)
                g = Gateway(
                    bot=SimpleNamespace(token=secrets.token_urlsafe(34), id=930000000099),
                    bot_name="test_placeholder_bot",
                    live=True,
                )
                site = create_app(
                    room / "test.sqlite", gateway=g, phone=phone, clock=lambda: now, background=False
                )
                store = site[STORE]
                await store.call(activate, g.bot.id)
                g.origin = (await start(site, ssl=tls)).rstrip("/")
                accounts = {}
                owner = 930000000001
                for i, label in enumerate(["owner", "guest"]):
                    u = {"id": owner + i, "username": "demo_guest_" + str(i), "first_name": "Гость"}
                    await store.call(admit, u, "match" if label == "owner" else "manual")
                    accounts[label] = auth.sign_fixture(g.bot.token, u, now)
                await phone.enable(store, owner)
                env.update(TEST_ORIGIN=g.origin, FIXTURE_INIT=json.dumps(accounts), TEST_ENGINE=engine)
                command = await asyncio.create_subprocess_exec("node", f"tests/{name}.mjs", env=env)
                status = await command.wait()
                if status:
                    return status
                if name == "phone-incident-ui":
                    assert phone.room is not None
                    await phone.room.snapshot(check_returned_cameras)
                    assert not await store.snapshot(lambda c: c.all("SELECT id FROM bookings"))
                    print(
                        engine,
                        "· все камеры приняты, в ремонт передали только замену, личных броней нет · OK",
                        flush=True,
                    )
            return 0
        if name == "guide":
            env["BASE_URL"] = await start(create_app(db, demo=True))
        elif name == "independent-ui":
            env["BASE_URL"] = await start(create_app(db, demo=True))
            env["UI_SITES"] = json.dumps(
                [
                    await start(create_app(directory / f"case{i}.sqlite", demo=True, background=False))
                    for i in range(12)
                ]
            )
        else:
            g = Gateway(
                bot=SimpleNamespace(token=secrets.token_urlsafe(34), id=930000000099),
                bot_name="test_placeholder_bot",
                live=True,
            )
            test_app = create_app(db, gateway=g)
            store = test_app[STORE]
            await store.call(activate, g.bot.id)
            g.origin = (await start(test_app, ssl=ephemeral_tls(directory))).rstrip("/")
            assert g.origin.startswith("https://127.0.0.1:")
            accounts = {}
            for i, scenario in enumerate(["match", "nick", "manual", "outside"]):
                u = {"id": 930000000001 + i, "username": "demo_guest_" + str(i), "first_name": "Гость"}
                if scenario != "outside":
                    await store.call(admit, u, scenario)
                accounts[scenario] = auth.sign_fixture(g.bot.token, u, int(time.time()))
            env.update(
                TEST_ORIGIN=g.origin,
                FIXTURE_INIT=json.dumps(accounts),
                BASE_URL=await start(create_app(db, demo=True, reviewer=True, background=False)),
            )
        command = await asyncio.create_subprocess_exec("node", f"tests/{name}.mjs", env=env)
        return await command.wait()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "name",
        choices=[
            "independent-ui",
            "telegram-ui",
            "phone-roles-ui",
            "phone-roles-race",
            "phone-equipment-ui",
            "phone-incident-ui",
            "phone-try-ui",
            "phone-question-retry",
            "phone-offline-ui",
            "guide",
            "kits-ui",
            "model-contents-ui",
            "cart-alternatives-ui",
            "studio-early-ui",
            "pilot-photos",
            "kit-refresh-ui",
            "own-ui",
            "clock-ui",
            "dates-ui",
            "affiliations-ui",
            "roles-directory-ui",
            "people-impact-ui",
            "fresh-review-ui",
            "channel-routes-ui",
            "booking-access-changes-ui",
            "event-organizations-ui",
            "manual-profile-ui",
            "draft-review-ui",
            "settings-ui",
            "layout-ui",
            "work-settings-ui",
            "work-retention-ui",
            "work-exchange-ui",
            "photos-policy-ui",
            "help-ui",
            "dashboard-ui",
            "cart-preview-ui",
            "cart-race-ui",
            "cart-replies-ui",
            "cart-reopen-ui",
            "schedule-ui",
            "resilience-ui",
            "receipts-ui",
            "recipient-ui",
            "recipient-history-ui",
            "catalog-ui",
            "booking-motion-ui",
            "motion-ui",
            "live-stock-ui",
            "studio-refresh-ui",
            "booking-offers-ui",
            "visit-actions-ui",
            "time-rollover-ui",
            "notice-links-ui",
            "gear-refresh-ui",
        ],
    )
    raise SystemExit(asyncio.run(run(p.parse_args().name)))
