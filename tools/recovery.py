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

from app import stock_registry, stock_units, store, talk_media, work_media, work_retention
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
    # Keep the exact pre-021 report shape: earlier backup manifests compare by value.
    stats = {"stock": 0, "bytes": 0, "attached": 0, "staged": 0, "samples": 0}
    if version >= 21 and db.execute("SELECT 1 FROM talk_media LIMIT 1").fetchone():
        stats.update(talk=0, talkDrafts=0, talkBytes=0, talkRemote=0, talkLost=0)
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
        now = max(int(time()) + offset, latest)
        retention = work_media.YEAR - 7 * 86400
        cutoff = now - retention
        expired = ""
        if version >= 31:
            work_retention.validate_expirations(db, now)
            expired = """AND NOT EXISTS (
                 SELECT 1 FROM work_expired_photos w
                 WHERE w.photo=f.value AND f.type='integer'
                   AND w.booking_id=e.booking_id AND w.version=e.version
              )"""
        # An unresolved case (including the linked one) protects the booking's pictures.
        # A later reopening cannot bring back a picture already eligible for deletion.
        if db.execute(
            f"""
            SELECT 1 FROM work_photos p JOIN work_events e
              ON e.booking_id=p.booking_id AND e.version=p.attached
            WHERE e.actor<>p.owner OR 1<>(
              SELECT count(*) FROM json_each(e.detail,'$.photos') f WHERE f.value=p.id
            )
            UNION ALL
            SELECT 1 FROM holdings h, json_each(h.data,'$.photos') f
            WHERE h.received IS NULL AND json_extract(h.data,'$.originalBooking') IS NULL
              AND NOT EXISTS (
                 SELECT 1 FROM work_photos p WHERE p.id=f.value AND f.type='integer'
                 AND p.booking_id=h.booking_id AND p.owner=h.issuer AND p.attached IS NOT NULL
                 AND p.purpose IN ('issue','extra','exchange')
                 AND p.attached=coalesce(json_extract(h.data,'$.eventVersion'),p.attached)
              )
            UNION ALL
            SELECT 1 FROM work_events e JOIN bookings b ON b.id=e.booking_id,
               json_each(e.detail,'$.photos') f
            WHERE NOT EXISTS (SELECT 1 FROM work_photos p WHERE f.type='integer' AND p.id=f.value
                    AND p.booking_id=e.booking_id AND p.attached=e.version)
              {expired}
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
    if (
        version >= 26
        and db.execute("""
        SELECT 1 FROM work_photos p
        JOIN holdings h ON h.id=p.exchange_holding
        JOIN work_events e ON e.booking_id=p.booking_id AND e.version=p.attached
        WHERE e.event<>'exchange' OR h.booking_id<>p.booking_id
           OR json_extract(e.detail,'$.old') IS NOT h.unit_id
           OR json_extract(h.data,'$.exchange') IS NOT p.attached
        LIMIT 1
    """).fetchone()
    ):
        raise ValueError("Фото обмена не соответствует сданному экземпляру.")
    if version >= 32:
        for picture, fingerprint in db.execute(
            "SELECT picture,fingerprint FROM studio_photos WHERE picture IS NOT NULL"
        ):
            try:
                talk_media.check_picture(picture, fingerprint)
            except Problem as exc:
                raise ValueError("Повреждено фото студии или его контрольная сумма.") from exc
            stats["studios"] = stats.get("studios", 0) + 1
            stats["bytes"] += len(picture)
    if version >= 28:
        from app.help_content import validate_photos

        validate_photos(db)
    if version >= 24:
        _broadcast_photos(db, stats, int(time()) + offset)
    if version >= 21:
        _talk_photos(db, stats)
        _question_uploads(db, int(time()))
    elif version >= 7:
        if db.execute("""
            SELECT 1 FROM talk_photos WHERE slot NOT BETWEEN 1 AND 5
              OR (removed IS NULL AND (typeof(sample)<>'integer' OR sample NOT BETWEEN 1 AND 6))
              OR (removed IS NOT NULL AND sample IS NOT NULL) LIMIT 1
        """).fetchone():
            raise ValueError("Повреждена ссылка на фото переписки.")
        stats["samples"] = db.execute("SELECT count(sample) FROM talk_photos").fetchone()[0]
    return stats


def _uploads(data, error):
    """IDs in a real bundle. Earlier local samples 1…6 require no BLOB."""
    if not isinstance(data, dict):
        raise ValueError(error)
    photos = data.get("photos", [])
    if not isinstance(photos, list) or len(photos) > 5:
        raise ValueError(error)
    if all(type(item) is int and 1 <= item <= 6 for item in photos):
        return set()
    ids = set()
    for item in photos:
        if (
            not isinstance(item, dict)
            or set(item) != {"upload"}
            or type(item["upload"]) is not int
            or not 1 <= item["upload"] < 10**16
            or item["upload"] in ids
        ):
            raise ValueError(error)
        ids.add(item["upload"])
    return ids


def _broadcast_photos(db, stats, now):
    error = "Повреждена привязка фото рассылки."
    attached = {}
    for n, owner, added, expires, batch, fp, picture, actor, sent in db.execute("""
        SELECT a.id,a.owner,a.added,a.expires,a.batch,a.fingerprint,a.picture,b.actor,b.sent
        FROM broadcast_media a LEFT JOIN talk_broadcasts b ON b.id=a.batch
    """):
        if type(added) is not int or type(expires) is not int:
            raise ValueError(error)
        if batch is None:
            if expires != added + talk_media.DRAFT_TTL:
                raise ValueError(error)
        else:
            if (
                type(sent) is not int
                or owner != actor
                or not added <= sent < added + talk_media.DRAFT_TTL
                or expires != sent + talk_media.QUEUE_TTL
            ):
                raise ValueError(error)
            attached.setdefault(batch, set()).add(n)
        try:
            talk_media.check_picture(picture, fp)
        except Problem as exc:
            raise ValueError("Повреждено фото рассылки или его SHA-256.") from exc
        # No rows means no extra keys, as in previous backup manifests.
        if "broadcast" not in stats:
            stats.update(broadcast=0, broadcastDrafts=0, broadcastBytes=0)
        stats["broadcastBytes"] += len(picture)
        stats["broadcast" if batch else "broadcastDrafts"] += 1

    # Check the reverse direction even if the last JPEG disappeared. A preview
    # may be abandoned, expired or reused by a different preview before sending.
    for batch, sent, data in db.execute(
        "SELECT id,sent,data FROM talk_broadcasts WHERE sent IS NOT NULL"
    ):
        body = json.loads(data)
        expected = _uploads(body, error)
        actual = attached.pop(batch, set())
        if type(sent) is not int or "photos" not in body:
            raise ValueError(error)
        deadline = sent + talk_media.QUEUE_TTL
        removed = body.get("photosRemovedAt")
        if "photosRemovedAt" in body:
            if not expected or (
                removed is not None and (type(removed) is not int or removed < deadline or actual)
            ):
                raise ValueError(error)
            if removed is not None:
                continue
        elif not actual and now >= deadline:
            # Older versions left the immutable upload list after a normal purge.
            continue
        if actual != expected:
            raise ValueError(error)
    if attached:
        raise ValueError(error)


def _question_uploads(db, wall):
    # Telegram draft expiry uses wall time, independent of the pilot clock. A
    # completed question keeps its evidence on the resulting message instead.
    error = "Повреждена ссылка на фото черновика обращения."
    for tid, data in db.execute(
        "SELECT telegram_id,data FROM telegram_question_draft WHERE expires>?", (wall,)
    ):
        body = json.loads(data)
        ids = _uploads(body, error)
        if body.get("anonymous") and body.get("photos"):
            raise ValueError(error)
        thread = body.get("reply")
        for upload in ids:
            if (thread is not None and type(thread) is not int) or not db.execute(
                """SELECT 1 FROM talk_media a JOIN users u ON u.id=a.owner
                   WHERE a.id=? AND u.telegram_id=? AND a.photo IS NULL AND a.private=0
                   AND a.booking IS NULL AND a.thread IS ?""",
                (upload, tid, thread),
            ).fetchone():
                raise ValueError(error)


def _talk_photos(db, stats):
    # A real message photo has one private file or exactly one legacy sample.
    # An expired photo has neither. A draft can only belong to its own author.
    if (
        db.execute("""
        SELECT 1 FROM talk_messages m LEFT JOIN talk_photos p ON p.message=m.id
        GROUP BY m.id HAVING (m.body='' AND count(p.id)=0) OR max(p.slot)<>count(p.id)
        LIMIT 1
        """).fetchone()
        or db.execute("""
        SELECT 1 FROM talk_media a WHERE a.state='stored'
        GROUP BY a.channel,a.remote_id HAVING count(*)>1
        UNION ALL
        SELECT 1 FROM talk_media a JOIN talk_media_cleanup d
          ON d.channel=a.channel AND d.remote_id=a.remote_id
        WHERE a.state='stored' LIMIT 1
        """).fetchone()
        or db.execute("""
        SELECT 1 FROM talk_photos p
        JOIN talk_messages m ON m.id=p.message JOIN talk_threads t ON t.id=m.thread
        LEFT JOIN talk_media a ON a.photo=p.id
        WHERE p.slot NOT BETWEEN 1 AND 5 OR t.anonymous
        OR (p.sample IS NOT NULL AND (typeof(p.sample)<>'integer' OR p.sample NOT BETWEEN 1 AND 6))
        OR (p.removed IS NULL AND (p.sample IS NULL)=(a.id IS NULL))
        OR (p.removed IS NOT NULL AND (p.removed<m.at OR p.sample IS NOT NULL OR a.id IS NOT NULL))
        OR (a.id IS NOT NULL AND (
           a.owner<>m.sender OR a.private<>m.private OR a.booking IS NOT t.booking_id
           OR a.thread IS NOT CASE WHEN t.booking_id IS NULL THEN t.id END
           OR (a.channel IS NOT NULL AND (p.delivered IS NOT NULL)<>(a.state='stored'))))
        LIMIT 1
    """).fetchone()
        or db.execute("""
        SELECT 1 FROM talk_media a LEFT JOIN talk_threads t ON t.id=a.thread
        WHERE a.photo IS NULL AND (t.anonymous OR t.booking_id IS NOT NULL
           OR (a.private AND ((a.thread IS NULL AND a.booking IS NULL) OR a.owner=t.owner)))
        LIMIT 1
    """).fetchone()
    ):
        raise ValueError("Повреждена ссылка на фото переписки.")
    stats["samples"] = db.execute("SELECT count(sample) FROM talk_photos").fetchone()[0]
    for fp, picture, photo, state, remote, file_id, secret in db.execute(
        "SELECT fingerprint,picture,photo,state,remote_id,remote_file,secret FROM talk_media"
    ):
        if not isinstance(fp, str) or not re.fullmatch("[0-9a-f]{64}", fp):
            raise ValueError("Повреждена контрольная сумма фото переписки.")
        if state == "stored":
            if (
                not isinstance(secret, str)
                or not re.fullmatch("[0-9a-f]{64}", secret)
                or type(remote) is not int
                or remote <= 0
                or not isinstance(file_id, str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,2048}", file_id)
            ):
                raise ValueError("Повреждена ссылка на закрытое вложение.")
            stats["talkRemote"] += 1
        elif state == "lost":
            stats["talkLost"] += 1
        else:
            try:
                talk_media.check_picture(picture, fp)
            except Problem as exc:
                raise ValueError("Повреждено фото переписки или его SHA-256.") from exc
            stats["talkBytes"] += len(picture)
            stats["talk" if photo else "talkDrafts"] += 1


_WORK_PHOTO_FIELDS = "id,booking_id,owner,purpose,added,fingerprint,attached"


def _fingerprint(db, table, *, columns="*", where="", project=None):
    # The validated SHA-256 already represents each BLOB. All other fields are SQLite scalars.
    if table == "work_photos" and columns == "*":
        columns = _WORK_PHOTO_FIELDS
        if db.execute("PRAGMA user_version").fetchone()[0] >= 26:
            columns += ",exchange_holding"
    elif table == "studio_photos":
        columns = "room,version,fingerprint"
    elif table == "broadcast_media":
        columns = "id,owner,added,expires,batch,fingerprint"
    elif table == "talk_media":
        columns = (
            "id,owner,booking,thread,private,added,photo,fingerprint,channel,"
            "remote_id,remote_file,secret,state,started"
        )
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


def check_contents(db, version):
    """Apply the same per-unit limits when checking local and Telegram snapshots."""
    if version >= 33:
        for (raw,) in db.execute("SELECT parts FROM model_contents"):
            try:
                parts = json.loads(raw)
                normalized = stock_registry.package_parts(parts)
                if not normalized or normalized != parts:
                    raise ValueError("Повреждён состав комплекта.")
                stock_registry.package_text(normalized)
            except (Problem, TypeError, json.JSONDecodeError) as exc:
                raise ValueError("Повреждён состав комплекта.") from exc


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
    check_contents(db, version)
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
    if 6 <= old < 26 <= target:
        # Older exchange drafts lack the exact holding. A migration must not guess one.
        expect("work_photos", columns=_WORK_PHOTO_FIELDS + ",NULL")
    rename = old < 19 <= target
    remove = old < 20 <= target
    roles = old < 22 <= target
    if roles:
        # Media Tech now follows the stored staff assignment in both directions.
        expect("grants", columns="user_id,staff,head,staff!='none',actor,since,reason")
    if rename or remove or roles:
        # Project both changes in one pass so comparison starts with the original snapshot.
        def settings(record):
            if rename:
                _new_config(record)
            if remove:
                _without_admin_unit(record, ("data",))
            if roles:
                cfg = json.loads(record["data"])
                defaults = ["Фотоотдел", "Видеоотдел", "Прод", "Дизайн", "SMM", "VFX"]
                ordered = defaults + [name for name in cfg["departments"] if name not in defaults]
                if cfg["departments"] != ordered:
                    cfg["departments"] = ordered
                    record["version"] += 1
                    record["data"] = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))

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
        if table == "sessions" and v < 22 <= new:
            actual = _fingerprint(db, table, columns="hash,user_id,csrf_hash,expires,transport")
            if db.execute(
                "SELECT 1 FROM sessions WHERE signed_username IS NOT NULL LIMIT 1"
            ).fetchone():
                changed.append("signed_username")
        if table == "report_exports" and v < 30 <= new:
            actual = _fingerprint(
                db, table, columns="key,kind,ref,sheet,at,state,sent,error,retry,attempts"
            )
            if db.execute("SELECT 1 FROM report_exports WHERE error_at IS NOT NULL LIMIT 1").fetchone():
                changed.append("report_exports.error_at")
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
    if v < 31 <= new and (
        after["tables"]["work_expired_photos"]["rows"]
        or not db.execute("SELECT 1 FROM work_retention WHERE id=1 AND months=12").fetchone()
    ):
        changed.append("work_retention")
    if v < 32 <= new and after["tables"]["studio_photos"]["rows"]:
        changed.append("studio_photos")
    if v < 33 <= new:
        # The only automatic conversion is the unmodified training contents
        # and a matching synthetic serial number. Its model name may have changed.
        example = db.execute(
            """SELECT 1 FROM models m WHERE m.id=8 AND m.removed IS NULL
               AND m.contents='Две световые трубки и одна длинная сумка'
               AND EXISTS (SELECT 1 FROM units u WHERE u.model_id=m.id
                            AND u.serial IN ('DEMO-08-01','DEMO-08-02'))"""
        ).fetchone()
        expected_parts = [
            {"name": "Световая трубка", "quantity": 2},
            {"name": "Длинная сумка", "quantity": 1},
        ]
        actual_parts = {
            mid: json.loads(raw) for mid, raw in db.execute("SELECT model_id,parts FROM model_contents")
        }
        if actual_parts != ({8: expected_parts} if example else {}):
            changed.append("model_contents")
    if changed:
        raise ValueError("Сверка не пройдена. Изменены данные в " + ", ".join(changed) + ".")
