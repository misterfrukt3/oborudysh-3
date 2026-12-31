"""Local private-gateway backups. A verified file is published only by the authorised writer."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import stat
import time
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tools import gateway_recovery as gateway
from tools import recovery

from .common import iso, packed


def binding(c):
    if c.demo or c.preview_user is not None:
        return None
    path = Path(c.one("PRAGMA database_list")["file"])
    if path.name != "telegram-test.sqlite":
        return None
    owner = c.one("SELECT bot_id FROM test_owner")
    linked = c.one("SELECT bot_id FROM connected_instance")
    if not owner or owner[0] <= 0 or (linked and linked[0] != owner[0]):
        return None
    if (path.parent.name == "connected" or c.links is not None) and not linked:
        return None
    if c.links is not None and c.links.bot_id != owner[0]:
        return None
    return path, owner[0]


def series(db):
    # A new database for the same bot must never inherit the old file series.
    row = db.execute("SELECT bot_id,generation FROM test_owner CROSS JOIN training").fetchone()
    if not row:
        raise ValueError
    return tuple(row)


def identity(db, kind, *params):
    return hashlib.sha256(packed([kind, *series(db), *params]).encode()).hexdigest()[:32]


def directory(path: Path):
    folder = path.parent / "gateway-backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    _private(folder, directory=True)
    return folder


def _checked(st, *, directory=False, links=1):
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError
    if directory:
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink != links:
        raise ValueError
    return st


def _private(path, *, directory=False):
    return _checked(path.lstat(), directory=directory)


def report(db, scripts, *, sealed):
    factory = db.row_factory
    try:
        db.row_factory = None
        return gateway._report(db, scripts, sealed=sealed)
    finally:
        db.row_factory = factory


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def _directory_fd(folder, *, parent=None):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        _checked(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


def _sync(folder):
    with _directory_fd(folder) as fd:
        os.fsync(fd)


def _signature(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _stamp(path):
    return _signature(_private(path))


def _sidecars(path):
    return any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-journal", "-shm"))


@dataclass(frozen=True)
class _InterruptedLink:
    """A previous worker linked its verified file but did not remove the staging name."""

    folder: str
    directory_id: tuple

    def finish(self, target, stamp):
        # The writer has re-authorised this job. Pin both private directories and
        # recheck the very inode whose bytes passed the digest and restore checks.
        with _directory_fd(target.parent) as root, _directory_fd(self.folder, parent=root) as stage:
            directory = os.fstat(stage)
            if (directory.st_dev, directory.st_ino) != self.directory_id:
                raise ValueError
            os.fsync(root)
            if _sidecars(target) or _sidecars(target.parent / self.folder / "manual.sqlite"):
                raise ValueError
            for fd, name in ((root, target.name), (stage, "manual.sqlite")):
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if _signature(_checked(st, links=2)) != stamp:
                    raise ValueError
            os.unlink("manual.sqlite", dir_fd=stage)
            os.fsync(stage)
            # Unlink changes ctime. The surviving name must still identify the checked file.
            if _stamp(target)[:4] != stamp[:4]:
                raise ValueError
            # Earlier releases could leave another file in the staging directory.
            # Only remove the exact directory if it is now empty.
            with suppress(OSError):
                current = os.stat(self.folder, dir_fd=root, follow_symlinks=False)
                if os.path.samestat(current, directory):
                    os.rmdir(self.folder, dir_fd=root)


def _published(target):
    st = target.lstat()
    if st.st_nlink != 2:
        return _signature(_checked(st)), None
    _checked(st, links=2)
    # Only the exact second link left by this publisher is recoverable. Do
    # not follow a directory symlink, traverse arbitrary trees or delete by glob.
    for folder in target.parent.iterdir():
        if not re.fullmatch(r"\.ops-[a-zA-Z0-9_-]+", folder.name):
            continue
        try:
            parent = _private(folder, directory=True)
            alias = folder / "manual.sqlite"
            candidate = alias.lstat()
        except (FileNotFoundError, ValueError):
            continue
        if os.path.samestat(candidate, st):
            if _sidecars(alias) or _signature(_checked(candidate, links=2)) != _signature(st):
                raise ValueError
            return _signature(st), _InterruptedLink(folder.name, (parent.st_dev, parent.st_ino))
    raise ValueError


@dataclass(frozen=True)
class Backup:
    staged: Path | None
    target: Path
    stamp: tuple
    record: dict
    interrupted: _InterruptedLink | None = None

    def publish(self):
        _private(self.target.parent, directory=True)
        if self.interrupted is not None:
            self.interrupted.finish(self.target, self.stamp)
            return
        if _stamp(self.staged or self.target) != self.stamp:
            raise ValueError
        if self.staged is None:
            return  # The worker died between link and commit. This file was verified again.
        os.link(self.staged, self.target)
        try:
            # Persist the new name before releasing the temporary one.
            _sync(self.target.parent)
            self.staged.unlink()
        except OSError:
            if os.path.samestat(self.target.lstat(), self.staged.lstat()):
                self.target.unlink()
            raise


def _rehearse(source, scratch, digest, scripts):
    restored = scratch / "restore.sqlite"
    shutil.copyfile(source, restored)
    restored.chmod(0o600)
    if _digest(restored) != digest:
        raise ValueError
    with gateway._readonly(restored) as db:
        return report(db, scripts, sealed=True)


def _copy(db, path):
    deadline = time.monotonic() + 120

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError

    with closing(sqlite3.connect(path)) as dest:
        db.backup(dest, pages=128, progress=progress)
    gateway._seal(path, drop_sessions=True)


def prepare(c, job, scratch: Path, *, kind="manual"):
    """The source is a pinned WAL read transaction, including the durable job receipt."""
    scripts = recovery.migrations()
    if kind not in ("manual", "weekly"):
        raise ValueError
    nonce = job["nonce"]
    if series(c.db)[0] != job["bot"]:
        raise ValueError
    if not re.fullmatch("[0-9a-f]{32}", nonce):
        raise ValueError
    matches = list(scratch.parent.glob(f"{kind}-*-{nonce}-*.sqlite"))
    interrupted = None
    if matches:
        # A previous attempt can have published the file but missed its DB commit.
        (target,) = matches
        match = re.fullmatch(
            rf"{kind}-(\d{{8}}T\d{{6}}Z)-{nonce}-([a-f0-9]{{64}})\.sqlite", target.name
        )
        if not match or _sidecars(target):
            raise ValueError
        stamp, interrupted = _published(target)
        created = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        verified = _rehearse(target, scratch, match[2], scripts)
        with gateway._readonly(scratch / "restore.sqlite") as db:
            if series(db) != series(c.db):
                raise ValueError
            if kind == "weekly":
                prev = db.execute("SELECT last_weekly FROM safety_state").fetchone()[0]
                if identity(db, "weekly", prev) != nonce:
                    raise ValueError
            if (
                "key" in job
                and not db.execute(
                    """SELECT 1 FROM operation_results WHERE user_id=? AND key=?
                AND fingerprint=? AND gate='senior'""",
                    (job["user"], job["key"], nonce),
                ).fetchone()
            ):
                raise ValueError
        source = target
        staged = None
        if interrupted is None:
            _sync(target.parent)
    else:
        expected = report(c.db, scripts, sealed=False)
        if expected["version"] != len(scripts):
            raise ValueError
        source = staged = scratch / "manual.sqlite"
        _copy(c.db, source)
        stamp = _stamp(source)
        digest = _digest(source)
        with gateway._readonly(source) as checked:
            if report(checked, scripts, sealed=True) != expected:
                raise ValueError
        verified = _rehearse(source, scratch, digest, scripts)
        if verified != expected:
            raise ValueError
        created = datetime.fromtimestamp(c.wall, UTC)
        target = scratch.parent / f"{kind}-{created:%Y%m%dT%H%M%SZ}-{nonce}-{digest}.sqlite"
    (scratch / "restore.sqlite").unlink()
    return Backup(
        staged,
        target,
        stamp,
        {
            "at": iso(int(created.timestamp())),
            "version": verified["version"],
            "size": source.stat().st_size,
            "bookings": verified["tables"]["bookings"]["rows"],
        },
        interrupted,
    )


def rotate(folder: Path, db_series, latest: Path):
    """Count only verified weekly files of this owner, never follow links or touch other series."""
    _private(folder, directory=True)
    scripts = recovery.migrations()
    valid = 0
    for path in sorted(folder.glob("weekly-*.sqlite"), reverse=True):
        match = re.fullmatch(r"weekly-(\d{8}T\d{6}Z)-[a-f0-9]{32}-([a-f0-9]{64})\.sqlite", path.name)
        if not match or path > latest:
            continue
        try:
            _private(path)
            if _sidecars(path):
                continue
            if _digest(path) != match[2]:
                continue
            with gateway._readonly(path) as db:
                report(db, scripts, sealed=True)
                if series(db) != db_series:
                    continue
                prev = db.execute("SELECT last_weekly FROM safety_state").fetchone()[0]
                if identity(db, "weekly", prev) != path.name.split("-")[2]:
                    continue
        except (sqlite3.Error, OSError, TypeError, ValueError):
            continue
        valid += 1
        if valid > 3:
            path.unlink()
    if valid > 3:
        _sync(folder)
