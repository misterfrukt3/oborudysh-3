"""Verified snapshots for named local pilots. No API accepts a path or returns a database."""

import json
import shutil
import tempfile
from pathlib import Path

from tools import backup

from . import access
from .common import Problem, hidden, iso, only, packed, timestamp

WEEK = 7 * 86400


def source(c):
    if not c.demo or c.one("SELECT 1 FROM test_owner"):
        return None
    raw = c.one("PRAGMA database_list")["file"]
    path = Path(raw)
    if (
        path.parent != backup.VAR.resolve()
        or path.suffix != ".sqlite"
        or path.stem in ("foundation", "telegram-test")
    ):
        return None
    return path.stem


def before_start(path):
    """Prepare an exact recovery point and rehearse all pending changes on a separate copy."""
    if path.parent.resolve() != backup.VAR.resolve() or not path.exists():
        return None
    if path != backup.local_file(path.stem) or path.stat().st_size == 0:
        raise ValueError("Нужен корректный именованный экземпляр пилота.")
    with backup._read(path) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == len(backup.migrations()):
            return None
        if not version or version > len(backup.migrations()):
            raise ValueError("База несовместима с выпуском.")
    saved = backup._save(path.stem, kind="before")
    backup.verify(saved["name"])
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        stage = Path(temp) / "rehearsal.sqlite"
        shutil.copyfile(backup.local_file(saved["name"], backup=True), stage)
        backup._validate(stage, saved)
        backup._migrate(stage, saved["report"])
    return saved["name"]


def ready(path, previous):
    if previous:
        backup.inspect_instance(path.stem, against=previous)


def public(record):
    return {
        "at": record["created"],
        "size": record["size"],
        "version": record["report"]["version"],
        "bookings": record["report"]["tables"].get("bookings", {}).get("rows", 0),
    }


def state(c):
    access.allow(c, "senior")
    if not source(c):
        return {"available": False}
    r = c.one("SELECT * FROM safety_state")
    return {
        "available": True,
        "due": iso(r["due"]),
        "failed": iso(r["failed"]),
        "manual": json.loads(r["last_manual"] or "null"),
        "weekly": json.loads(r["last_weekly"] or "null"),
    }


def save(c, b):
    access.allow(c, "senior")
    only(b)
    instance = source(c)
    if not instance:
        hidden()
    try:
        # Use a separate read connection to the last committed version. The writer is still held
        # by this operation. A retry in the API sees the same receipt, not a second file.
        record = backup._save(instance)
        verified = public(backup.verify(record["name"]))
    except backup.ERRORS as e:
        raise Problem(
            503, "SNAPSHOT", "Не удалось проверить новую копию. Предыдущие копии сохранены."
        ) from e
    c.sql("UPDATE safety_state SET last_manual=?", packed(verified))
    c.audit(None, "Резервная копия проверена", verified)
    return {"snapshot": verified}


def tick(c):
    row = c.one("SELECT due FROM safety_state")
    if not row or c.wall < row[0] or not (instance := source(c)):
        return
    try:
        record, created = backup.weekly(instance)
        data = public(record)
        due = timestamp(record["created"]) + WEEK
        c.sql("UPDATE safety_state SET last_weekly=?,due=?,failed=NULL", packed(data), due)
        if created:
            c.audit(None, "Недельная копия проверена", data)
        else:
            c.changed()
    except backup.ERRORS:
        # Never roll back domain events because the backup medium is unavailable.
        c.sql("UPDATE safety_state SET failed=?,due=?", c.wall, c.wall + 3600)
        c.seniors(
            f"weekly-backup:{c.wall // 86400}",
            "Не удалось проверить недельную копию. Следующая попытка через час.",
            "admin",
        )
        c.changed()
