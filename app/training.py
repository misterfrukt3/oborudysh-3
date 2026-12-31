"""Local training clock. Authentication, real backup schedules and Telegram always use wall time."""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from tools import backup

from . import access, jobs, reports_config, safety, store
from .booking_core import booking_label
from .common import Problem, bad, conflict, fixture, hidden, iso, only, require_version
from .schedule import DAY, midnight


def gate(parts, b):
    return "senior"


def ensure_demo(c):
    if not c.demo or c.one("SELECT 1 FROM test_owner UNION ALL SELECT 1 FROM test_guests"):
        hidden()
    access.allow(c, "senior")


def run_times(c):
    values = [("hour", "На час вперёд", c.now + 3600), ("tomorrow", "На следующий день", c.now + DAY)]
    for scope, label in (("channel", "Общая сводка"), ("personal", "Личная сводка")):
        data = reports_config.options(c, scope, c.uid if scope == "personal" else None)["data"]
        for key, title in (("morning", "утро"), ("evening", "вечер")):
            if data[key]:
                at = midnight(c.now) + reports_config.clock(data[key + "Time"])
                if at <= c.now:
                    at += DAY
                values.append((scope + "-" + key, label + " · " + title, at))
    for row in c.all(
        """SELECT id,kind,ref_no,starts,ends,issue_at,status FROM bookings
       WHERE closed_at IS NULL AND status IN ('approved','issued','problem') AND ends+60>?
       ORDER BY starts,id""",
        c.now,
    ):
        gear = row["kind"] == "equipment"
        title = booking_label(row)
        start = "Выдача" if gear else "Открытие"
        for key, label, t in (
            ("start", start, row["starts"]),
            ("return", "Возврат", row["ends"]),
            ("late", "Просрочка", row["ends"] + 60),
        ):
            if t <= c.now or (key == "start" and row["issue_at"]):
                continue
            values.append((key + "-" + str(row["id"]), title + " · " + label, t))
    return {key: (label, t) for key, label, t in values}


def read(c, parts):
    ensure_demo(c)
    if parts:
        hidden()
    row = c.one("SELECT * FROM training")
    return {
        "now": iso(c.now),
        "wall": iso(c.wall),
        "version": row["version"],
        "offset": row["offset_sec"],
        "resettable": bool(safety.source(c)),
        "times": [{"key": k, "label": name, "at": iso(t)} for k, (name, t) in run_times(c).items()],
        "events": [
            {"kind": r["mode"], "status": r["state"], "at": iso(r["due"])}
            for r in c.all(
                "SELECT mode,state,due FROM report_runs WHERE uid IS NULL OR uid=? ORDER BY created DESC,rowid DESC LIMIT 8",
                c.uid,
            )
        ],
    }


def reset(c):
    """Replace only a verified demo scenario, after a durable copy, inside one SQLite transaction."""
    instance = safety.source(c)
    expected = {a["id"] for a in fixture("actors").values()}
    if not instance or not {r[0] for r in c.all("SELECT telegram_id FROM users")} <= expected:
        hidden()
    schema = c.one("PRAGMA user_version")[0]
    if schema != len(backup.migrations()):
        conflict("Версия приложения изменилась. Перезапусти стенд перед восстановлением.")
    if not hasattr(c.db, "setconfig"):
        conflict("Эта сборка SQLite не поддерживает восстановление учебной базы.")
    # The independent recovery validator also rejects foreign databases or Telegram sessions.
    try:
        snapshot = backup._save(instance)
        backup.verify(snapshot["name"])
    except backup.ERRORS as e:
        raise Problem(503, "SNAPSHOT", "Копия не проверена. Учебные данные не изменены.") from e
    with tempfile.TemporaryDirectory(dir=backup.VAR) as folder:
        fresh = Path(folder) / "fresh.sqlite"
        store.setup(fresh, demo=True, now=c.wall)
        with closing(sqlite3.connect(fresh)) as template:
            if template.execute("PRAGMA user_version").fetchone()[0] != schema:
                conflict("Версия приложения изменилась. Перезапусти стенд перед восстановлением.")
            tables = [
                t[0]
                for t in template.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY rowid"
                )
                if not t[0].startswith("sqlite_")
            ]
            c.sql("PRAGMA defer_foreign_keys=ON")
            # The template already contains the effects of the initial triggers.
            c.db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
            try:
                for table in reversed(tables):
                    c.sql(f'DELETE FROM "{table}"')
                c.sql("DELETE FROM sqlite_sequence")
                for table in tables:
                    # table_info excludes computed columns such as grants.media_tech.
                    columns = ",".join(
                        f'"{r[1]}"' for r in template.execute(f'PRAGMA table_info("{table}")')
                    )
                    data = template.execute(f'SELECT {columns} FROM "{table}"')
                    params = ",".join("?" for _ in data.description)
                    c.db.executemany(f'INSERT INTO "{table}" VALUES({params})', data)
                c.sql("DELETE FROM sqlite_sequence")
                c.db.executemany(
                    "INSERT INTO sqlite_sequence VALUES(?,?)",
                    template.execute("SELECT * FROM sqlite_sequence"),
                )
            finally:
                c.db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, True)
            if c.one("PRAGMA foreign_key_check"):
                conflict("Связи не прошли проверку. Учебные данные сохранены.")
    return {"fresh": True}


def command(c, method, parts, b):
    ensure_demo(c)
    if method != "POST":
        hidden()
    row = c.one("SELECT * FROM training")
    require_version(b, row["version"])
    if parts == ["reset"]:
        only(b, "version", "confirm")
        if b.get("confirm") is not True:
            bad()
        return reset(c)
    if parts != ["advance"]:
        hidden()
    only(b, "version", "target")
    k = b.get("target")
    times = run_times(c)
    if not isinstance(k, str) or k not in times:
        conflict("Момент недоступен. Проверь актуальное расписание.")
    label, t = times[k]
    if t - c.wall > 366 * DAY:
        conflict("Достигнут предел учебных часов. Начни новый учебный сценарий.")
    c.sql("UPDATE training SET offset_sec=?,version=version+1", t - c.wall)
    c.now = t
    c.audit(None, "Изменено учебное время", {"target": label, "at": iso(t)})
    # A clock jump is an ordinary background pass. Do not impersonate a scheduler user.
    saved = c.uid, c.me
    c.uid = c.me = None
    try:
        jobs.tick(c)
    finally:
        c.uid, c.me = saved
    return {"now": iso(t), "version": row["version"] + 1}
