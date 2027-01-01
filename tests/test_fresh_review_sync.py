"""09.09–10: scheduled reads and the exact impact recorded at each successful comparison."""

import pytest
from test_connected import SENIOR
from test_connected import lab as lab
from test_connected_sheets import enroll, login
from test_foundation import env as env
from test_people_impact import commitments, scenario
from test_rental import order, reserve
from test_sheets_adapter import HEADER, PERSON, response
from test_sheets_adapter import account as account
from test_sheets_adapter import load as load
from test_sheets_adapter import wire as wire
from test_tasks import book, hold

from app import bot_exchange, directory
from app.http import STORE


@pytest.mark.parametrize("target", ["all", "person", "review"])
@pytest.mark.parametrize("failed", [False, True])
async def test_manual_check_never_moves_the_automatic_slot(lab, wire, load, target, failed):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    due = lab.scalar("SELECT next_check FROM sync_state")
    lab.now = due - 15 * 60
    senior = await login(lab, SENIOR)
    _, member = await enroll(lab)
    me = (await member("bootstrap"))["me"]
    if target == "review":
        form = {**me["profile"], "unit": ["Видеоотдел"]}
        form.pop("level")
        change = await member("me/changes", {"version": me["profileVersion"], "data": form})
        path = f"sync/applications/{change['number']}"
        body = {"version": 1}
    elif target == "person":
        path, body = f"people/{me['id']}/actions", {"version": me["version"], "action": "sync"}
    else:
        path, body = "sync", {}
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Стажёр", PERSON[4]]])
    if failed:
        wire.before = lambda: response(b"unavailable", 403)
    receipt = await senior(path, body)
    assert await bot_exchange.run_once(lab.store, client)
    done = await senior(f"sync/jobs/{receipt['job']}")
    assert bool(done["error"]) == failed
    applied = not failed and target != "review"
    assert done["changed"] == int(applied)
    assert lab.scalar("SELECT next_check FROM sync_state") == due
    wire.before = None
    lab.now = due - 1
    assert not await bot_exchange.run_once(lab.store, client)
    lab.now = due
    assert await bot_exchange.run_once(lab.store, client)
    latest = (await senior("sync"))["runs"][0]
    assert latest["scope"] is None and not latest["error"]
    assert len(latest["changes"]) == int(not applied)
    assert lab.scalar("SELECT next_check FROM sync_state") == due + 1800
    assert lab.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'sync:%'") == 1
    assert (await member("bootstrap"))["me"]["profile"]["level"] == "Стажёр"


async def sync_as(senior, user, level):
    table = await senior.get("/test-table")
    name = (await user.get())["me"]["username"]
    next(r for r in table["data"]["rows"] if r[2] == name)[8] = level
    await senior.cmd("/test-table", table, method="PUT")
    await senior.cmd("/sync", {})
    return (await senior.get("/sync"))["runs"][0]


def summary(c):
    c.sql("UPDATE sync_state SET next_summary=?", c.now)
    directory.summary_tick(c)
    return [r[0] for r in c.all("SELECT message FROM outbox WHERE event_key LIKE 'summary:%'")]


async def test_live_reservation_in_report_and_summary_uses_snapshot_and_distinct_numbers(env):
    user, senior = await env.actor("member"), await env.actor("senior")
    db = env.app[STORE]
    booked = await reserve(user, order(items={"4": 1}))
    before = await db.call(commitments)
    model = await db.call(lambda c: c.one("SELECT name FROM models WHERE id=4")[0])
    report = await sync_as(senior, user, "Стажёр")
    changed = report["changes"][0]
    assert changed["id"] == user.uid and changed["diff"]["level"] == ["Активист", "Стажёр"]
    (row,) = changed["affected"]
    assert row["number"] == booked["number"]
    assert row["lost"] == [model] and not row["gained"] and not row["issued"]
    assert not (await sync_as(senior, user, "Стажёр"))["changes"]
    reverse = await sync_as(senior, user, "Активист")
    assert reverse["changes"][0]["affected"] == [row | {"lost": [], "gained": [model]}]
    assert await db.call(commitments) == before
    # The first snapshot remains a loss even after a later restoration.
    assert (await senior.get("/sync"))["runs"][2] == report
    messages = await db.call(summary)
    assert messages and all("затронутых активных заявок 1" in line for line in messages)
    assert "повышений 1" in messages[0] and "понижений 1" in messages[0]
    assert await db.call(summary) == messages


async def test_affected_excludes_closed_studio_responsible_and_unchanged_models(env):
    user, senior = await env.actor("member"), await env.actor("senior")
    db = env.app[STORE]
    one, two, _ = await db.call(scenario)

    def issued(c):
        # Actual equipment was exchanged. Only the holding still in hand matters.
        n = book(c, status="issued", items={"1": 1})
        hold(c, n, c.one("SELECT id FROM units WHERE model_id=4 LIMIT 1")[0])
        return n

    current = await db.call(issued)
    before = await db.call(commitments)
    report = await sync_as(senior, user, "Стажёр")
    affected = report["changes"][0]["affected"]
    assert {r["number"] for r in affected} == {one, two, current}
    assert [r["number"] for r in affected if r["issued"]] == [current]
    assert all(len(r["lost"]) == 1 and not r["gained"] for r in affected)
    assert await db.call(commitments) == before
    assert "затронутых активных заявок 3" in (await db.call(summary))[0]


@pytest.mark.parametrize("role", ["equipment", "admin", "head"])
async def test_level_change_without_access_change_does_not_count_booking(env, role):
    user, senior = await env.actor("member"), await env.actor("senior")
    await reserve(user, order(items={"4": 1}))
    if role == "equipment":
        await senior.manage(user, {"action": "restrict", "scopes": [role], "until": None})
    else:
        await senior.manage(
            user,
            {"action": "rights", "staff": "none" if role == "head" else role, "head": role == "head"},
        )
    before = (await user.get())["rights"]
    change = (await sync_as(senior, user, "Стажёр"))["changes"][0]
    assert change["diff"]["level"] == ["Активист", "Стажёр"]
    assert change["affected"] == []
    assert (await user.get())["rights"] == before
    assert "затронутых активных заявок 0" in (await env.app[STORE].call(summary))[0]


async def test_head_change_alone_counts_new_special_access_and_uses_public_number(env):
    user, senior = await env.actor("member"), await env.actor("senior")

    def prepare(c):
        book(c, kind="626")
        n = book(c, items={"4": 1})
        c.sql("UPDATE models SET level='special' WHERE id=4")
        return n, c.one("SELECT ref_no FROM bookings WHERE id=?", n)[0]

    n, display = await env.app[STORE].call(prepare)
    assert n != display
    change = (await sync_as(senior, user, "Глава"))["changes"][0]
    assert "head" in change["diff"] and "level" not in change["diff"]
    (row,) = change["affected"]
    assert row["number"] == n and row["displayNo"] == display
    assert row["gained"] and not row["lost"]


async def test_failed_manual_check_at_due_instant_keeps_automatic_read(lab, wire, load):
    client = load()
    senior = await login(lab, SENIOR)
    due = lab.scalar("SELECT next_check FROM sync_state")
    assert due == lab.now
    receipt = await senior("sync", {})
    wire.before = lambda: response(b"unavailable", 403)
    assert await bot_exchange.run_once(lab.store, client)
    assert (await senior(f"sync/jobs/{receipt['job']}"))["error"]
    wire.before = None
    assert lab.scalar("SELECT next_check FROM sync_state") == due
    assert await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT owner FROM bot_exchange ORDER BY id DESC LIMIT 1") is None
    assert not await bot_exchange.run_once(lab.store, client)


@pytest.mark.parametrize("offset", [-1, 0, 45])
async def test_slot_depends_on_actual_start_not_reply_time_or_enqueue(lab, wire, load, offset):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    due = lab.scalar("SELECT next_check FROM sync_state")
    lab.now = due - 300
    senior = await login(lab, SENIOR)
    await senior("sync", {})
    lab.now = due + offset
    job = lab.run(bot_exchange.claim)
    raw = await client.read_directory(job["columns"])
    lab.now += 10
    lab.run(bot_exchange.finish, job, raw, None)
    assert lab.scalar("SELECT next_check FROM sync_state") == (due if offset < 0 else due + 1800)
    assert (await bot_exchange.run_once(lab.store, client)) == (offset < 0)
    assert not await bot_exchange.run_once(lab.store, client)
