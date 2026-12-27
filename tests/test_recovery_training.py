"""Training clock and reset in a local snapshot. All databases use pytest's private folder."""

import hashlib
from contextlib import closing
from secrets import token_hex

import pytest
from test_recovery_migrations import IMAGE

from app import auth, service, store, work_media
from app.common import Problem
from tools import backup, recovery

NOW = 1_800_000_000
DAY = 86400


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    monkeypatch.setattr(recovery, "time", lambda: NOW)
    with closing(store.Store(tmp_path / "pilot.sqlite", demo=True, clock=lambda: NOW)) as instance:
        yield instance


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM training",
        "UPDATE training SET offset_sec='abc'",
        "UPDATE training SET offset_sec=-1",
        "UPDATE training SET offset_sec=366*86400+1",
        "UPDATE training SET version=0",
        "UPDATE training SET version=1.5",
        "UPDATE training SET generation=''",
        "UPDATE training SET generation=replace(hex(zeroblob(16)),'0','x')",
    ],
)
def test_invalid_training_clock_is_not_a_recovery_point(pilot, change):
    snapshot = backup.copy("pilot", "valid")
    with closing(store.connect(pilot.path)) as db:
        db.execute(change)
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError, match="training"):
        backup.copy("pilot", "invalid")
    assert not list(snapshot.parent.glob("invalid.*"))
    assert backup.verify("valid")["report"]["tables"]["training"]["rows"] == 1


def test_private_booking_targets_block_local_snapshots(pilot):
    with closing(store.connect(pilot.path)) as db:
        db.execute("INSERT INTO telegram_inbox(bot_id,update_id,received) VALUES(7,8,9)")
        db.execute("INSERT INTO telegram_booking_links VALUES(7,8,1)")
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
    with pytest.raises(ValueError, match="вымышленными"):
        backup.copy("pilot", "private")
    assert not list((pilot.path.parent / "backups").glob("private.*"))


def login(instance):
    key = token_hex(24)
    raw = auth.sign_fixture(key, auth.ACTORS["senior"], NOW)
    return instance.run(auth.login, {"initData": raw, "transport": "memory"}, key)[0]


def post(instance, session, action, body, key):
    return instance.run(
        service.execute,
        session["token"],
        "memory",
        session["csrf"],
        "POST",
        "training/" + action,
        body,
        key,
    )


def test_restore_pre_reset_snapshot_and_replay_last_clock_command(pilot, monkeypatch):
    session = login(pilot)
    last = None
    for version in range(1, 9):
        key = token_hex(16)
        body = {"target": "tomorrow", "version": version}
        last = post(pilot, session, "advance", body, key)
    with closing(store.connect(pilot.path)) as db:
        row = tuple(db.execute("SELECT * FROM training").fetchone())
        assert row[:3] == (1, 8 * DAY, 9)
        assert db.execute("SELECT due FROM safety_state").fetchone()[0] == NOW + 7 * DAY
        assert not db.execute("SELECT last_weekly FROM safety_state").fetchone()[0]
        assert db.execute("SELECT count(*) FROM operation_results").fetchone()[0] == 8
    reset = {"version": 9, "confirm": True}
    with monkeypatch.context() as broken:

        def fail(*args, **kwargs):
            raise OSError("Имитируем ошибку публикации")

        broken.setattr(backup, "_publish", fail)
        with pytest.raises(Problem) as e:
            post(pilot, session, "reset", reset, token_hex(16))
        assert e.value.status == 503
    assert pilot.run(lambda c: tuple(c.training)) == row
    assert post(pilot, session, "reset", reset, token_hex(16))["fresh"]
    fresh = pilot.run(lambda c: tuple(c.training))
    assert fresh[:3] == (1, 0, 1) and fresh[3] != row[3]
    assert not pilot.run(lambda c: c.one("SELECT 1 FROM sessions"))
    (saved,) = backup._history("pilot", "manual")
    path = backup.copy(saved["name"], "restored", restore=True)
    with closing(store.Store(path, demo=True, clock=lambda: NOW)) as restored:
        assert backup.inspect_instance("restored", against=saved["name"]) == saved["report"]
        assert restored.run(lambda c: (tuple(c.training), c.wall, c.now)) == (row, NOW, NOW + 8 * DAY)
        with pytest.raises(Problem) as expired:
            post(restored, session, "advance", body, key)
        assert expired.value.status == 401
        renewed = login(restored)
        assert post(restored, renewed, "advance", body, key) == last
        assert restored.run(lambda c: tuple(c.training)) == row
        assert restored.run(lambda c: c.one("SELECT count(*) FROM operation_results")[0]) == 8


@pytest.fixture
def expired_booking(pilot):
    # The upload expired in the pilot even though less than one wall year elapsed.
    at = NOW - 350 * DAY
    with closing(store.connect(pilot.path)) as db:
        db.execute("UPDATE training SET offset_sec=?, version=2", (16 * DAY,))
        db.execute(
            """INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
               VALUES(6,'626',1,12,1,?,'Тест','Пример','closed',?)""",
            (at, at),
        )
        db.execute("""INSERT INTO work_events VALUES(1,1,'studio',3,?,'{"photos":[1]}')""", (at,))
        picture = work_media.png(IMAGE)
        db.execute(
            """INSERT INTO work_photos(booking_id,owner,purpose,added,fingerprint,picture,attached)
                    VALUES(1,3,'studio',?,?,?,1)""",
            (at, hashlib.sha256(picture).hexdigest(), picture),
        )
    return pilot


def test_retention_uses_training_clock_for_closed_events_only(expired_booking):
    pilot = expired_booking
    pilot.run(work_media.tick)
    assert not pilot.run(lambda c: c.one("SELECT 1 FROM work_photos"))
    backup.copy("pilot", "expired")
    assert backup.verify("expired")["report"]["tables"]["work_events"]["rows"] == 1
    with closing(store.connect(pilot.path)) as db:
        db.execute("UPDATE bookings SET closed_at=NULL,status='approved'")
    with pytest.raises(ValueError, match="Фото"):
        backup.copy("pilot", "missing")


@pytest.mark.parametrize("linked", [False, True])
def test_unresolved_case_protects_old_photos_until_a_decision(expired_booking, linked):
    pilot = expired_booking
    at = NOW - 350 * DAY
    with closing(store.connect(pilot.path)) as db:
        db.execute(
            """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description)
                    VALUES(1,1,?,3,'studio','Тест')""",
            (at,),
        )
        if linked:
            db.execute(
                """INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org)
                        VALUES(6,'626',13,14,1,?,'Связанная','Пример')""",
                (at,),
            )
            db.execute(
                """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description,related)
                        VALUES(2,1,?,3,'studio','Связанная',1)""",
                (at,),
            )
            db.execute("UPDATE work_cases SET resolved=?,related=2 WHERE id=1", (at,))
    pilot.run(work_media.tick)
    backup.copy("pilot", "protected")
    assert backup.verify("protected")["report"]["photos"]["attached"] == 1
    with closing(store.connect(pilot.path)) as db:
        assert db.execute("DELETE FROM work_photos").rowcount == 1
    with pytest.raises(ValueError, match="Фото"):
        backup.copy("pilot", "missing")
    with closing(store.connect(pilot.path)) as db:
        db.execute(
            """INSERT INTO work_decisions(case_id,actor,at,verdict,reason)
                    SELECT id,3,?,'reopen','Повторный разбор после истечения срока'
                    FROM work_cases WHERE resolved IS NULL""",
            (NOW + 16 * DAY,),
        )
    backup.copy("pilot", "late")
    assert backup.verify("late")["report"]["tables"]["work_events"]["rows"] == 1
