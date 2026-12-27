"""Б5.5. Вымышленные брони, однопиксельные PNG и ссылки на образцы чата."""

from contextlib import closing
from hashlib import sha256

import pytest

from app import store, talk_actions, talk_delivery, work_common, work_media
from app.common import packed
from tools import backup, recovery

NOW = 1_800_000_000
OLD = NOW - 367 * 86400
ISSUE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQ0KgAAAD8ALFfBm0vAAAAAElFTkSuQmCC"
)
DRAFT = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGOYoFEBAAJ8ATGr/pMtAAAAAElFTkSuQmCC"
)


def issue(c):
    # Локальные ключи демо-участников из store.seed. Выдаёт 3, получает 6, принимает 4.
    n = c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,items,
            status,curator,approved_by,approved_at) VALUES(6,'equipment',?,?,?,?,'Тест','СО',
            '{"1":1}','approved',3,3,?)""",
        c.now,
        c.now + 1800,
        c.now - 3600,
        c.now - 60,
        c.now - 60,
    ).lastrowid
    c.signed_in(6)
    talk_actions.chat(c, n, {"action": "send", "version": 0, "photos": [6]})
    c.signed_in(3)
    b = c.one("SELECT * FROM bookings WHERE id=?", n)
    photo = work_media.stage(c, b, {"purpose": "issue", "image": ISSUE})["number"]
    c.sql(
        "INSERT INTO holdings(booking_id,unit_id,issuer,issued,data) VALUES(?,1,3,?,?)",
        n,
        c.now,
        packed({"photos": [photo]}),
    )
    work_common.operation(
        c, b, "issue", photos=[photo], changes={"status": "issued", "issue_at": c.now}
    )
    c.sql("UPDATE bookings SET receiver=4 WHERE id=?", n)
    c.signed_in(4)
    return c.one("SELECT * FROM bookings WHERE id=?", n)


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    monkeypatch.setattr(recovery, "time", lambda: NOW)
    path = tmp_path / "pilot.sqlite"
    store.setup(path, demo=True, now=OLD - 86400)
    with closing(store.connect(path)) as db:
        c = store.Context(db, OLD, demo=True)
        c.sql("UPDATE units SET place='Шкаф А',inventory='ТЕСТ-1',photo=? WHERE id=1", ISSUE)
        c.sql("UPDATE models SET guide='Включить питание', photo=? WHERE id=1", DRAFT)
        c.sql("""INSERT INTO kits(user_id,name,items,published) VALUES(6,'Личный','{"1":1}',0)""")
        old = issue(c)
        c.now += 1800
        c.sql("UPDATE holdings SET received=?,receiver=4 WHERE booking_id=?", c.now, old["id"])
        work_common.operation(c, old, "receive", changes={"status": "closed"})
        c.now = NOW
        c.sql("INSERT INTO desk_presence VALUES(4,1,?,?,NULL,0,1,'[]',0)", NOW, NOW + 3600)
        active = issue(c)
        work_media.stage(c, active, {"purpose": "receive", "image": DRAFT})
        work_media.tick(c)
        thread = c.one("SELECT * FROM talk_threads WHERE booking_id=?", old["id"])
        closed = c.one("SELECT * FROM bookings WHERE id=?", old["id"])
        assert talk_delivery.expire_media(c, thread, closed)
    return path


def test_recover_photos_and_booking_links(pilot):
    backup.copy("pilot", "snapshot")
    with closing(store.connect(pilot)) as db:
        db.execute("UPDATE work_photos SET picture=x'00'")
    restored = backup.copy("snapshot", "restored", restore=True)
    with closing(store.connect(restored)) as db:
        c = store.Context(db, NOW, demo=True)
        c.signed_in(4)
        b = c.one("SELECT * FROM bookings WHERE status='issued'")
        photo = c.one(
            """SELECT p.id FROM work_photos p JOIN holdings h ON h.booking_id=p.booking_id
               JOIN work_events e ON e.booking_id=p.booking_id AND e.version=p.attached
               WHERE h.received IS NULL AND e.actor=p.owner AND e.event=p.purpose
                 AND json_extract(h.data,'$.photos[0]')=p.id
                 AND json_extract(e.detail,'$.photos[0]')=p.id"""
        )[0]
        assert work_media.photo(c, b, photo)["image"] == ISSUE
        (draft,) = work_media.metadata(c, b, "receive")
        assert work_media.photo(c, b, draft)["image"] == DRAFT
        assert c.one("SELECT count(*) FROM work_photos")[0] == 2
        assert c.one("SELECT count(*) FROM work_events WHERE event='issue'")[0] == 2
        chat = c.all("""SELECT t.booking_id,p.sample,p.removed FROM talk_photos p
            JOIN talk_messages m ON p.message=m.id JOIN talk_threads t ON t.id=m.thread
            ORDER BY t.booking_id""")
        assert [tuple(r) for r in chat] == [(1, None, NOW), (b["id"], 6, None)]
        stock = c.one(
            """SELECT u.inventory,u.place,u.photo,m.guide,m.photo FROM holdings h
            JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id
            JOIN kits k ON k.user_id=? AND k.published=0 AND json_extract(k.items,'$.1')=1
            WHERE h.booking_id=? AND m.id=1""",
            b["user_id"],
            b["id"],
        )
        assert tuple(stock) == ("ТЕСТ-1", "Шкаф А", ISSUE, "Включить питание", DRAFT)
        shift = c.one(
            """SELECT p.user_id,p.until_at FROM task_transferred t JOIN desk_presence p
               ON p.user_id=t.successor WHERE t.booking_id=? AND t.slot='receiver' AND t.previous=3""",
            b["id"],
        )
        assert b["receiver"] == 4
        assert tuple(shift) == (b["receiver"], NOW + 3600)
        assert [
            tuple(r) for r in c.all("SELECT uid,amount FROM report_scores WHERE booking=1 ORDER BY uid")
        ] == [(3, 10), (4, 10)]
        assert not c.all("PRAGMA foreign_key_check")


BROKEN = work_media.png(ISSUE)[:-1]


@pytest.mark.parametrize(
    ("sql", "args"),
    [
        ("UPDATE work_photos SET fingerprint=? WHERE attached IS NULL", ("0" * 64,)),
        (
            "UPDATE work_photos SET picture=?,fingerprint=? WHERE attached IS NOT NULL",
            (BROKEN, sha256(BROKEN).hexdigest()),
        ),
        ("UPDATE units SET photo='data:image/png;base64,AAAA' WHERE id=1", ()),
        ("UPDATE models SET photo='data:image/png;base64,!' WHERE id=1", ()),
        ("UPDATE talk_photos SET sample=7 WHERE removed IS NULL", ()),
        ("UPDATE work_photos SET owner=6 WHERE attached IS NOT NULL", ()),
    ],
    ids=["draft-hash", "truncated-png", "unit-signature", "model-base64", "chat-sample", "event-actor"],
)
def test_refuse_damaged_source_photo(pilot, sql, args):
    with closing(store.connect(pilot)) as db:
        assert db.execute(sql, args).rowcount == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
    with pytest.raises(ValueError):
        backup.copy("pilot", "snapshot")
    assert not (pilot.parent / "backups" / "snapshot.sqlite").exists()


def test_recently_closed_booking_still_requires_photo(pilot):
    with closing(store.connect(pilot)) as db:
        db.execute("UPDATE bookings SET closed_at=?,status='closed' WHERE status='issued'", (NOW,))
        assert db.execute("DELETE FROM work_photos WHERE attached IS NOT NULL").rowcount == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
    with pytest.raises(ValueError, match="Фото"):
        backup.copy("pilot", "incomplete")
