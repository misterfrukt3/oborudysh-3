"""Local-only command, retention, integrity and publication boundaries."""

import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from app import store
from tools import backup


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    path = tmp_path / "pilot.sqlite"
    store.setup(path, demo=True, now=1_800_000_000)
    return path


def test_pilot_cli_default_unique_names_and_explicit_restore(pilot, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tools.backup", *args])
        old = os.umask(0o077)
        try:
            backup.main()
        finally:
            os.umask(old)
        return capsys.readouterr().out

    monkeypatch.setattr(backup, "_now", lambda: datetime(2026, 1, 1, tzinfo=UTC))
    assert "Проверка пройдена" in run("check")
    first = run("save").split()[1]
    second = run("save", "pilot").split()[1]
    before = run("save", "--before-migration").split()[1]
    assert first.startswith("pilot-m-") and second != first
    assert before.startswith("pilot-p-") and before in run("status")
    assert "SHA-256" in run("verify", first)
    assert "candidate.sqlite" in run("restore", before, "candidate", "--migrate")
    assert "Сверка пройдена" in run("compare", before, "candidate")
    assert "Семь суток" not in run("weekly")
    assert "Семь суток" in run("weekly")
    for p in (pilot.parent / "backups").iterdir():
        assert p.stat().st_mode & 0o777 == 0o600
        assert p.stat().st_nlink == 1
    assert (pilot.parent / "candidate.sqlite").stat().st_mode & 0o777 == 0o600
    for cmd in (("restore", first, "pilot"), ("save", "foundation"), ("verify", "../foo")):
        with pytest.raises(SystemExit) as exc:
            run(*cmd)
        assert exc.value.code == 2


def test_weekly_retention_independent_of_manual_before_and_other_instances(pilot, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(backup, "_now", lambda: now)
    manual = backup._save("pilot")
    before = backup._save("pilot", kind="before")
    backup.copy(manual["name"], "other", restore=True)
    other, _ = backup.weekly("other")
    weekly, created = backup.weekly()
    assert created
    now -= timedelta(seconds=1)
    with pytest.raises(ValueError, match="часы"):
        backup.weekly()
    now += timedelta(days=7)
    assert backup.weekly() == (weekly, False)
    now += timedelta(seconds=1)
    names = [weekly["name"]]
    for _ in range(3):
        item, created = backup.weekly()
        assert created
        names.append(item["name"])
        now += timedelta(days=7)
    folder = pilot.parent / "backups"
    assert not list(folder.glob(names[0] + ".*"))
    assert [r["name"] for r in backup._history("pilot", "weekly")] == names[:0:-1]
    for kept in (manual, before, other):
        assert backup.verify(kept["name"]) == kept
    assert len(list(folder.iterdir())) == 12


@pytest.mark.parametrize("operation", ["manual", "weekly"])
def test_failed_publication_preserves_previous_and_last_success(pilot, monkeypatch, operation):
    now = datetime(2026, 2, 1, tzinfo=UTC)
    monkeypatch.setattr(backup, "_now", lambda: now)
    save = backup.weekly if operation == "weekly" else lambda: (backup._save("pilot"), True)
    for _ in range(3):
        previous, _ = save()
        now += timedelta(days=7)
    folder = pilot.parent / "backups"
    files = set(folder.iterdir())
    link = os.link

    def fail(src, dest):
        if dest.suffix == ".sqlite":
            raise OSError("Имитируем нехватку места при публикации")
        link(src, dest)

    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(OSError):
        save()
    assert set(folder.iterdir()) == files
    assert next(backup._history("pilot", operation)) == previous


@pytest.mark.parametrize("change", ["db", "missing", "manifest", "truncate", "wal", "shm", "journal"])
def test_restore_fails_closed_even_if_changed_sqlite_remains_valid(pilot, change):
    path = backup.copy("pilot", "snapshot")
    manifest = path.with_suffix(".json")
    if change == "db":
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE users SET first_name='Изменено' WHERE id=1")
            db.commit()
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    elif change == "missing":
        manifest.unlink()
    elif change == "manifest":
        record = json.loads(manifest.read_text())
        record["report"]["tables"]["users"]["rows"] += 1
        manifest.write_text(json.dumps(record))
    elif change == "truncate":
        path.write_bytes(path.read_bytes()[:500])
    else:
        path.with_name(path.name + "-" + change).touch()
    with pytest.raises(ValueError):
        backup.verify("snapshot")
    with pytest.raises(ValueError):
        backup.copy("snapshot", "recovered", restore=True)
    assert not list(pilot.parent.glob("recovered*"))


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_no_overwrite_even_with_only_an_orphan_journal(pilot, suffix):
    backup.copy("pilot", "snapshot")
    target = pilot.parent / ("candidate.sqlite" + suffix)
    target.write_bytes(b"untouched")
    with pytest.raises(ValueError, match="уже есть"):
        backup.copy("snapshot", "candidate", restore=True)
    assert target.read_bytes() == b"untouched"
    assert list(pilot.parent.glob("candidate*")) == [target]


def test_restore_never_takes_over_the_pilot_name(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    store.setup(tmp_path / "study.sqlite", demo=True, now=1)
    backup.copy("study", "snapshot")
    with pytest.raises(ValueError, match="отдельным"):
        backup.copy("snapshot", "pilot", restore=True)
    assert not (tmp_path / "pilot.sqlite").exists()


def test_refuse_links_and_unsafe_names_before_publication(pilot, monkeypatch):
    root = pilot.parent
    for name in ("telegram-test", "foundation", "../pilot", "", "a" * 49, "старый", "."):
        with pytest.raises(ValueError):
            backup.copy(name, "snapshot")
    with pytest.raises(ValueError):
        backup.copy("pilot", "b" * 81)
    (root / "alias.sqlite").hardlink_to(pilot)
    with pytest.raises(ValueError, match="ссылкой"):
        backup.copy("alias", "snapshot")
    (root / "alias.sqlite").unlink()
    (root / "backups").symlink_to(root)
    with pytest.raises(ValueError, match="ссылкой"):
        backup.copy("pilot", "snapshot")
    (root / "backups").unlink()
    path = backup.copy("pilot", "snapshot")
    side = root / "candidate.sqlite-wal"
    side.symlink_to(root / "absent")
    with pytest.raises(ValueError, match="ссылкой"):
        backup.copy("snapshot", "candidate", restore=True)
    manifest = path.with_suffix(".json")
    actual = manifest.rename(root / "record.json")
    manifest.symlink_to(actual)
    with pytest.raises(ValueError, match="ссылкой"):
        backup.verify("snapshot")
    (root / "alias").symlink_to(root)
    monkeypatch.setattr(backup, "VAR", root / "alias")
    with pytest.raises(ValueError, match="ссылкой"):
        backup.copy("pilot", "new")


def test_racing_destination_is_not_replaced(pilot, monkeypatch):
    snapshot = backup.copy("pilot", "snapshot")
    link = os.link

    def race(src, dest):
        dest.write_bytes(b"other")
        link(src, dest)

    monkeypatch.setattr(os, "link", race)
    with pytest.raises(FileExistsError):
        backup.copy("snapshot", "candidate", restore=True)
    assert (pilot.parent / "candidate.sqlite").read_bytes() == b"other"
    assert backup.verify("snapshot")["sha256"] == backup._hash(snapshot)


@pytest.mark.parametrize(
    "change",
    [
        "PRAGMA user_version=0",
        "PRAGMA user_version=9999",
        "DROP INDEX session_time",
        "CREATE TRIGGER surprise AFTER DELETE ON sessions BEGIN SELECT 1; END",
        "INSERT INTO test_guests VALUES (71,1,'match')",
        "INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport) VALUES ('sample',1,'sample',10,'tg:cookie')",
        "INSERT INTO desk_watch(user_id,created) VALUES(999,1)",
        "DELETE FROM settings",
        "UPDATE settings SET data='{'",
        "UPDATE settings SET data='[]'",
        "DELETE FROM work_config",
        "DELETE FROM talk_config",
        "DELETE FROM report_health",
        "DELETE FROM safety_state",
    ],
)
def test_refuse_unknown_incomplete_or_private_source(pilot, change):
    with closing(sqlite3.connect(pilot)) as db:
        db.execute(change)
        db.commit()
    with pytest.raises(ValueError):
        backup.copy("pilot", "snapshot")
    assert not list((pilot.parent / "backups").iterdir())


def test_fake_profiles_are_required_even_without_private_markers(pilot):
    store.setup(pilot.parent / "empty.sqlite", demo=False, now=1)
    with pytest.raises(ValueError, match="вымышленными"):
        backup.copy("empty", "snapshot")


def test_interrupted_copy_does_not_create_new_files(pilot):
    def cancel(*_):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        backup.copy("pilot", "snapshot", progress=cancel)
    assert not list((pilot.parent / "backups").iterdir())
    assert backup.inspect_instance()["tables"]["users"]["rows"] == 7


def test_publication_sync_failure_keeps_verified_snapshots(pilot, monkeypatch):
    folder = pilot.parent / "backups"
    previous = backup._save("pilot")
    files = set(folder.iterdir())

    def fail(_):
        raise OSError("Имитируем отказ записи каталога")

    monkeypatch.setattr(backup, "_sync_directory", fail)
    with pytest.raises(OSError):
        backup._save("pilot")
    assert set(folder.iterdir()) == files
    assert backup.verify(previous["name"]) == previous
    with pytest.raises(OSError):
        backup.copy(previous["name"], "candidate", restore=True)
    assert not list(pilot.parent.glob("candidate*"))


def test_recheck_published_file_and_refuse_changed_manifest(pilot, monkeypatch):
    folder = pilot.parent / "backups"
    original_sync = backup._sync_directory

    def change_file(path):
        original_sync(path)
        if path == folder:
            manifest = folder / "test.json"
            record = json.loads(manifest.read_text())
            record["source"] = "other"
            manifest.write_text(json.dumps(record))

    monkeypatch.setattr(backup, "_sync_directory", change_file)
    with pytest.raises(ValueError, match="опись"):
        backup.copy("pilot", "test")
    assert not list(folder.iterdir())
