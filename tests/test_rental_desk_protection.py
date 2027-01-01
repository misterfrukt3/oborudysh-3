"""19.06. Перенос визита и согласие с новым временем сохраняют назначение в рубке."""

import pytest
from test_reports import TestBed, at
from test_studio_replans import act, card, reserve, slot

DESK = "/tasks/desk"
OWNERS = {"opener": "admin", "receiver": "senior"}


@pytest.fixture
def shift(tmp_path):
    db = TestBed(tmp_path / "desk.sqlite")
    try:
        for actor in ("admin", "senior", "tech"):
            db.request(
                actor,
                DESK,
                {
                    "version": db.request(actor, DESK)["version"],
                    "action": "presence",
                    "until": "20:00" if actor == "tech" else "17:00",
                },
            )
        yield db
    finally:
        db.store.close()


def visit(db, actor, r, name):
    desk = db.request(actor, DESK)
    [v] = [v for v in desk["visits"] if v["number"] == r["number"] and v["slot"] == name]
    command = {
        "action": "claim",
        "version": desk["version"],
        "visits": [{"key": v["key"], "signature": v["signature"]}],
        "accept": True,
    }
    return v, command


def claim(db, actor, r, name):
    v, command = visit(db, actor, r, name)
    assert not v["reason"]
    assert db.request(actor, DESK, command)["count"] == 1
    return card(db, actor, r)


def protected(db, r, name, owner):
    # Актуальная подпись и согласие с пересечением не заменяют явную передачу.
    v, command = visit(db, "tech", r, name)
    assert v["owner"] == db.ids[owner] and "явная передача" in v["reason"]
    db.request("tech", DESK, command, status=409)
    assert card(db, "senior", r)["version"] == r["version"]


def start(db, *, receiver_at_desk="senior"):
    r = reserve(db, "member", {**slot("equipment", at(14), at(16)), "items": {"1": 1}})
    r = act(db, "senior", r, "approve" if receiver_at_desk else "approve_take")
    r = claim(db, "admin", r, "opener")
    return claim(db, receiver_at_desk, r, "receiver") if receiver_at_desk else r


@pytest.mark.parametrize("moved", ["opener", "receiver"])
@pytest.mark.parametrize("first,second", [("opener", "receiver"), ("receiver", "opener")])
def test_one_time_change_preserves_both_desk_claims_in_either_confirmation_order(
    shift, moved, first, second
):
    db = shift
    r = start(db)
    times = (at(14, 30), at(16)) if moved == "opener" else (at(14), at(16, 30))
    r = act(db, "member", r, "edit", **slot("equipment", *times))
    assert card(db, "member", r)["status"] == "pending"
    r = act(db, "senior", r, "approve")
    for pending in ((first, second), (second,), ()):
        assert set(card(db, "member", r)["reconfirm"]) == set(pending)
        for name, owner in OWNERS.items():
            protected(db, r, name, owner)
        if pending:
            name = pending[0]
            r = act(db, OWNERS[name], r, "confirm", slot=name, accept=True)


def test_only_the_desk_assignment_stays_protected_when_an_offer_is_accepted(shift):
    db = shift
    r = start(db, receiver_at_desk=None)
    r = act(
        db,
        "admin",
        r,
        "propose",
        reason="Сдвинем приём",
        options=[slot("equipment", at(14), at(16, 30))],
    )
    r = act(db, "member", r, "accept_offer", index=0)
    r = act(db, "senior", r, "approve")
    assert card(db, "member", r)["reconfirm"] == ["receiver"]
    r = act(db, "senior", r, "confirm", slot="receiver", accept=True)
    protected(db, r, "opener", "admin")
    r = claim(db, "tech", r, "receiver")
    protected(db, r, "opener", "admin")


@pytest.mark.parametrize("refuse", [False, True])
def test_moved_return_outside_presence_still_needs_a_decision(shift, refuse):
    db = shift
    r = start(db)
    r = act(db, "member", r, "edit", **slot("equipment", at(14), at(18)))
    r = act(db, "senior", r, "approve")
    protected(db, r, "receiver", "senior")
    r = act(db, "senior", r, "confirm", slot="receiver", accept=not refuse)
    if not refuse:
        protected(db, r, "receiver", "senior")
        r = act(db, "senior", r, "release", slot="receiver")
    assert card(db, "senior", r)["staff"]["receiver"] is None
    r = claim(db, "tech", r, "receiver")
    assert r["reconfirm"] == ["opener"]
    protected(db, r, "opener", "admin")


@pytest.mark.parametrize("accept", [False, True])
def test_only_accepted_transfer_changes_protection_for_the_selected_visit(shift, accept):
    db = shift
    r = start(db)
    r = act(db, "admin", r, "transfer", slot="opener", target=db.ids["second"])
    [invitation] = card(db, "second", r)["staff"]["invitations"]
    protected(db, r, "opener", "admin")
    r = act(db, "second", r, "answer_transfer", invite=invitation["id"], accept=accept)
    if accept:
        assert card(db, "senior", r)["staff"]["opener"] == db.ids["second"]
        r = claim(db, "tech", r, "opener")
    else:
        protected(db, r, "opener", "admin")
    protected(db, r, "receiver", "senior")


def test_senior_assigning_both_to_one_colleague_only_changes_the_other_assignment(shift):
    db = shift
    r = start(db)
    r = act(db, "senior", r, "assign", slot="both", target=db.ids["admin"])
    protected(db, r, "opener", "admin")
    r = claim(db, "tech", r, "receiver")
    protected(db, r, "opener", "admin")


def test_one_employee_confirming_both_and_leaving_keeps_unfinished_visits(shift):
    db = shift
    r = start(db, receiver_at_desk="admin")
    r = act(db, "member", r, "edit", **slot("equipment", at(14, 30), at(16, 30)))
    r = act(db, "admin", r, "confirm", slot="both", accept=True)
    r = act(db, "senior", r, "approve")
    assert not card(db, "member", r)["reconfirm"]
    desk = db.request("admin", DESK)
    db.request("admin", DESK, {"action": "leave", "version": desk["version"]})
    remaining = db.request("admin", DESK)["remaining"]
    assert {v["slot"] for v in remaining if v["number"] == r["number"]} == {"opener", "receiver"}
    for name in OWNERS:
        protected(db, r, name, "admin")


def test_lapsed_invitation_cannot_take_the_unchanged_visit_after_rescheduling(shift):
    db = shift
    r = start(db)
    r = act(db, "admin", r, "transfer", slot="opener", target=db.ids["second"])
    [invite] = card(db, "second", r)["staff"]["invitations"]
    r = act(db, "member", r, "edit", **slot("equipment", at(14), at(16, 30)))
    r = act(db, "senior", r, "approve")
    db.request(
        "second",
        f"/rental/booking/{r['number']}",
        {"action": "answer_transfer", "invite": invite["id"], "accept": True, "version": r["version"]},
        status=409,
    )
    protected(db, r, "opener", "admin")
    protected(db, r, "receiver", "senior")
