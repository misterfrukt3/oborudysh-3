"""The isolated simulator must never turn a protected gateway into a local fixture."""

from uuid import uuid4

from test_foundation import env as env
from test_rental import change, order, reserve

from app import auth, training
from app.common import iso, timestamp
from app.http import STORE
from tools import backup


async def advance(s, k, **other):
    v = (await s.get("/training"))["version"]
    return await s.cmd("/training/advance", {"version": v, "target": k}, **other)


async def test_only_local_senior_can_advance_and_age_of_login_is_real(env):
    s = await env.actor("senior")
    m = await env.actor("member")
    a = await env.actor("admin")
    for actor in m, a:
        await actor.get("/training", 403)
        await actor.cmd("/training/advance", {"version": 1, "target": "hour"}, 403)
    body = {"version": 1, "target": "tomorrow"}
    key = uuid4().hex
    res = await s.cmd("/training/advance", body, key=key)
    assert res["now"] == iso(env.now + 86400)
    assert res == await s.cmd("/training/advance", body, key=key)
    await s.cmd("/training/advance", body, 409)
    assert (await m.get())["now"] == res["now"]
    assert (await (await env.actor("member")).get())["now"] == res["now"]
    env.now += auth.SESSION_TTL
    await s.get("/training", 401)


async def test_jump_runs_due_jobs_and_preserves_backup_clock(env):
    s = await env.actor("senior")
    user = await env.actor("member")
    r = await reserve(user)
    await change(s, r, "correct", reason="Уточни состав")
    await advance(s, "tomorrow")
    assert (await user.get("/rental/booking/1"))["status"] == "expired"
    b = await reserve(user, order("628"))
    await change(s, b, "approve_take")
    receipt = await advance(s, "start-2")
    assert timestamp(receipt["now"]) == timestamp(order("628")["start"])
    await advance(s, "return-2")
    later = await advance(s, "late-2")
    assert timestamp(later["now"]) == timestamp(order("628")["end"]) + 60
    await advance(s, "channel-evening")
    await advance(s, "personal-morning")
    assert await env.scalar("SELECT count(*) FROM report_runs") > 0
    assert (await s.get("/training"))["wall"] == iso(env.now)
    assert not (await s.get("/backups"))["available"]


async def test_expired_clock_option_or_staff_loss_can_never_replay(env):
    a = await env.actor("senior")
    s = await env.actor("second")
    m = await env.actor("member")
    key = uuid4().hex
    await advance(a, "hour", key=key)
    b = await change(a, await reserve(m), "approve_take")
    await change(m, b, "cancel")
    await advance(a, "return-1", status=409)
    await s.manage(a, {"action": "rights", "staff": "admin", "head": False, "mediaTech": False})
    await a.cmd("/training/advance", {"version": 1, "target": "hour"}, 403, key=key)
    assert (await s.get("/training"))["offset"] == 3600


async def test_training_reset_requires_confirmation_copy_and_invalidates_sessions(env, monkeypatch):
    s = await env.actor("senior")
    m = await env.actor("member")
    await reserve(m)
    old = (await s.get())["training"]["generation"]
    payload = {"version": 1, "confirm": True}
    await s.cmd("/training/reset", payload, 404)
    folder = env.app[STORE].path.parent
    monkeypatch.setattr(backup, "VAR", folder)
    await s.cmd("/training/reset", {"version": 1}, 422)
    await s.cmd("/training/reset", {**payload, "path": "local"}, 422)
    await m.cmd("/training/reset", payload, 403)
    with monkeypatch.context() as upgraded:
        migrations = backup.migrations()
        upgraded.setattr(backup, "migrations", lambda: [*migrations, "next"])
        await s.cmd("/training/reset", payload, 409)
        assert await env.scalar("SELECT count(*) FROM bookings") == 1
    with monkeypatch.context() as broken:

        def fail(*a, **kw):
            raise OSError("Имитируем отказ записи")

        broken.setattr(backup, "_save", fail)
        await s.cmd("/training/reset", payload, 503)
        assert await env.scalar("SELECT count(*) FROM bookings") == 1
    assert (await s.cmd("/training/reset", payload))["fresh"]
    await s.get("/training", 401)
    await m.get("/rental", 401)
    s = await env.actor("senior")
    assert old != (await s.get())["training"]["generation"]
    assert await env.scalar("SELECT count(*) FROM bookings") == 0
    assert await env.scalar("SELECT count(*) FROM units") == 72
    assert await env.scalar("SELECT count(*) FROM users") == 7
    assert await env.scalar("SELECT count(*) FROM pragma_foreign_key_check") == 0
    records = list(backup._history("local", "manual"))
    assert records[0]["report"]["tables"]["bookings"]["rows"] == 1


async def test_bound_bot_and_unrecognized_users_fail_closed(env, monkeypatch):
    s = await env.actor("senior")
    monkeypatch.setattr(backup, "VAR", env.app[STORE].path.parent)
    await env.actor("member", id=82900000199)
    await s.cmd("/training/reset", {"version": 1, "confirm": True}, 404)

    def mark(c):
        c.sql("INSERT INTO test_owner VALUES(1,111)")

    await env.app[STORE].call(mark)
    await s.cmd("/training/reset", {"version": 1, "confirm": True}, 404)
    await s.get("/training", 404)
    assert not list((backup.VAR / "backups").glob("*"))
    assert training.gate([], {}) == "senior"
