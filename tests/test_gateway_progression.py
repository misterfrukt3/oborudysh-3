"""Check both sides of the test app across the first foundation's schema change."""

from contextlib import closing
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_gateway import HEADERS, NOW, ORIGIN, USER, FakeBot, tg_login
from test_gateway_recovery import build, connect
from test_rental import order

from app import store, telegram
from app.common import packed
from app.http import STORE, create_app
from app.schedule import midnight, moscow
from tools import gateway_recovery

PROFILE = {
    "first": "Анна",
    "last": "Тестова",
    "org": ["Media BMSTU"],
    "unit": ["Видеоотдел"],
    "level": "Стажёр",
}
RETURN = {"action": "return", "reason": "Уточни отдел", "version": 1, "fields": ["unit"]}
FIX = {"action": "resubmit", "version": 2, "data": {**PROFILE, "unit": ["Фотоотдел"]}}
APPROVE = {"action": "approve", "version": 3, "level": "Стажёр", "reason": "Подтверждена проверка"}


def reviewed_guest(tmp_path, complete):
    # Limit the old database to the three original migrations. No new app tables exist yet.
    path = build(tmp_path, 3)
    with closing(store.connect(path)) as db:
        c = store.Context(db, NOW, False)
        uid = c.one("SELECT id FROM users WHERE telegram_id=?", USER["id"])[0]
        reviewer = c.one("SELECT user_id FROM grants WHERE staff='senior'")[0]
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, NOW)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", reviewer, NOW)
        c.sql(
            "UPDATE users SET verified=?,source='manual',step='member',profile=?,profile_version=1 WHERE id=?",
            NOW,
            packed({**PROFILE, "first": "Ирина", "level": "Активист"}),
            reviewer,
        )
        # Insert the historical representation, without invoking newer handlers against schema 003.
        n = 34
        aid = c.sql(
            """INSERT INTO applications
               (number,user_id,kind,scenario,status,version,submitted,due,base_version,username)
               VALUES(?,?,'registration','wrong',?,?,?,?,0,?)""",
            n,
            uid,
            "approved" if complete else "correction",
            4 if complete else 2,
            NOW,
            NOW + 43200,
            USER["username"],
        ).lastrowid
        for revision, form, decision in ((1, PROFILE, RETURN), (3, FIX["data"], APPROVE)):
            if revision == 3 and not complete:
                break
            c.sql(
                "INSERT INTO application_versions VALUES (?,?,?,'',?,?,NULL)",
                aid,
                revision,
                packed(form),
                NOW,
                NOW + 43200,
            )
            c.sql(
                "INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)",
                aid,
                revision,
                reviewer,
                NOW,
                decision["action"],
                packed(decision.get("fields", [])),
                decision["reason"],
                decision.get("level"),
            )
        if complete:
            c.sql(
                "UPDATE users SET verified=?,source='manual',step='member',profile=?,profile_version=1 WHERE id=?",
                NOW,
                packed(FIX["data"]),
                uid,
            )
            c.signed_in(reviewer)
            for head in (1, 0):
                c.sql(
                    "UPDATE grants SET head=?,actor=?,reason='Проверка роли' WHERE user_id=?",
                    head,
                    reviewer,
                    uid,
                )
                c.audit(uid, "Изменение прав", {"head": bool(head)})
    return path, uid, n


def credentials(headers, account, **extra):
    return {
        **headers,
        "Authorization": "Bearer " + account["token"],
        "X-CSRF-Token": account["csrf"],
        **extra,
    }


async def request(client, h, path, body=None, *, key=None, status=200):
    url = "/api/v3/" + path
    if body is None:
        res = await client.get(url, headers=h)
    else:
        res = await client.post(url, headers={**h, "Idempotency-Key": key or uuid4().hex}, json=body)
    payload = await res.json()
    assert res.status == status, (path, res.status, payload.get("code"), payload.get("message"))
    return payload


@pytest.mark.parametrize("complete", [True, False], ids=["approved", "correction"])
async def test_old_profile_survives_and_can_book_through_private_stand(tmp_path, complete):
    path, uid, n = reviewed_guest(tmp_path, complete)
    backup = gateway_recovery.prepare(path)
    with connect(backup) as old:
        assert old.execute("PRAGMA user_version").fetchone() == (3,)
        assert old.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
        assert old.execute("SELECT number,status FROM applications").fetchone() == (
            n,
            "approved" if complete else "correction",
        )
    bot = FakeBot()
    gateway = telegram.Gateway(bot=bot, bot_name="unit_test_bot", origin=ORIGIN, live=True)
    public = create_app(path, gateway=gateway, background=False, clock=lambda: NOW)
    await public[STORE].call(telegram.activate, bot.id)
    staff = create_app(path, demo=True, reviewer=True, background=False, clock=lambda: NOW)
    async with TestClient(TestServer(public)) as c, TestClient(TestServer(staff)) as review:
        guest = await tg_login(gateway, c)
        assert guest["account"] == uid
        h = credentials(HEADERS, guest)
        local = {"Origin": str(review.make_url("/").origin())}
        invitation = await (
            await review.post("/local/launch", headers=local, json={"actor": "senior"})
        ).json()
        reviewer = await (
            await review.post(
                "/api/v3/session", headers=local, json={**invitation, "transport": "memory"}
            )
        ).json()
        rh = credentials(local, reviewer)
        app_path = f"applications/{n}"
        info = await request(c, h, "bootstrap")
        tomorrow = moscow(midnight(NOW) + 86400).date().isoformat()
        body = order(kind="628", day=tomorrow)
        if not complete:
            await request(c, h, "rental/bookings", body, status=403)
            assert (await request(c, h, app_path))["status"] == "correction"
            assert (await request(c, h, app_path + "/actions", FIX))["number"] == n
            shown = await request(review, rh, app_path)
            assert shown["version"] == APPROVE["version"]
            await request(
                review,
                rh,
                app_path + "/actions",
                {**APPROVE, "reviewToken": shown["matches"]["reviewToken"]},
            )
            info = await request(c, h, "bootstrap")
        assert info["stage"] == "member" and info["application"]["number"] == n
        assert info["me"]["profile"]["unit"] == ["Фотоотдел"]
        assert info["me"]["profile"]["level"] == "Стажёр"
        assert not info["rights"]["admin"] and not info["rights"]["special"]
        trail = (await request(review, rh, app_path))["history"]
        assert [(x["version"], x["review"]["action"]) for x in trail] == [(1, "return"), (3, "approve")]
        assert trail[0]["data"]["unit"] == PROFILE["unit"]
        assert trail[1]["data"]["unit"] == FIX["data"]["unit"]
        assert "reason" not in info["application"]["history"][-1]["review"]
        key = uuid4().hex
        created = await request(c, h, "rental/bookings", body, key=key)
        card = f"rental/booking/{created['number']}"
        assert (await request(c, h, card))["status"] == "pending"
        await request(review, rh, card, {"action": "approve", "version": created["version"]})
        second = credentials(HEADERS, await tg_login(gateway, c))
        replay = await request(c, second, "rental/bookings", body, key=key)
        assert replay["number"] == created["number"]
        result = await request(c, second, card)
        assert result["kind"] == "628" and result["status"] == "approved" and result["displayNo"] == 1
        await request(c, second, "people", status=403)
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM users").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM applications").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM bookings").fetchone() == (1,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
