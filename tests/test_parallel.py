"""Independent clients share committed WAL snapshots and a single write order."""

import asyncio
import sqlite3
import threading
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import reserve

from app import service
from app.http import STORE


async def test_two_http_reads_overlap_and_cannot_mutate_the_store(env, monkeypatch):
    first, second = await asyncio.gather(env.actor("member"), env.actor("senior"))
    read = service.read
    ready = threading.Barrier(2, timeout=6)

    def synchronized(c, path):
        assert c.one("PRAGMA query_only")[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            c.sql("UPDATE revision SET value=1")
        ready.wait()
        return read(c, path)

    monkeypatch.setattr(service, "read", synchronized)
    a, b = await asyncio.gather(first.get(), second.get("/changes"))
    assert a["me"]["id"] == first.uid and b["uid"] == second.uid
    assert a["revision"] == b["revision"]


async def test_boot_snapshot_does_not_wait_for_writer_or_observe_uncommitted_state(env):
    a = await env.actor("member")
    initial = await a.get("/changes")
    started = threading.Event()
    release = threading.Event()

    def hold(c):
        c.changed()
        started.set()
        assert release.wait(7)

    writer = asyncio.create_task(env.app[STORE].call(hold))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        visible = await asyncio.wait_for(a.get("/changes"), 3)
        assert visible == initial
    finally:
        release.set()
        await writer
    assert (await a.get("/changes"))["revision"] == initial["revision"] + 1


async def test_conflicting_decision_names_the_winner_only_to_authorized_staff(env):
    m, a, b = await asyncio.gather(env.actor("member"), env.actor("senior"), env.actor("second"))
    r = await reserve(m)
    path = f"/rental/booking/{r['number']}"
    data = {"action": "approve_take", "version": r["version"]}

    async def decide(actor):
        key = uuid4().hex
        headers = {**actor.h, "Idempotency-Key": key, "Origin": str(env.client.make_url("/").origin())}
        result = await env.client.post("/api/v3" + path, json=data, headers=headers)
        return result.status, actor, key, await result.json()

    winners = sorted(await asyncio.gather(decide(a), decide(b)), key=lambda row: row[0])
    assert [r[0] for r in winners] == [200, 409]
    _, first, key, receipt = winners[0]
    _, other, _, conflict = winners[1]
    latest = await other.get(path)
    event = next(e for e in latest["staff"]["history"] if e["detail"].get("approved"))
    assert conflict["code"] == "VERSION_CONFLICT" and event["actor"] in conflict["message"]
    assert event["actor"] not in str(await m.cmd(path, data, 403))
    assert await first.cmd(path, data, key=key) == receipt
    assert (
        await env.scalar(
            "SELECT count(*) FROM booking_events WHERE booking_id=? AND event='Заявка согласована'",
            r["number"],
        )
        == 1
    )
