"""Read-only checks for snapshots of the local pilot. No application startup or jobs."""

import base64
import hashlib
import json
import re
import sqlite3
import tempfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from time import time

from app import stock_units, store, work_media
from app.common import Problem, fixture, packed


def migrations():
    paths = sorted((store.ROOT / "app" / "migrations").glob("[0-9]*.sql"))
    if not paths or any(int(p.name.split("_")[0]) != i for i, p in enumerate(paths, 1)):
        raise ValueError("Нарушена последовательность миграций.")
    return tuple((p.name, p.read_text(encoding="utf-8")) for p in paths)


def _schema(db):
    return [
        tuple(r)
        for r in db.execute(
            """SELECT type,name,tbl_name,sql FROM sqlite_schema
           WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name"""
        )
    ]


@lru_cache(maxsize=12)
def _expected(scripts):
    # Compare against this release's DDL (including triggers), never run SQL from the backup.
    with (
        tempfile.TemporaryDirectory() as folder,
        closing(sqlite3.connect(Path(folder) / "reference.sqlite")) as db,
    ):
        db.execute("PRAGMA foreign_keys=ON")
        for i, (_, sql) in enumerate(scripts, 1):
            db.executescript("BEGIN IMMEDIATE;\n" + sql)
            if i == 1:
                db.execute(f"PRAGMA application_id={store.APP_ID}")
                store.seed(db, now=1, demo=True)
            db.execute(f"PRAGMA user_version={i}")
            db.commit()
        return _schema(db)


def _local_schema(db):
    if db.execute("PRAGMA application_id").fetchone()[0] != store.APP_ID:
        raise ValueError("Формат файла отличается от базы Основы.")
    scripts = migrations()
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 1 <= version <= len(scripts):
        raise ValueError("Неизвестная версия базы. Нужен совместимый выпуск.")
    scripts = scripts[:version]
    schema = _schema(db)
    if schema != _expected(scripts):
        raise ValueError("Схема базы не соответствует миграциям выпуска.")
    tables = [name for kind, name, _, _ in schema if kind == "table"]
    private = [t for t in tables if t in ("test_owner", "test_guests") or t.startswith("telegram_")]
    if (
        any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in private)
        or db.execute("SELECT 1 FROM sessions WHERE transport LIKE 'tg:%' LIMIT 1").fetchone()
        or not db.execute(
            "SELECT 1 FROM users WHERE telegram_id=?", (fixture("actors")["senior"]["id"],)
        ).fetchone()
    ):
        raise ValueError("Команда работает только с локальными вымышленными данными.")
    required = (
        "documents",
        "revision",
        "sync_state",
        "settings",
        "mock_sheet",
        "stock_maintenance",
        "work_config",
        "talk_config",
        "report_health",
        "safety_state",
    )
    for name in required:
        if name in tables and not db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone():
            raise ValueError(f"Отсутствуют обязательные данные в {name}.")
    for name in ("settings", "mock_sheet", "rental_config", "talk_config"):
        if name in tables:
            for (data,) in db.execute(f"SELECT data FROM {name}"):
                if not isinstance(data, str) or not isinstance(json.loads(data), dict):
                    raise ValueError(f"Повреждены настройки в {name}.")
    if db.execute("SELECT 1 FROM users WHERE id NOT IN (SELECT user_id FROM grants)").fetchone():
        raise ValueError("Есть профиль без записи о правах.")
    return tables, scripts


def _training_offset(db, version):
    if version < 14:
        return 0
    row = db.execute("SELECT offset_sec,version,generation FROM training WHERE id=1").fetchone()
    if row is None:
        raise ValueError("Отсутствуют обязательные данные в training.")
    offset, revision, generation = row
    if (
        type(offset) is not int
        or not 0 <= offset <= 366 * 86400
        or type(revision) is not int
        or revision < 1
        or not isinstance(generation, str)
        or not re.fullmatch(r"[0-9a-f]{32}", generation)
    ):
        raise ValueError("Повреждены настройки учебного режима в training.")
    return offset


def _photos(db, version, offset):
    stats = {"stock": 0, "bytes": 0, "attached": 0, "staged": 0, "samples": 0}
    if version >= 5:
        for table in ("models", "units", "stock_events", "stock_faults", "stock_repairs"):
            columns = ("photo", "pinned_photo") if table == "units" else ("photo",)
            for col in columns:
                for (value,) in db.execute(f"SELECT {col} FROM {table} WHERE {col}<>''"):
                    try:
                        stock_units.photo(value)
                    except Problem as exc:
                        raise ValueError(f"Повреждено фото реестра в {table}.") from exc
                    stats["stock"] += int(value.startswith("data:"))
    if version >= 6:
        for fp, picture, attached in db.execute("SELECT fingerprint,picture,attached FROM work_photos"):
            if (
                not isinstance(picture, bytes)
                or len(picture) > 1_425_000
                or hashlib.sha256(picture).hexdigest() != fp
            ):
                raise ValueError("Не сходится SHA-256 фото передачи.")
            try:
                image = work_media.png(
                    "data:image/png;base64," + base64.b64encode(picture).decode("ascii")
                )
            except Problem as exc:
                raise ValueError("Повреждено фото передачи (PNG).") from exc
            if image != picture:
                raise ValueError("Изменён формат фото передачи.")
            stats["bytes"] += len(picture)
            stats["attached" if attached is not None else "staged"] += 1
        # After expiry the event keeps the ID but the upload time is gone. Allow for
        # seven days in staging and for the pilot's simulated clock moving forward.
        latest = db.execute("SELECT max(at) FROM work_events").fetchone()[0] or 0
        retention = work_media.YEAR - 7 * 86400
        cutoff = max(int(time()) + offset, latest) - retention
        # An unresolved case (including the linked one) protects the booking's pictures.
        # A later reopening cannot bring back a picture already eligible for deletion.
        if db.execute(
            """
            SELECT 1 FROM work_photos p JOIN work_events e
              ON e.booking_id=p.booking_id AND e.version=p.attached
            WHERE e.actor<>p.owner OR NOT EXISTS
              (SELECT 1 FROM json_each(e.detail,'$.photos') f WHERE f.value=p.id)
            UNION ALL
            SELECT 1 FROM work_events e JOIN bookings b ON b.id=e.booking_id,
               json_each(e.detail,'$.photos') f
            WHERE NOT EXISTS (SELECT 1 FROM work_photos p WHERE p.id=f.value
                    AND p.booking_id=e.booking_id AND p.attached=e.version)
              AND (b.closed_at IS NULL OR e.at>? OR EXISTS (
                SELECT 1 FROM work_cases own JOIN work_cases pending
                  ON pending.id IN (own.id, own.related)
                WHERE own.booking_id=b.id AND pending.resolved IS NULL
                  AND max(own.reported, pending.reported, coalesce((
                    SELECT max(d.at) FROM work_decisions d
                    WHERE d.case_id=pending.id AND d.verdict='reopen'
                  ), 0)) <= max(b.closed_at, e.at+?)
              ))
            LIMIT 1
        """,
            (cutoff, retention),
        ).fetchone():
            raise ValueError("Фото не соответствует событию передачи.")
    if version >= 7:
        if db.execute("""
            SELECT 1 FROM talk_photos WHERE slot NOT BETWEEN 1 AND 5
              OR (removed IS NULL AND (typeof(sample)<>'integer' OR sample NOT BETWEEN 1 AND 6))
              OR (removed IS NOT NULL AND sample IS NOT NULL) LIMIT 1
        """).fetchone():
            raise ValueError("Повреждена ссылка на фото переписки.")
        stats["samples"] = db.execute("SELECT count(sample) FROM talk_photos").fetchone()[0]
    return stats


def _fingerprint(db, table, *, columns="*", where="", project=None):
    # The validated SHA-256 already represents each BLOB. All other fields are SQLite scalars.
    if table == "work_photos":
        columns = "id,booking_id,owner,purpose,added,fingerprint,attached"
    h = hashlib.sha256()
    count = 0
    cursor = db.execute(f'SELECT {columns} FROM "{table}" {where} ORDER BY rowid')
    names = [col[0] for col in cursor.description]
    for row in cursor:
        try:
            if project:
                record = dict(zip(names, row, strict=True))
                project(record)
                row = [record[k] for k in names]
            h.update(packed(tuple(row)).encode("utf-8"))
        except TypeError as exc:
            raise ValueError(f"Неожиданный тип данных в {table}.") from exc
        h.update(b"\n")
        count += 1
    return {"rows": count, "sha256": h.hexdigest()}


def check_numbers(db, version):
    """The visible number must resolve to this booking in the active resource."""
    if (
        version >= 17
        and db.execute("""
        SELECT 1 FROM bookings b WHERE NOT EXISTS (
          SELECT 1 FROM booking_numbers r
          WHERE r.booking_id=b.id AND r.kind=b.kind AND r.ref_no=b.ref_no
        ) LIMIT 1
    """).fetchone()
    ):
        raise ValueError("Номер брони не соответствует реестру ресурса.")


def check(db, *, snapshot=False):
    """Call inside a single read transaction. Sessions never enter a report."""
    tables, scripts = _local_schema(db)
    if snapshot and db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
        raise ValueError("Снимок содержит сеансы входа.")
    if [r[0] for r in db.execute("PRAGMA integrity_check")] != ["ok"] or db.execute(
        "PRAGMA foreign_key_check"
    ).fetchone():
        raise ValueError("Нарушена целостность базы или внешние ключи.")
    version = len(scripts)
    check_numbers(db, version)
    photos = _photos(db, version, _training_offset(db, version))
    stock = {}
    if "units" in tables:
        stock = dict(
            db.execute("""
            SELECT state, count(*) FROM units WHERE removed IS NULL GROUP BY state
        """)
        )
        stock["held"] = db.execute("SELECT count(*) FROM holdings WHERE received IS NULL").fetchone()[0]
        stock["missing"] = db.execute(
            "SELECT count(*) FROM units WHERE removed IS NULL AND missing"
        ).fetchone()[0]
    scores = 0
    if "report_scores" in tables:
        scores = db.execute("SELECT coalesce(sum(amount),0) FROM report_scores").fetchone()[0]
        if db.execute("""
            SELECT 1 FROM bookings b WHERE b.closed_at IS NOT NULL AND NOT EXISTS
              (SELECT 1 FROM report_exports x WHERE x.kind='final'
               AND x.key='v3:'||b.kind||':'||b.id AND x.ref=CAST(b.id AS TEXT))
            UNION ALL
            SELECT 1 FROM report_scores s WHERE NOT EXISTS
              (SELECT 1 FROM report_exports x WHERE x.kind='points'
               AND x.key='points:'||s.id AND x.ref=s.id)
            LIMIT 1
        """).fetchone():
            raise ValueError("В очереди отчётов отсутствует закрытая бронь или начисление.")
    return {
        "version": version,
        "migrations": hashlib.sha256(packed(scripts).encode()).hexdigest(),
        "revision": db.execute("SELECT value FROM revision WHERE id=1").fetchone()[0],
        "tables": {t: _fingerprint(db, t) for t in tables if t != "sessions"},
        "sequences": dict(db.execute("SELECT name,seq FROM sqlite_sequence")) if version >= 4 else {},
        "photos": photos,
        "stock": stock,
        "score_milli": scores,
    }


# The only two complete synthetic sheet records accepted by migration 019, including their id.
_ORIGINAL_DEMO = "c6b8e5652e2c32c7c50d2b4f35bb2f7a99e59aa6bc64a9d11e55b6351e95a115"
_DETAILED_DEMO = "f1a4a10f110fe8e6dd7d971d28d425c203b01fe4b97cf6c85a2d48d982e8aa6d"

_DEPARTMENTS_DEMO = "a2e7f00cafe8083b2b0653462e167b31b348d8354f4e9ee43116ecb423e8b2de"


def _renamed(data, key):
    old = data.get(key)
    if not isinstance(old, list) or "Дизайн" not in old:
        return False
    data[key] = list(dict.fromkeys("Прод" if v == "Дизайн" else v for v in old))
    return True


def _new_profile(row):
    # Check the expected values using Python, independently of the SQL which performs the migration.
    for field in ("profile", "sheet_snapshot"):
        if row[field]:
            data = json.loads(row[field])
            if _renamed(data, "unit"):
                row[field] = json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _new_config(row):
    cfg = json.loads(row["data"])
    changed = _renamed(cfg, "departments")
    columns = cfg["sync"]["columns"]
    extended = False
    for obj, key, initial in [
        (
            cfg,
            "faculties",
            ["Факультет визуальных технологий", "Факультет прикладной оптики", "Факультет медиасистем"],
        ),
        (cfg, "squads", ["Меридиан", "Спектр", "Маяк"]),
        (columns, "faculty", "Факультет"),
        (columns, "squad", "Отряд"),
    ]:
        if key not in obj and (obj is not columns or initial not in columns.values()):
            obj[key] = initial
            extended = True
    if changed or extended:
        row["version"] += 1
        row["data"] = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))


def _without_admin_unit(record, fields):
    for field in fields:
        if not record[field]:
            continue
        data = json.loads(record[field])
        key = "departments" if field == "data" else "unit"
        previous = data.get(key, [])
        current = [v for v in previous if v.lower().replace(" ", "") != "mediatech"]
        if current == previous:
            continue
        if key == "departments":
            record["version"] += 1
        data[key] = current
        record[field] = json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def expected_upgrade(db, before, target):
    """Only alter the expected hashes in memory. Old manifests remain directly verifiable."""
    old = before["version"]
    if target <= old:
        return before
    tables = before["tables"].copy()

    def expect(table, **kwargs):
        if _fingerprint(db, table) != tables[table]:
            raise ValueError(f"До обновления изменились данные в {table}.")
        tables[table] = _fingerprint(db, table, **kwargs)

    if 8 <= old < 18 <= target:
        expect(
            "desk_presence",
            columns="user_id,version+visible,started,until_at,ended,0,willing,busy,busy_now",
        )
    rename = old < 19 <= target
    remove = old < 20 <= target
    if rename or remove:
        # Project both changes in one pass so comparison starts with the original snapshot.
        def settings(record):
            if rename:
                _new_config(record)
            if remove:
                _without_admin_unit(record, ("data",))

        def profile(record):
            if rename:
                _new_profile(record)
            if remove:
                _without_admin_unit(record, ("profile", "sheet_snapshot"))

        expect("settings", project=settings)
        expect("users", project=profile)
        if old < 2 or not db.execute("SELECT 1 FROM test_owner").fetchone():
            if rename and tables["mock_sheet"]["sha256"] == _ORIGINAL_DEMO:
                tables["mock_sheet"] = {"rows": 1, "sha256": _DETAILED_DEMO}
            if remove and tables["mock_sheet"]["sha256"] == _DETAILED_DEMO:
                tables["mock_sheet"] = {"rows": 1, "sha256": _DEPARTMENTS_DEMO}
    return {**before, "tables": tables}


def compare(before, after, db):
    """Preserve every old row across known additive migrations, including operation receipts."""
    v, new = before["version"], after["version"]
    if new < v:
        raise ValueError("Целевая база старше снимка. Нужен соответствующий выпуск.")
    changed = []
    for table, expected in before["tables"].items():
        actual = after["tables"].get(table)
        if table == "outbox" and v < 2 <= new:
            actual = _fingerprint(
                db,
                table,
                columns="id,event_key,recipient,staff_only,message,route,created,delivered,discarded",
            )
        if table == "bookings" and v < 17 <= new:
            # Compare exactly the pre-017 payload, then independently verify the new mapping.
            actual = _fingerprint(
                db,
                table,
                columns=(
                    "id,user_id,kind,starts,ends,title,org,note,purpose,responsible,items,linked,"
                    "data,status,version,created,updated,curator,opener,receiver,approved_by,"
                    "approved_at,due,issue_at,submitted_at,closed_at"
                ),
            )
            if db.execute("SELECT 1 FROM bookings WHERE ref_no IS NOT id LIMIT 1").fetchone() or (
                after["tables"]["booking_numbers"]["rows"] != expected["rows"]
            ):
                changed.append("booking_numbers")
            check_numbers(db, new)
        if table == "kits" and v < 5 <= new:
            actual = _fingerprint(db, table, where="WHERE user_id IS NOT NULL OR id NOT IN (1,2,3)")
        if actual != expected:
            changed.append(table)
    if {t: n for t, n in after["sequences"].items() if t in before["tables"]} != before["sequences"]:
        changed.append("sqlite_sequence")
    if v < 9 <= new and after["tables"]["report_scores"]["rows"]:
        changed.append("report_scores")
    if v < 18 <= new and after["tables"]["desk_form_versions"]["rows"]:
        changed.append("desk_form_versions")
    if changed:
        raise ValueError("Сверка не пройдена. Изменены данные в " + ", ".join(changed) + ".")
