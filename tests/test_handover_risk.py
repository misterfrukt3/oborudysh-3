"""03.07, 05.04 и 12.10. Сдача вовремя и задержка следующей выдачи — разные события."""

import pytest
from test_reports import at
from test_reports import db as db
from test_work import image

from app import reports_notifications
from app.common import iso, packed

WARNING = "Возможна задержка"
CAMERAS = [{"id": n, "model": 1, "number": n} for n in (1, 2)]


def act(db, actor, n, action, *, status=None, **kw):
    path = f"/work/{n}"
    v = db.request(actor, path)["version"]
    return db.request(actor, path, {"action": action, "version": v, **kw}, status=status)


def bookings(db, *, quantity=2, eta=None):
    db.login("head")
    first = db.booking(ref_no=184, end=at(18), curator="admin", approved_by="senior", approved_at=at(9))
    nxt = db.booking(
        who="head",
        ref_no=211,
        start=at(18, 30),
        end=at(20),
        items=packed({"1": quantity}),
        opener="tech",
        receiver="tech",
        approved_by="senior",
        approved_at=at(9),
    )
    db.now = at(14)
    act(db, "admin", first, "issue", units=CAMERAS[:1])
    db.now = at(17, 45)
    if eta:
        act(db, "member", first, "eta", eta=iso(eta))
    act(db, "admin", first, "permit", place="Рубка", until=iso(at(18)))
    db.now = at(17, 55)
    path = f"/work/{first}"
    version = db.request("member", path)["version"]
    picture = db.request(
        "member", path + "/photos", {"purpose": "submit", "version": version, "image": image()}
    )
    act(db, "member", first, "submit", photos=[picture["number"]])
    return first, nxt


def warnings(db, actor):
    return [
        item
        for notice in db.inbox(actor)
        for item in notice["body"]["items"]
        if item["group"] == WARNING
    ]


def pending(db):
    def probe(c):
        part = c.one(
            """SELECT p.*,r.mode,r.due FROM report_parts p JOIN report_runs r ON r.key=p.run
               WHERE r.uid=? AND r.mode='owner' AND p.state='check'""",
            db.ids["head"],
        )
        assert part
        return reports_notifications.current(c, part)

    return WARNING in packed(db.store.run(probe))


def test_author_on_time_but_no_receipt_warns_next_once_until_ready(db):
    first, nxt = bookings(db)
    db.tick(at(18))
    assert not warnings(db, "head")
    for minute in [5, 20]:
        db.tick(at(18, minute))
    act(db, "admin", first, "receive", units=[1])
    db.tick(at(18, 30))
    act(db, "tech", nxt, "issue", units=CAMERAS, status=409)
    db.tick(at(18, 50))
    act(db, "tech", nxt, "issue", units=CAMERAS)
    for who in ("admin", "tech"):
        (message,) = warnings(db, who)
        assert "№184" in message["text"] and "Нужен приём" in message["text"]
        assert "Не вернули к сроку" not in packed(db.inbox(who))
    assert "Уточни время возврата" not in packed(db.inbox("member"))
    assert not warnings(db, "member") and not warnings(db, "senior")
    (item,) = warnings(db, "head")
    assert item["route"] == f"booking/{nxt}" and item["displayNo"] == 211
    assert "№184" not in packed(item) and item["key"] == f"risk:{nxt}:{at(18, 30)}:holder"


def test_first_check_after_receipt_uses_real_preparation_and_removes_old_warning(db):
    first, _ = bookings(db)
    db.now = at(18, 20)
    act(db, "admin", first, "receive", units=[1])
    db.fault("owner", error="lost")
    db.tick(at(18, 21))
    (message,) = warnings(db, "tech")
    assert "принята" in message["text"] and "№184" in message["text"]
    assert pending(db)
    db.now = at(18, 50) - 1
    assert pending(db)
    db.now += 1
    assert not pending(db)


@pytest.mark.parametrize("how", ["less", "replace", "cancel", "reschedule"])
def test_unsent_warning_stops_when_shoot_or_composition_changes(db, how):
    _, nxt = bookings(db)
    db.fault("owner", error="lost")
    db.tick(at(18, 5))
    assert pending(db)
    if how == "replace":
        act(db, "tech", nxt, "offer", items={"3": 1})
        assert pending(db)
        act(db, "head", nxt, "accept")
    else:
        changes = {
            "less": {"action": "edit", "items": {"1": 1}},
            "cancel": {"action": "cancel"},
            "reschedule": {
                "action": "edit",
                "start": iso(at(19)),
                "end": iso(at(20)),
                "items": {"3": 1},
            },
        }
        db.request("head", f"/rental/booking/{nxt}", {"version": 1, **changes[how]})
    assert not pending(db)
    db.tick(at(18, 6))
    assert not warnings(db, "head")


def test_no_warning_for_spare_or_when_late_eta_was_replaced_by_early_drop(db):
    first, _ = bookings(db, eta=at(19))
    db.tick(at(17, 55))
    db.now = at(18)
    act(db, "admin", first, "receive", units=[1])
    db.tick(at(18, 5))
    for who in ("admin", "tech", "head", "member"):
        assert not warnings(db, who)


def test_different_free_unit_covers_booking_and_no_claim_against_submitter(db):
    bookings(db, quantity=1)
    db.tick(at(18, 5))
    for who in ("admin", "tech", "head", "member"):
        assert not warnings(db, who)
    assert "Уточни время возврата" not in packed(db.inbox("member"))
    assert "Не вернули к сроку" not in packed(db.inbox("admin"))


def test_two_delayed_units_one_next_author_and_personal_preferences(db):
    bookings(db)
    other = db.booking(end=at(18), who="admin", status="issued", issue_at=at(15), receiver="tech")
    db.hold(other, 2, "tech")
    db.config(who="tech", events=[])
    db.tick(at(18, 5))
    db.tick(at(18, 6))
    assert len(warnings(db, "head")) == 1
    assert len(warnings(db, "admin")) == 1
    assert not warnings(db, "tech")
