"""Independent per-instance retention and the same permissions for the Mini App."""

import json
from contextlib import closing

import pytest
from test_bot_ops import (
    BOT,
    NOW,
    ON,
    PERSON,
    accept,
    execute,
    files,
    instance,
    replies,
    status,
    update,
    work,
)

from app import bot_ops_backup as backups
from app import bot_ops_safety as safety
from app import store
from app.common import Problem, iso


def api(s, function, *args, enabled=True, **kwargs):
    def call(c):
        c.signed_in(s.actor)
        return function(c, *args, enabled=enabled, **kwargs)

    return s.run(call)


def tick(s):
    s.run(lambda c: safety.tick(c, enabled=True))


@pytest.mark.parametrize("connected", [False, True])
def test_mini_app_and_command_per_gateway(tmp_path, monkeypatch, connected):
    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        assert api(s, safety.state, enabled=False) == {"available": False}
        with pytest.raises(Problem):
            api(s, safety.save, {}, enabled=False)
        with pytest.raises(Problem):
            api(s, safety.save, {"path": "sample"})
        with pytest.raises(Problem):
            api(s, safety.save, {}, key="ops:unsafe")
        assert not files(s)
        key = "test_request_key_001"
        first = api(s, safety.save, {}, key=key)
        assert set(first["snapshot"]) == {"at", "size", "version", "bookings"}
        assert first["snapshot"] == api(s, safety.state)["manual"]
        assert first == api(s, safety.save, {}, key=key)
        assert len(files(s)) == 1
        assert accept(s, update()) and work(s) and status(s) == ["done"]
        assert len(files(s)) == 2  # same second, different manual operations
        assert all(path.parent == s.path.parent / "gateway-backups" for path in files(s))
        assert not files(s, "weekly")
        execute(s, "UPDATE grants SET staff='admin'")
        with pytest.raises(Problem):
            api(s, safety.save, {})
        assert len(files(s)) == 2


def test_isolated_directories_and_unbound_connected(tmp_path, monkeypatch):
    with (
        closing(instance(tmp_path, monkeypatch)) as a,
        closing(instance(tmp_path, monkeypatch, True)) as b,
    ):
        execute(b, "DELETE FROM connected_instance")
        b.links = None
        assert accept(b, update()) and not work(b)
        assert api(b, safety.state) == {"available": False}
        with pytest.raises(Problem):
            api(b, safety.save, {})
        execute(b, "UPDATE safety_state SET due=1")
        tick(b)
        assert not files(b) and not files(b, "weekly")
        execute(b, "INSERT INTO connected_instance VALUES(1,?,-1,-2,-3,?)", BOT, NOW)
        for s in (a, b):
            assert accept(s, update(n=2)) and work(s)
            execute(s, "UPDATE safety_state SET due=1")
            tick(s)
            assert len(files(s)) == len(files(s, "weekly")) == 1
        assert files(a)[0].parent != files(b)[0].parent
        assert files(a, "weekly")[0].parent != files(b, "weekly")[0].parent


@pytest.mark.parametrize("connected", [False, True])
def test_weekly_cutoff_rotation_and_failure(tmp_path, monkeypatch, connected):
    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        api(s, safety.save, {})
        (manual,) = files(s)
        original = manual.read_bytes()
        other = manual.parent / "before-v21-synthetic.sqlite"
        other.write_bytes(b"synthetic")
        s.clock = lambda: NOW + safety.WEEK - 1
        tick(s)
        assert not files(s, "weekly")
        for i in range(1, 5):
            now = NOW + i * safety.WEEK
            s.clock = lambda t=now: t
            s.run(safety.tick)  # disabled by default
            previous = files(s, "weekly")
            assert len(previous) == i - 1
            tick(s)
            tick(s)
            current = files(s, "weekly")
            assert len(current) == min(i, 3) and current[:-1] == previous[-2:]
            assert current[-1].stat().st_mode & 0o777 == 0o600
            state = api(s, safety.state)
            assert state["due"] == iso(now + safety.WEEK) and state["weekly"]["at"] == iso(now)
        before = files(s, "weekly")
        s.clock = lambda: NOW + 5 * safety.WEEK

        def fail(*args):
            raise OSError("synthetic-exception")

        with monkeypatch.context() as m:
            m.setattr(backups, "_copy", fail)
            tick(s)
            failed = api(s, safety.state)
            assert failed["weekly"] == state["weekly"]
            assert failed["failed"] == iso(s.clock()) and failed["due"] == iso(s.clock() + 3600)
            assert files(s, "weekly") == before
            with pytest.raises(Problem, match="Не удалось проверить"):
                api(s, safety.save, {})
        s.clock = lambda: NOW + 5 * safety.WEEK + 3600
        tick(s)
        assert not api(s, safety.state)["failed"]
        assert files(s, "weekly")[:-1] == before[-2:]
        assert files(s) == [manual] and manual.read_bytes() == original
        assert other.read_bytes() == b"synthetic"
        assert not replies(s)
        assert "synthetic-exception" not in str(execute(s, "SELECT * FROM outbox"))


@pytest.mark.parametrize("problem", ["symlink", "public", "regular"])
def test_dangerous_destination_is_never_used(tmp_path, monkeypatch, problem):
    with closing(instance(tmp_path, monkeypatch)) as s:
        folder = tmp_path / "gateway-backups"
        outside = tmp_path / "outside"
        outside.mkdir()
        if problem == "symlink":
            folder.symlink_to(outside, target_is_directory=True)
        elif problem == "regular":
            folder.write_bytes(b"keep")
        else:
            folder.mkdir()
            folder.chmod(0o755)
        assert accept(s, update()) and work(s)
        assert status(s) == ["failed"] and not files(s)
        assert not list(outside.iterdir())
        assert not api(s, safety.state)["manual"]
        if problem == "regular":
            assert folder.read_bytes() == b"keep"


def test_demo_even_with_spurious_binding_is_disabled(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch)) as s:
        with closing(store.Store(s.path, demo=True, clock=lambda: NOW)) as demo:
            demo.actor = s.actor
            execute(demo, "UPDATE training SET offset_sec=?", 10 * safety.WEEK)
            assert accept(demo, update(), ON)
            assert not work(demo) and not status(demo)
            assert api(demo, safety.state) == {"available": False}
            tick(demo)
            assert not files(demo) and not files(demo, "weekly")


def test_only_sealed_local_files_are_rotated(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch)) as s:
        snapshots = []
        for i in range(1, 6):
            s.clock = lambda i=i: NOW + safety.WEEK * i
            tick(s)
            snapshots.append(files(s, "weekly")[-1])
            if i == 1:
                snapshots[0].write_bytes(b"corrupted")
        assert snapshots[0].read_bytes() == b"corrupted"
        assert not snapshots[1].exists()
        assert files(s, "weekly")[1:] == snapshots[-3:]
        assert json.loads(execute(s, "SELECT last_weekly FROM safety_state")[0][0])["at"] == iso(
            s.clock()
        )


@pytest.mark.parametrize("connected", [False, True])
def test_service_auth_and_idempotent_request(tmp_path, monkeypatch, connected):
    from app import service
    from app.common import digest

    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        execute(
            s,
            "UPDATE sessions SET hash=?,csrf_hash=?,transport='tg:memory'",
            digest("synthetic-login"),
            digest("synthetic-csrf"),
        )

        def request(method="POST", csrf="synthetic-csrf"):
            return s.run(
                service.execute,
                "synthetic-login",
                "memory",
                csrf,
                method,
                "backups",
                {},
                "test_request_key_002",
            )

        assert request("GET") == {"available": False}
        with pytest.raises(Problem):
            request()
        s.operations = True
        with pytest.raises(Problem):
            request(csrf="wrong")
        assert not files(s)
        receipt = request()
        assert receipt["ok"] and request() == receipt
        assert request("GET")["manual"] == receipt["snapshot"]
        execute(s, "UPDATE grants SET staff='admin'")
        with pytest.raises(Problem):
            request()
        assert len(files(s)) == 1
        assert b"synthetic-login" not in files(s)[0].read_bytes()


@pytest.mark.parametrize("connected", [False, True])
def test_gateway_batch_and_delivery_permission(tmp_path, monkeypatch, connected):
    from app import bot_queue, bot_transport, telegram

    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        incoming = [update("/checks"), update("/backup", 2)]
        for _ in range(2):
            s.run(telegram.record_batch, BOT, incoming, {}, None, ON)
        assert status(s) == ["queued", "queued"]
        assert work(s) and work(s) and not work(s)
        assert status(s) == ["done", "done"]
        assert len(files(s)) == 1 and len(replies(s)) == 4
        if connected:
            s.run(bot_queue.notices)
            assert execute(s, "SELECT DISTINCT gate,chat FROM bot_delivery WHERE kind='notice'") == [
                ("senior", PERSON)
            ]
        execute(s, "UPDATE grants SET staff='admin'")
        for _ in range(5):
            if connected:
                assert s.run(bot_transport.claim, BOT) is None
            else:
                assert s.run(telegram.next_message) is None
        assert not replies(s)


def test_connected_checks_show_real_counters_without_counting_own_notice(tmp_path, monkeypatch):
    from app import bot_queue
    from app.bot_ops import Config, _date

    with closing(instance(tmp_path, monkeypatch, True)) as s:
        execute(
            s,
            """INSERT INTO bot_delivery(code,kind,chat,gate,body,created,status,sent)
                  VALUES('old','reply',-1,'channel','{}',1,'sent',?)""",
            NOW - 70,
        )
        execute(
            s,
            """INSERT INTO staff_channel_checks(user_id,created,actor,generation)
                  VALUES(?,?,?,1)""",
            s.actor,
            NOW,
            s.actor,
        )
        assert accept(s, update("/checks"))
        s.run(bot_queue.notices)
        assert work(s, Config(enabled=True, work_channel=True))
        message = replies(s)[-1]
        assert "Доставка — 0" in message and "Личные — 0" in message
        assert _date(NOW - 70) in message and "Публикации приостановлены" in message
        assert "Рабочий канал — при запуске доступно" in message


def test_reinitialised_database_has_own_series(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch)) as s:
        execute(s, "UPDATE safety_state SET due=1")
        key = "test_request_key_003"
        api(s, safety.save, {}, key=key)
        tick(s)
        (old,) = files(s, "weekly")
        execute(s, "UPDATE training SET generation='other-instance'")
        execute(s, "UPDATE safety_state SET last_weekly=NULL,due=1")
        api(s, safety.save, {}, key=key)
        for i in range(1, 5):
            s.clock = lambda i=i: NOW + i * safety.WEEK
            tick(s)
        assert len(files(s)) == 2
        assert len(files(s, "weekly")) == 4 and old.is_file()
