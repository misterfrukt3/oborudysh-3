"""Mini App and scheduler hooks, opt-in and limited to the caller's private gateway."""

from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from tools import gateway_recovery as gateway

from . import access
from . import bot_ops_backup as backups
from .common import KEY_PATTERN, Problem, hidden, iso, only, packed, timestamp
from .store import Context

WEEK = 7 * 86400


def _source(c, enabled):
    if enabled is not True:
        return None
    access.allow(c, "senior")
    source = backups.binding(c)
    if (
        source
        and c.one(
            """SELECT 1 FROM users u JOIN test_guests g ON u.telegram_id=g.telegram_id
           WHERE u.id=?""",
            c.uid,
        )
        and access.rights(c, c.user(c.uid))["senior"]
    ):
        return source
    return None


def state(c, *, enabled=False):
    if not _source(c, enabled):
        return {"available": False}
    row = c.one("SELECT * FROM safety_state")
    return {
        "available": True,
        "due": iso(row["due"]),
        "failed": iso(row["failed"]),
        "manual": json.loads(row["last_manual"] or "null"),
        "weekly": json.loads(row["last_weekly"] or "null"),
    }


def _snapshot(c, source, kind, nonce):
    # The caller holds BEGIN IMMEDIATE. Use an independent reader for the last
    # committed state so SQLite never tries to back up its own write transaction.
    path, bot_id = source
    gateway._check_path(path)
    folder = backups.directory(path)
    with TemporaryDirectory(dir=folder, prefix=".ops-") as scratch:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            read = Context(db, c.wall, False)
            read.links = c.links
            if backups.binding(read) != source or backups.series(c.db) != backups.series(db):
                raise ValueError
            job = {"nonce": nonce, "bot": bot_id}
            result = backups.prepare(read, job, Path(scratch), kind=kind)
        result.publish()
        if kind == "weekly":
            backups.rotate(folder, backups.series(c.db), result.target)
        return result.record


def save(c, b, *, enabled=False, key=None):
    if not (source := _source(c, enabled)):
        hidden()
    only(b)
    if key is not None and (not isinstance(key, str) or not KEY_PATTERN.fullmatch(key)):
        raise Problem(422, "KEY", "Для действия нужен уникальный ключ.")
    nonce = backups.identity(c.db, "manual", c.uid, key) if key else secrets.token_hex(16)
    try:
        record = _snapshot(c, source, "manual", nonce)
    except Exception:
        raise Problem(
            503, "SNAPSHOT", "Не удалось проверить новую копию. Предыдущие копии сохранены."
        ) from None
    c.sql("UPDATE safety_state SET last_manual=?", packed(record))
    c.audit(None, "Резервная копия проверена", record)
    return {"snapshot": record}


def tick(c, *, enabled=False):
    if enabled is not True or c.demo:
        return
    row = c.one("SELECT due,last_weekly FROM safety_state")
    if not row or c.wall < row["due"] or not (source := backups.binding(c)):
        return
    try:
        # Keep the same identity across retries until the last success advances.
        nonce = backups.identity(c.db, "weekly", row["last_weekly"])
        record = _snapshot(c, source, "weekly", nonce)
        due = timestamp(record["at"]) + WEEK
    except Exception:
        c.sql("UPDATE safety_state SET failed=?,due=?", c.wall, c.wall + 3600)
        c.seniors(
            f"weekly-backup:{c.wall // 86400}",
            "Не удалось проверить недельную копию. Следующая попытка через час.",
            "admin",
        )
        c.changed()
        return
    c.sql("UPDATE safety_state SET last_weekly=?,due=?,failed=NULL", packed(record), due)
    c.audit(None, "Недельная копия проверена", record)
