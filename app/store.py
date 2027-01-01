from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from .common import ROOT, Problem, fixture, iso, packed

APP_ID = 0x4F424635  # OBF5


def connect(path: Path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA secure_delete=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def setup(path: Path, demo: bool, now: int, *, training_inventory=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db:
        app_id = db.execute("PRAGMA application_id").fetchone()[0]
        if app_id != APP_ID and (
            app_id or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        ):
            raise RuntimeError("Нужна новая база или база «Основы».")
        if (
            demo
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='connected_instance'"
            ).fetchone()
            and db.execute("SELECT 1 FROM connected_instance").fetchone()
        ):
            raise RuntimeError("Подключённую базу нельзя открыть в учебном режиме.")
        db.execute("PRAGMA journal_mode=WAL")
        migrations = sorted((ROOT / "app" / "migrations").glob("[0-9]*.sql"))
        current = db.execute("PRAGMA user_version").fetchone()[0]
        if current > len(migrations):
            raise RuntimeError("Версия базы новее приложения.")
        for i, path_sql in enumerate(migrations, 1):
            if i <= current:
                continue
            if int(path_sql.name.split("_")[0]) != i:
                raise RuntimeError("Нарушена последовательность миграций.")
            sql = path_sql.read_text(encoding="utf-8")
            if i == 5 and not (demo or training_inventory):
                # The original migration also contains the local sample data. Its schema and
                # categories are shared. Do not copy fictional assets to a clean installation.
                sql, marker, _ = sql.partition("-- Названия для проверки поиска.")
                if not marker:
                    raise RuntimeError("Не удалось отделить учебный реестр.")
            db.executescript("BEGIN IMMEDIATE;\n" + sql)
            if i == 1:
                db.execute(f"PRAGMA application_id={APP_ID}")
                seed(db, now, demo)
            db.execute(f"PRAGMA user_version={i}")
            db.commit()
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Связи базы нарушены.")


def seed(db, now, demo):
    cfg = fixture("settings")
    db.execute("INSERT INTO settings VALUES (1,1,?)", (packed(cfg),))
    for doc in fixture("rules"):
        db.execute(
            "INSERT INTO documents VALUES (?,1,?,?,?,1,NULL,?)",
            (doc["id"], doc["title"], doc["summary"], doc["body"], now),
        )
    sheet = fixture("organization") if demo else {"rows": [], "available": False, "complete": False}
    db.execute("INSERT INTO mock_sheet VALUES(1,?)", (packed(sheet),))
    db.execute(
        "INSERT INTO sync_state VALUES(1,?, ?, ?, NULL, ?, 0)",
        (now if demo else None, now + 1800, packed(sheet["rows"]) if demo else None, now + 86400),
    )
    if not demo:
        return
    actors = fixture("actors")
    for alias in ("senior", "second", "admin", "tech", "head", "member", "manual"):
        a = actors[alias]
        uid = create_user(db, a, now)
        if alias == "manual":
            data = {"first": "Марта", "last": "Озёрная", "org": ["ССК"], "level": "СО/ССФ"}
            origin, key, snapshot = "manual", None, None
        else:
            row = next(row for row in sheet["rows"] if row[1] == a["id"])
            fields = ("last", "first", "middle", "org", "unit", "level", "faculty", "squad")
            data = dict(zip(fields, [*row[3:], *[""] * (11 - len(row))], strict=True))
            data = {k: v for k, v in data.items() if v}
            origin, key, snapshot = "sheet", row[0], packed({**data, "username": row[2]})
        db.execute(
            """UPDATE users SET profile=?, source=?, sheet_key=?, sheet_snapshot=?,
                   profile_version=1,verified=?,step='member' WHERE id=?""",
            (packed(data), origin, key, snapshot, now, uid),
        )
        staff = (
            "senior"
            if alias in ("senior", "second")
            else "admin"
            if alias in ("admin", "tech")
            else "none"
        )
        db.execute(
            "UPDATE grants SET staff=?,head=?,media_tech=?,reason=? WHERE user_id=?",
            (staff, alias == "head", alias == "tech", "Стартовый тестовый состав", uid),
        )
        db.execute("INSERT INTO consents SELECT ?,id,version,? FROM documents", (uid, now))


def create_user(db, actor, now):
    from .people_delete import next_user_id

    uid = db.execute(
        "INSERT INTO users(id,telegram_id,username,first_name,photo,created,last_seen) VALUES(?,?,?,?,?,?,?)",
        (
            next_user_id(db),
            actor["id"],
            actor.get("username") or "",
            actor["first_name"],
            actor.get("photo_url") or "",
            now,
            now,
        ),
    ).lastrowid
    db.execute("INSERT INTO grants(user_id,since,reason) VALUES(?,?,?)", (uid, now, "Первый вход"))
    return uid


class Store:
    """Serialized commits, plus bounded readers with independent WAL snapshots."""

    def __init__(
        self, path: Path, *, demo: bool, clock: Callable = time.time, training_inventory=False
    ):
        self.path = path
        self.clock = clock
        self.demo = demo
        # Instance-local, immutable transport options. Never inferred from the presence
        # of credentials on disk, a request body, or a simulated account.
        self.links = None
        self.operations = False
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="foundation")
        self.readers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pilot-read")
        setup(self.path, demo, int(clock()), training_inventory=training_inventory)

    def run(self, func, *params):
        with closing(connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            ctx = Context(db, int(self.clock()), self.demo)
            ctx.links = self.links
            ctx.operations = self.operations
            try:
                result = func(ctx, *params)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            return result

    async def call(self, func, *params):
        return await asyncio.get_running_loop().run_in_executor(self.writer, self.run, func, *params)

    def _snapshot(self, func, *params):
        with closing(connect(self.path)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            ctx = Context(db, int(self.clock()), self.demo)
            ctx.links = self.links
            ctx.operations = self.operations
            return func(ctx, *params)

    async def snapshot(self, func, *params):
        return await asyncio.get_running_loop().run_in_executor(
            self.readers, self._snapshot, func, *params
        )

    def close(self):
        self.readers.shutdown(wait=True, cancel_futures=True)
        self.writer.shutdown(wait=True, cancel_futures=True)


class Context:
    def __init__(self, db, now, demo):
        self.db = db
        self.wall = now
        self.demo = demo
        self.training = self.one("SELECT * FROM training") if demo else None
        self.now = now + (self.training["offset_sec"] if self.training else 0)
        s = self.one("SELECT * FROM settings")
        self.cfg = json.loads(s["data"])
        self.settings_version = s["version"]
        self.uid = None
        self.me = None
        self.preview_user = None
        self.links = None
        self.operations = False

    @property
    def work_channel(self):
        from .channel_routes import resolve

        if not self.links:
            return None
        if not hasattr(self, "_work_channel"):
            self._work_channel = resolve(self.db, self.links)
        return self._work_channel

    def sql(self, sql, *params):
        return self.db.execute(sql, params)

    def one(self, sql, *params):
        return self.sql(sql, *params).fetchone()

    def all(self, sql, *params):
        return self.sql(sql, *params).fetchall()

    def user(self, uid):
        if self.preview_user is not None and uid == self.preview_user["id"]:
            return self.preview_user
        return self.one(
            """SELECT u.*,g.staff,g.head,g.media_tech,g.actor,g.since,g.reason
           FROM users u JOIN grants g ON u.id=g.user_id WHERE u.id=?""",
            uid,
        )

    def signed_in(self, uid):
        self.uid = uid
        self.me = self.user(uid)
        if not self.me:
            raise Problem(401, "SESSION", "Открой Оборудыш заново.")

    def changed(self):
        self.sql("UPDATE revision SET value=value+1")

    def revision(self):
        return self.one("SELECT value FROM revision")[0]

    def audit(self, subject, event, detail=None):
        self.changed()
        return self.sql(
            "INSERT INTO audit(at,actor,subject,event,detail) VALUES(?,?,?,?,?)",
            self.now,
            self.uid,
            subject,
            event,
            packed(detail or {}),
        ).lastrowid

    def notify(self, key, recipient, message, route="profile", *, staff=False):
        self.sql(
            """INSERT OR IGNORE INTO outbox(event_key,recipient,staff_only,message,route,created)
                    VALUES(?,?,?,?,?,?)""",
            key,
            recipient,
            2 if staff == "admin" else int(staff),
            message,
            route,
            self.now,
        )

    def seniors(self, key, message, route="queue", sync=False):
        recipients = self.cfg["sync"]["recipients"] if sync else []
        from .access import rights

        seniors = [
            r[0]
            for r in self.all("SELECT user_id FROM grants WHERE staff='senior'")
            if rights(self, self.user(r[0]))["senior"]
        ]
        for uid in [sid for sid in seniors if sid in recipients] or seniors:
            self.notify(key, uid, message, route, staff=True)

    def history(self, subject):
        return [
            {
                "at": iso(r["at"]),
                "actor": r["name"] or "Система",
                "event": r["event"],
                "detail": json.loads(r["detail"]),
            }
            for r in self.all(
                """SELECT a.*,json_extract(u.profile,'$.last') AS name FROM audit a
                  LEFT JOIN users u ON a.actor=u.id WHERE a.subject=? ORDER BY a.id DESC LIMIT 60""",
                subject,
            )
        ]
