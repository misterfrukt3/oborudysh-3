"""Resume a verified publication after the two names have been linked, before unlink."""

import hashlib
import json
import os
from contextlib import closing
from pathlib import Path

import pytest
from test_bot_ops import NOW, accept, execute, files, instance, replies, status, update, work
from test_bot_ops_recovery import populate, rows, sealed_reference
from test_bot_ops_safety import api, tick

from app import bot_ops_backup as backups
from app import bot_ops_safety as safety
from app import store
from app.common import iso
from tools import gateway_recovery as gateway
from tools import recovery

KEY = "sample_recovery_request_1"


class Interrupted(BaseException):
    """Stop the operation without catching it as an ordinary file error."""


def run(s, mode):
    if mode == "bot":
        assert work(s)
    elif mode == "weekly":
        tick(s)
    else:
        api(s, safety.save, {}, key=KEY)


def interrupt(s, monkeypatch, mode="bot"):
    if mode == "bot":
        assert accept(s, update())
    elif mode == "weekly":
        execute(s, "UPDATE safety_state SET due=1")
    before = sealed_reference(s.path)
    link = os.link

    def stop_after_link(staged, final):
        link(staged, final)
        # Keep the original inode beyond Python's TemporaryDirectory cleanup,
        # as it would survive if a process stopped at precisely this point.
        staged.parent.rename(final.parent / ".ops-aborted")
        raise Interrupted

    with monkeypatch.context() as m:
        m.setattr(os, "link", stop_after_link)
        with pytest.raises(Interrupted):
            run(s, mode)
    (final,) = files(s, "weekly" if mode == "weekly" else "manual")
    alias = final.parent / ".ops-aborted" / "manual.sqlite"
    assert alias.samefile(final) and final.stat().st_nlink == 2
    assert execute(s, "SELECT last_manual,last_weekly FROM safety_state") == [(None, None)]
    return final, alias, before


@pytest.mark.parametrize("connected", [False, True])
@pytest.mark.parametrize("mode", ["bot", "weekly", "button"])
def test_finish_same_verified_file_after_restart(tmp_path, monkeypatch, connected, mode):
    with closing(instance(tmp_path, monkeypatch, connected)) as source:
        source.run(lambda c: populate(c.db, source.actor, len(recovery.migrations())))
        path, links, actor = source.path, source.links, source.actor
        target, alias, before = interrupt(source, monkeypatch, mode)
        inode = target.stat().st_ino
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        assert target.name.endswith(f"-{digest}.sqlite")
        execute(source, "UPDATE report_alerts SET posted=3")
    with closing(store.Store(path, demo=False, clock=lambda: NOW + 100)) as restarted:
        restarted.links, restarted.actor = links, actor
        run(restarted, mode)
        assert not alias.exists() and not alias.parent.exists()
        assert target.stat().st_ino == inode and target.stat().st_nlink == 1
        assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
        assert execute(restarted, "PRAGMA application_id") == [(store.APP_ID,)]
        with gateway._readonly(target) as db:
            assert db.execute("PRAGMA application_id").fetchone() == (gateway.ARCHIVE_ID,)
            assert rows(db) == before
            assert db.execute("SELECT posted FROM report_alerts").fetchone() == (2,)
        assert execute(restarted, "SELECT posted FROM report_alerts") == [(3,)]
        assert execute(restarted, "SELECT count(*) FROM sessions") == [(1,)]
        state = api(restarted, safety.state)
        kind = "weekly" if mode == "weekly" else "manual"
        assert state[kind]["at"] == iso(NOW)
        if mode == "bot":
            assert status(restarted) == ["done"] and len(replies(restarted)) == 2
            assert not work(restarted)
        else:
            run(restarted, mode)
        assert files(restarted, kind) == [target]
        if mode == "weekly":
            assert state["due"] == iso(NOW + safety.WEEK)
            assert state["failed"] is None
            restarted.clock = lambda: NOW + safety.WEEK
            tick(restarted)
            assert len(files(restarted, "weekly")) == 2


@pytest.mark.parametrize(
    "case",
    [
        "third_link",
        "outside",
        "symlink_directory",
        "wrong_name",
        "sidecar",
        "shared_dir",
        "shared_file",
        "changed_digest",
        "different_series",
        "wrong_owner",
        "wrong_directory_owner",
        "other_inode",
    ],
)
def test_untrusted_second_name_is_not_removed(tmp_path, monkeypatch, case):
    with closing(instance(tmp_path, monkeypatch, True)) as s:
        target, alias, _ = interrupt(s, monkeypatch)
        other = tmp_path / "keep"
        if case == "third_link":
            os.link(target, other)
        elif case == "outside":
            alias = alias.rename(other)
        elif case == "symlink_directory":
            alias.parent.rename(other)
            alias.parent.symlink_to(other, target_is_directory=True)
        elif case == "wrong_name":
            alias = alias.rename(alias.with_name("restore.sqlite"))
        elif case == "sidecar":
            alias.with_suffix(".sqlite-wal").write_bytes(b"synthetic")
        elif case == "shared_dir":
            alias.parent.chmod(0o755)
        elif case == "shared_file":
            target.chmod(0o644)
        elif case == "different_series":
            execute(s, "UPDATE training SET generation='new-instance'")
        elif case == "changed_digest":
            # A different valid SQLite file with an otherwise intact schema.
            with closing(store.connect(target)) as db:
                db.execute("UPDATE users SET first_name='Изменено'")
        elif case in ("wrong_owner", "wrong_directory_owner"):
            path = alias if case == "wrong_owner" else alias.parent
            real = Path.lstat

            def wrong_uid(self):
                st = real(self)
                if self == path:
                    fields = list(st)
                    fields[4] = os.getuid() + 1
                    return os.stat_result(fields)
                return st

            monkeypatch.setattr(Path, "lstat", wrong_uid)
        elif case == "other_inode":
            alias.rename(other)
            alias.write_bytes(target.read_bytes())
        expected = (alias.stat().st_ino, target.stat().st_ino, target.read_bytes())
        assert work(s) and status(s) == ["failed"]
        assert (alias.stat().st_ino, target.stat().st_ino, target.read_bytes()) == expected
        assert not api(s, safety.state)["manual"]
        assert files(s) == [target]
        if case in ("third_link", "other_inode"):
            assert other.samefile(target)


@pytest.mark.parametrize("change", ["role", "alias", "directory", "content", "extra_link"])
def test_recheck_at_publication_without_removing_changed_name(tmp_path, monkeypatch, change):
    with closing(instance(tmp_path, monkeypatch, True)) as s:
        target, alias, _ = interrupt(s, monkeypatch)
        other = tmp_path / "keep"
        original = backups.prepare

        def prepare(*args, **kwargs):
            result = original(*args, **kwargs)
            assert result.interrupted
            if change == "role":
                execute(s, "UPDATE grants SET staff='admin'")
            elif change == "alias":
                alias.rename(other)
                alias.write_bytes(b"replacement")
            elif change == "directory":
                alias.parent.rename(other)
                alias.parent.mkdir(mode=0o700)
                (other / alias.name).rename(alias)
            elif change == "content":
                target.write_bytes(b"changed")
            else:
                os.link(target, other)
            return result

        monkeypatch.setattr(backups, "prepare", prepare)
        assert work(s)
        assert status(s) == ["cancelled" if change == "role" else "failed"]
        assert alias.exists() and target.exists()
        assert execute(s, "SELECT last_manual FROM safety_state") == [(None,)]
        if change == "role":
            assert not replies(s)
        if change == "alias":
            assert alias.read_bytes() == b"replacement" and other.samefile(target)


def test_second_interruption_before_commit_does_not_duplicate(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, False)) as s:
        target, alias, _ = interrupt(s, monkeypatch)
        unrelated = alias.parent / "untouched"
        unrelated.write_bytes(b"placeholder")
        original = backups.Backup.publish

        def stop_after_unlink(item):
            original(item)
            raise Interrupted

        with monkeypatch.context() as m:
            m.setattr(backups.Backup, "publish", stop_after_unlink)
            with pytest.raises(Interrupted):
                work(s)
        assert not alias.exists() and target.stat().st_nlink == 1
        assert status(s) == ["queued"] and work(s) and status(s) == ["done"]
        assert unrelated.read_bytes() == b"placeholder"
        assert files(s) == [target] and len(replies(s)) == 2
        record = json.loads(execute(s, "SELECT last_manual FROM safety_state")[0][0])
        assert record["at"] == iso(NOW)
