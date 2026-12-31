"""Offline recovery, always in disposable directories, without an active bot or service."""

import hashlib
import os
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest
from test_bot_ops import BOT, NOW, accept, execute, files, instance, update, work
from test_bot_ops_recovery import populate, rows
from test_gateway_recovery import build

from app import bot_ops_safety, store
from tools import gateway_recovery as gateway
from tools import gateway_restore as restore
from tools import recovery


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp(path):
    item = path.stat()
    return (
        digest(path),
        item.st_ino,
        item.st_nlink,
        item.st_mtime_ns,
        item.st_ctime_ns,
        stat.S_IMODE(item.st_mode),
    )


@pytest.fixture(autouse=True)
def separate(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(restore, "VAR", tmp_path)


def create(tmp_path, monkeypatch, *, connected=True, weekly=False):
    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        if connected:
            s.path.parent.chmod(0o700)
        s.run(lambda c: populate(c.db, s.actor, len(recovery.migrations())))
        for state in ("sending", "check", "failed", "skipped", "sent"):
            execute(
                s,
                """INSERT INTO bot_delivery(code,kind,chat,owner,gate,body,created,status,claimed,sent)
                  VALUES(?, 'reply',99,?,'senior','{"text":"FAKE-PRIVATE-BODY"}',?,?,?,?)""",
                state,
                s.actor,
                NOW,
                state,
                NOW if state == "sending" else None,
                NOW if state == "sent" else None,
            )
        if weekly:
            execute(s, "UPDATE safety_state SET due=0")
            s.run(lambda c: bot_ops_safety.tick(c, enabled=True))
            (archive,) = files(s, "weekly")
        else:
            assert accept(s, update()) and work(s)
            (archive,) = files(s)
        return archive


@pytest.fixture
def archive(tmp_path, monkeypatch):
    return create(tmp_path, monkeypatch)


def approved(path, *, connected=True, bot=BOT):
    info = restore.check(path.name, connected=connected)
    return dict(connected=connected, bot_id=bot, sha256=info.sha256, queues_reviewed=info.review)


def replace_digest(path):
    new = path.with_name(path.stem.rsplit("-", 1)[0] + "-" + digest(path) + ".sqlite")
    path.rename(new)
    return new


@pytest.mark.parametrize("connected", [False, True])
@pytest.mark.parametrize("weekly", [False, True])
def test_separate_candidate_preserves_all_rows_and_never_opens_installed_databases(
    tmp_path, monkeypatch, connected, weekly
):
    source = create(tmp_path, monkeypatch, connected=connected, weekly=weekly)
    base = source.parent.parent
    live = base / restore.FILE
    other = (tmp_path if connected else tmp_path / "connected") / restore.FILE
    other.parent.mkdir(exist_ok=True, mode=0o700)
    other.write_bytes(b"synthetic installed database")
    wal = Path(str(other) + "-wal")
    wal.write_bytes(b"leave this alone")
    before = {p: stamp(p) for p in (source, live, other, wal)}
    original = sqlite3.connect

    def guard(db, *args, **kwargs):
        assert not any(str(db) == str(p) or str(db).startswith(p.as_uri()) for p in before)
        return original(db, *args, **kwargs)

    with monkeypatch.context() as section:
        section.setattr(sqlite3, "connect", guard)
        info = restore.check(source.name, connected=connected)
        assert info.sha256 == digest(source)
        assert info.queues["Telegram · sending"] == info.queues["Telegram · check"] == 1
        assert info.queues["Telegram · waiting"] == info.queues["Telegram · failed"] == 1
        assert info.queues["Команды резервного копирования"] == int(not weekly)
        assert not (base / "gateway-restores").exists()
        out = restore.stage(source.name, **approved(source, connected=connected))
    assert before == {p: stamp(p) for p in before}
    assert out.name == restore.FILE and out.parent.parent == base / "gateway-restores"
    assert out.stat().st_nlink == 1 and stat.S_IMODE(out.stat().st_mode) == 0o600
    for part in (out.parent, out.parent.parent):
        assert stat.S_IMODE(part.stat().st_mode) == 0o700
    assert list(out.parent.iterdir()) == [out]
    assert gateway.bound_bot(out, connected=connected) == BOT
    with gateway._readonly(source) as src, gateway._readonly(out) as staged:
        assert src.execute("PRAGMA application_id").fetchone() == (gateway.ARCHIVE_ID,)
        assert staged.execute("PRAGMA application_id").fetchone() == (store.APP_ID,)
        assert src.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert rows(src) == rows(staged)
        assert not staged.execute("SELECT * FROM sessions").fetchall()
        assert staged.execute("SELECT status FROM bot_delivery WHERE code='sending'").fetchone() == (
            "sending",
        )
        if not weekly:
            assert staged.execute(
                "SELECT json_extract(result,'$.state') FROM operation_results WHERE key GLOB 'ops:*'"
            ).fetchone() == ("queued",)


@pytest.mark.parametrize("version", range(2, len(recovery.migrations())))
def test_before_upgrade_name_has_digest_and_migrates_only_copy(tmp_path, version):
    installed = build(tmp_path, version)
    with closing(sqlite3.connect(installed)) as db:
        owner = db.execute("SELECT bot_id FROM test_owner").fetchone()[0]
        if 4 <= version < 9:
            db.execute("""INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
                         VALUES(1,'626',1,12,1,13,'Тест','Пример','closed',13)""")
            db.commit()
    archive = gateway.prepare(installed)
    assert archive.name.endswith("-" + digest(archive) + ".sqlite")
    assert archive.name.startswith(f"before-v{version}-")
    before = stamp(archive), stamp(installed)
    info = restore.check(archive.name)
    assert info.version == version and info.target == len(recovery.migrations())
    if 4 <= version < 9:
        assert info.queues["Выгрузки без подтверждения"] == 1
    result = restore.stage(archive.name, **approved(archive, connected=False, bot=owner))
    assert before == (stamp(archive), stamp(installed))
    assert gateway.bound_bot(result) == owner
    with gateway._readonly(result) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (info.target,)
        assert db.execute("SELECT attempts FROM outbox").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)


def test_cli_no_body_or_errors_and_explicit_review(archive, capsys):
    assert restore.main(["check", archive.name, "--connected"]) == 0
    lines = capsys.readouterr().out
    info = restore.check(archive.name, connected=True)
    assert "FAKE-PRIVATE-BODY" not in lines and "synthetic_reference" not in lines
    assert info.review in lines and digest(archive) in lines and "sending" in lines
    args = ["stage", archive.name, "--connected", "--sha256", info.sha256, "--bot-id", str(BOT)]
    with pytest.raises(SystemExit) as exc:
        restore.main(args)
    assert exc.value.code == 2
    assert restore.main([*args, "--queues-reviewed", "FAKE-PRIVATE-BODY"]) == 1
    assert "FAKE-PRIVATE-BODY" not in capsys.readouterr().err
    assert restore.main([*args, "--queues-reviewed", info.review]) == 0
    out = capsys.readouterr().out
    assert "gateway-restores" in out and "FAKE-PRIVATE-BODY" not in out


@pytest.mark.parametrize(
    "value",
    [
        "",
        "x.sqlite",
        "../x.sqlite",
        "/tmp/work.sqlite",
        "before-v2-20200101T010000Z-12345678.sqlite",
        "manual-20260101T000000Z-" + ("d" * 32) + "-" + ("a" * 64) + ".sqlite-wal",
    ],
)
def test_name_boundary(value):
    with pytest.raises(restore.RestoreError):
        restore.check(value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"bot_id": BOT + 1},
        {"bot_id": True},
        {"queues_reviewed": ""},
        {"queues_reviewed": "0" * 20},
        {"sha256": "0" * 64},
    ],
)
def test_no_release_without_exact_operator_input(archive, overrides):
    options = approved(archive)
    with pytest.raises(restore.RestoreError):
        restore.stage(archive.name, **{**options, **overrides})
    assert not (archive.parent.parent / "gateway-restores").exists()


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_orphan_or_dangling_sidecar_is_never_ignored(archive, suffix):
    options = approved(archive)
    side = archive.with_name(archive.name + suffix)
    side.symlink_to(archive.parent / "missing")
    with pytest.raises(restore.RestoreError):
        restore.check(archive.name, connected=True)
    side.unlink()
    side.write_bytes(b"synthetic")
    with pytest.raises(restore.RestoreError):
        restore.stage(archive.name, **options)
    assert side.read_bytes() == b"synthetic"


@pytest.mark.parametrize(
    "action",
    [
        "bad_hash",
        "archived_live_id",
        "wal_header",
        "extra_table",
        "photo",
        "owner",
        "cursor",
        "sessions",
        "different_mode",
    ],
)
def test_integrity_even_if_file_has_a_valid_checksum(archive, action):
    if action == "bad_hash":
        raw = bytearray(archive.read_bytes())
        raw[-1] ^= 1
        archive.write_bytes(raw)
    elif action == "different_mode":
        dest = archive.parent.parent.parent / "gateway-backups"
        dest.mkdir(mode=0o700)
        copy = dest / archive.name
        shutil.copyfile(archive, copy)
        copy.chmod(0o600)
        with pytest.raises(ValueError):
            restore.check(copy.name)
        return
    else:
        query = {
            "archived_live_id": f"PRAGMA application_id={store.APP_ID}",
            "wal_header": "PRAGMA journal_mode=WAL",
            "extra_table": "CREATE TABLE unsafe(value TEXT)",
            "photo": "UPDATE talk_media SET picture=X'00' WHERE photo IS NULL",
            "owner": "UPDATE connected_instance SET bot_id=133",
            "cursor": "INSERT INTO telegram_cursor VALUES(133,1,1)",
            "sessions": "INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport) VALUES('private',1,'fake',22,'memory')",
        }[action]
        with closing(sqlite3.connect(archive)) as db:
            db.execute(query)
            db.commit()
        archive = replace_digest(archive)
    before = stamp(archive)
    with pytest.raises(ValueError):
        restore.check(archive.name, connected=True)
    assert before == stamp(archive)


@pytest.mark.parametrize(
    "action",
    [
        "file_link",
        "directory_link",
        "base_link",
        "hardlink",
        "file_mode",
        "dir_mode",
        "output_link",
        "output_open",
    ],
)
def test_no_permission_bypass_or_path_alias(archive, action, tmp_path):
    options = approved(archive)
    base = archive.parent.parent
    if action in ("file_link", "directory_link", "base_link"):
        thing = {"file_link": archive, "directory_link": archive.parent, "base_link": base}[action]
        elsewhere = tmp_path / "moved"
        thing.rename(elsewhere)
        thing.symlink_to(elsewhere)
    elif action == "hardlink":
        os.link(archive, tmp_path / "copy")
    elif action == "file_mode":
        archive.chmod(0o644)
    elif action == "dir_mode":
        archive.parent.chmod(0o755)
    elif action == "output_link":
        (base / "gateway-restores").symlink_to(tmp_path)
    else:
        # test.sh sets umask 077. Explicitly create the overly broad permissions
        # so this case exercises the same input from the shell and from pytest.
        output = base / "gateway-restores"
        output.mkdir()
        output.chmod(0o755)
    with pytest.raises((OSError, ValueError)):
        restore.stage(archive.name, **options)
    assert not list(tmp_path.rglob("stage-*"))


def test_recheck_source_after_approval_and_never_publish_changed_copy(archive, monkeypatch):
    options = approved(archive)
    migrate = restore._migrate

    def replace(*args):
        result = migrate(*args)
        swap = archive.parent / "new"
        shutil.copy2(archive, swap)
        os.replace(swap, archive)
        return result

    monkeypatch.setattr(restore, "_migrate", replace)
    with pytest.raises(restore.RestoreError):
        restore.stage(archive.name, **options)
    assert not (archive.parent.parent / "gateway-restores").exists()


def test_no_silent_delivery_acknowledgement_during_migration(archive, monkeypatch):
    options = approved(archive)
    setup = store.setup

    def changed(path, *args, **kwargs):
        setup(path, *args, **kwargs)
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "UPDATE bot_delivery SET status='sent',claimed=NULL,sent=1 WHERE status='sending'"
            )
            db.commit()

    monkeypatch.setattr(store, "setup", changed)
    with pytest.raises(restore.RestoreError):
        restore.stage(archive.name, **options)
    assert not (archive.parent.parent / "gateway-restores").exists()


def test_directory_collision_never_overwrites_a_candidate(archive, monkeypatch):
    options = approved(archive)
    monkeypatch.setattr(restore.secrets, "token_hex", lambda size: "a" * (size * 2))
    first = restore.stage(archive.name, **options)
    before = stamp(first)
    with pytest.raises(FileExistsError):
        restore.stage(archive.name, **options)
    assert stamp(first) == before


def test_copy_failure_removes_only_unpublished_temporary_files(archive, monkeypatch):
    options = approved(archive)
    original = restore._copy

    def fail(source, dest):
        if isinstance(source.name, str) and Path(source.name).name == "candidate.sqlite":
            dest.write(b"partial")
            raise OSError
        return original(source, dest)

    monkeypatch.setattr(restore, "_copy", fail)
    with pytest.raises(OSError):
        restore.stage(archive.name, **options)
    assert not list((archive.parent.parent / "gateway-restores").iterdir())


def test_even_an_empty_snapshot_needs_review_and_current_migrations(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, False)) as s:
        execute(s, "UPDATE safety_state SET due=0")
        s.run(lambda c: bot_ops_safety.tick(c, enabled=True))
        (empty,) = files(s, "weekly")
    info = restore.check(empty.name)
    assert not any(info.queues.values())
    options = approved(empty, connected=False)
    with pytest.raises(restore.RestoreError):
        restore.stage(empty.name, **{**options, "queues_reviewed": ""})
    scripts = recovery.migrations()
    altered = (*scripts[:-1], (scripts[-1][0], scripts[-1][1] + "\n-- changed local release\n"))
    monkeypatch.setattr(recovery, "migrations", lambda: altered)
    with pytest.raises(restore.RestoreError):
        restore.stage(empty.name, **options)
    assert not (tmp_path / "gateway-restores").exists()


def test_stage_will_not_overwrite_foreign_file_during_publish(archive, monkeypatch):
    options = approved(archive)
    link = os.link

    def other(src, target, **kwargs):
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=kwargs["dst_dir_fd"])
        with os.fdopen(fd, "wb") as file:
            file.write(b"do not replace")
        link(src, target, **kwargs)

    monkeypatch.setattr(os, "link", other)
    with pytest.raises(FileExistsError):
        restore.stage(archive.name, **options)
    (foreign,) = list((archive.parent.parent / "gateway-restores").rglob(restore.FILE))
    assert foreign.read_bytes() == b"do not replace"
    assert list(foreign.parent.iterdir()) == [foreign]


def test_stage_rejects_modified_file_during_publish(archive, monkeypatch):
    options = approved(archive)
    link = os.link

    def altered(src, target, **kwargs):
        link(src, target, **kwargs)
        fd = os.open(target, os.O_WRONLY, dir_fd=kwargs["dst_dir_fd"])
        with os.fdopen(fd, "wb") as file:
            file.write(b"changed")

    monkeypatch.setattr(os, "link", altered)
    with pytest.raises(restore.RestoreError):
        restore.stage(archive.name, **options)
    assert not list((archive.parent.parent / "gateway-restores").iterdir())


def test_error_messages_never_echo_archive_input_or_private_exceptions(archive, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise sqlite3.DatabaseError("FAKE-PRIVATE-BODY")

    monkeypatch.setattr(gateway, "_report", fail)
    assert restore.main(["check", archive.name, "--connected"]) == 1
    assert restore.main(["check", "../FAKE-PRIVATE-BODY"]) == 1
    with pytest.raises(SystemExit):
        restore.main(["check", archive.name, "--bad=FAKE-PRIVATE-BODY"])
    captured = capsys.readouterr()
    assert "FAKE-PRIVATE-BODY" not in captured.err + captured.out


def test_receipt_is_specific_to_snapshot_even_for_identical_counters(archive):
    options = approved(archive)
    previous = restore.check(archive.name, connected=True)
    with closing(sqlite3.connect(archive)) as db:
        db.execute("UPDATE bot_delivery SET body=json_object('text','replaced') WHERE status='waiting'")
        db.commit()
    new = replace_digest(archive)
    assert new != archive
    fresh = restore.check(new.name, connected=True)
    assert fresh.queues == previous.queues
    assert fresh.review != options["queues_reviewed"]
    with pytest.raises(restore.RestoreError):
        restore.stage(new.name, **{**options, "sha256": fresh.sha256})
    assert not (new.parent.parent / "gateway-restores").exists()


@pytest.mark.parametrize("kind", ["weekly", "before-v2"])
def test_name_must_match_archive_history(archive, kind):
    nonce = "0" * (32 if kind == "weekly" else 8)
    invalid = archive.with_name(f"{kind}-20260101T000000Z-{nonce}-{digest(archive)}.sqlite")
    archive.rename(invalid)
    with pytest.raises(restore.RestoreError):
        restore.check(invalid.name, connected=True)


def test_archive_without_bound_identity_is_rejected(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, False)) as s:
        execute(s, "UPDATE safety_state SET due=0")
        s.run(lambda c: bot_ops_safety.tick(c, enabled=True))
        (empty,) = files(s, "weekly")
    with closing(sqlite3.connect(empty)) as db:
        db.execute("DELETE FROM test_owner")
        db.commit()
    with pytest.raises(ValueError):
        restore.check(replace_digest(empty).name)


def test_archive_root_must_be_real(tmp_path, archive, monkeypatch):
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(restore, "VAR", alias)
    with pytest.raises(restore.RestoreError):
        restore.check(archive.name, connected=True)
