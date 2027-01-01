"""06.06, 06.10. Закрытое помещение и варианты переноса в одной учебной базе."""

import pytest
from test_reports import TestBed, at
from test_work import image

from app import schedule
from app.common import Problem, iso, packed


@pytest.fixture
def trial(tmp_path):
    bed = TestBed(tmp_path / "replan.sqlite")
    try:
        bed.login("head")
        yield bed
    finally:
        bed.store.close()


def tue(hour, minute=0):
    return at(hour, minute) + schedule.DAY


def slot(room, start, end):
    return {"kind": room, "start": iso(start), "end": iso(end)}


def reserve(db, who, period):
    return db.request(who, "/rental/bookings", {**period, "title": "Семинар", "org": "Media BMSTU"})


def act(db, who, row, action, **data):
    return db.request(
        who,
        f"/rental/booking/{row['number']}",
        {"version": row["version"], "action": action, **data},
    )


def card(db, who, row):
    return db.request(who, f"/rental/booking/{row['number']}")


def block(db, period):
    return db.request(
        "second",
        "/rental/blocks",
        {
            "room": period["kind"],
            "start": period["start"],
            "end": period["end"],
            "reason": "Служебное уточнение только для команды",
        },
    )


def occupied(db, who, row, action, **data):
    with pytest.raises(Problem) as failure:
        act(db, who, row, action, **data)
    assert (failure.value.status, failure.value.code) == (409, "OCCUPIED")


@pytest.mark.parametrize(("room", "other"), [("626", "628"), ("628", "626")])
def test_block_after_proposal_keeps_original_until_another_option_is_saved(trial, room, other):
    db = trial
    old = slot(room, tue(10), tue(11))
    new = slot(other, tue(13), at(38))
    r = act(db, "senior", reserve(db, "member", old), "approve_take")
    r = act(db, "senior", r, "propose", reason="Измени время", options=[new])
    before = card(db, "member", r)
    assert not before["originalStudioClosed"] and card(db, "senior", r)["staff"]["canKeepTime"]
    block(db, slot(room, tue(10, 59), tue(12)))
    after = card(db, "member", r)
    assert after["originalStudioClosed"] and "закрыта" in after["next"]
    # No staff name, reason, or other additional information is exposed to the author.
    assert after == {**before, "originalStudioClosed": True, "next": after["next"]}
    assert "Служебное уточнение" not in packed(after)
    assert db.request("member", "/rental/mine")["items"][0]["next"] == after["next"]
    staff = card(db, "senior", r)
    assert staff["originalStudioClosed"] and not staff["staff"]["canKeepTime"]
    occupied(db, "senior", r, "keep_time")
    with pytest.raises(Problem) as refused:
        act(db, "admin", r, "keep_time")
    assert refused.value.status == 403
    reserve(db, "head", new)
    occupied(db, "member", r, "accept_offer", index=0)
    assert card(db, "member", r) == after
    query = {**new, "exclude": r["number"]}
    options = db.request("member", "/planning", query)["suggestions"]
    assert options
    assert not db.request("member", "/planning", {**query, **options[0]})["error"]
    assert card(db, "member", r) == after
    edited = act(db, "member", r, "edit", kind=other, **options[0])
    moved = card(db, "member", edited)
    assert moved["kind"] == other and moved["start"] == options[0]["start"]
    assert not moved["offer"] and not moved["originalStudioClosed"] and not moved["approved"]
    assert moved["status"] == "pending" and set(moved["reconfirm"]) == {"opener", "receiver"}


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_closure_before_offer_is_explicit_and_removal_restores_original(trial, room):
    db = trial
    old = slot(room, tue(10), tue(11))
    r = act(db, "senior", reserve(db, "member", old), "approve_take")
    # Adjacent blocks and simultaneous work in the other room leave the booking usable.
    block(db, slot(room, tue(9), tue(10)))
    block(db, slot(room, tue(11), tue(12)))
    block(db, slot("628" if room == "626" else "626", tue(10), tue(11)))
    assert not card(db, "member", r)["originalStudioClosed"]
    stop = block(db, old)
    assert card(db, "member", r)["originalStudioClosed"]
    assert card(db, "admin", r)["originalStudioClosed"]
    r = act(db, "senior", r, "propose", reason="Обсудим", options=[slot(room, tue(13), at(38))])
    messages = db.sql(
        "SELECT message FROM outbox WHERE recipient=? AND route=? AND message LIKE '%Обсудим%'",
        db.ids["member"],
        f"booking/{r['number']}",
    )
    assert len(messages) == 1 and "закрыта" in messages[0][0]
    assert "резерв сохранён" not in messages[0][0] and "Служебное уточнение" not in messages[0][0]
    occupied(db, "senior", r, "keep_time")
    db.request("second", "/rental/blocks", {"remove": stop["number"]})
    assert card(db, "senior", r)["staff"]["canKeepTime"]
    kept = card(db, "member", act(db, "senior", r, "keep_time"))
    assert not kept["originalStudioClosed"] and not kept["offer"] and kept["approved"]
    assert kept["start"] == old["start"] and kept["end"] == old["end"]


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_block_stops_new_arrival_promises_and_start_reminder_until_reopening(trial, room):
    db = trial
    old = slot(room, tue(10), tue(11))
    r = act(db, "senior", reserve(db, "member", old), "approve_take")
    path = f"arrival/{r['number']}"
    before = db.request("member", path)
    assert before["available"]
    closed = block(db, old)
    assert not db.request("member", path)["available"]
    request = {"number": r["number"], "version": before["version"], "arrival": iso(tue(10, 15))}
    db.request("member", "arrival", request, status=409)
    db.tick(tue(9, 15))
    assert not any(entry.get("arrival") for msg in db.inbox("member") for entry in msg["body"]["items"])
    db.request("second", "/rental/blocks", {"remove": closed["number"]})
    assert db.request("member", path)["available"]
    db.tick(tue(9, 16))
    assert any(entry.get("arrival") for msg in db.inbox("member") for entry in msg["body"]["items"])
    db.request("member", "arrival", request)


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_author_can_still_send_return_photos_after_start_when_room_is_closed(trial, room):
    db = trial
    old = slot(room, tue(10), tue(11))
    r = act(db, "senior", reserve(db, "member", old), "approve_take")
    block(db, old)
    path = f"/work/{r['number']}"
    before = db.request("member", path)
    assert before["originalStudioClosed"] and "submit" not in before["actions"]
    assert "Служебное уточнение" not in packed(before)
    assert not card(db, "member", r)["canReturn"]
    db.now = tue(10)
    assert "open" not in db.request("senior", path)["actions"]
    assert card(db, "member", r)["canReturn"]
    current = db.request("member", path)
    assert current["originalStudioClosed"] and "submit" in current["actions"]
    version = current["version"]
    photo = db.request(
        "member", path + "/photos", {"version": version, "purpose": "submit", "image": image()}
    )
    db.request("member", path, {"version": version, "action": "submit", "photos": [photo["number"]]})
    after = db.request("senior", path)
    assert after["status"] == "returned" and not after["originalStudioClosed"]
    assert "studio" in after["actions"]


def test_opening_hours_follow_author_and_explicit_day_exception(trial):
    db = trial
    # Monday morning in 626 is available to staff unless this date is explicitly closed.
    r = reserve(db, "admin", slot("626", at(10), at(11)))
    assert not card(db, "admin", r)["originalStudioClosed"]
    assert not card(db, "senior", r)["originalStudioClosed"]
    r = act(db, "senior", r, "propose", reason="Вариант", options=[slot("628", at(13), at(14))])
    config = db.request("senior", "/rental/config")
    config["data"]["626"]["exceptions"]["2027-01-18"] = {"open": "10:01–14:00"}
    db.request(
        "senior",
        "/rental/config",
        {"data": config["data"], "version": config["version"]},
        method="PUT",
    )
    assert card(db, "admin", r)["originalStudioClosed"]
    occupied(db, "senior", r, "keep_time")
    moved = card(db, "admin", act(db, "admin", r, "accept_offer", index=0))
    assert moved["kind"] == "628" and not moved["originalStudioClosed"]


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_closest_window_can_be_yesterday_even_with_three_tomorrow(trial, room):
    db = trial
    thursday, friday, saturday = (i * schedule.DAY for i in (3, 4, 5))
    target = slot(room, friday + at(9), friday + at(10))
    assert not db.request("member", "/planning", target)["error"]
    for start, end in (
        (friday + at(9), friday + at(21, 30)),
        (saturday + at(10, 15), saturday + at(11, 15)),
        (saturday + at(13), saturday + at(14)),
    ):
        reserve(db, "head", slot(room, start, end))
    with pytest.raises(Problem) as failure:
        reserve(db, "member", target)
    assert failure.value.code == "OCCUPIED"
    options = db.request("member", "/planning", target)["suggestions"]
    assert [o["start"] for o in options] == [
        iso(thursday + at(20, 30)),
        iso(saturday + at(9)),
        iso(saturday + at(11, 30)),
    ]
    for option in options:
        assert not db.request("member", "/planning", {**target, **option})["error"]
    reserve(db, "member", {**target, **options[0]})


def test_nearest_minute_in_same_window_skips_only_the_unchanged_booking(trial):
    db = trial
    r = reserve(db, "member", slot("626", tue(11), tue(12)))
    target = slot("626", tue(12, 15), tue(13, 15))
    reserve(db, "head", target)
    query = {**target, "exclude": r["number"]}
    options = db.request("member", "/planning", query)["suggestions"]
    assert [o["start"] for o in options[:2]] == [iso(tue(13, 30)), iso(tue(10, 59))]
    assert not db.request("member", "/planning", {**query, **options[1]})["error"]


def test_three_nearby_options_do_not_scan_distant_days(trial, monkeypatch):
    db = trial
    for hour in (11, 14, 17):
        reserve(db, "head", slot("628", tue(hour), tue(hour + 1)))
    days = set()
    ranges = schedule.ranges

    def measured(c, room, day, *, exclude=None):
        days.add(day)
        return ranges(c, room, day, exclude=exclude)

    monkeypatch.setattr(schedule, "ranges", measured)
    options = db.request("member", "/planning", slot("628", tue(14), tue(15)))["suggestions"]
    # При равном расстоянии до начала встречи раньше показываем более раннее окно.
    assert [o["start"] for o in options] == [iso(tue(12, 45)), iso(tue(15, 15)), iso(tue(9, 45))]
    assert days == {tue(0)}
