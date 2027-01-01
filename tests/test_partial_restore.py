"""12.05 · частичный приём и потерянное подтверждение доставки при восстановлении."""

import base64
import hashlib
import io
import json
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from uuid import uuid4

from PIL import Image

from app import bot_queue, bot_transport, service, store
from app.common import Problem, digest, iso
from tools import gateway_recovery as gateway
from tools import gateway_restore as restore
from tools import recovery

START = int(datetime(2027, 1, 5, 11, tzinfo=UTC).timestamp())
LINKS = bot_queue.Links(51)
STAFF, MEMBER = 1, 2


def seed(c):
    c.sql("INSERT INTO test_owner VALUES(1,?)", LINKS.bot_id)
    c.sql("INSERT INTO connected_instance(singleton,bot_id,created) VALUES(1,?,?)", LINKS.bot_id, c.now)
    for uid, role in [(STAFF, "senior"), (MEMBER, "none")]:
        actor = {"id": 60 + uid, "first_name": "Сотрудник" if uid == STAFF else "Участник"}
        c.sql("INSERT INTO test_guests VALUES(?,?,'manual')", actor["id"], c.now)
        assert store.create_user(c.db, actor, c.now) == uid
        c.sql(
            """UPDATE users SET verified=?,profile='{"unit":[],"level":"СО/ССФ","org":["СО"]}',source='manual',
                 step='member' WHERE id=?""",
            c.now,
            uid,
        )
        c.sql("UPDATE grants SET staff=? WHERE user_id=?", role, uid)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,items,status,created,updated,
             title,org,curator,approved_by,approved_at)
             VALUES(?,'equipment',?,?,'{"3":2}','approved',?,?,'Проверка','СО',?,?,?)""",
        MEMBER,
        c.now - 60,
        c.now + 10800,
        c.now - 600,
        c.now - 600,
        STAFF,
        STAFF,
        c.now - 300,
    )


def session(s, uid):
    # Fresh in-memory test credentials on every opening. Old sessions must be absent.
    token, csrf = uuid4().hex, uuid4().hex
    s.run(
        lambda c: c.sql(
            """INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport)
                             VALUES(?,?,?,?,'tg:memory')""",
            digest(token),
            uid,
            digest(csrf),
            c.wall + 86400,
        )
    )

    def post(path, body, key=None):
        return s.run(service.execute, token, "memory", csrf, "POST", path, body, key or uuid4().hex)

    return post


def capture(db):
    assert db.execute("PRAGMA user_version").fetchone()[0] == len(recovery.migrations())
    assert [r[0] for r in db.execute("PRAGMA integrity_check")] == ["ok"]
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    return {
        name: Counter(tuple(r) for r in db.execute(f'SELECT * FROM "{name}"'))
        for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
    }


def sql(s, query, *args):
    return s.run(lambda c: [tuple(r) for r in c.all(query, *args)])


def photo(post, version, purpose, color, **fields):
    data = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(data, "PNG")
    content = data.getvalue()
    uri = "data:image/png;base64," + base64.b64encode(content).decode()
    pid = post("work/1/photos", dict(image=uri, purpose=purpose, version=version, **fields))["number"]
    return pid, content


def local_ack(s):
    # Confirm earlier, unrelated notices locally, one per handover step.
    s.run(bot_queue.notices)
    item = s.run(bot_transport.claim, LINKS.bot_id)
    if item:
        job, payload = item
        s.run(bot_transport.finish, job, payload, "sent", 100 + job["id"])


def test_partial_return_restores_one_receipt_and_keeps_exchange_draft(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setattr(restore, "VAR", root)
    now = START
    base = root / "connected"
    base.mkdir(mode=0o700)
    dbpath = base / restore.FILE
    with closing(store.Store(dbpath, demo=False, clock=lambda: now, training_inventory=True)) as s:
        s.links = LINKS
        s.operations = True
        s.run(seed)
        staff, user = session(s, STAFF), session(s, MEMBER)
        units = [dict(id=i, model=3, number=i - 5) for i in (6, 7)]
        staff("work/1", dict(action="issue", version=1, units=units))
        local_ack(s)
        staff("work/1", dict(action="permit", version=2, until=iso(now + 300), place="Стойка"))
        local_ack(s)
        p1, b1 = photo(user, 3, "submit", "blue")
        p2, b2 = photo(user, 3, "submit", "red")
        user("work/1", dict(action="submit", version=3, photos=[p1, p2]))
        assert sql(s, "SELECT status FROM bookings") == [("returned",)]
        assert sql(s, "SELECT count(*) FROM holdings WHERE received IS NULL") == [(2,)]
        local_ack(s)
        now += 1800
        p3, b3 = photo(staff, 4, "receive", "green")
        action = dict(action="receive", version=4, units=[6], photos=[p3])
        action_key = uuid4().hex
        accepted = staff("work/1", action, action_key)
        assert accepted["version"] == 5
        draft, b4 = photo(staff, 5, "exchange", "yellow", old=7)
        assert sql(s, "SELECT status,closed_at FROM bookings") == [("issued", None)]
        event = json.loads(sql(s, "SELECT detail FROM work_events WHERE event='receive'")[0][0])
        assert event["submittedPhotos"] == [p1, p2] and event["photos"] == [p3]
        assert event["accepted"] == [6] and event["remaining"] == [7] and event["submittedAt"] == START
        s.run(bot_queue.notices)
        job, payload = s.run(bot_transport.claim, LINKS.bot_id)
        assert job["owner"] == MEMBER and job["kind"] == "notice"
        out = json.loads(job["body"])
        assert out["key"] == "booking:1:5:update"
        assert event["summary"] in payload["text"] and "закрыта" not in payload["text"].lower()
        assert payload["route"] == "booking/1"
        assert sql(s, "SELECT message FROM outbox WHERE id=?", out["id"]) == [(payload["text"],)]
        assert (
            "№1" in event["summary"].split("Осталось")[0]
            and "№2" in event["summary"].split("Осталось")[1]
        )
        assert sql(s, "SELECT status,attempts FROM bot_delivery WHERE id=?", job["id"]) == [
            ("sending", 1)
        ]
        original = s.run(lambda c: capture(c.db))
        assert len(original["sessions"]) == 2
        original["sessions"].clear()
        staff("backups", {})
        (archive,) = (base / "gateway-backups").glob("manual-*.sqlite")
    # Inspect the frozen queues before authorising an isolated candidate.
    original_hash = hashlib.sha256(dbpath.read_bytes()).digest()
    info = restore.check(archive.name, connected=True)
    assert (
        info.version == info.target == len(recovery.migrations())
        and info.queues["Telegram · sending"] == 1
    )
    assert info.sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()
    candidate = restore.stage(
        archive.name,
        connected=True,
        bot_id=LINKS.bot_id,
        sha256=info.sha256,
        queues_reviewed=info.review,
    )
    assert candidate.parent.parent == base / "gateway-restores"
    for path, marker in ((archive, gateway.ARCHIVE_ID), (candidate, store.APP_ID)):
        with gateway._readonly(path) as db:
            assert db.execute("PRAGMA application_id").fetchone() == (marker,)
            assert capture(db) == original
    now += 91
    with closing(store.Store(candidate, demo=False, clock=lambda: now)) as s:
        s.links = LINKS
        staff = session(s, STAFF)
        assert s.run(bot_transport.claim, LINKS.bot_id) is None
        delivery = "SELECT status,attempts,sent FROM bot_delivery WHERE id=?"
        assert sql(s, delivery, job["id"]) == [("check", 1, None)]
        assert sql(s, "SELECT delivered,discarded FROM outbox WHERE id=?", out["id"]) == [(None, None)]
        stored = sql(
            s, "SELECT result FROM operation_results WHERE user_id=? AND key=?", STAFF, action_key
        )
        assert len(stored) == 1 and json.loads(stored[0][0]) == accepted
        url = f"reports/transport/{job['id']}"
        review = dict(action="received", attempts=1)
        review_key = uuid4().hex
        resolved = staff(url, review, review_key)
        assert resolved["status"] == "sent"
        assert sql(s, delivery, job["id"]) == [("sent", 1, now)]
        assert sql(s, "SELECT delivered,discarded FROM outbox WHERE id=?", out["id"]) == [(now, None)]
        after = s.run(lambda c: capture(c.db))
        now += 60
        # A late response from the original attempt, followed by both client retries.
        s.run(bot_transport.finish, job, payload, "sent", 5)
        assert staff(url, review, review_key) == resolved
        try:
            staff(url, review)
        except Problem as exc:
            assert exc.status == 409
        else:
            raise AssertionError("A second manual acknowledgement was accepted")
        assert staff("work/1", action, action_key) == accepted
        try:
            staff("work/1", {**action, "units": [7]}, action_key)
        except Problem as exc:
            assert (exc.status, exc.code) == (409, "KEY_CONFLICT")
        else:
            raise AssertionError("Changed payload was accepted")
        s.run(bot_queue.notices)
        assert s.run(bot_transport.claim, LINKS.bot_id) is None
        assert s.run(lambda c: capture(c.db)) == after
        assert sql(s, "SELECT unit_id,received FROM holdings ORDER BY unit_id") == [
            (6, START + 1800),
            (7, None),
        ]
        assert sql(s, "SELECT status,version,closed_at FROM bookings") == [("issued", 5, None)]
        assert sql(s, "SELECT count(*) FROM work_events WHERE event='receive'") == [(1,)]
        assert sql(
            s,
            """SELECT p.id,p.picture,p.attached,h.unit_id FROM work_photos p
                         LEFT JOIN holdings h ON h.id=p.exchange_holding ORDER BY p.id""",
        ) == [(p1, b1, 4, None), (p2, b2, 4, None), (p3, b3, 5, None), (draft, b4, None, 7)]
    assert hashlib.sha256(dbpath.read_bytes()).digest() == original_hash
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == info.sha256
