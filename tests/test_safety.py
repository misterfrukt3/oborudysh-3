"""Exercise an actual named pilot in its own directory, including snapshot and upgrade failures."""

from contextlib import closing
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_recovery_migrations import old_pilot

from app import safety, store
from app.http import STORE, create_app
from tools import backup, recovery


@pytest.fixture
async def site(env, monkeypatch):
    folder = env.app[STORE].path.parent
    monkeypatch.setattr(backup, "VAR", folder)
    monkeypatch.setattr(backup, "_now", lambda: datetime.fromtimestamp(env.now, UTC))
    return env


async def test_manual_snapshot_only_senior_is_idempotent_verified_and_not_downloadable(site):
    s = await site.actor("senior")
    for actor in ["admin", "member"]:
        untrusted = await site.actor(actor)
        await untrusted.get("/backups", 403)
        await untrusted.cmd("/backups", {}, 403)
    await s.cmd("/backups", {"path": "other.sqlite"}, 422)
    before = await s.get("/backups")
    assert before["available"] and not before["manual"]
    key = uuid4().hex
    res = await s.cmd("/backups", {}, key=key)
    assert res["snapshot"]["size"] > 0
    assert (await s.get("/backups"))["manual"] == res["snapshot"]
    assert res == await s.cmd("/backups", {}, key=key)
    manual = list(backup._history("local", "manual"))
    assert len(manual) == 1
    assert manual[0]["name"] not in str(res)
    forbidden = await site.client.get("/var/backups/" + manual[0]["name"] + ".sqlite")
    assert forbidden.status == 404
    await s.cmd("/backups", {})
    assert len(list(backup._history("local", "manual"))) == 2
    restored = backup.copy(manual[0]["name"], "rebuilt", restore=True)
    with closing(store.connect(restored)) as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


async def test_failed_checks_preserve_last_success_and_leave_weekly_schedule_separate(
    site, monkeypatch
):
    s = await site.actor("senior")
    first = await s.cmd("/backups", {})

    def failure(*args, **kwargs):
        raise OSError("проверочный отказ записи")

    with monkeypatch.context() as broken:
        broken.setattr(backup, "_save", failure)
        await s.cmd("/backups", {}, 503)
        assert (await s.get("/backups"))["manual"] == first["snapshot"]
        site.now += safety.WEEK
        await site.app[STORE].call(safety.tick)
        assert await site.scalar("SELECT failed FROM safety_state") == site.now
    assert len(list(backup._history("local", "manual"))) == 1
    site.now += 3599
    await site.app[STORE].call(safety.tick)
    assert not list(backup._history("local", "weekly"))
    site.now += 1
    await site.app[STORE].call(safety.tick)
    assert await site.scalar("SELECT failed FROM safety_state") is None
    assert len(list(backup._history("local", "weekly"))) == 1


async def test_worker_retains_three_separate_weekly_copies_without_touching_manual(site):
    s = await site.actor("senior")
    await s.cmd("/backups", {})
    site.now += safety.WEEK - 1
    await site.tick()
    assert not list(backup._history("local", "weekly"))
    site.now += 1
    for weeks in range(1, 6):
        await site.tick()
        await site.tick()
        saved = list(backup._history("local", "weekly"))
        assert len(saved) == min(weeks, 3)
        assert len(list(backup._history("local", "manual"))) == 1
        assert await site.scalar("SELECT due FROM safety_state") == site.now + safety.WEEK
        site.now += safety.WEEK


def test_rehearsal_is_mandatory_and_exact_before_launch(tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, 3)
    with monkeypatch.context() as fail:

        def abort(*_):
            raise ValueError("проверка")

        fail.setattr(backup, "_migrate", abort)
        with pytest.raises(ValueError, match="проверка"):
            create_app(path, demo=True, background=False)
        with closing(store.connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 3
    app = create_app(path, demo=True, background=False)
    app[STORE].close()
    saved = list(backup._history("pilot", "before"))
    assert len(saved) == 2
    assert saved[0]["report"]["version"] == 3
    assert backup.inspect_instance("pilot", against=saved[0]["name"])["version"] == len(
        recovery.migrations()
    )


async def test_no_backups_for_unmanaged_fixture_or_telegram_review(env):
    s = await env.actor("senior")
    assert (await s.get("/backups")) == {"available": False}
    await s.cmd("/backups", {}, 404)
