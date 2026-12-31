"""Repeatable WAL drill. Run with pytest -s for local timings, with no speed assertions."""

import hashlib
import random
import sqlite3
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from test_recovery_migrations import release

from app import store
from tools import backup

NOW = 1_800_000_000


def synthetic_png(seed):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    rng = random.Random(seed)
    pixels = b"".join(b"\0" + rng.randbytes(320 * 3) for _ in range(240))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 320, 240, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def populate(db, *, scores=True):
    db.execute("BEGIN IMMEDIATE")
    db.executemany(
        """INSERT INTO bookings(id,user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
           VALUES(?,6,'626',?,?,?,?,'Учебная бронь','Пример','closed',?)""",
        ((n, n * 100, n * 100 + 60, n * 100 - 1, n * 100 + 60, n * 100 + 60) for n in range(1, 1001)),
    )
    if scores:
        db.execute("""INSERT INTO report_scores(id,uid,label,at,booking,kind,amount,rate,reason)
                    SELECT 'sample-'||id,3,'Тест',closed_at,id,'626',50,50,'Приём' FROM bookings""")
    for n in range(1, 9):
        picture = synthetic_png(n)
        db.execute(
            "INSERT INTO work_events VALUES(?,1,'studio',3,?,json_object('photos',json_array(?)))",
            (n, n * 100 + 60, n),
        )
        db.execute(
            """INSERT INTO work_photos(id,booking_id,owner,purpose,added,fingerprint,picture,attached)
               VALUES(?,?,3,'studio',?,?,?,1)""",
            (n, n, n * 100 + 59, hashlib.sha256(picture).hexdigest(), picture),
        )
    db.execute(
        "INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport) VALUES('session-example',6,'csrf-example',?,'local:cookie')",
        (NOW,),
    )
    db.commit()


def new_booking(path):
    started = time.perf_counter()
    with closing(store.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org)
                    VALUES(6,'628',200000,200100,199900,199900,'Параллельная','Тест')""")
        db.execute("INSERT INTO operation_results VALUES(6,'during','test','member','{}',199900)")
        db.execute("UPDATE revision SET value=value+1")
        db.commit()
    return time.perf_counter() - started


def test_commit_between_backup_steps_is_not_partially_replayed(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    path = tmp_path / "pilot.sqlite"
    store.setup(path, demo=True, now=NOW)
    with closing(store.connect(path)) as active, ThreadPoolExecutor(max_workers=1) as writer:
        assert active.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        active.execute("PRAGMA wal_autocheckpoint=0")
        populate(active)
        active.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        active.execute("INSERT INTO operation_results VALUES(6,'before','test','member','{}',1)")
        assert (tmp_path / "pilot.sqlite-wal").stat().st_size > 32
        # The last receipt is committed in WAL and absent from the main file at this point.
        with closing(sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)) as main_only:
            assert not main_only.execute("SELECT 1 FROM operation_results").fetchone()
        steps, commits = [], []

        def write_mid_copy(status, remaining, total):
            steps.append((status, remaining, total))
            if 0 < remaining < total and not commits:
                commits.append(writer.submit(new_booking, path).result(timeout=8))
                assert active.execute("SELECT count(*) FROM bookings").fetchone()[0] == 1001

        start = time.perf_counter()
        snapshot = backup.copy("pilot", "drill", progress=write_mid_copy)
        saved = time.perf_counter()
        assert len(commits) == 1 and steps[-1][1] == 0
        record = backup.verify("drill")
        verified = time.perf_counter()
        assert record["report"]["photos"]["attached"] == 8
        assert record["report"]["score_milli"] == 50_000
        assert record["report"]["tables"]["report_exports"]["rows"] == 2000
        restored = backup.copy("drill", "recovered", restore=True)
        recovered = time.perf_counter()
        assert backup.inspect_instance("recovered", against="drill") == record["report"]
        compared = time.perf_counter()
        with closing(store.connect(restored)) as db:
            assert db.execute("SELECT count(*) FROM bookings").fetchone()[0] == 1000
            assert not db.execute("SELECT 1 FROM sessions").fetchone()
            assert [r[0] for r in db.execute("SELECT key FROM operation_results")] == ["before"]
            assert db.execute("SELECT value FROM revision").fetchone()[0] == 1
        assert active.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        assert active.execute("SELECT count(*) FROM operation_results").fetchone()[0] == 2
        assert active.execute("SELECT value FROM revision").fetchone()[0] == 2
        with pytest.raises(ValueError, match="bookings.*operation_results.*revision"):
            backup.inspect_instance("pilot", against="drill")
        # Save all later operations for reconciliation before considering a rollback.
        backup.copy("pilot", "after")
        assert backup.verify("after")["report"]["tables"]["bookings"]["rows"] == 1001
        assert backup.verify("drill") == record
        print(
            f"drill schema={record['report']['version']} bytes={snapshot.stat().st_size} "
            f"png={record['report']['photos']['bytes']} pages={steps[0][2]} steps={len(steps)} "
            f"save_ms={(saved - start) * 1000:.2f} verify_ms={(verified - saved) * 1000:.2f} "
            f"restore_ms={(recovered - verified) * 1000:.2f} compare_ms={(compared - recovered) * 1000:.2f} "
            f"writer_ms={commits[0] * 1000:.2f}"
        )


def test_upgrade_drill_with_photo_history_and_backfill(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    path = tmp_path / "pilot.sqlite"
    release(tmp_path / "previous", 8)
    with monkeypatch.context() as prior:
        prior.setattr(store, "ROOT", tmp_path / "previous")
        store.setup(path, demo=True, now=NOW)
        with closing(store.connect(path)) as db:
            populate(db, scores=False)
        old = backup._save("pilot", kind="before")
    start = time.perf_counter()
    backup.copy(old["name"], "candidate", restore=True, migrate=True)
    migrated = time.perf_counter()
    new = backup.inspect_instance("candidate", against=old["name"])
    assert old["report"]["photos"] == new["photos"] and new["photos"]["attached"] == 8
    assert new["tables"]["report_exports"]["rows"] == new["tables"]["bookings"]["rows"] == 1000
    assert new["tables"]["report_scores"]["rows"] == 0
    assert backup.inspect_instance("pilot", against=old["name"])["version"] == 8
    print(
        f"upgrade 8->{new['version']} bytes={old['size']} "
        f"restore_and_migrate_ms={(migrated - start) * 1000:.2f}"
    )
