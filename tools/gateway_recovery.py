"""Checked, local-only upgrade of the separate private stand database before startup.

The stand owns the process lock. SQLite's exclusive lock also protects against a
second writer. No command line accepts arbitrary database names or backup paths.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from app import store
from tools import recovery

ARCHIVE_ID = 0x4F424253  # OBBS. Never accepted by Store.setup or a live stand.


class UpgradeError(Exception):
    """Only this non-sensitive error is shown by the stand launcher."""


def _check_path(path: Path):
    # Reject symlinks before opening SQLite, including WAL or journal substitutions.
    if path.name != "telegram-test.sqlite" or path.parent.resolve() != path.parent.absolute():
        raise ValueError
    for suffix in ("", "-wal", "-shm", "-journal"):
        file = Path(str(path) + suffix)
        if file.is_symlink() or file.exists() and (not file.is_file() or file.stat().st_nlink != 1):
            raise ValueError
        if suffix and file.exists() and not path.exists():
            raise ValueError


def _schema(db, scripts, *, archive=False):
    allowed = (store.APP_ID, ARCHIVE_ID) if archive else (store.APP_ID,)
    if db.execute("PRAGMA application_id").fetchone()[0] not in allowed:
        raise ValueError
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 2 <= version <= len(scripts):
        raise ValueError
    schema = recovery._schema(db)
    if schema != recovery._expected(scripts[:version]):
        raise ValueError
    # An unactivated stand may be completely empty. Demo instances are never eligible.
    owner = db.execute("SELECT bot_id FROM test_owner").fetchone()
    if not owner and (
        db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        or db.execute("SELECT 1 FROM test_guests LIMIT 1").fetchone()
    ):
        raise ValueError
    if (
        owner
        and db.execute("SELECT 1 FROM telegram_inbox WHERE bot_id!=? LIMIT 1", (owner[0],)).fetchone()
    ):
        raise ValueError
    return version, [name for kind, name, _, _ in schema if kind == "table" and name != "sessions"]


def _report(db, scripts, *, sealed):
    version, tables = _schema(db, scripts, archive=sealed)
    recovery.check_numbers(db, version)
    recovery.check_contents(db, version)
    if sealed and db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
        raise ValueError
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError
    return {
        "version": version,
        "tables": {t: recovery._fingerprint(db, t) for t in tables},
        "sequences": dict(db.execute("SELECT name,seq FROM sqlite_sequence")) if version >= 4 else {},
        # The private gateway always runs on wall time, even after training was added.
        "photos": recovery._photos(db, version, offset=0),
    }


def _seal(path, *, drop_sessions=False):
    with closing(sqlite3.connect(path)) as db:
        if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise ValueError
        if drop_sessions:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM sessions")
            db.commit()
            db.execute("VACUUM")
            db.execute(f"PRAGMA application_id={ARCHIVE_ID}")
            if db.execute("PRAGMA application_id").fetchone()[0] != ARCHIVE_ID:
                raise ValueError
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
        raise ValueError
    path.chmod(0o600)
    with path.open("rb") as fp:
        os.fsync(fp.fileno())


def check_mode(db, version, connected):
    owner = db.execute("SELECT bot_id FROM test_owner").fetchone()
    marker = db.execute("SELECT bot_id FROM connected_instance").fetchone() if version >= 23 else None
    if connected:
        if version < 23 or (marker and marker != owner) or (owner and not marker):
            raise ValueError
        if not marker and any(
            db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
            for t in (
                "users",
                "bookings",
                "test_guests",
                "models",
                "units",
                "telegram_inbox",
                "bot_delivery",
                "report_parts",
                "talk_threads",
                "report_exports",
            )
        ):
            raise ValueError
    elif marker:
        raise ValueError
    return owner[0] if owner else None


def bound_bot(path: Path, *, connected=False, optional=False):
    """Read the identity of a running test bot without ignoring uncheckpointed WAL data."""
    path = path.absolute()
    _check_path(path)
    if optional and not path.exists():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        version, _ = _schema(db, recovery.migrations())
        owner = check_mode(db, version, connected)
        if not owner and not optional:
            raise ValueError
        return owner


@contextmanager
def ownership(path: Path, bot_id: int, *, connected: bool):
    """Reserve this identity until binding commits. No getUpdates before the check."""
    path = path.absolute()
    if type(bot_id) is not int or not 0 < bot_id < 2**52:
        raise ValueError
    base = path.parent.parent if connected else path.parent
    if base.resolve() != base or (path.parent.name == "connected") != connected:
        raise ValueError
    _check_path(path)
    other = (base if connected else base / "connected") / "telegram-test.sqlite"
    with os.fdopen(
        os.open(base / f".binding-{bot_id}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b"
    ) as lock:
        st = os.fstat(lock.fileno())
        if st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o077:
            raise ValueError
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if bound_bot(other, connected=not connected, optional=True) == bot_id:
            raise ValueError
        if bound_bot(path, connected=connected, optional=True) not in (None, bot_id):
            raise ValueError
        yield


def _readonly(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True))


def _publish(source, directory, version):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    target = directory / f"before-v{version}-{stamp}-{secrets.token_hex(4)}-{digest}.sqlite"
    os.link(source, target)
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return target


def _upgrade(path, *, connected=False):
    _check_path(path)
    if not path.exists():
        return None
    scripts = recovery.migrations()
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2, isolation_level=None)
    ) as live:
        version, _ = _schema(live, scripts)
        check_mode(live, version, connected)
        if version == len(scripts):
            live.execute("BEGIN")
            _report(live, scripts, sealed=False)
            live.execute("ROLLBACK")
            return None
        # Keep SQLite's exclusive lock through the final transactional backup.
        live.execute("PRAGMA locking_mode=EXCLUSIVE")
        live.execute("BEGIN EXCLUSIVE")
        live.execute("COMMIT")
        before = _report(live, scripts, sealed=False)
        directory = path.parent / "gateway-backups"
        if directory.is_symlink():
            raise ValueError
        directory.mkdir(mode=0o700, exist_ok=True)
        if not directory.is_dir() or directory.stat().st_uid != os.getuid():
            raise ValueError
        directory.chmod(0o700)
        with TemporaryDirectory(dir=directory, prefix=".stage-") as tmp:
            snapshot = Path(tmp) / "original.sqlite"
            with closing(sqlite3.connect(snapshot)) as dst:
                live.backup(dst)
            _seal(snapshot, drop_sessions=True)
            with _readonly(snapshot) as checked:
                if _report(checked, scripts, sealed=True) != before:
                    raise ValueError
            backup = _publish(snapshot, directory, version)
            candidate = Path(tmp) / "candidate.sqlite"
            with _readonly(backup) as src, closing(sqlite3.connect(candidate)) as dest:
                before = recovery.expected_upgrade(src, before, len(scripts))
                src.backup(dest)
                dest.execute(f"PRAGMA application_id={store.APP_ID}")
            store.setup(candidate, demo=False, now=int(time.time()), training_inventory=not connected)
            _seal(candidate)
            with _readonly(candidate) as tested:
                after = _report(tested, scripts, sealed=True)
                if after["version"] != len(scripts):
                    raise ValueError
                if before["version"] < 3:
                    after["tables"]["telegram_inbox"] = recovery._fingerprint(
                        tested, "telegram_inbox", columns="bot_id,update_id,received,done"
                    )
                recovery.compare(before, after, tested)
                # Atomic SQLite backup, including a source originally in WAL mode.
                # No live DDL or renames of a database with unresolved sidecar files.
                tested.backup(live)
        return backup


def prepare(path: Path, *, connected=False):
    try:
        return _upgrade(path.absolute(), connected=connected)
    except (OSError, sqlite3.Error, ValueError, RuntimeError, TypeError) as exc:
        raise UpgradeError(
            "Не удалось проверить тестовую базу или подготовить её обновление. Запуск остановлен."
        ) from exc
