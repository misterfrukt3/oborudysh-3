"""Local pilot only. Take a consistent SQLite snapshot, verify it, restore under a new name."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app import store
from app.common import ROOT, packed
from tools.recovery import check, compare, expected_upgrade, migrations

VAR = ROOT / "var"
SIDECARS = ("-wal", "-shm", "-journal")
KINDS = {"manual": "m", "weekly": "w", "before": "p"}
STAMP = "%Y%m%d-%H%M%S-%f"
ERRORS = (ValueError, OSError, sqlite3.Error, RuntimeError)


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Нужен обычный файл. Он не может быть ссылкой.")
    return True


def _sidecars(path):
    return [Path(str(path) + suffix) for suffix in SIDECARS]


def local_file(name: str, backup=False):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-z0-9_-]{1,80}" if backup else r"[a-z0-9_-]{1,48}", name)
        or name in ("telegram-test", "foundation")
    ):
        raise ValueError("Разрешены только именованные локальные экземпляры пилота.")
    folder = VAR / "backups" if backup else VAR
    if VAR.is_symlink() or folder.is_symlink():
        raise ValueError("Каталог не может быть ссылкой.")
    path = folder / (name + ".sqlite")
    _regular(path)
    for side in _sidecars(path):
        if _regular(side) and backup:
            raise ValueError("У снимка есть посторонний журнал SQLite.")
    if backup:
        _regular(path.with_suffix(".json"))
    return path


def _source(name, *, backup=False):
    path = local_file(name, backup=backup)
    if not _regular(path):
        raise ValueError("Исходный экземпляр не найден.")
    return path


def _target(name, *, backup=False):
    path = local_file(name, backup=backup)
    files = [path, *_sidecars(path)]
    if backup:
        files.append(path.with_suffix(".json"))
    if any(_regular(p) for p in files):
        raise ValueError("Файл с таким именем уже есть. Укажи новое имя.")
    if not backup and name == "pilot":
        raise ValueError("Восстановление возможно только под отдельным именем.")
    return path


@contextmanager
def _read(path, *, sealed=False):
    # A deferred BEGIN alone wouldn't pin a WAL snapshot. Start reading before the checks.
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if sealed else "")
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        yield db


def _hash(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _sync_directory(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(stage, target, *, backup=False):
    # A final .sqlite is the commit marker. Hard links never replace a file, even in a race.
    pairs = [(stage, target)]
    if backup:
        pairs.insert(0, (stage.with_suffix(".json"), target.with_suffix(".json")))
    for src, _ in pairs:
        os.chmod(src, 0o600)
        with src.open("rb") as file:
            os.fsync(file.fileno())
    _target(target.stem, backup=backup)
    linked = []
    try:
        for src, dest in pairs:
            identity = src.stat()
            os.link(src, dest)
            linked.append((identity, dest))
            src.unlink()
        _sync_directory(target.parent)
        if backup:
            _sync_directory(target.parent.parent)
            verify(target.stem)
    except BaseException:
        for identity, dest in reversed(linked):
            with suppress(FileNotFoundError):
                if os.path.samestat(identity, dest.lstat()):
                    dest.unlink()
        raise


def _finish(db):
    if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
        raise ValueError("Не удалось собрать автономный файл SQLite.")


def _snapshot(source, stage, progress):
    with _read(source) as src, closing(sqlite3.connect(stage)) as dest:
        before = check(src)
        started = time.monotonic()

        def report(status, remaining, total):
            if (
                status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                and time.monotonic() - started > 10
            ):
                raise TimeoutError("Не удалось получить доступ к базе за 10 секунд.")
            if progress:
                progress(status, remaining, total)

        src.backup(dest, pages=64, progress=report, sleep=0.05)
    # Release the source before compacting and decoding the destination's photos.
    with closing(sqlite3.connect(stage)) as db:
        _finish(db)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM sessions")
        db.commit()
        db.execute("VACUUM")
    if any(_regular(p) for p in _sidecars(stage)):
        raise ValueError("Копия зависит от журнала SQLite.")
    with _read(stage, sealed=True) as db:
        if check(db, snapshot=True) != before:
            raise ValueError("Содержимое снимка отличается от исходной транзакции.")
    return before


def _now():
    return datetime.now(UTC)


def _name(source, kind, created):
    return f"{source}-{KINDS[kind]}-{created.strftime(STAMP)}-{secrets.token_hex(3)}"


def _save(source_name, *, kind="manual", name=None, progress=None):
    source = _source(source_name)
    created = _now()
    if name is None:
        name = _name(source_name, kind, created)
    target = _target(name, backup=True)
    target.parent.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "copy.sqlite"
        report = _snapshot(source, stage, progress)
        record = {
            "format": 1,
            "name": name,
            "source": source_name,
            "kind": kind,
            "created": created.isoformat(),
            "size": stage.stat().st_size,
            "sha256": _hash(stage),
            "report": report,
        }
        record["manifest_sha256"] = hashlib.sha256(packed(record).encode()).hexdigest()
        stage.with_suffix(".json").write_text(packed(record) + "\n", encoding="utf-8")
        _publish(stage, target, backup=True)
    return record


def _record(path):
    manifest = path.with_suffix(".json")
    if not _regular(manifest) or manifest.stat().st_size > 1_048_576:
        raise ValueError("Нет корректной описи снимка.")
    try:
        info = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(info, dict):
            raise ValueError
        checksum = info.pop("manifest_sha256")
        if (
            hashlib.sha256(packed(info).encode()).hexdigest() != checksum
            or info.get("format") != 1
            or info.get("name") != path.stem
            or info.get("kind") not in KINDS
            or not isinstance(info.get("source"), str)
            or not re.fullmatch(r"[a-z0-9_-]{1,48}", info["source"])
            or info["source"] in ("telegram-test", "foundation")
            or datetime.fromisoformat(info["created"]).tzinfo != UTC
            or path.stat().st_size != info.get("size")
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Не совпадают опись или размер снимка.") from exc
    info["manifest_sha256"] = checksum
    return info


def _validate(path, record):
    if any(_regular(p) for p in _sidecars(path)) or _hash(path) != record.get("sha256"):
        raise ValueError("Не совпадает SHA-256 файла снимка или найден журнал SQLite.")
    with _read(path, sealed=True) as db:
        if check(db, snapshot=True) != record.get("report"):
            raise ValueError("Данные или миграции не совпадают с описью снимка.")


def verify(name):
    path = _source(name, backup=True)
    record = _record(path)
    _validate(path, record)
    return record


def inspect_instance(source="pilot", *, against=None):
    before = verify(against)["report"] if against else None
    with _read(_source(source)) as db:
        after = check(db)
        if before:
            with _read(_source(against, backup=True), sealed=True) as original:
                expected = expected_upgrade(original, before, after["version"])
            compare(expected, after, db)
        return after


def _migrate(stage, before):
    # setup() commits each version separately. A failure only affects a private disposable file.
    with _read(stage) as db:
        expected = expected_upgrade(db, before, len(migrations()))
    store.setup(stage, demo=True, now=int(time.time()))
    with closing(sqlite3.connect(stage)) as db:
        _finish(db)
    if any(_regular(p) for p in _sidecars(stage)):
        raise ValueError("После миграции остался журнал SQLite.")
    with _read(stage, sealed=True) as db:
        after = check(db, snapshot=True)
        if after["version"] != len(migrations()):
            raise ValueError("Не все миграции применены.")
        compare(expected, after, db)
        return after


def _restore(source_name, target_name, *, migrate=False):
    source = _source(source_name, backup=True)
    target = _target(target_name)
    record = _record(source)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "copy.sqlite"
        shutil.copyfile(source, stage)
        # Verify the exact bytes that will be restored before opening them for migration.
        _validate(stage, record)
        report = _migrate(stage, record["report"]) if migrate else record["report"]
        _publish(stage, target)
    return target, report


def copy(source_name, target_name, *, restore=False, migrate=False, progress=None):
    """Keep the original Path-returning API for named copies."""
    if restore:
        return _restore(source_name, target_name, migrate=migrate)[0]
    if migrate:
        raise ValueError("Миграции разрешены только при восстановлении в новый экземпляр.")
    saved = _save(source_name, name=target_name, progress=progress)
    return local_file(saved["name"], backup=True)


def _history(source, kind):
    folder = local_file(source).parent / "backups"
    if folder.is_symlink():
        raise ValueError("Каталог не может быть ссылкой.")
    prefix = f"{source}-{KINDS[kind]}-"
    for path in sorted(folder.glob(prefix + "*.sqlite"), reverse=True):
        suffix = path.stem.removeprefix(prefix)
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[0-9a-f]{6}", suffix):
            continue
        try:
            record = verify(path.stem)
            if (record["source"], record["kind"]) != (source, kind) or (
                datetime.fromisoformat(record["created"]).strftime(STAMP) != suffix[:-7]
            ):
                raise ValueError("Имя не совпадает с описью.")
        except ERRORS as exc:
            print(f"Пропущен непроверенный снимок {path.stem}. {exc}", file=sys.stderr)
            continue
        yield record


def weekly(source="pilot"):
    """A single on-demand run. Serialize the due check and retention on this local Mac."""
    folder = _source(source).parent / "backups"
    folder.mkdir(exist_ok=True, mode=0o700)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = list(_history(source, "weekly"))
        if previous:
            elapsed = _now() - datetime.fromisoformat(previous[0]["created"])
            if elapsed < timedelta():
                raise ValueError("Последняя недельная копия датирована будущим. Проверь часы.")
            if elapsed < timedelta(days=7):
                return previous[0], False
        saved = _save(source, kind="weekly")
        # Rotate only verified weekly files of this instance, never manual or pre-upgrade copies.
        for record in previous[2:]:
            path = _source(record["name"], backup=True)
            if _record(path) != record or _hash(path) != record["sha256"]:
                raise ValueError("Старый снимок изменился. Удаление пропущено.")
            path.unlink()
            path.with_suffix(".json").unlink()
        if len(previous) >= 3:
            os.fsync(directory)
        return saved, True
    finally:
        os.close(directory)


def _summary(report):
    counts = {table: item["rows"] for table, item in report["tables"].items()}
    photos = report["photos"]
    print(f"Схема {report['version']}, ревизия {report['revision']}, таблиц без сеансов {len(counts)}.")
    print(
        f"Профилей {counts['users']}, анкет {counts['applications']}, броней {counts.get('bookings', 0)}, "
        f"экземпляров {counts.get('units', 0)}, на руках {report['stock'].get('held', 0)}, "
        f"начислений {counts.get('report_scores', 0)}, сумма в тысячных балла {report['score_milli']}."
    )
    print(
        f"Фото передачи {photos['attached']}, черновиков {photos['staged']}, "
        f"всего {photos['bytes']} байт. Встроенных фото реестра {photos['stock']}, "
        f"образцов в переписках {photos['samples']}."
    )
    if "talk" in photos:
        print(
            f"Фото переписок {photos['talk']}, черновиков {photos['talkDrafts']}, "
            f"всего {photos['talkBytes']} байт. Ссылок на закрытые вложения {photos['talkRemote']}, "
            f"нужна повторная загрузка для {photos['talkLost']} снимков."
        )


def _print_saved(record):
    print(f"Проверено {record['name']} · {record['created']} · {record['size']} байт")
    print("SHA-256", record["sha256"])


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Копии локального вымышленного пилота")
    sub = parser.add_subparsers(dest="action", required=True)
    save = sub.add_parser("save", help="сделать отдельный проверенный снимок")
    save.add_argument(
        "--before-migration", action="store_true", help="отметить копию перед обновлением"
    )
    verify_cmd = sub.add_parser("verify", help="сверить снимок с описью")
    restore = sub.add_parser("restore", help="восстановить в новое имя без перезаписи")
    restore.add_argument("snapshot")
    restore.add_argument("target", metavar="NEW_INSTANCE")
    restore.add_argument(
        "--migrate", action="store_true", help="обновить только новый дубликат и сверить"
    )
    compare_cmd = sub.add_parser("compare", help="сверить экземпляр со снимком")
    for cmd in (verify_cmd, compare_cmd):
        cmd.add_argument("snapshot")
    for cmd in (
        save,
        sub.add_parser("weekly", help="один раз проверить недельный срок и сохранить до трёх копий"),
        sub.add_parser("status", help="последние проверенные копии каждого вида"),
        sub.add_parser("check", help="проверить именованный экземпляр"),
        compare_cmd,
    ):
        cmd.add_argument("source", nargs="?", default="pilot")
    args = parser.parse_args()
    try:
        if args.action == "status":
            for kind, label in (
                ("manual", "Ручная"),
                ("weekly", "Недельная"),
                ("before", "До обновления"),
            ):
                print(label)
                last = next(_history(args.source, kind), None)
                if last:
                    _print_saved(last)
                else:
                    print("Нет проверенных снимков.")
            return
        if args.action in ("check", "compare"):
            result = inspect_instance(args.source, against=getattr(args, "snapshot", None))
            _summary(result)
            print("Сверка пройдена." if args.action == "compare" else "Проверка пройдена.")
            return
        if args.action == "restore":
            target, result = _restore(args.snapshot, args.target, migrate=args.migrate)
            print("Восстановлено и проверено", target.name)
            _summary(result)
            return
        if args.action == "verify":
            record = verify(args.snapshot)
        elif args.action == "weekly":
            record, created = weekly(args.source)
            if not created:
                print("Семь суток ещё не прошли. Сохранён прежний снимок.")
        else:
            record = _save(args.source, kind="before" if args.before_migration else "manual")
        _print_saved(record)
        _summary(record["report"])
        print(".venv/bin/python -m tools.backup restore", record["name"], "restored")
    except ERRORS as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
