"""Automatic stand upgrade, entirely under pytest tmp_path. No running tunnel or Bot API."""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_gateway import NOW, USER, FakeBot

from app import stand, store, telegram
from tools import gateway_recovery as recovery
from tools.recovery import migrations


def connect(path):
    return closing(sqlite3.connect(path))


def build(tmp_path, version=3, *, demo=False):
    path = tmp_path / "telegram-test.sqlite"
    with closing(store.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for idx, (_, sql) in enumerate(migrations()[:version], 1):
            db.executescript("BEGIN IMMEDIATE;\n" + sql)
            if idx == 1:
                db.execute(f"PRAGMA application_id={store.APP_ID}")
                store.seed(db, NOW, demo)
            db.execute(f"PRAGMA user_version={idx}")
            db.commit()
        if demo:
            return path
        c = store.Context(db, NOW, False)
        bot = FakeBot()
        # Construct historical rows without invoking a newer activation handler.
        c.sql("INSERT INTO test_owner VALUES(1,?)", bot.id)
        reviewer = store.create_user(db, telegram.auth.ACTORS["senior"], NOW)
        c.sql("UPDATE grants SET staff='senior' WHERE user_id=?", reviewer)
        telegram.admit(c, USER, "manual")
        uid = store.create_user(db, USER, NOW)
        c.sql(
            "INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport) VALUES('transient',?,'temporary',?,'tg:fake')",
            uid,
            NOW + 3600,
        )
        c.notify("queue", uid, "Сообщение из теста")
        c.sql("UPDATE outbox SET attempts=2,next_attempt=?", NOW + 30)
        telegram.start_update(c, bot.id, 39)
        if version >= 3:
            c.sql("INSERT INTO telegram_cursor VALUES(?,?,?)", bot.id, 40, NOW)
            c.sql(
                "INSERT INTO telegram_welcome(bot_id,update_id,telegram_id) VALUES(?,?,?)",
                bot.id,
                39,
                USER["id"],
            )
        if version >= 10:
            telegram.enqueue_menu(c)
    return path


def snapshots(path):
    return sorted((path.parent / "gateway-backups").glob("*.sqlite"))


def verify(path, version, *, sessions, initial):
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (version,)
        expected = recovery.ARCHIVE_ID if path.name.startswith("before-") else store.APP_ID
        assert db.execute("PRAGMA application_id").fetchone() == (expected,)
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM users").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (sessions,)
        assert db.execute("SELECT scenario FROM test_guests").fetchone() == ("manual",)
        assert db.execute("SELECT attempts,next_attempt,delivered FROM outbox").fetchone() == (
            2,
            NOW + 30,
            None,
        )
        assert db.execute("SELECT update_id FROM telegram_inbox").fetchone() == (39,)
        if initial >= 3:
            assert db.execute("SELECT update_id FROM telegram_welcome").fetchone() == (39,)
            assert db.execute("SELECT next_offset FROM telegram_cursor").fetchone() == (40,)
        if initial >= 10:
            assert db.execute("SELECT count(*) FROM telegram_menu").fetchone() == (1,)


@pytest.mark.parametrize("version", [2, 3, 4, 9, 10, 11, 12])
def test_preupgrade_snapshot_retains_guests_and_queued_work_without_sessions(tmp_path, version):
    path = build(tmp_path, version)
    backup = recovery.prepare(path)
    assert backup and snapshots(path) == [backup]
    assert backup.stat().st_mode & 0o777 == 0o600
    assert backup.parent.stat().st_mode & 0o777 == 0o700
    assert backup.name.startswith(f"before-v{version}-")
    verify(backup, version, sessions=0, initial=version)
    verify(path, len(migrations()), sessions=0, initial=version)
    with connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM models").fetchone()[0] > 0
        assert db.execute("SELECT COUNT(*) FROM units").fetchone()[0] > 0
    assert recovery.prepare(path) is None
    assert snapshots(path) == [backup]


def test_empty_and_current_instances_do_not_generate_unneeded_snapshots(tmp_path):
    path = tmp_path / "telegram-test.sqlite"
    assert recovery.prepare(path) is None and not path.exists()
    build(tmp_path, len(migrations()))
    assert recovery.prepare(path) is None and not snapshots(path)
    verify(path, len(migrations()), sessions=1, initial=len(migrations()))


def test_preupgrade_captures_transaction_committed_only_in_wal(tmp_path):
    original = build(tmp_path)
    root = tmp_path / "restart"
    root.mkdir()
    path = root / original.name
    with connect(original) as source:
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("UPDATE outbox SET attempts=7")
        source.commit()
        for suffix in ("", "-wal"):
            shutil.copyfile(Path(str(original) + suffix), Path(str(path) + suffix))
    backup = recovery.prepare(path)
    for check in [backup, path]:
        with connect(check) as db:
            assert db.execute("SELECT attempts FROM outbox").fetchone() == (7,)


@pytest.mark.parametrize("fault", ["unavailable", "partial", "data", "newer"])
def test_failed_upgrade_preserves_source_and_never_opens_stand(tmp_path, monkeypatch, fault):
    path = build(tmp_path)
    original = store.setup

    def simulate(stage, demo, now, *, training_inventory=False):
        assert stage != path and not demo and snapshots(path) and training_inventory
        if fault == "partial":
            with connect(stage) as db:
                db.execute("DELETE FROM outbox")
                db.commit()
            raise sqlite3.DatabaseError("interrupted update")
        original(stage, demo, now, training_inventory=training_inventory)
        with connect(stage) as db:
            db.execute("UPDATE outbox SET attempts=100")
            db.commit()

    if fault == "unavailable":
        monkeypatch.setattr(recovery, "_publish", Mock(side_effect=OSError("no space")))
    elif fault == "newer":
        with connect(path) as db:
            db.execute("PRAGMA user_version=900")
    else:
        monkeypatch.setattr(store, "setup", simulate)
    with pytest.raises(recovery.UpgradeError):
        recovery.prepare(path)
    verify(path, 900 if fault == "newer" else 3, sessions=1, initial=3)
    if fault in ("unavailable", "newer"):
        assert not snapshots(path)
    else:
        assert len(snapshots(path)) == 1
        verify(snapshots(path)[0], 3, sessions=0, initial=3)


@pytest.mark.parametrize(
    "other", ["foreign", "demo", "empty-name", "linked", "linked-dir", "changed-schema"]
)
def test_refuse_non_stand_paths_and_incompatible_schema(tmp_path, other):
    path = tmp_path / "telegram-test.sqlite"
    if other == "foreign":
        with connect(path) as db:
            db.execute("CREATE TABLE unrelated(n INTEGER)")
    else:
        build(tmp_path, demo=other == "demo")
        if other == "empty-name":
            path = path.rename(tmp_path / "other.sqlite")
        elif other == "linked":
            real = path.rename(tmp_path / "source.sqlite")
            path.symlink_to(real)
        elif other == "linked-dir":
            (tmp_path / "gateway-backups").symlink_to(tmp_path, target_is_directory=True)
        elif other == "changed-schema":
            with connect(path) as db:
                db.execute("ALTER TABLE users ADD COLUMN unrelated INTEGER")
    with pytest.raises(recovery.UpgradeError):
        recovery.prepare(path)
    assert not list(tmp_path.rglob("before-*.sqlite"))


def test_stand_checks_private_storage_before_listener(tmp_path, monkeypatch):
    # Replace the process lock, launcher and OS state. Never start the test service.
    work = tmp_path / "stand"
    work.mkdir()
    state = work / "var"
    state.mkdir()
    path = build(state)
    monkeypatch.chdir(work)
    monkeypatch.setattr(stand, "ROOT", work)
    monkeypatch.setattr(stand.os, "umask", lambda *_: None)
    monkeypatch.setattr(stand, "Stand", Mock(side_effect=AssertionError("stand must not start")))
    monkeypatch.setattr(stand, "prepare", Mock(side_effect=recovery.UpgradeError("ошибка теста")))
    with pytest.raises(SystemExit) as exc:
        stand.main()
    assert exc.value.code == 73
    stand.prepare.assert_called_once_with(path)
    stand.Stand.assert_not_called()


def test_simulated_private_transfer_media_and_scores_are_preserved_exactly(tmp_path):
    import hashlib

    from test_work import image

    from app.work_media import png

    path = build(tmp_path, 10)
    pixel = png(image())
    with connect(path) as db:
        user, staff = [r[0] for r in db.execute("SELECT id FROM users ORDER BY id DESC")]
        db.execute(
            """INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,
                     title,org,curator,issue_at,version) VALUES(1,?,'equipment',?,?,?,'issued',?,?,
                     'Проверка','СО',?,?,2)""",
            (user, NOW - 20, NOW + 3600, '{"3":1}', NOW - 90, NOW, staff, NOW),
        )
        db.execute("INSERT INTO work_events VALUES(1,2,'issue',?,?,?)", (staff, NOW, '{"photos":[1]}'))
        db.execute(
            """INSERT INTO holdings(booking_id,unit_id,issued,issuer) VALUES(1,6,?,?)""", (NOW, staff)
        )
        db.execute(
            """INSERT INTO work_photos(id,booking_id,owner,purpose,added,fingerprint,picture,attached)
                 VALUES(1,1,?,'issue',?,?,?,2)""",
            (staff, NOW, hashlib.sha256(pixel).hexdigest(), pixel),
        )
        db.execute(
            """INSERT INTO report_scores(id,uid,label,at,kind,amount,rate,reason)
                         VALUES('demo',?,'Учебные баллы',?,'correction',1200,1200,'Тест')""",
            (staff, NOW),
        )
        db.commit()
    backup = recovery.prepare(path)
    for artifact in (path, backup):
        with connect(artifact) as db:
            assert db.execute("SELECT count(*) FROM holdings WHERE received IS NULL").fetchone() == (1,)
            assert db.execute("SELECT issue_at,status FROM bookings").fetchone() == (NOW, "issued")
            assert db.execute("SELECT picture FROM work_photos").fetchone() == (pixel,)
            assert db.execute("SELECT sum(amount) FROM report_scores").fetchone() == (1200,)
            assert db.execute(
                "SELECT count(*) FROM report_exports WHERE state='waiting'"
            ).fetchone() == (1,)


def test_second_writer_stops_update_and_keeps_unfinished_write(tmp_path):
    path = build(tmp_path)
    with connect(path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE outbox SET attempts=4")
        with pytest.raises(recovery.UpgradeError):
            recovery.prepare(path)
        assert not snapshots(path)
        writer.commit()
    with connect(path) as db:
        assert db.execute("SELECT attempts FROM outbox").fetchone() == (4,)
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
