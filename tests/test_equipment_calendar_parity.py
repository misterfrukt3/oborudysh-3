"""04.02–04.06. Compare the equipment calendar with submission on isolated synthetic stock."""

import pytest

from app import stock
from app.common import Problem, iso, timestamp
from tools.benchmark_pilot import DAY, NOW, isolated, order


@pytest.fixture
def pilot():
    with isolated() as p:
        for role in ("member", "admin", "senior"):
            p.sign_in(role)
        yield p


def slot(start, duration=3600):
    return {"start": iso(start), "end": iso(start + duration)}


def plan(p, start, duration=3600, *, role="member", **options):
    return p.request(
        role,
        "planning",
        {"kind": "equipment", "month": "2027-01-21", **slot(start, duration), **options},
    )


def configure(p, **changes):
    config = p.request("senior", "rental/config")
    config["data"]["equipment"].update(changes)
    p.request(
        "senior",
        "rental/config",
        {"version": config["version"], "data": config["data"]},
        method="PUT",
    )


def check_suggestions(p, result, duration, *, role="member", **options):
    alternatives = result["suggestions"]
    assert 1 <= len(alternatives) <= 3
    starts = [timestamp(t["start"]) for t in alternatives]
    assert starts == sorted(set(starts))
    for candidate in alternatives:
        assert timestamp(candidate["end"]) - timestamp(candidate["start"]) == duration
        fresh = p.request(role, "planning", {"kind": "equipment", **options, **candidate})
        assert not fresh["error"]
        assert not any("Согласуй" in hint for hint in fresh["warnings"])


@pytest.mark.parametrize(
    ("clock", "duration", "agreement"),
    [
        ("00:01", 60, True),
        ("08:59", 60, True),
        ("09:00", 60, False),
        ("21:29", 60, False),
        ("21:30", 60, True),
        ("21:31", 3600, True),
        ("23:59", 9 * 3600 + 60, True),
    ],
)
def test_weekday_transfer_matches_checkout_even_across_moscow_midnight(
    pilot, clock, duration, agreement
):
    start = timestamp(f"2027-01-25T{clock}:00+03:00")
    result = plan(pilot, start, duration, items={"1": 1})
    day = result["days"]["2027-01-25"]
    assert day["state"] == "free" and day["byAgreement"] is agreement
    assert not result["error"]
    assert sum("Согласуй" in hint for hint in result["warnings"]) == int(agreement)
    assert pilot.request("member", "rental/bookings", order(**slot(start, duration)))["number"]


@pytest.mark.parametrize(("items", "state"), [({}, "schedule"), ({"1": 1}, "free")])
def test_thursday_evening_to_friday_morning_is_allowed_by_agreement(pilot, items, state):
    start = NOW + 8 * 3600
    result = plan(pilot, start, 12 * 3600, items=items)
    day = result["days"]["2027-01-21"]
    assert day["state"] == state and day["byAgreement"]
    assert not result["error"] and len(result["warnings"]) == 1
    check_suggestions(pilot, result, 12 * 3600, items=items)


def test_hours_only_without_items_or_admission_and_with_no_interval(pilot):
    empty = plan(pilot, NOW + DAY)
    assert empty["days"]["2027-01-22"]["state"] == "schedule"
    assert empty["days"]["2027-01-24"]["state"] == "closed"
    assert all(not day["byAgreement"] for day in empty["days"].values())
    query = {"kind": "equipment", "month": "2027-01-21", "items": {"1": 1}}
    undated = pilot.request("member", "planning", query)
    assert {d["state"] for d in undated["days"].values()} == {"schedule", "closed"}
    assert not undated["suggestions"] and all(not d["byAgreement"] for d in undated["days"].values())
    denied = plan(pilot, NOW + DAY, model=16)
    assert not denied["models"][0]["allowed"] and denied["models"][0]["reason"]
    assert denied["days"]["2027-01-22"]["state"] == "schedule"
    assert not denied["suggestions"]
    configure(pilot, mode="admin", reason="Приём только для сотрудников")
    restricted = plan(pilot, NOW + DAY, items={"1": 1})
    assert restricted["error"] and not restricted["suggestions"]
    assert restricted["days"]["2027-01-22"]["state"] == "schedule"
    assert plan(pilot, NOW + DAY, role="admin", items={"1": 1})["days"]["2027-01-22"]["state"] == "free"


def test_saturday_sunday_and_separate_exceptions_are_checked_on_both_ends(pilot):
    saturday = NOW + 2 * DAY + 4 * 3600
    assert plan(pilot, saturday, items={"1": 1})["days"]["2027-01-23"]["state"] == "free"
    late = plan(pilot, saturday, 3660, items={"1": 1})
    assert late["code"] == "SCHEDULE"
    assert late["days"]["2027-01-23"]["state"] == "closed"
    assert not late["days"]["2027-01-23"]["byAgreement"]
    sunday = NOW + 3 * DAY
    for role in ("member", "admin", "senior"):
        res = plan(pilot, sunday, items={"1": 1}, role=role)
        assert bool(res["error"]) == (role != "senior")
        day = res["days"]["2027-01-24"]
        assert day["state"] == ("free" if role == "senior" else "closed")
        assert not day["byAgreement"]
    configure(
        pilot,
        exceptions={
            "2027-01-24": {"issue": "12:00–15:00", "receive": ""},
            "2027-01-25": {"receive": "10:00–11:00,13:00–15:00"},
        },
    )
    for role in ("member", "admin", "senior"):
        closed = plan(pilot, sunday, role=role, items={"1": 1})
        assert "end" in closed["fields"] and closed["days"]["2027-01-24"]["state"] == "closed"
    valid = plan(pilot, sunday, DAY, items={"1": 1})
    assert not valid["error"] and valid["days"]["2027-01-24"]["state"] == "free"
    early = plan(pilot, sunday + DAY - 6 * 3600, items={"1": 1})
    assert "end" in early["fields"] and early["days"]["2027-01-25"]["state"] == "closed"
    assert not early["days"]["2027-01-25"]["byAgreement"]
    check_suggestions(pilot, early, 3600, items={"1": 1})


@pytest.mark.parametrize("role", ["member", "admin", "senior"])
@pytest.mark.parametrize("items", [{}, {"1": 1}])
def test_new_booking_duration_limit_is_inclusive_for_everyone(pilot, role, items):
    full = plan(pilot, NOW, 7 * DAY, role=role, items=items)
    assert not full["error"]
    check_suggestions(pilot, full, 7 * DAY, role=role, items=items)
    invalid = plan(pilot, NOW, 7 * DAY + 60, role=role, items=items)
    assert "end" in invalid["fields"] and not invalid["suggestions"]
    expected = {"schedule"} if role == "senior" else {"closed", "schedule"}
    assert {d["state"] for d in invalid["days"].values()} == expected
    assert all(not d["byAgreement"] for d in invalid["days"].values())


def test_only_senior_can_move_an_extended_booking_and_the_authors_hours_still_apply(pilot):
    row = pilot.request("member", "rental/bookings", order())
    path = f"rental/booking/{row['number']}"
    options = {"exclude": row["number"], "items": {"1": 1}}
    duration = 7 * DAY + 60
    extension = slot(NOW + DAY, duration)
    for role in ("admin", "member"):
        res = plan(pilot, NOW + DAY, duration, role=role, **options)
        assert "end" in res["fields"] and not res["suggestions"]
    senior = plan(pilot, NOW + DAY, duration, role="senior", **options)
    assert not senior["error"] and senior["days"]["2027-01-22"]["state"] == "free"
    assert senior["days"]["2027-01-24"]["state"] == "closed"
    check_suggestions(pilot, senior, duration, role="senior", **options)
    for candidate in senior["suggestions"]:
        assert timestamp(candidate["start"]) <= NOW + 7 * DAY
    row = pilot.request("senior", path, {"action": "edit", "version": row["version"], **extension})
    kept = plan(pilot, NOW + DAY, duration, **options)
    assert not kept["error"] and kept["days"]["2027-01-22"]["state"] == "free"
    assert kept["days"]["2027-01-25"]["state"] == "schedule"
    assert not kept["suggestions"]
    row = pilot.request("member", path, {"action": "edit", "version": row["version"], "note": "Свет"})
    with pytest.raises(Problem) as failure:
        pilot.request(
            "member", path, {"action": "edit", "version": row["version"], **slot(NOW, duration)}
        )
    assert "end" in failure.value.fields
    shifted = plan(pilot, NOW, duration, role="senior", **options)
    assert extension not in shifted["suggestions"]


def test_distinct_horizon_and_duration_rules_allow_exact_last_minute_but_no_later(pilot):
    configure(pilot, days=1, duration=2, exceptions={"2027-01-22": {"issue": "14:00–18:00"}})
    start = NOW + DAY - 60
    last = plan(pilot, start, 3600, items={"1": 1})
    assert last["code"] == "SCHEDULE"
    assert last["suggestions"] == [slot(NOW + DAY)]
    check_suggestions(pilot, last, 3600, items={"1": 1})
    future = plan(pilot, NOW + DAY + 60, items={"1": 1})
    assert future["code"] == "TOO_EARLY" and not future["suggestions"]
    assert future["days"]["2027-01-22"]["state"] == "free"
    for role in ("admin", "senior"):
        team = plan(pilot, NOW + DAY + 60, role=role, items={"1": 1})
        assert not team["error"]
        check_suggestions(pilot, team, 3600, role=role, items={"1": 1})
    longer = plan(pilot, NOW, duration=2 * DAY + 60)
    assert "end" in longer["fields"] and not longer["suggestions"]


def test_last_minute_of_the_seven_day_window_can_be_moscow_midnight(pilot):
    pilot.now = NOW + 10 * 3600  # Friday, 00:00 Moscow (Thursday UTC)
    pilot.sign_in("member")
    pilot.sign_in("senior")
    hours = "00:00–01:00"
    configure(pilot, exceptions={"2027-01-29": {"issue": hours, "receive": hours}})
    midnight = pilot.now + 7 * DAY
    result = plan(pilot, midnight - 60, items={"1": 1})
    assert result["suggestions"] == [slot(midnight)]
    check_suggestions(pilot, result, 3600, items={"1": 1})
    later = plan(pilot, midnight + 60, items={"1": 1})
    assert later["code"] == "TOO_EARLY" and not later["suggestions"]


def test_move_skips_original_slot_and_obeys_both_shortened_windows(pilot):
    friday = NOW + DAY - 5 * 3600
    row = pilot.request("member", "rental/bookings", order(**slot(friday), items={"1": 2}))
    configure(
        pilot,
        exceptions={"2027-01-22": {"issue": "09:00–09:01", "receive": "10:00–10:01"}},
        mode="pause",
        reason="Временно закрыты новые заявки",
    )
    options = {"exclude": row["number"], "items": {"1": 2}}
    result = plan(pilot, friday - 3600, **options)
    assert result["code"] == "SCHEDULE"
    assert result["suggestions"][0] == slot(friday + 60)
    check_suggestions(pilot, result, 3600, **options)
    moved = pilot.request(
        "member",
        f"rental/booking/{row['number']}",
        {"version": row["version"], "action": "edit", **result["suggestions"][0]},
    )
    assert moved["version"] > row["version"]


def test_model_alone_and_partial_cart_use_one_timeline_per_model_and_preparation(pilot, monkeypatch):
    start = NOW + DAY
    pilot.request("admin", "rental/bookings", order(items={"1": 2}))
    counted = []
    original = stock.calendar

    def snapshot(c, model_id, *args, **kwargs):
        counted.append(model_id)
        return original(c, model_id, *args, **kwargs)

    monkeypatch.setattr(stock, "calendar", snapshot)
    model = plan(pilot, start, model=1)
    assert counted == [1] and model["days"]["2027-01-22"]["state"] == "busy"
    assert model["suggestions"][0] == slot(start + 2 * 3600 + 1800)
    check_suggestions(pilot, model, 3600, items={"1": 1})
    counted.clear()
    items = {"1": 1, "2": 1}
    checks = []
    check = stock.check

    def validate(c, quantities, *args, **kwargs):
        checks.append(quantities)
        return check(c, quantities, *args, **kwargs)

    monkeypatch.setattr(stock, "check", validate)
    cart = plan(pilot, start, items=items)
    assert checks == [items]
    assert sorted(counted) == [1, 2] and cart["days"]["2027-01-22"]["state"] == "some"
    assert cart["suggestions"] == model["suggestions"]
    check_suggestions(pilot, cart, 3600, items=items)
    early = plan(pilot, start - 6 * 3600, 7 * 3600, items=items)
    assert early["days"]["2027-01-22"]["state"] == "some"
    assert early["days"]["2027-01-22"]["byAgreement"]
