"""Synthetic SQLite only. No app, Bot, network client or real instance is started."""

import asyncio
import json
import sqlite3
import tempfile
from contextlib import closing
from types import SimpleNamespace as Obj

import pytest

from app import bot_ops as ops
from app import bot_ops_backup as backups
from app import store
from app.bot_queue import Links

NOW = 1_800_000_000
BOT = 101
PERSON = 102
ON = ops.Config(enabled=True, bot_name="synthetic_bot")


def enrol(db):
    db.execute("INSERT INTO test_owner VALUES(1,?)", (BOT,))
    db.execute("INSERT INTO test_guests VALUES(?,?,'manual')", (PERSON, NOW))
    uid = store.create_user(db, {"id": PERSON, "first_name": "Пример"}, NOW)
    db.execute(
        """UPDATE users SET profile='{"unit":[]}', source='manual',
        verified=?,step='member' WHERE id=?""",
        (NOW, uid),
    )
    db.execute("UPDATE grants SET staff='senior' WHERE user_id=?", (uid,))
    db.execute("INSERT INTO consents SELECT ?,id,version,? FROM documents", (uid, NOW))
    db.execute(
        """INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport)
           VALUES('synthetic-login',?,'example',?,'memory')""",
        (uid, NOW + 100),
    )
    return uid


def instance(tmp_path, monkeypatch, connected=False):
    monkeypatch.setattr(ops, "ROOT", tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    path = (tmp_path / "connected" if connected else tmp_path) / "telegram-test.sqlite"
    s = store.Store(path, demo=False, clock=lambda: NOW, training_inventory=True)
    s.actor = s.run(lambda c: enrol(c.db))
    if connected:
        s.links = Links(BOT, -1, -2, -3)
        execute(s, "INSERT INTO connected_instance VALUES(1,?,-1,-2,-3,?)", BOT, NOW)
    return s


@pytest.fixture
def local(tmp_path, monkeypatch):
    s = instance(tmp_path, monkeypatch)
    yield s
    s.close()


def execute(s, query, *args):
    return s.run(lambda c: [tuple(row) for row in c.all(query, *args)])


def files(s, kind="manual"):
    return sorted((s.path.parent / "gateway-backups").glob(f"{kind}-*.sqlite"))


def update(text="/backup", n=1):
    return Obj(
        update_id=n,
        message=Obj(
            message_id=n + 1000,
            text=text,
            from_user=Obj(id=PERSON, is_bot=False),
            chat=Obj(type="private", id=PERSON),
        ),
    )


def accept(s, incoming, config=ON, bot_id=BOT):
    def batch(c):
        args = bot_id, incoming.update_id
        c.sql("INSERT OR IGNORE INTO telegram_inbox VALUES(?,?,?,NULL,NULL,NULL)", *args, c.now)
        handled = ops.receive(c, incoming, bot_id, config)
        c.sql("UPDATE telegram_inbox SET done=? WHERE bot_id=? AND update_id=?", c.now, *args)
        return handled

    return s.run(batch)


def work(s, config=ON, bot_id=BOT):
    return asyncio.run(ops.run_once(s, bot_id, config))


def status(s):
    return [
        json.loads(r[0])["state"]
        for r in execute(s, "SELECT result FROM operation_results ORDER BY rowid")
    ]


def replies(s):
    return [
        r[0]
        for r in execute(
            s,
            "SELECT message FROM outbox WHERE discarded IS NULL AND event_key GLOB 'ops:*' ORDER BY id",
        )
    ]


def test_opt_in_and_command_boundary(local):
    assert local.run(lambda c: ops.receive(c, update(), BOT))
    assert not asyncio.run(ops.run_once(local, BOT))
    assert not accept(local, update("/question", 1))
    assert not accept(local, update("/backups", 2))
    assert accept(local, update("/checks", 3), ops.Config())
    assert accept(local, update("/backup@another_bot", 4))
    assert accept(local, update("/backup\nsynthetic-argument", 5))
    assert accept(local, update("/checks@synthetic_bot arg", 6))
    assert accept(local, update("/backup", 7), bot_id=BOT + 1)
    assert not work(local)
    assert not status(local) and not replies(local)
    assert not (local.path.parent / "gateway-backups").exists()


@pytest.mark.parametrize(
    "attr,value",
    [
        ("chat", Obj(type="group", id=PERSON)),
        ("chat", Obj(type="private", id=PERSON + 1)),
        ("from_user", Obj(id=PERSON, is_bot=True)),
        ("from_user", None),
        ("via_bot", Obj()),
        ("sender_chat", Obj()),
        ("forward_origin", Obj()),
        ("edit_date", NOW),
        ("business_connection_id", "synthetic"),
        ("message_id", -1),
    ],
)
def test_private_original_only(local, attr, value):
    u = update("/checks")
    setattr(u.message, attr, value)
    assert accept(local, u)
    assert not work(local)
    assert not status(local) and not replies(local)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE grants SET staff='admin'",
        "UPDATE grants SET staff='none',head=1",
        "DELETE FROM test_guests",
        "DELETE FROM consents",
        "UPDATE users SET archived=1",
        "UPDATE users SET verified=NULL,profile=NULL",
        "INSERT INTO maintenance VALUES(1,'тест',NULL)",
        "DELETE FROM test_owner",
        "INSERT INTO connected_instance VALUES(1,999,NULL,NULL,NULL,1)",
    ],
)
def test_unauthorised_role_never_queued(local, change):
    execute(local, change)
    assert accept(local, update("/checks"))
    assert accept(local, update("/backup", 2))
    assert not status(local) and not replies(local)
    assert not work(local) and not files(local)


def test_checks_are_read_only_and_redacted(local):
    root = local.path.parent / "dist-pilot"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text('<script type="module" src="/assets/app.js"></script>')
    (root / "assets" / "app.js").write_text("/* synthetic */")
    execute(local, "UPDATE report_health SET tick=?", NOW - 5)
    execute(local, "UPDATE sync_state SET error='synthetic-internal-detail',last_success=?", NOW - 100)
    execute(
        local, "INSERT INTO channel_sim(event_key,target,created,body) VALUES('sample','work',1,'{}')"
    )
    execute(
        local,
        "INSERT INTO bot_delivery(code,kind,chat,gate,body,created,status) VALUES('sample','sample',-1,'senior','{}',1,'check')",
    )
    local.run(lambda c: c.notify("pending", local.actor, "synthetic-internal-detail"))
    tables = [
        "report_health",
        "sync_state",
        "report_scores",
        "report_runs",
        "report_daily",
        "channel_sim",
        "bot_delivery",
        "mock_sheet",
        "bookings",
        "talk_delivery",
        "safety_state",
        "sessions",
    ]

    def domain():
        return {name: execute(local, f"SELECT * FROM {name}") for name in tables}

    before = domain()
    assert accept(local, update("/checks@SYNTHETIC_BOT"))
    assert work(
        local,
        ops.Config(True, mini_app=False, work_channel=True, directory="synthetic-internal-detail"),
    )
    assert domain() == before and not files(local)
    assert status(local) == ["done"]
    ack, result = replies(local)
    assert "№" in ack and "проверка пройдена" in result
    assert "локальная сборка — доступно" in result and "Mini App — недоступно" in result
    assert (
        "Рабочий канал — не проверено, нет привязки" in result
        and "Канал истории — не проверено" in result
    )
    assert "организаций — не проверено" in result and "ошибка чтения" in result
    assert (
        "Личные — 1" in result and "имитация каналов — 1" in result and "требуют проверки — 1" in result
    )
    assert ops._date(NOW - 100) in result and ops._date(NOW - 5) in result
    assert "synthetic-internal-detail" not in result and str(local.path) not in result
    assert (
        execute(local, "SELECT recipient,staff_only,route FROM outbox WHERE event_key GLOB 'ops:*'")
        == [(local.actor, 1, "profile")] * 2
    )


def test_replay_concurrency_and_restart(local):
    incoming = update("/BACKUP@Synthetic_Bot")
    assert accept(local, incoming) and accept(local, incoming)
    incoming.update_id += 1
    assert accept(local, incoming)
    assert status(local) == ["queued"] and len(replies(local)) == 1
    assert not work(local, ops.Config()) and not work(local, bot_id=BOT + 1)
    local.close()
    with closing(store.Store(local.path, demo=False, clock=lambda: NOW)) as reopened:

        async def workers():
            return await asyncio.gather(*(ops.run_once(reopened, BOT, ON) for _ in range(4)))

        assert sum(asyncio.run(workers())) == 1
        assert not work(reopened)
        assert status(reopened) == ["done"]
        assert len(replies(reopened)) == 2 and ops._date(NOW) in replies(reopened)[1]
        assert len(files(reopened)) == 1


@pytest.mark.parametrize("during", [False, True])
def test_rights_lost_before_publication(local, monkeypatch, during):
    assert accept(local, update())
    revoke = "UPDATE grants SET staff='admin'"
    if not during:
        execute(local, revoke)
    else:
        original = backups._copy

        def copy(db, path):
            original(db, path)
            execute(local, revoke)

        monkeypatch.setattr(backups, "_copy", copy)
    assert work(local)
    assert status(local) == ["cancelled"] and not files(local) and not replies(local)


@pytest.mark.parametrize("step", ["_rehearse", "_sync"])
def test_failed_backup_preserves_last_good(local, monkeypatch, step):
    assert accept(local, update()) and work(local)
    assert status(local) == ["done"]
    (previous,) = files(local)
    saved = previous.read_bytes()
    receipt = execute(local, "SELECT * FROM safety_state")

    def fail(*args):
        raise OSError("synthetic-internal-detail")

    monkeypatch.setattr(backups, step, fail)
    local.clock = lambda: NOW + 900
    assert accept(local, update(n=2)) and work(local)
    assert status(local) == ["done", "failed"]
    assert files(local) == [previous] and previous.read_bytes() == saved
    assert execute(local, "SELECT * FROM safety_state") == receipt
    assert "Не удалось" in replies(local)[-1] and ops._date(NOW) in replies(local)[-1]
    assert "synthetic-internal-detail" not in replies(local)[-1]


def test_recover_published_file_after_sql_rollback(local, monkeypatch):
    assert accept(local, update())
    publish = backups.Backup.publish

    def crash(item):
        publish(item)
        raise sqlite3.OperationalError("synthetic-interruption")

    with monkeypatch.context() as m:
        m.setattr(backups.Backup, "publish", crash)
        assert not work(local)
    assert status(local) == ["queued"]
    (saved,) = files(local)
    assert work(local) and status(local) == ["done"]
    assert files(local) == [saved] and len(replies(local)) == 2


def test_blocked_and_preview_cannot_bypass_access(local):
    execute(
        local,
        "INSERT INTO restrictions(user_id,scope,reason,actor,created) VALUES(?,'account','Пример',?,?)",
        local.actor,
        local.actor,
        NOW,
    )
    assert accept(local, update())
    execute(local, "UPDATE restrictions SET ended=?", NOW)

    def preview(c):
        c.signed_in(local.actor)
        c.preview_user = c.me
        c.sql("INSERT INTO telegram_inbox VALUES(?,?,?,NULL,NULL,NULL)", BOT, 2, NOW)
        return ops.receive(c, update(n=2), BOT, ON)

    assert local.run(preview)
    assert not status(local) and not work(local)


def test_checks_suppressed_if_rights_change_during_read(local, monkeypatch):
    assert accept(local, update("/checks"))

    def revoke(c, config):
        execute(local, "UPDATE users SET archived=?", NOW)
        return "must-not-be-published"

    monkeypatch.setattr(ops, "_checks", revoke)
    assert work(local) and status(local) == ["cancelled"]
    assert not replies(local)
    assert "must-not-be-published" not in str(execute(local, "SELECT * FROM outbox"))


def test_pending_and_rollback_are_not_consumed(local):
    def interrupted(c):
        c.sql("INSERT INTO telegram_inbox VALUES(?,?,?,NULL,NULL,NULL)", BOT, 1, NOW)
        assert ops.receive(c, update(), BOT, ON)
        raise RuntimeError

    with pytest.raises(RuntimeError):
        local.run(interrupted)
    assert not work(local) and not status(local) and not replies(local)
    assert accept(local, update())
    execute(local, "UPDATE telegram_inbox SET done=NULL")
    assert not work(local)
    execute(local, "UPDATE telegram_inbox SET done=?", NOW)
    assert work(local) and len(files(local)) == 1


def test_replacement_after_rehearsal_is_not_published(local, monkeypatch):
    assert accept(local, update())
    prepare = backups.prepare

    def changed(*args):
        result = prepare(*args)
        result.staged.write_bytes(b"synthetic-damage")
        return result

    monkeypatch.setattr(backups, "prepare", changed)
    assert work(local) and status(local) == ["failed"]
    assert not files(local)
    assert "Не удалось" in replies(local)[-1]


def test_newer_mini_app_receipt_wins_during_wal_read(local, monkeypatch):
    from app import bot_ops_safety

    assert accept(local, update())
    prepare = backups.prepare

    def overlap(*args):
        result = prepare(*args)
        local.clock = lambda: NOW + 60

        def manual(c):
            c.signed_in(local.actor)
            bot_ops_safety.save(c, {}, enabled=True)

        local.run(manual)
        return result

    monkeypatch.setattr(
        backups,
        "prepare",
        lambda *args, **kwargs: prepare(*args, **kwargs) if kwargs else overlap(*args),
    )
    assert work(local) and status(local) == ["done"]
    assert len(files(local)) == 2 and ops._date(NOW + 60) in replies(local)[-1]
