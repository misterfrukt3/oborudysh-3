"""Учебный переход к старшему без сети и без личной базы шлюза."""

from uuid import uuid4

import pytest

from app import phone, service
from app.common import Problem, timestamp
from tools import backup


class Room:
    def __init__(self, path):
        self.path = path
        self.binding = uuid4().hex
        self.secret = uuid4().hex
        self.open()

    def open(self):
        self.store = phone.open_room(self.path, lambda: timestamp("2027-01-18T09:00:00+03:00"))

    def switch(self, alias=phone.AVAILABLE_SENIOR):
        chosen = self.store.run(phone.select_fixture, alias, False, self.binding, self.secret)
        self.session = chosen["session"]
        return chosen["boot"]

    def request(self, path, body=None):
        return self.store.run(
            service.execute,
            self.session,
            "phone",
            self.binding,
            "GET" if body is None else "POST",
            path,
            body or {},
            uuid4().hex,
        )

    def manage(self, uid, **changes):
        path = f"people/{uid}"
        person = self.request(path)
        return self.request(
            path + "/actions", dict(version=person["version"], reason="Проверка", **changes)
        )

    def staff(self, uid, staff):
        return self.manage(uid, action="rights", staff=staff, head=False)


@pytest.fixture
def room(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    test_room = Room(tmp_path / "phone-aaaaaaaaaaaaaaaa.sqlite")
    try:
        yield test_room
    finally:
        test_room.store.close()


def test_shortcut_uses_current_grants_even_after_reopening_and_resets_only_when_confirmed(room):
    irina = room.switch("senior")["me"]["id"]
    olga = room.switch("admin")["me"]["id"]
    maxim = room.switch("second")["me"]["id"]
    assert room.switch()["phoneRole"] == "second"  # часы открывает тот же действующий старший
    room.staff(irina, "admin")
    assert not room.switch("senior")["rights"]["senior"]
    assert room.switch()["phoneRole"] == "second"
    room.staff(olga, "senior")
    room.staff(maxim, "none")
    room.store.close()
    room.open()
    generation = room.switch("member")["training"]["generation"]
    selected = room.switch()
    assert selected["phoneRole"] == "admin" and selected["rights"]["senior"]
    assert selected["training"]["generation"] == generation
    clock = room.request("training")
    assert clock["resettable"]
    for action in (
        {"action": "rights", "staff": "admin", "head": False},
        {"action": "archive"},
        {"action": "restrict", "scopes": ["account"]},
    ):
        with pytest.raises(Problem) as failure:
            room.manage(olga, **action)
        assert failure.value.status == 409
    with pytest.raises(Problem) as failure:
        room.request("training/reset", {"version": clock["version"], "confirm": False})
    assert failure.value.status == 422
    assert room.switch()["training"]["generation"] == generation
    assert room.request("training/reset", {"version": clock["version"], "confirm": True})["fresh"]
    restored = room.switch()
    assert restored["phoneRole"] == "senior" and restored["training"]["generation"] != generation


def test_shortcut_opens_required_rules_without_granting_rights_or_resetting_the_room(room):
    start = room.switch()
    document = next(d for d in start["rules"] if d["id"] == "equipment")
    room.request(
        "settings/rules/equipment",
        dict(version=document["version"], required=True, summary="Обновление", body="Новые правила"),
    )
    pending = room.switch()
    assert pending["stage"] == "rules" and not pending["rights"]["senior"]
    with pytest.raises(Problem) as failure:
        room.request("training")
    assert failure.value.status == 403
    second = room.switch("second")
    room.request(
        "registration/actions",
        dict(
            action="accept",
            version=second["me"]["version"],
            versions={d["id"]: d["version"] for d in second["rules"]},
        ),
    )
    room.switch("member")
    selected = room.switch()
    assert selected["phoneRole"] == "second" and selected["rights"]["senior"]
    assert selected["training"]["generation"] == start["training"]["generation"]
    assert room.request("training")["resettable"]
