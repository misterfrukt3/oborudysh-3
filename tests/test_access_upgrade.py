"""Check the exact 017→022 conversion of consents and organisational details."""

import json
from contextlib import closing

import pytest
from test_gateway_recovery import build
from test_recovery_migrations import NOW, old_pilot

from app import safety, store
from app.common import fixture, packed
from tools import backup, gateway_recovery, recovery


def old_references(path, *, custom=False):
    with closing(store.connect(path)) as db:
        cfg = json.loads(db.execute("SELECT data FROM settings").fetchone()[0])
        cfg["departments"] = ["Видеоотдел", "Фотоотдел", "Дизайн", "Media Tech"]
        for key in ["faculties", "squads"]:
            cfg.pop(key, None)
        for key in ["faculty", "squad"]:
            cfg["sync"]["columns"].pop(key, None)
        if custom:
            cfg["sync"]["columns"]["unit"] = "Команда"
            cfg["departments"].append("Прод")
            cfg["faculties"] = ["Учебный факультет"]
        db.execute("UPDATE settings SET data=?,version=4", (packed(cfg),))
        # A custom form, historical entries and submitted text must not be renamed by string replacement.
        user = db.execute(
            "SELECT user_id FROM grants WHERE staff='senior' ORDER BY user_id LIMIT 1"
        ).fetchone()[0]
        profile = {
            "first": "Ирина",
            "last": "Ветрова",
            "org": ["Media BMSTU", "Другая"],
            "other": "Дизайн",
            "unit": ["Дизайн", "Фотоотдел"],
            "level": "Активист",
        }
        if custom:
            profile["unit"].append("Прод")
        db.execute(
            "UPDATE users SET verified=?,source='sheet',sheet_key='test_old',step='member',profile=?,sheet_snapshot=?,profile_version=3 WHERE id=?",
            (NOW, packed(profile), packed({**profile, "username": "sample"}), user),
        )
        db.execute(
            "INSERT INTO audit (actor,at,subject,event,detail) VALUES (?,?,?,?,?)",
            (user, NOW, user, "Профиль на момент решения", packed(profile)),
        )
        raw = fixture("organization")
        raw["header"] = raw["header"][:9]
        raw["rows"] = [r[:9] for r in raw["rows"]]
        for r in raw["rows"]:
            if r[0] == "r09":
                r[7] = ["Media Tech"]
            elif r[0] == "r10":
                r[7] = ["Media Tech", "Видеоотдел"]
            elif r[7] == ["Прод"]:
                r[7] = ["Дизайн"]
        if custom:
            raw["header"][7] = "Команда"
            raw["rows"][0][3] = "Образцова"
        db.execute("UPDATE mock_sheet SET data=?", (packed(raw),))
        db.execute(
            "INSERT INTO desk_presence VALUES(?,9,?,?,NULL,1,1,'[]',0)", (user, NOW - 60, NOW + 3600)
        )
    return raw, user, profile


def verify_changes(path, prior, *, custom, private=False):
    raw, user, profile = prior
    with closing(store.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(recovery.migrations())
        presence = db.execute("SELECT * FROM desk_presence WHERE user_id=?", (user,)).fetchone()
        assert tuple(presence) == (user, 10, NOW - 60, NOW + 3600, None, 0, 1, "[]", 0)
        row = db.execute("SELECT * FROM users WHERE id=?", (user,)).fetchone()
        current = {**profile, "unit": ["Прод", "Фотоотдел"]}
        assert json.loads(row["profile"]) == current
        assert json.loads(row["sheet_snapshot"]) == {**current, "username": "sample"}
        assert row["profile_version"] == 3 and row["verified"] == NOW and row["sheet_key"] == "test_old"
        assert (
            json.loads(db.execute("SELECT detail FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0])
            == profile
        )
        cfg = db.execute("SELECT * FROM settings").fetchone()
        assert cfg["version"] == 7
        cfg = json.loads(cfg["data"])
        assert cfg["departments"] == ["Фотоотдел", "Видеоотдел", "Прод", "Дизайн", "SMM", "VFX"]
        assert cfg["faculties"] == (
            ["Учебный факультет"] if custom else fixture("settings")["faculties"]
        )
        assert cfg["squads"] == fixture("settings")["squads"]
        assert cfg["sync"]["columns"]["unit"] == ("Команда" if custom else "Отделы")
        assert cfg["sync"]["columns"]["faculty"] == "Факультет"
        assert cfg["sync"]["columns"]["squad"] == "Отряд"
        assert json.loads(db.execute("SELECT data FROM mock_sheet").fetchone()[0]) == (
            raw if custom or private else fixture("organization")
        )
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("custom", [False, True])
def test_pre_upgrade_copy_hides_location_and_preserves_every_other_field(tmp_path, monkeypatch, custom):
    path = old_pilot(tmp_path, monkeypatch, 17)
    prior = old_references(path, custom=custom)
    name = safety.before_start(path)
    assert backup.verify(name)["report"]["version"] == 17
    store.setup(path, demo=True, now=NOW)
    safety.ready(path, name)
    verify_changes(path, prior, custom=custom)
    upgraded = backup.copy(name, "rehearsal", restore=True, migrate=True)
    verify_changes(upgraded, prior, custom=custom)
    # A second launch cannot clear an explicit, new opt-in.
    with closing(store.connect(path)) as db:
        db.execute("UPDATE desk_presence SET visible=1,version=version+1")
    store.setup(path, demo=True, now=NOW)
    with closing(store.connect(path)) as db:
        assert tuple(db.execute("SELECT visible,version FROM desk_presence").fetchone()) == (1, 11)
    with pytest.raises(ValueError, match="desk_presence"):
        backup.inspect_instance("pilot", against=name)


@pytest.mark.parametrize("custom", [False, True])
def test_private_stand_never_substitutes_a_training_sheet(tmp_path, custom):
    path = build(tmp_path, 17)
    prior = old_references(path, custom=custom)
    original = gateway_recovery.prepare(path)
    assert original is not None
    verify_changes(path, prior, custom=custom, private=True)
    with closing(store.connect(original)) as db:
        assert db.execute("SELECT visible FROM desk_presence").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("mutation", "column"),
    [
        ("UPDATE desk_presence SET willing=0", "desk_presence"),
        (
            "UPDATE users SET profile=json_set(profile,'$.other','Прод') WHERE profile IS NOT NULL",
            "users",
        ),
        ("UPDATE settings SET data=json_set(data,'$.requireNote',true)", "settings"),
        ("UPDATE mock_sheet SET data=json_set(data,'$.rows[0][3]','Чужая')", "mock_sheet"),
        ("UPDATE grants SET head=1", "grants"),
        (
            "INSERT INTO desk_form_versions SELECT id, 100 FROM users LIMIT 1",
            "desk_form_versions",
        ),
    ],
)
def test_a_rehearsed_upgrade_rejects_unexpected_changes(tmp_path, monkeypatch, mutation, column):
    path = old_pilot(tmp_path, monkeypatch, 17)
    old_references(path, custom=False)
    snap = backup._save("pilot", kind="manual")
    candidate = backup.copy(snap["name"], "candidate", restore=True, migrate=True)
    with closing(store.connect(candidate)) as db:
        db.execute(mutation)
    with pytest.raises(ValueError, match=column):
        backup.inspect_instance("candidate", against=snap["name"])


def test_custom_column_mappings_cannot_be_occupied_twice(tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, 17)
    old_references(path, custom=True)
    with closing(store.connect(path)) as db:
        cfg = json.loads(db.execute("SELECT data FROM settings").fetchone()[0])
        columns = cfg["sync"]["columns"]
        columns.update(unit="Факультет", org="Отряд")
        db.execute("UPDATE settings SET data=?", (packed(cfg),))
    snap = safety.before_start(path)
    store.setup(path, demo=True, now=NOW)
    safety.ready(path, snap)
    with closing(store.connect(path)) as db:
        migrated = json.loads(db.execute("SELECT data FROM settings").fetchone()[0])
    assert migrated["sync"]["columns"] == columns
    assert migrated["squads"] and migrated["faculties"] == cfg["faculties"]


@pytest.mark.parametrize("private", [False, True])
def test_upgrade_019_keeps_history_and_admin_grants_separate(tmp_path, monkeypatch, private):
    path = build(tmp_path, 19) if private else old_pilot(tmp_path, monkeypatch, 19)
    raw = fixture("organization")
    next(r for r in raw["rows"] if r[0] == "r09")[7] = ["Media Tech"]
    next(r for r in raw["rows"] if r[0] == "r10")[7] = ["Media Tech", "Видеоотдел"]
    cfg = fixture("settings")
    cfg["departments"] = ["Фотоотдел", "Media Tech", "Прод", "Видеоотдел"]
    with closing(store.connect(path)) as db:
        db.execute("UPDATE settings SET data=?,version=9", (packed(cfg),))
        db.execute("UPDATE mock_sheet SET data=?", (packed(raw),))
        people = db.execute("SELECT user_id FROM grants ORDER BY user_id LIMIT 2").fetchall()
        original = []
        for role, row in enumerate(people):
            uid = row[0]
            profile = {
                "org": ["Media BMSTU", "Другая"],
                "other": "Media Tech",
                "last": "Учебная",
                "first": "Анна",
                "level": "Стажёр",
                "unit": ["Видеоотдел", "Media Tech", "Фотоотдел"] if role else ["Media Tech"],
            }
            original.append(profile)
            db.execute(
                "UPDATE users SET verified=?,profile=?,sheet_snapshot=?,profile_version=7 WHERE id=?",
                (NOW, packed(profile), packed({**profile, "username": "demo"}), uid),
            )
            db.execute(
                "UPDATE grants SET staff=?,head=0,media_tech=? WHERE user_id=?",
                ("admin" if role else "none", role, uid),
            )
            db.execute(
                "INSERT INTO audit(actor,at,subject,event,detail) VALUES (?,?,?,?,?)",
                (uid, NOW, uid, "До обновления", packed(profile)),
            )
        grants = [tuple(r) for r in db.execute("SELECT * FROM grants ORDER BY user_id")]
    if private:
        snapshot = gateway_recovery.prepare(path)
        assert snapshot
        with closing(store.connect(snapshot)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 19
            assert (
                json.loads(db.execute("SELECT profile FROM users ORDER BY id LIMIT 1").fetchone()[0])
                == original[0]
            )
    else:
        snapshot = safety.before_start(path)
        store.setup(path, demo=True, now=NOW)
        safety.ready(path, snapshot)
    with closing(store.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(recovery.migrations())
        assert [tuple(r) for r in db.execute("SELECT * FROM grants ORDER BY user_id")] == [
            (*r[:3], int(r[1] != "none"), *r[4:]) for r in grants
        ]
        assert json.loads(db.execute("SELECT data FROM mock_sheet").fetchone()[0]) == (
            raw if private else fixture("organization")
        )
        assert db.execute("SELECT version FROM settings").fetchone()[0] == 11
        assert json.loads(db.execute("SELECT data FROM settings").fetchone()[0])["departments"] == [
            "Фотоотдел",
            "Видеоотдел",
            "Прод",
            "Дизайн",
            "SMM",
            "VFX",
        ]
        for role, row in enumerate(people):
            uid = row[0]
            active = {**original[role], "unit": ["Видеоотдел", "Фотоотдел"] if role else []}
            profile, sheet, version = db.execute(
                "SELECT profile,sheet_snapshot,profile_version FROM users WHERE id=?", (uid,)
            ).fetchone()
            assert json.loads(profile) == active and version == 7
            assert json.loads(sheet) == {**active, "username": "demo"}
            assert (
                json.loads(
                    db.execute(
                        "SELECT detail FROM audit WHERE subject=? ORDER BY id DESC LIMIT 1", (uid,)
                    ).fetchone()[0]
                )
                == original[role]
            )
