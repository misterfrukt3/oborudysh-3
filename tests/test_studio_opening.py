"""06.02, 06.12–06.15. Передача следующей студии по фактическому приёму."""

import pytest
from test_reports import START, at
from test_reports import db as db
from test_work import image

from app import schedule
from app.common import iso, packed


def visit(db, room, *, second=False, needs=(), **kw):
    return db.booking(
        room,
        who="manual" if second else "member",
        start=at(16, 15) if second else at(15),
        end=at(18) if second else at(16),
        opener="admin",
        receiver="tech",
        approved_by="senior",
        approved_at=at(14),
        data=packed({"needs": list(needs), **kw.pop("detail", {})}),
        **kw,
    )


def opening(db, n, *, blocked=False, who="admin"):
    path = f"/work/{n}"
    card = db.request(who, path)
    assert ("open" in card["actions"]) is not blocked
    payload = {"action": "open", "version": card["version"]}
    if blocked:
        db.request(who, path, payload, status=409)
        assert db.sql("SELECT version,status,issue_at FROM bookings WHERE id=?", n) == [
            (card["version"], "approved", None)
        ]
        assert not db.sql("SELECT 1 FROM work_events WHERE booking_id=?", n)
        return card
    assert "previousStudio" not in card and "open" not in card["hints"]
    assert db.request(who, path, payload)["version"] == card["version"] + 1
    assert db.sql("SELECT status,issue_at FROM bookings WHERE id=?", n) == [("issued", db.now)]


def submit(db, n):
    path = f"/work/{n}"
    v = db.request("member", path)["version"]
    photo = db.request(
        "member", path + "/photos", {"version": v, "purpose": "submit", "image": image()}
    )
    db.request("member", path, {"version": v, "action": "submit", "photos": [photo["number"]]})


def accept(db, n, **detail):
    path = f"/work/{n}"
    v = db.request("tech", path)["version"]
    return db.request("tech", path, {"version": v, "action": "studio", "outcome": "accept", **detail})


def day(db, room, exclude):
    def read(c):
        c.signed_in(db.ids["admin"])
        return schedule.studio_day(c, room, START, exclude=exclude)

    return db.store.run(read)


def gap(db, room, minutes):
    config = schedule.initial()
    config[room]["gap"] = minutes
    db.sql("INSERT OR REPLACE INTO rental_config VALUES(1,1,?)", packed(config))


@pytest.mark.parametrize("room", schedule.ROOMS)
@pytest.mark.parametrize("marked", [False, True])
def test_unfinished_before_and_after_author_submission_and_late_receipt(db, room, marked):
    first = visit(db, room, ref_no=184)
    second = visit(db, room, second=True)
    db.now = at(15)
    if marked:
        opening(db, first)
    db.now = at(16, 15)
    card = opening(db, second, blocked=True)
    assert card["previousStudio"] == {"number": first, "displayNo": 184}
    assert "Предыдущая бронь" in card["hints"]["open"]
    for actor in ("manual", "tech"):
        view = db.request(actor, f"/work/{second}")
        assert "previousStudio" not in view and "open" not in view["hints"]
        db.request(actor, f"/work/{second}", {"version": 1, "action": "open"}, status=403)
    # Отметка открытия не является условием сдачи. Сами снимки время не освобождают.
    submit(db, first)
    pending = opening(db, second, blocked=True, who="senior")
    assert pending["previousStudio"] == card["previousStudio"]
    assert "отправил фото" in pending["hints"]["open"]
    db.now = at(16, 20)
    accept(db, first)
    assert day(db, room, second)["free"][0]["start"] == iso(at(16, 35))
    db.now = at(16, 35) - 1
    prep = opening(db, second, blocked=True)
    assert "previousStudio" not in prep and "16:35 мск" in prep["hints"]["open"]
    db.now += 1
    opening(db, second)


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_undelivered_may_be_cancelled_only_by_senior_then_ready_without_gap(db, room):
    first = visit(db, room)
    second = visit(db, room, second=True)
    db.now = at(16, 15)
    assert "старший" in opening(db, second, blocked=True)["hints"]["open"]
    cancel = {"action": "cancel_staff", "version": 1, "reason": "Съёмка не состоялась"}
    db.request("senior", f"/rental/booking/{first}", cancel)
    opening(db, second)


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_real_1610_receipt_opens_1625_and_other_studio_is_independent(db, room):
    first = visit(db, room)
    second = visit(db, room, second=True)
    other = visit(db, "626" if room == "628" else "628", second=True)
    db.now = at(16)
    submit(db, first)
    db.now = at(16, 10)
    accept(db, first, outcome="note", note="Убрали стойку")
    db.now = at(16, 15)
    assert day(db, room, second)["free"][0]["start"] == iso(at(16, 25))
    assert "18.01.2027 в 16:25 мск" in opening(db, second, blocked=True)["hints"]["open"]
    opening(db, other)
    db.now = at(16, 25)
    opening(db, second)


@pytest.mark.parametrize("room", schedule.ROOMS)
def test_zero_gap_still_needs_receipt_and_changed_gap_is_rechecked(db, room):
    gap(db, room, 0)
    first = visit(db, room)
    second = visit(db, room, second=True)
    db.now = at(16, 15) + 1
    submit(db, first)
    opening(db, second, blocked=True)
    accept(db, first)
    assert "open" in db.request("admin", f"/work/{second}")["actions"]
    gap(db, room, 20)
    db.request("admin", f"/work/{second}", {"action": "open", "version": 1}, status=409)
    db.now = at(16, 35)
    assert "16:35:01 мск" in opening(db, second, blocked=True)["hints"]["open"]
    db.now += 1
    opening(db, second)


@pytest.mark.parametrize(
    ("effect", "needs", "blocked"),
    [("none", True, False), ("feature", False, False), ("feature", True, True), ("room", False, True)],
)
def test_actual_acceptance_with_problem_blocks_only_affected_shoots(db, effect, needs, blocked):
    room = "628"
    first = visit(db, room)
    second = visit(db, room, second=True, needs=["Белый фон"] if needs else [])
    db.now = at(16, 10)
    submit(db, first)
    feature = {"feature": "Белый фон"} if effect == "feature" else {}
    accept(db, first, outcome="problem", effect=effect, note="Проверить крепления", **feature)
    db.now = at(16, 15)
    opening(db, second, blocked=True)
    db.now = at(16, 25)
    if blocked:
        card = opening(db, second, blocked=True)
        assert ("временно закрыта" if effect == "room" else "недоступна") in card["hints"]["open"]
        path = f"/work/{first}"
        current = db.request("senior", path)
        db.request(
            "senior",
            path,
            {
                "version": current["version"],
                "action": "resolve",
                "verdict": "clear",
                "case": current["issues"][0]["id"],
                "revision": 1,
                "reason": "Проверено",
            },
        )
    # Перерыв идёт от приёма, а не от решения старшего по проблеме.
    opening(db, second)


def test_opening_rechecks_manual_block_after_card_loaded(db):
    n = visit(db, "626", second=True)
    db.now = at(16, 15)
    assert "open" in db.request("admin", f"/work/{n}")["actions"]
    db.sql(
        "INSERT INTO studio_blocks(room,starts,ends,reason,actor) VALUES('626',?,?,?,?)",
        db.now,
        at(17),
        "Подготовка помещения",
        db.ids["senior"],
    )
    db.request("admin", f"/work/{n}", {"action": "open", "version": 1}, status=409)
    assert "временно закрыта" in opening(db, n, blocked=True)["hints"]["open"]
    db.now = at(17)
    opening(db, n)


def test_previous_day_without_opening_and_late_problem_at_moscow_midnight(db):
    first = db.booking(
        "626", start=at(-4), end=at(-3), opener="admin", receiver="tech", approved_by="senior"
    )
    next_id = db.booking(
        "626", start=at(0), end=at(1), opener="admin", approved_by="senior", approved_at=at(-4)
    )
    db.now = at(0, 3)
    submit(db, first)
    assert opening(db, next_id, blocked=True)["previousStudio"]["number"] == first
    assert day(db, "626", next_id)["busy"][0]["end"] == iso(db.now)
    accept(db, first, outcome="problem", effect="none", note="Мелкая царапина")
    db.now += 1
    assert day(db, "626", next_id)["busy"][0]["end"] == iso(at(0, 3))
    assert "18.01.2027 в 00:18 мск" in opening(db, next_id, blocked=True)["hints"]["open"]
    db.now = at(0, 18)
    opening(db, next_id)
