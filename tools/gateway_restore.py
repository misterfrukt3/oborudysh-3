"""Offline inspection and explicit staging of an OBBS archive. Never install or start it."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import sqlite3
import stat
import sys
import time
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from app import bot_ops_backup, store
from app.bot_queue import Links
from app.common import ROOT, packed
from tools import gateway_recovery as gateway
from tools import recovery

VAR = ROOT / "var"
FILE = "telegram-test.sqlite"
ARCHIVE = re.compile(
    r"(?P<kind>manual|weekly|before-v(?P<version>[1-9][0-9]{0,3}))-"
    r"(?P<stamp>[0-9]{8}T[0-9]{6}Z)-(?(version)[a-f0-9]{8}|[a-f0-9]{32})-"
    r"(?P<digest>[a-f0-9]{64})\.sqlite"
)
SIDE = ("-wal", "-shm", "-journal")
READ_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
PENDING = "delivered IS NULL AND discarded IS NULL"

# These are separate layers. One delivery may appear at several layers.
COUNTS = (
    (2, "Входящие без завершения", "telegram_inbox", "done IS NULL"),
    (2, "Личные уведомления", "outbox", PENDING),
    (
        2,
        "Команды резервного копирования",
        "operation_results",
        "key GLOB 'ops:*' AND json_extract(result,'$.state')='queued' AND json_extract(result,'$.command')='backup'",
    ),
    (
        2,
        "Другие команды обслуживания",
        "operation_results",
        "key GLOB 'ops:*' AND json_extract(result,'$.state')='queued' AND json_extract(result,'$.command') IS NOT 'backup'",
    ),
    (3, "Сохранённые позиции чтения Telegram", "telegram_cursor", "1"),
    (3, "Приветствия", "telegram_welcome", PENDING),
    (4, "Карточки и история", "channel_sim", "sent IS NULL"),
    (7, "Уведомления переписок", "talk_delivery", "delivered IS NULL"),
    (7, "Получатели без подтверждения рассылки", "talk_recipients", "delivered IS NULL"),
    (9, "Отчёты без подтверждения", "report_runs", "state IN ('waiting','check')"),
    (9, "Части отчётов в очереди", "report_parts", "state='waiting'"),
    (9, "Части отчётов на сверке", "report_parts", "state='check'"),
    (9, "Выгрузки без подтверждения", "report_exports", "state!='sent'"),
    (10, "Персональные меню", "telegram_menu", PENDING),
    (11, "Проверки доступа сотрудников", "staff_channel_checks", "done IS NULL"),
    (16, "Ответы на вопросы", "telegram_question_queue", PENDING),
    (21, "Фото в очереди канала", "talk_media", "channel IS NOT NULL AND state='ready'"),
    (21, "Фото с неясным результатом", "talk_media", "state IN ('sending','review')"),
    (21, "Фото, для которых нужна новая загрузка", "talk_media", "state='lost'"),
    (21, "Удаление вложений на сверке", "talk_media_cleanup", "1"),
    (23, "Telegram · waiting", "bot_delivery", "status='waiting'"),
    (23, "Telegram · sending", "bot_delivery", "status='sending'"),
    (23, "Telegram · check", "bot_delivery", "status='check'"),
    (23, "Telegram · failed", "bot_delivery", "status='failed'"),
    (23, "Обмен в очереди", "bot_exchange", "started IS NULL AND finished IS NULL"),
    (23, "Обмен без результата", "bot_exchange", "started IS NOT NULL AND finished IS NULL"),
    (25, "Неподтверждённые версии предупреждений", "report_alerts", "posted<>revision"),
)


@dataclass(frozen=True)
class Inspection:
    sha256: str
    version: int
    target: int
    queues: dict[str, int]
    review: str


class RestoreError(ValueError):
    """Only operator-safe messages may be exposed by the CLI."""


def _require(ok):
    if not ok:
        raise RestoreError("Архив, его привязка или приватность файлов не прошли проверку.")


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _private(st, *, directory=False, shared_parent=False):
    mode = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    _require(mode and st.st_uid == os.getuid() and not st.st_mode & (0o022 if shared_parent else 0o077))
    return st


def _stat(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _absent(fd, name):
    try:
        _stat(fd, name)
    except FileNotFoundError:
        return
    _require(False)


def _no_sidecars(fd, name):
    for suffix in SIDE:
        _absent(fd, name + suffix)


@contextmanager
def _directory(name, *, parent=None, shared_parent=False):
    fd = os.open(name, READ_DIR, dir_fd=parent)
    try:
        _private(os.fstat(fd), directory=True, shared_parent=shared_parent)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _base(connected):
    _require(type(connected) is bool and VAR.is_absolute() and VAR.resolve(strict=True) == VAR)
    with _directory(VAR, shared_parent=True) as root:
        if connected:
            with _directory("connected", parent=root) as linked:
                yield VAR / "connected", linked
        else:
            yield VAR, root


def _same_dir(fd, path):
    st = _private(os.fstat(fd), directory=True, shared_parent=path == VAR)
    _require(path.resolve(strict=True) == path and os.path.samestat(path.lstat(), st))


def _header(source, size):
    head = os.pread(source.fileno(), 100, 0)
    _require(len(head) == 100 and head[:16] == b"SQLite format 3\0")
    # Sealing uses DELETE journalling. An immutable connection alone would
    # silently ignore WAL state, including WAL mode without a companion file.
    _require(head[18:20] == b"\x01\x01")
    _require(int.from_bytes(head[68:72], "big") == gateway.ARCHIVE_ID)
    page = int.from_bytes(head[16:18], "big")
    page = 65536 if page == 1 else page
    _require(512 <= page <= 65536 and page & (page - 1) == 0)
    _require(page * int.from_bytes(head[28:32], "big") == size)


def _copy(source, dest):
    digest = hashlib.sha256()
    left = os.fstat(source.fileno()).st_size
    while left:
        block = source.read(min(left, 1024 * 1024))
        _require(block)
        dest.write(block)
        digest.update(block)
        left -= len(block)
    _require(not source.read(1))
    dest.flush()
    os.fsync(dest.fileno())
    return digest.hexdigest()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _queues(db, version):
    counts = {}
    for minimum, label, table, where in COUNTS:
        count = (
            db.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]
            if version >= minimum
            else 0
        )
        # Migration 009 schedules every existing closed booking for an export.
        # Include those new rows in what the operator must review *before* stage.
        if table == "report_exports" and 4 <= version < 9:
            count = db.execute("SELECT count(*) FROM bookings WHERE closed_at IS NOT NULL").fetchone()[
                0
            ]
        counts[label] = count
    return counts


def _binding(db, version, connected):
    bot = gateway.check_mode(db, version, connected)
    _require(type(bot) is int and 0 < bot < 2**52)
    if version >= 3:
        _require(not db.execute("SELECT 1 FROM telegram_cursor WHERE bot_id!=?", (bot,)).fetchone())
    if connected:
        Links(*db.execute("SELECT bot_id,work,history,media FROM connected_instance").fetchone())
    return bot


def _info(db, scripts, name, match, connected):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    _require(db.execute("PRAGMA application_id").fetchone()[0] == gateway.ARCHIVE_ID)
    before = gateway._report(db, scripts, sealed=True)
    version = before["version"]
    if match["version"]:
        _require(int(match["version"]) == version)
    owner = _binding(db, version, connected)
    if match["kind"] == "weekly":
        # The weekly writer derives its nonce from this exact backup series.
        last = db.execute("SELECT last_weekly FROM safety_state").fetchone()
        _require(last and bot_ops_backup.identity(db, "weekly", last[0]) == name.split("-")[2])
    counts = _queues(db, version)
    challenge = hashlib.sha256(
        packed(["gateway-stage-v1", name, connected, owner, scripts, counts]).encode()
    ).hexdigest()[:20]
    return Inspection(match["digest"], version, len(scripts), counts, challenge), owner, before


@contextmanager
def _verified(name, connected):
    match = ARCHIVE.fullmatch(name) if isinstance(name, str) else None
    if not match:
        raise RestoreError("Нужно точное имя запечатанного архива со встроенным SHA-256.")
    datetime.strptime(match["stamp"], "%Y%m%dT%H%M%SZ")
    scripts = recovery.migrations()
    with _base(connected) as (base, parent), _directory("gateway-backups", parent=parent) as folder:
        _no_sidecars(folder, name)
        stamp = _identity(_private(_stat(folder, name)))

        def unchanged():
            _same_dir(parent, base)
            _same_dir(folder, base / "gateway-backups")
            _no_sidecars(folder, name)
            _require(_identity(_private(_stat(folder, name))) == stamp)

        unchanged()
        # Copy from a pinned, checked descriptor. SQLite never opens the archive
        # path or any installed file, even if a directory entry changes meanwhile.
        with TemporaryDirectory(prefix="gateway-check-") as work:
            snapshot = Path(work) / "sealed.sqlite"
            with os.fdopen(os.open(name, READ_FILE, dir_fd=folder), "rb") as src:
                _require(_identity(_private(os.fstat(src.fileno()))) == stamp)
                _header(src, stamp[2])
                with os.fdopen(os.open(snapshot, NEW_FILE, 0o600), "wb") as target:
                    digest = _copy(src, target)
                _require(_identity(_private(os.fstat(src.fileno()))) == stamp)
            if digest != match["digest"] or _digest(snapshot) != digest:
                raise RestoreError("SHA-256 архива не совпадает с именем файла.")
            unchanged()
            with gateway._readonly(snapshot) as db:
                info, owner, before = _info(db, scripts, name, match, connected)
                unchanged()
                yield info, owner, before, db, scripts, base, parent, unchanged


def check(name: str, *, connected: bool = False) -> Inspection:
    """Verify a sealed archive without producing a runnable candidate."""
    with _verified(name, connected) as (info, *_):
        return info


def _migrate(candidate, source, scripts, before, info, owner, connected):
    expected = recovery.expected_upgrade(source, before, len(scripts))
    os.close(os.open(candidate, NEW_FILE, 0o600))
    with closing(sqlite3.connect(candidate)) as dest:
        source.backup(dest)
        dest.execute(f"PRAGMA application_id={store.APP_ID}")
    store.setup(candidate, demo=False, now=int(time.time()), training_inventory=not connected)
    gateway._seal(candidate)
    with gateway._readonly(candidate) as db:
        _require(db.execute("PRAGMA application_id").fetchone()[0] == store.APP_ID)
        after = gateway._report(db, scripts, sealed=True)
        _require(
            after["version"] == len(scripts) and _binding(db, after["version"], connected) == owner
        )
        _require(_queues(db, after["version"]) == info.queues)
        if before["version"] < 3:
            after["tables"]["telegram_inbox"] = recovery._fingerprint(
                db, "telegram_inbox", columns="bot_id,update_id,received,done"
            )
        recovery.compare(expected, after, db)
    _require(not any(os.path.lexists(str(candidate) + suffix) for suffix in SIDE))
    return _digest(candidate)


def _publish(base, parent, candidate, sha, unchanged):
    """Make one new private directory. No replace, rename-over or cleanup of other files."""
    _same_dir(parent, base)
    with suppress(FileExistsError):
        os.mkdir("gateway-restores", 0o700, dir_fd=parent)
    with _directory("gateway-restores", parent=parent) as root:
        here = base / "gateway-restores"
        _same_dir(root, here)
        folder = "stage-" + secrets.token_hex(12)
        os.mkdir(folder, 0o700, dir_fd=root)
        path = here / folder
        with _directory(folder, parent=root) as dest:
            part = ".preparing.sqlite"
            linked = False
            created = None
            try:
                _same_dir(dest, path)
                _no_sidecars(dest, FILE)
                with (
                    candidate.open("rb") as src,
                    os.fdopen(os.open(part, NEW_FILE, 0o600, dir_fd=dest), "wb") as out,
                ):
                    created = os.fstat(out.fileno())
                    _require(_copy(src, out) == sha)
                unchanged()
                _same_dir(dest, path)
                _no_sidecars(dest, FILE)
                _require(os.path.samestat(_private(_stat(dest, part)), created))
                os.link(part, FILE, src_dir_fd=dest, dst_dir_fd=dest, follow_symlinks=False)
                linked = True
                _require(os.path.samestat(_stat(dest, part), created))
                os.unlink(part, dir_fd=dest)
                with os.fdopen(os.open(FILE, READ_FILE, dir_fd=dest), "rb") as stream:
                    stamp = _private(os.fstat(stream.fileno()))
                    _require(os.path.samestat(stamp, created))
                    _require(hashlib.file_digest(stream, "sha256").hexdigest() == sha)
                os.fsync(dest)
                os.fsync(root)
                os.fsync(parent)
                unchanged()
                _same_dir(root, here)
                _same_dir(dest, path)
                _no_sidecars(dest, FILE)
                _require(_identity(_private(_stat(dest, FILE))) == _identity(stamp))
                _require(os.listdir(dest) == [FILE])
                return path / FILE
            except BaseException:
                if created:
                    for current in (part, FILE) if linked else (part,):
                        with suppress(OSError):
                            if os.path.samestat(_stat(dest, current), created):
                                os.unlink(current, dir_fd=dest)
                with suppress(OSError):
                    if os.path.samestat(_stat(root, folder), os.fstat(dest)):
                        os.rmdir(folder, dir_fd=root)
                raise


def stage(
    name: str, *, sha256: str, bot_id: int, queues_reviewed: str, connected: bool = False
) -> Path:
    """A deliberate operator decision is required even if every counter is zero."""
    with _verified(name, connected) as (info, owner, before, db, scripts, base, parent, unchanged):
        if (
            type(bot_id) is not int
            or type(sha256) is not str
            or type(queues_reviewed) is not str
            or bot_id != owner
            or sha256 != info.sha256
            or queues_reviewed != info.review
        ):
            raise RestoreError("Сверь режим, SHA-256, ID бота и код подтверждения очередей.")
        with TemporaryDirectory(prefix="gateway-verify-") as work:
            candidate = Path(work) / "candidate.sqlite"
            digest = _migrate(candidate, db, scripts, before, info, owner, connected)

            def reviewed():
                unchanged()
                _require(recovery.migrations() == scripts)

            reviewed()
            return _publish(base, parent, candidate, digest, reviewed)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Проверь параметры команды. Справка доступна с --help.\n")


def main(argv=None):
    cli = _Parser(
        description="Проверка архива и подготовка отдельной копии без установки и запуска.",
        allow_abbrev=False,
    )
    sub = cli.add_subparsers(dest="action", required=True)
    for action in ("check", "stage"):
        parser = sub.add_parser(action, allow_abbrev=False)
        parser.add_argument("name", help="Только имя архива из gateway-backups")
        parser.add_argument("--connected", action="store_true", help="Архив подключённого режима")
        if action == "stage":
            parser.add_argument("--sha256", required=True, help="Проверенный SHA-256 архива")
            parser.add_argument(
                "--bot-id", required=True, help="Числовой ID бота из независимой записи"
            )
            parser.add_argument(
                "--queues-reviewed", required=True, help="Код из check после ручной сверки очередей"
            )
    args = cli.parse_args(argv)
    try:
        if args.action == "check":
            info = check(args.name, connected=args.connected)
            print("Подключённый режим" if args.connected else "Тестовый шлюз")
            print(f"Архив OBBS · схема {info.version} → {info.target}")
            print(f"SHA-256  {info.sha256}")
            print("Требуют сверки по слоям. Одно действие может встречаться в нескольких строках.")
            for label, count in info.queues.items():
                print(f"{label} · {count}")
            print("Проверь более свежие квитанции, позиции чтения, команды и фоновые задания.")
            print("Даже нулевые счётчики не исключают более новых действий.")
            print(f"Код сверки  {info.review}")
        else:
            _require(re.fullmatch("[1-9][0-9]{0,15}", args.bot_id))
            path = stage(
                args.name,
                sha256=args.sha256,
                bot_id=int(args.bot_id),
                queues_reviewed=args.queues_reviewed,
                connected=args.connected,
            )
            print("Отдельный кандидат проверен. Установка и запуск не выполнялись.")
            print(path.relative_to(VAR.parent))
            print("Состояния очередей сохранены. Не запускай отправители до завершения сверки.")
    except RestoreError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        # CLI privacy boundary. Database and image errors can contain private data.
        print(
            "Проверка архива или подготовка кандидата не завершена. Рабочие базы не изменены.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
