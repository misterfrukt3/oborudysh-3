"""Rehearse release changes on synthetic old databases, never on a running instance."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import store, work_media
from tools import backup, recovery

NOW = 1_800_000_000
IMAGE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQ0KgAAAD8ALFfBm0vAAAAAElFTkSuQmCC"
)


def release(folder: Path, version: int):
    dest = folder / "app" / "migrations"
    dest.mkdir(parents=True)
    for name, sql in recovery.migrations()[:version]:
        (dest / name).write_text(sql, encoding="utf-8")
    return dest


def old_pilot(tmp_path, monkeypatch, version):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    old = tmp_path / "previous"
    release(old, version)
    path = tmp_path / "pilot.sqlite"
    with monkeypatch.context() as prior:
        prior.setattr(store, "ROOT", old)
        store.setup(path, demo=True, now=NOW)
    with closing(store.connect(path)) as db:
        db.execute("""INSERT INTO outbox(event_key,recipient,staff_only,message,route,created)
                    VALUES('test',1,1,'Учебное уведомление','profile',1)""")
        db.execute("""INSERT INTO operation_results VALUES(1,'sample','check','member','{}',1)""")
        if version >= 4:
            db.execute("""INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
                        VALUES(6,'626',1,12,1,13,'Тест','Пример','closed',13)""")
            db.execute("""INSERT INTO kits(id,user_id,name,items,published)
                        VALUES(9,6,'Личный','{"1":1}',0)""")
        if version >= 6:
            picture = work_media.png(IMAGE)
            db.execute("""INSERT INTO work_events VALUES(1,1,'studio',3,13,'{"photos":[1]}')""")
            db.execute(
                """INSERT INTO work_photos(booking_id,owner,purpose,added,fingerprint,picture,attached)
                   VALUES(1,3,'studio',12,?,?,1)""",
                (hashlib.sha256(picture).hexdigest(), picture),
            )
        if version >= 9:
            db.execute("""INSERT INTO report_scores(id,uid,label,at,booking,kind,amount,rate,reason)
                        VALUES('sample',3,'Тест',14,1,'626',50,50,'Тест')""")
    return path


@pytest.mark.parametrize("version", range(1, len(recovery.migrations()) + 1))
def test_rehearse_every_known_version_and_exact_rollback(version, tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, version)
    record = backup._save("pilot", kind="before")
    name = record["name"]
    assert record["report"]["version"] == version
    upgraded = backup.copy(name, "upgraded", restore=True, migrate=True)
    report = backup.inspect_instance("upgraded", against=name)
    assert report["version"] == len(recovery.migrations())
    assert report["tables"]["operation_results"]["rows"] == report["tables"]["outbox"]["rows"] == 1
    assert report["tables"]["kits"]["rows"] == 3 + int(version >= 4)
    assert report["photos"]["attached"] == int(version >= 6)
    assert report["score_milli"] == (50 if version >= 9 else 0)
    with closing(store.connect(upgraded)) as db:
        assert db.execute("SELECT count(*) FROM report_exports WHERE kind='final'").fetchone()[
            0
        ] == int(version >= 4)
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
    # Restoring with the matching previous release must not silently run the newer migrations.
    with monkeypatch.context() as prior:
        prior.setattr(store, "ROOT", tmp_path / "previous")
        exact = backup.copy(name, "rollback", restore=True)
        assert backup.inspect_instance("rollback", against=name) == record["report"]
        assert backup._hash(exact) == record["sha256"]
        assert backup.inspect_instance("pilot") == record["report"]
    assert path.is_file() and backup.verify(name) == record


def test_conflict_with_seed_data_leaves_source_and_pre_update_snapshot(tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, 4)
    with closing(store.connect(path)) as db:
        db.execute("UPDATE kits SET id=1 WHERE id=9")
    backup.copy("pilot", "before")
    with pytest.raises(sqlite3.IntegrityError):
        backup.copy("before", "candidate", restore=True, migrate=True)
    assert not list(tmp_path.glob("candidate*"))
    assert backup.inspect_instance("pilot", against="before")["version"] == 4
    backup.copy("before", "rollback", restore=True)
    assert backup.inspect_instance("rollback", against="before")["version"] == 4


@pytest.mark.parametrize("failure", ["gap", "edited", "error", "silent"])
def test_failed_late_migration_or_incompatible_release_cannot_publish(tmp_path, monkeypatch, failure):
    old_pilot(tmp_path, monkeypatch, 8)
    backup.copy("pilot", "before")
    version = len(recovery.migrations())
    build = tmp_path / "next-release"
    scripts = release(build, version)
    if failure == "edited":
        sql = scripts / "008_tasks.sql"
        sql.write_text(sql.read_text() + "\n-- Изменён старый файл\n")
    else:
        n = version + (2 if failure == "gap" else 1)
        sql = "SELECT 1 FROM missing_table" if failure == "error" else "UPDATE units SET place='Тест'"
        (scripts / f"{n:03}_test.sql").write_text(sql + ";")
    with monkeypatch.context() as patch:
        patch.setattr(store, "ROOT", build)
        reason = {
            "gap": "последовательность",
            "edited": "описью",
            "error": "missing_table",
            "silent": "units",
        }[failure]
        with pytest.raises((ValueError, sqlite3.Error), match=reason):
            backup.copy("before", "candidate", restore=True, migrate=True)
    assert not list(tmp_path.glob("candidate*"))
    assert backup.inspect_instance("pilot", against="before")["version"] == 8
    assert backup.verify("before")["report"]["version"] == 8


@pytest.mark.parametrize(
    ("sql", "table"),
    [
        ("UPDATE users SET first_name='Заменено' WHERE id=1", "users"),
        ("UPDATE bookings SET title='Изменено' WHERE id=1", "bookings"),
        ("UPDATE units SET state='repair' WHERE id=1", "units"),
        ("UPDATE report_scores SET uid=4 WHERE uid=3", "report_scores"),
        ("UPDATE operation_results SET result='[]'", "operation_results"),
        ("UPDATE kits SET name='Заменён' WHERE id=9", "kits"),
    ],
)
def test_equal_counts_and_totals_do_not_mask_lost_data(tmp_path, monkeypatch, sql, table):
    path = old_pilot(tmp_path, monkeypatch, 9)
    backup.copy("pilot", "before")
    with closing(store.connect(path)) as db:
        assert db.execute(sql).rowcount == 1
    with pytest.raises(ValueError, match=table):
        backup.inspect_instance("pilot", against="before")


def test_missing_migration_backfill_cannot_pass_reconciliation(tmp_path, monkeypatch):
    old_pilot(tmp_path, monkeypatch, 8)
    backup.copy("pilot", "before")
    target = backup.copy("before", "candidate", restore=True, migrate=True)
    with closing(store.connect(target)) as db:
        assert db.execute("DELETE FROM report_exports WHERE kind='final'").rowcount == 1
    with pytest.raises(ValueError, match="очереди отчётов"):
        backup.inspect_instance("candidate", against="before")
