"""Recovery and upgrades for the contents of an indivisible equipment model."""

import json
from contextlib import closing

import pytest
from test_recovery_migrations import old_pilot

from app import store
from tools import backup, recovery


@pytest.mark.parametrize(
    "parts",
    [
        [{"name": "Крепление", "quantity": True}],
        [{"name": "Опора", "quantity": 0}],
        [{"name": "Опора", "quantity": 1}, {"name": "опора", "quantity": 2}],
        [{"name": str(i) * 112, "quantity": 1} for i in range(5)],
        [None],
    ],
)
def test_invalid_contents_cannot_be_a_recovery_point(tmp_path, monkeypatch, parts):
    path = old_pilot(tmp_path, monkeypatch, 33)
    with closing(store.connect(path)) as db:
        db.execute("UPDATE model_contents SET parts=? WHERE model_id=8", (json.dumps(parts),))
        with pytest.raises(ValueError, match="состав комплекта"):
            recovery.check(db)
        with pytest.raises(ValueError, match="состав комплекта"):
            recovery.check_contents(db, 33)


def test_upgrade_only_creates_parts_for_the_original_training_model(tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, 30)
    with closing(store.connect(path)) as db:
        db.execute("UPDATE models SET name='Переименованный свет' WHERE id=8")
    previous = backup._save("pilot", kind="before")
    migrated = backup.copy(previous["name"], "changed", restore=True, migrate=True)
    with closing(store.connect(migrated)) as db:
        old = recovery.expected_upgrade(db, previous["report"], 33)
        before = recovery.check(db)
        assert before["tables"]["model_contents"]["rows"] == 1
        db.execute(
            "UPDATE model_contents SET parts=?", (json.dumps([{"name": "Иное", "quantity": 1}]),)
        )
        with pytest.raises(ValueError, match="model_contents"):
            recovery.compare(old, recovery.check(db), db)
    with closing(store.connect(path)) as db:
        db.execute("UPDATE models SET contents='Свой комплект' WHERE id=8")
    protected = backup._save("pilot", kind="before")
    other = backup.copy(protected["name"], "custom", restore=True, migrate=True)
    with closing(store.connect(other)) as db:
        assert recovery.check(db)["tables"]["model_contents"]["rows"] == 0
        assert db.execute("SELECT contents FROM models WHERE id=8").fetchone()[0] == "Свой комплект"
