"""Check the issue screen and the final scan against the same physical availability rules."""

import pytest
from test_stock_engine import NOW, book, who
from test_stock_engine import exercise as exercise

from app import stock, work, work_equipment
from app.common import Problem


def trace(c, fn):
    statements = []
    c.db.set_trace_callback(lambda statement: statements.append(statement.split()[0]))
    try:
        return fn(), len(statements)
    finally:
        c.db.set_trace_callback(None)


def test_one_batch_for_many_models_and_no_trust_in_a_previous_scan(exercise):
    def scenario(c):
        booking = book(c, NOW, NOW + 3600, {"1": 1})
        r = c.one("SELECT * FROM bookings WHERE id=?", booking)
        models, load = trace(c, lambda: work.catalog(c, r))
        units = [
            {"id": m["units"][0]["id"], "model": m["id"], "number": m["units"][0]["number"]}
            for m in models
            if m["units"]
        ]
        assert len(units) >= 15

        def submit(batch):
            chosen, photos = work_equipment.validate_selection(c, r, {"units": batch})
            assert not photos
            return chosen

        chosen, check = trace(c, lambda: submit(units))
        single, base = trace(c, lambda: submit(units[:1]))
        assert single == chosen[:1] and [item["unit_id"] for item in chosen] == [u["id"] for u in units]
        assert load < 24 and check == base < 24
        # A unit with the same sticker from another model cannot be used in its place.
        wrong = {**units[0], "model": units[1]["model"]}
        with pytest.raises(Problem) as ex:
            submit([wrong, units[0]])
        assert ex.value.status == 409
        c.sql("UPDATE units SET missing=1 WHERE id=?", units[-1]["id"])
        with pytest.raises(Problem) as ex:
            submit(units)
        assert ex.value.status == 409 and not c.one("SELECT 1 FROM holdings")
        c.signed_in(who(c, "member"))
        with pytest.raises(Problem) as ex:
            stock.issue_inventory(c, booking)
        assert ex.value.status == 403

    exercise(scenario)


def test_next_booking_within_preparation_window_closes_current_issue(exercise):
    def scenario(c):
        booking = book(c, NOW, NOW + 3600, {"1": 1})
        later = book(c, NOW + 3600 + 1799, NOW + 10800, {"1": 2})
        assert not stock.available_units(c, booking, 1)
        assert not stock.issue_inventory(c, booking)[1]["units"]
        c.sql("UPDATE bookings SET starts=starts+1 WHERE id=?", later)
        assert len(stock.issue_inventory(c, booking)[1]["units"]) == 2
        # An authorized member on the earlier screen must lose all labels on suspension.
        c.sql("UPDATE users SET archived=? WHERE id=?", NOW, who(c, "member"))
        snapshot = stock.issue_inventory(c, booking)
        assert snapshot and all(not m["units"] and not m["allowed"] for m in snapshot.values())

    exercise(scenario)
