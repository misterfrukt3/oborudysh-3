"""Independent data comparison, including the actual BLOB bytes and the new queues."""

import hashlib
import io
import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing

import pytest
from PIL import Image
from test_bot_ops import (
    NOW,
    PERSON,
    accept,
    enrol,
    execute,
    files,
    instance,
    replies,
    status,
    update,
    work,
)

from app import bot_ops_backup as backups
from app import store
from tools import gateway_recovery as gateway
from tools import recovery


def picture():
    stream = io.BytesIO()
    Image.new("RGB", (4, 3), (10, 70, 120)).save(stream, "JPEG")
    return stream.getvalue()


def populate(db, uid, version):
    db.execute(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,created,updated)
           VALUES(?,'626',1,2,'Тест','Пример',?,?)""",
        (uid, NOW, NOW),
    )
    db.execute(
        """INSERT INTO report_scores(id,uid,label,at,booking,kind,amount,rate,reason)
           VALUES('example',?,'Пример',?,1,'example',1000,1,'Тест')""",
        (uid, NOW),
    )
    db.execute("UPDATE training SET offset_sec=777, version=2")
    db.execute(
        """INSERT INTO talk_threads(owner,topic,title,anonymous,origin,created)
           VALUES(?,'question','Тема',0,'app',?)""",
        (uid, NOW),
    )
    db.execute(
        """INSERT INTO talk_messages(public_id,thread,sender,name,role,at,body,private,source)
           VALUES(1,1,?,'Пример','member',?,'Тест',0,'app')""",
        (uid, NOW),
    )
    db.execute("INSERT INTO talk_photos(message,slot,sample) VALUES(1,1,3)")
    if version >= 21:
        raw = picture()
        digest = hashlib.sha256(raw).hexdigest()
        db.execute("INSERT INTO talk_media_route VALUES(1,-3)")
        db.execute("INSERT INTO talk_photos(message,slot) VALUES(1,2)")
        db.execute(
            """INSERT INTO talk_media(owner,thread,private,added,photo,fingerprint,picture)
               VALUES(?,1,0,?,2,?,?),(?,1,0,?,NULL,?,?)""",
            (uid, NOW, digest, raw, uid, NOW, digest, raw),
        )
        for slot in (3, 4):
            db.execute("INSERT INTO talk_photos(message,slot,delivered) VALUES(1,?,?)", (slot, NOW))
            db.execute(
                """INSERT INTO talk_media(
                    owner,thread,private,added,photo,fingerprint,channel,remote_id,remote_file,secret,state)
                   VALUES(?,1,0,?,?,?,-3,?,'synthetic_reference',?,'stored')""",
                (uid, NOW, slot, digest, slot, "0" * 64),
            )
        db.execute("UPDATE talk_photos SET removed=? WHERE id=4", (NOW,))
        assert db.execute("SELECT count(*) FROM talk_media_cleanup").fetchone()[0] == 1
    if version >= 22:
        db.execute("INSERT INTO directory_links VALUES('synthetic',?)", (PERSON,))
    if version >= 23:
        db.execute(
            """INSERT INTO bot_delivery(code,kind,chat,owner,gate,body,created)
               VALUES('example','reply',?,?,'senior','{}',?)""",
            (PERSON, uid, NOW),
        )
        db.execute("INSERT INTO bot_cards VALUES(-1,1,88,2,1)")
        db.execute("INSERT INTO bot_choices VALUES('example',?,'[]',?)", (PERSON, NOW + 360))
        db.execute(
            "INSERT INTO bot_exchange(code,owner,kind,created) VALUES('sample',?,'scoresync',?)",
            (uid, NOW),
        )
    if version >= 25:
        db.execute("INSERT INTO report_alerts VALUES(1,'curator',3,2)")


def rows(db):
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
    return {t: Counter(tuple(r) for r in db.execute(f'SELECT * FROM "{t}"')) for t in tables}


def sealed_reference(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        before = rows(db)
    assert before["sessions"]
    before["sessions"].clear()
    return before


@pytest.mark.parametrize("connected", [False, True])
def test_exact_restore_while_writing(tmp_path, monkeypatch, connected):
    with closing(instance(tmp_path, monkeypatch, connected)) as s:
        version = len(recovery.migrations())
        s.run(lambda c: populate(c.db, s.actor, version))
        assert accept(s, update())
        before = sealed_reference(s.path)
        copy = backups._copy

        def concurrent(db, path):
            execute(s, "UPDATE talk_messages SET body='Позже'")
            execute(s, "UPDATE report_scores SET amount=2000")
            copy(db, path)

        monkeypatch.setattr(backups, "_copy", concurrent)
        assert work(s) and status(s) == ["done"]
        (archive,) = files(s)
        assert archive.name.endswith(hashlib.sha256(archive.read_bytes()).hexdigest() + ".sqlite")
        assert "synthetic_reference" not in str(replies(s))
        assert not any(archive.parent.glob(".ops-*"))
        restored = tmp_path / "restored" / "telegram-test.sqlite"
        restored.parent.mkdir()
        shutil.copyfile(archive, restored)
        with pytest.raises(gateway.UpgradeError):
            gateway.prepare(restored, connected=connected)
        with pytest.raises(RuntimeError):
            store.setup(restored, demo=False, now=NOW, training_inventory=True)
        with closing(sqlite3.connect(restored)) as db:
            assert db.execute("PRAGMA application_id").fetchone() == (gateway.ARCHIVE_ID,)
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("PRAGMA user_version").fetchone()[0] == version
            assert rows(db) == before
            assert db.execute("SELECT picture FROM talk_media WHERE photo=2").fetchone() == (picture(),)
        assert execute(s, "SELECT body FROM talk_messages") == [("Позже",)]
        assert execute(s, "SELECT amount FROM report_scores") == [(2000,)]
        assert execute(s, "SELECT count(*) FROM sessions") == [(1,)]


@pytest.mark.parametrize("old", range(20, 30))
def test_gateway_migration_preserves_values(old, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    scripts = recovery.migrations()
    root = tmp_path / "old"
    dest = root / "app" / "migrations"
    dest.mkdir(parents=True)
    for name, text in scripts[:old]:
        (dest / name).write_text(text, encoding="utf-8")
    path = tmp_path / "telegram-test.sqlite"
    with monkeypatch.context() as m:
        m.setattr(store, "ROOT", root)
        store.setup(path, demo=False, now=NOW, training_inventory=True)
        with closing(store.connect(path)) as db:
            uid = enrol(db)
            populate(db, uid, old)
            if old < 22:
                db.execute(
                    """UPDATE settings SET data=json_set(data,'$.departments',json('["Прод","Резерв"]'))"""
                )
    before = sealed_reference(path)
    backup = gateway.prepare(path)
    assert backup and backup.parent == tmp_path / "gateway-backups"
    with closing(sqlite3.connect(backup)) as saved:
        assert rows(saved) == before
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(scripts)
        current = rows(db)
        assert current.get("sessions") == Counter()
        for table, expected in before.items():
            if old < 22 and table in ("grants", "settings"):
                continue
            if table == "report_exports" and old < 30:
                expected = Counter({(*row, None): count for row, count in expected.items()})
            assert current[table] == expected, table
        assert db.execute("SELECT staff,media_tech FROM grants").fetchall() == [("senior", 1)]
        if old < 22:
            config = json.loads(db.execute("SELECT data FROM settings").fetchone()[0])
            assert "Дизайн" in config["departments"] and "Резерв" in config["departments"]
        assert {
            "bot_choices",
            "bot_delivery",
            "bot_cards",
            "bot_exchange",
            "connected_instance",
        } <= current.keys()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE talk_media SET picture=X'00' WHERE photo=2",
        "UPDATE talk_media SET picture=X'00' WHERE photo IS NULL",
        "UPDATE talk_media SET secret='synthetic-internal' WHERE state='stored'",
        "DELETE FROM talk_media WHERE photo=2",
        "UPDATE talk_media SET private=1 WHERE photo=2",
    ],
)
def test_corrupt_media_cannot_be_confirmed(damage, tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch)) as s:
        s.run(lambda c: populate(c.db, s.actor, len(recovery.migrations())))
        execute(s, damage)
        assert accept(s, update()) and work(s)
        assert status(s) == ["failed"] and not files(s)
        assert accept(s, update("/checks", 2)) and work(s)
        assert "проверка не пройдена" in replies(s)[-1]
        assert "synthetic-internal" not in str(replies(s))
