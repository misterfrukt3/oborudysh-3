"""Verify offline launch checks and ownership across the two independent instances."""

import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from test_connected import BOTID, HISTORY, MEDIA, NAME, ORIGIN, WORK, Fake

from app import bot_queue, connected, store, telegram
from tools import gateway_recovery as recovery

LINKS = bot_queue.Links(BOTID, WORK, HISTORY, MEDIA)


@pytest.fixture
def paths(tmp_path):
    private = tmp_path / "connected"
    private.mkdir(mode=0o700)
    return tmp_path / connected.FILE, private / connected.FILE


def bind(path, connected_mode, bot_id=BOTID):
    with closing(store.Store(path, demo=False, training_inventory=not connected_mode)) as db:
        if connected_mode:
            db.links = replace(LINKS, bot_id=bot_id)
            db.run(connected.bind, db.links)
        else:
            db.run(telegram.activate, bot_id)


@pytest.mark.parametrize("connected_mode", [True, False])
def test_one_bot_cannot_own_both_databases_even_after_stop(paths, connected_mode):
    path, other = (paths[1], paths[0]) if connected_mode else paths
    with recovery.ownership(path, BOTID, connected=connected_mode):
        assert not path.exists()
        with pytest.raises(BlockingIOError):
            with recovery.ownership(other, BOTID, connected=not connected_mode):
                pytest.fail()
        bind(path, connected_mode)
    with pytest.raises(ValueError):
        with recovery.ownership(other, BOTID, connected=not connected_mode):
            pytest.fail()
    with recovery.ownership(other, BOTID + 1, connected=not connected_mode):
        bind(other, not connected_mode, BOTID + 1)
    with recovery.ownership(path, BOTID, connected=connected_mode):
        assert recovery.bound_bot(path, connected=connected_mode) == BOTID
    with pytest.raises(ValueError):
        with recovery.ownership(path, BOTID + 2, connected=connected_mode):
            pytest.fail()


def test_binding_checks_include_the_latest_wal_commit(paths):
    test, external = paths
    with closing(store.Store(external, demo=False)) as instance:
        instance.links = LINKS
        assert recovery.bound_bot(external, connected=True, optional=True) is None
        with closing(sqlite3.connect(external)) as steady:
            steady.execute("BEGIN")
            assert not steady.execute("SELECT * FROM test_owner").fetchall()
            instance.run(connected.bind, LINKS)
            assert not steady.execute("SELECT * FROM test_owner").fetchall()
            with closing(sqlite3.connect(external.as_uri() + "?immutable=1", uri=True)) as stale:
                assert not stale.execute("SELECT * FROM test_owner").fetchall()
            assert recovery.bound_bot(external, connected=True) == BOTID
            with pytest.raises(ValueError):
                with recovery.ownership(test, BOTID, connected=False):
                    pytest.fail()


def test_connected_copy_is_rejected_by_reviewer_and_demo(paths):
    _, path = paths
    bind(path, True)
    before = path.read_bytes()
    with pytest.raises(RuntimeError):
        store.setup(path, demo=True, now=100)
    with pytest.raises(recovery.UpgradeError):
        recovery.prepare(path)
    assert before == path.read_bytes()


def test_unactivated_sample_inventory_is_not_an_empty_installation(paths):
    _, path = paths
    store.setup(path, demo=False, now=100, training_inventory=True)
    with pytest.raises(recovery.UpgradeError):
        recovery.prepare(path, connected=True)
    with pytest.raises(ValueError):
        connected.check_routes(path, LINKS)


@pytest.mark.parametrize("target", ["work", "history", "media", "bot_id"])
async def test_mismatched_address_stops_before_api_calls_or_migrations(paths, target, monkeypatch):
    _, path = paths
    bind(path, True)
    fake = Fake()
    links = replace(LINKS, **{target: getattr(LINKS, target) + 41})
    config = connected.Settings(NAME, ORIGIN, 8846, links)
    supervisor = AsyncMock()
    monkeypatch.setattr(connected, "serve_bound", supervisor)
    with pytest.raises(ValueError):
        await connected.serve(path, config, None, fake)
    fake.get_me.assert_not_awaited()
    fake.get_updates.assert_not_awaited()
    supervisor.assert_not_awaited()
    await connected.serve(path, replace(config, links=LINKS), None, fake)
    fake.get_updates.assert_awaited_once()
    supervisor.assert_awaited_once()


def test_lock_hardlinks_and_aliased_stores_do_not_create_bindings(paths):
    test, ext = paths
    marker = test.parent / "untouched"
    marker.write_bytes(b"untouched")
    os.link(marker, test.parent / f".binding-{BOTID}.lock")
    with pytest.raises(ValueError):
        with recovery.ownership(test, BOTID, connected=False):
            pytest.fail()
    for path, mode in ((test, True), (ext, False)):
        with pytest.raises(ValueError):
            with recovery.ownership(path, BOTID + 2, connected=mode):
                pytest.fail()
    assert marker.read_bytes() == b"untouched"
    assert not test.exists() and not ext.exists()
