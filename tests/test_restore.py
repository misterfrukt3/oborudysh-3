import sqlite3
from contextlib import closing

import pytest

from app import auth
from app.store import Store
from tools import backup


def test_online_copy_restore_with_session_invalidation(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    live = Store(tmp_path / "local.sqlite", demo=True)
    try:
        raw = auth.sign_fixture("fiction", auth.ACTORS["anna"], int(live.clock()))
        live.run(auth.login, {"initData": raw}, "fiction")
        live.run(lambda c: c.audit(None, "До копирования"))
        with closing(sqlite3.connect(live.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE users SET first_name='Не завершено'")
            backup.copy("local", "snapshot")
            writer.commit()
        live.run(lambda c: c.audit(None, "После копирования"))
        restored = Store(backup.copy("snapshot", "restored", restore=True), demo=True)
        try:
            assert not restored.run(lambda c: c.one("SELECT 1 FROM sessions"))
            assert live.run(lambda c: c.one("SELECT 1 FROM sessions"))
            assert not restored.run(
                lambda c: c.one("SELECT 1 FROM users WHERE first_name='Не завершено'")
            )
            assert [x["event"] for x in restored.run(lambda c: c.all("SELECT event FROM audit"))] == [
                "До копирования"
            ]
            assert live.run(lambda c: c.one("SELECT count(*) FROM audit")[0]) == 2
        finally:
            restored.close()
        with pytest.raises(ValueError, match="уже есть"):
            backup.copy("snapshot", "local", restore=True)
    finally:
        live.close()


@pytest.mark.parametrize("name", ["../other", "/dev/null", "telegram-test", "old.db", "other/side"])
def test_refuse_arbitrary_files(name, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    with pytest.raises(ValueError):
        backup.copy(name, "copy")
    assert not list(tmp_path.iterdir())


def test_reject_links_foreign_schema_and_test_bot_db(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    with closing(sqlite3.connect(tmp_path / "foreign.sqlite")) as db:
        db.execute("CREATE TABLE unrelated(a INTEGER)")
    with pytest.raises(ValueError, match="отличается"):
        backup.copy("foreign", "copy")
    (tmp_path / "link.sqlite").symlink_to(tmp_path / "foreign.sqlite")
    with pytest.raises(ValueError, match="ссылкой"):
        backup.copy("link", "copy")
    s = Store(tmp_path / "stand.sqlite", demo=False)
    try:
        s.run(lambda c: c.sql("INSERT INTO test_owner VALUES(1,111)"))
        with pytest.raises(ValueError, match="вымышленными"):
            backup.copy("stand", "copy")
    finally:
        s.close()
    assert not (tmp_path / "backups" / "copy.sqlite").exists()
