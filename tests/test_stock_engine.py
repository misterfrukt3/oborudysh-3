"""Independent checks for half-open intervals, calendars, permissions and exact physical returns."""

import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from app import stock
from app.common import Problem, fixture, packed
from app.store import Store

NOW = 1_810_000_000


@pytest.fixture
def exercise():
    with TemporaryDirectory(dir=Path("tmp"), prefix="stock-engine-") as directory:
        db = Store(Path(directory) / "registry.db", demo=True, clock=lambda: NOW)

        def run(test):
            def invoke(c):
                c.signed_in(who(c, "senior"))
                return test(c)

            return db.run(invoke)

        try:
            yield run
        finally:
            db.close()


def who(c, role):
    return c.one("SELECT id FROM users WHERE telegram_id=?", fixture("actors")[role]["id"])[0]


def book(c, start, end, items, status="approved", owner="member", eta=None):
    return c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,items,status,created,updated,title,org,data)
      VALUES(?,'equipment',?,?,?,?,?,?,'Учебный репортаж','СО',?)""",
        who(c, owner),
        start,
        end,
        packed(items),
        status,
        c.now,
        c.now,
        packed({"eta": eta}),
    ).lastrowid


def available(c, mid, a, b, **kw):
    return next(m for m in stock.catalog(c, a, b, **kw) if m["id"] == mid)["available"]


def issue(c, booking, unit, at):
    c.sql("UPDATE bookings SET status='issued',issue_at=? WHERE id=?", at, booking)
    return c.sql(
        "INSERT INTO holdings(booking_id,unit_id,issued,issuer) VALUES(?,?,?,?)",
        booking,
        unit,
        at,
        c.uid,
    ).lastrowid


def accept(c, hold, t):
    c.sql("UPDATE holdings SET received=?,receiver=? WHERE id=?", t, c.uid, hold)


def test_one_query_is_enough_for_all_slots(exercise):
    def scenario(c):
        ref = NOW + 7200
        for offset in (0, 7200, 14400):
            book(c, ref + offset, ref + offset + 3600, {"1": 1})
        assert available(c, 1, NOW, ref + 18000) == 1
        assert available(c, 1, ref - 3600, ref - 1800) == 2
        assert available(c, 1, ref - 3600, ref - 1740) == 1
        assert available(c, 1, ref + 5340, ref + 5400) == 1
        assert available(c, 1, ref + 5400, ref + 5401) == 1  # preparation for next booking
        assert stock.calendar(c, 1, ref, ref + 7200) == [
            {"start": ref, "end": ref + 5400, "available": 1},
            {"start": ref + 5400, "end": ref + 7200, "available": 2},
        ]
        book(c, ref + 1800, ref + 2700, {"1": 1})
        assert available(c, 1, NOW, ref + 18000) == 0
        with pytest.raises(Problem) as e:
            stock.check(c, {"1": 1, "2": 4, "5": 1}, NOW, ref + 18000)
        assert e.value.status == 409 and set(e.value.fields) == {"1", "2"}

    exercise(scenario)


def test_sweep_matches_independent_minute_by_minute_counts(exercise):
    def scenario(c):
        rng = random.Random(144)
        data = []
        for _ in range(13):
            start = rng.randrange(0, 600)
            end = start + rng.randrange(1, 75)
            count = rng.randrange(1, 3)
            book(c, NOW + 60 * start, NOW + 60 * end, {"3": count})
            data.append((start, end, count))
        free = [
            max(0, 5 - sum(n for start, end, n in data if start <= t < end + 30)) for t in range(720)
        ]
        segments = stock.calendar(c, 3, NOW, NOW + 720 * 60)
        expanded = [s["available"] for s in segments for _ in range((s["end"] - s["start"]) // 60)]
        assert expanded == free
        for _ in range(40):
            a = rng.randrange(0, 560)
            b = a + rng.randrange(1, 130)
            assert available(c, 3, NOW + a * 60, NOW + b * 60) == min(free[a : b + 30])

    exercise(scenario)


def test_delayed_receipt_and_physical_gate(exercise):
    def scenario(c):
        b = book(c, NOW - 3600, NOW + 600, {"1": 1}, eta=NOW + 1200)
        h = issue(c, b, 1, NOW - 3600)
        new = book(c, NOW + 2400, NOW + 7200, {"1": 1})
        assert available(c, 1, NOW + 2400, NOW + 3000, exclude=new) == 1
        assert available(c, 1, NOW + 3000, NOW + 3600, exclude=new) == 2
        c.now += 600
        c.sql("UPDATE bookings SET status='returned',submitted_at=? WHERE id=?", c.now, b)
        assert available(c, 1, NOW + 99999, NOW + 120000) == 1
        assert [x["number"] for x in stock.available_units(c, new, 1)] == [2]
        c.now = NOW + 1200
        accept(c, h, c.now)
        assert available(c, 1, c.now + 1740, c.now + 1800, exclude=new) == 1
        assert available(c, 1, c.now + 1800, c.now + 3600, exclude=new) == 2
        c.now += 1800
        assert [x["id"] for x in stock.available_units(c, new, 1)] == [1, 2]

    exercise(scenario)


def test_same_booking_held_and_partial_receipt_not_duplicated(exercise):
    def scenario(c):
        b = book(c, NOW - 3600, NOW + 3600, {"1": 2})
        h1 = issue(c, b, 1, NOW - 3600)
        issue(c, b, 2, NOW - 3600)
        assert available(c, 1, NOW, NOW + 300) == 0
        assert available(c, 1, NOW, NOW + 300, exclude=b) == 2
        accept(c, h1, NOW - 300)
        assert available(c, 1, NOW, NOW + 300, exclude=b) == 1
        assert available(c, 1, NOW + 1500, NOW + 2400) == 1
        assert available(c, 1, NOW + 5400, NOW + 7000) == 2
        assert not stock.available_units(c, b, 1)
        c.now = NOW + 1500
        assert [x["id"] for x in stock.available_units(c, b, 1)] == [1]

    exercise(scenario)


def test_substitute_numbers_independent_of_model_limit(exercise):
    def scenario(c):
        rows = {m["id"]: m for m in stock.catalog(c)}
        assert [rows[i]["total"] for i in (11, 12, 13)] == [3, 2, 2]
        assert [
            r[0] for r in c.all("SELECT number FROM units WHERE model_id=11 ORDER BY number")
        ] == list(range(5, 17))
        book(c, NOW + 3600, NOW + 7200, {"11": 3})
        assert available(c, 11, NOW + 7200, NOW + 7300) == 3
        assert available(c, 11, NOW + 7199, NOW + 7300) == 0
        c.sql("UPDATE units SET state='repair' WHERE model_id=11 AND number>6")
        assert available(c, 11, NOW, NOW + 300) == 2
        assert available(c, 11, NOW + 7200, NOW + 7300) == 0
        assert available(c, 11, NOW + 9000, NOW + 9300) == 2

    exercise(scenario)


def test_held_faulty_unit_not_subtracted_twice(exercise):
    def scenario(c):
        b = book(c, NOW - 100, NOW + 3600, {"1": 1})
        issue(c, b, 1, NOW - 100)
        stock.problem(c, 1, "Разъём не работает", b)
        assert available(c, 1, NOW, NOW + 300) == 1
        assert available(c, 1, NOW + 8000, NOW + 9000) == 1

    exercise(scenario)


def test_loan_correction_reserved_until_exact_deadline(exercise):
    def scenario(c):
        b = book(c, NOW + 600, NOW + 3600, {"1": 2}, status="correction")
        c.sql("UPDATE bookings SET due=? WHERE id=?", NOW + 500, b)
        assert available(c, 1, NOW + 600, NOW + 3600) == 0
        assert available(c, 1, NOW + 600, NOW + 3600, exclude=b) == 2
        c.now += 500
        assert available(c, 1, NOW + 600, NOW + 3600) == 2
        for status in ("expired", "declined", "cancelled", "closed"):
            book(c, NOW, NOW + 4000, {"1": 2}, status=status)
        assert available(c, 1, NOW + 600, NOW + 3600) == 2

    exercise(scenario)


@pytest.mark.parametrize(
    "role,normal,special,senior",
    [
        ("member", True, False, False),
        ("manual", False, False, False),
        ("tech", False, True, False),
        ("head", False, True, False),
        ("admin", False, False, False),
        ("senior", True, False, True),
    ],
)
def test_responsible_only_extends_current_order(exercise, role, normal, special, senior):
    def scenario(c):
        user = c.user(who(c, role))
        for flag in (False, True):
            rows = {m["id"]: m for m in stock.catalog(c, responsible=flag, user=user)}
            assert rows[4]["allowed"] is (normal or flag)
            assert rows[15]["allowed"] is special and rows[16]["allowed"] is senior
            assert not any(
                key in rows[1] for key in ("inventory", "serial", "holder", "issued", "units")
            )
            if not special:
                with pytest.raises(Problem) as e:
                    stock.check(c, {"15": 1}, NOW, NOW + 600, user=user, responsible=flag)
                assert e.value.status == 403
        assert c.user(user["id"])["profile"] == user["profile"]

    exercise(scenario)


@pytest.mark.parametrize(
    "items", [{}, {"1": 0}, {"01": 1}, {"1": True}, {"1": 1.1}, {"1": 1000000}, {"1": "1"}, [1], {1: 1}]
)
def test_bad_request_keeps_inventory_unchanged(exercise, items):
    def scenario(c):
        with pytest.raises(Problem) as exc:
            stock.check(c, items, NOW, NOW + 3600)
        assert exc.value.status == 422

    exercise(scenario)


def test_transient_equipment_restriction_overrides_responsible_and_role(exercise):
    def scenario(c):
        u = c.user(who(c, "tech"))
        c.sql(
            "INSERT INTO restrictions(user_id,scope,reason,created,actor,until_at) VALUES(?,'equipment','Проверка',?,?,?)",
            u["id"],
            NOW,
            c.uid,
            NOW + 100,
        )
        for key in ("1", "4", "15"):
            with pytest.raises(Problem) as exc:
                stock.check(c, {key: 1}, NOW, NOW + 400, user=u, responsible=True)
            assert exc.value.status == 403
        c.now += 100
        stock.check(c, {"15": 1}, c.now, NOW + 400, user=u)
        assert json.loads(c.user(u["id"])["profile"])["level"] == "Стажёр"

    exercise(scenario)


def test_calendar_matches_the_checkout_when_fund_has_spares(exercise):
    def scenario(c):
        book(c, NOW + 3600, NOW + 7200, {"11": 3})
        segments = stock.calendar(c, 11, NOW, NOW + 12000)
        for start, end in ((0, 3600), (1200, 3660), (7200, 8200), (7201, 9000)):
            amount = available(c, 11, NOW + start, NOW + end)
            assert all(
                stock.fits(segments, NOW + start, NOW + end, n) == (n <= amount) for n in range(1, 5)
            )

    exercise(scenario)
