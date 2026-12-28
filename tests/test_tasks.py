"""Проверки 02.00, 07, 12.06 и 19.06 на изолированной учебной базе."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from app import jobs, rental_actions, tasks
from app.booking_core import assigned
from app.common import Problem, fixture, packed, timestamp
from app.store import Store

BASE = timestamp("2027-01-21T14:00:00+03:00")
MINUTE = 60
DAY = 86400


@pytest.fixture
def run():
    with TemporaryDirectory(dir=Path("tmp"), prefix="tasks-") as directory:
        db = Store(Path(directory) / "temporary.db", demo=True, clock=lambda: BASE)
        try:
            yield db.run
        finally:
            db.close()


def who(c, role):
    return c.one("SELECT id FROM users WHERE telegram_id=?", fixture("actors")[role]["id"])[0]


def sign(c, role):
    c.signed_in(who(c, role))


def book(
    c,
    at=30,
    end=240,
    *,
    kind="equipment",
    status="approved",
    owner="member",
    staff=None,
    title="Макет",
    data=None,
    items=None,
):
    return c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,items,status,created,updated,title,org,data,curator)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        who(c, owner),
        kind,
        BASE + at * 60,
        BASE + end * 60,
        packed(items or ({"1": 1} if kind == "equipment" else {})),
        status,
        c.now,
        c.now,
        title,
        "Студсовет",
        packed(data or {}),
        who(c, staff) if staff else None,
    ).lastrowid


def row(c, n):
    return c.one("SELECT * FROM bookings WHERE id=?", n)


def change(c, **kwargs):
    return tasks.command(c, "POST", ["desk"], kwargs)


def here(c, show=False, free=False, until="17:00", busy=None):
    version = tasks.read(c, ["desk"])["version"]
    return change(
        c,
        action="presence",
        version=version,
        visible=show,
        free=free,
        until=until,
        busy=busy or [],
        **({"audience": "members"} if show else {}),
    )


def watch(c, value=True):
    return tasks.command(c, "POST", ["board"], {"enabled": value})


def select(desk, *numbers, confirm=False):
    return {
        "action": "claim",
        "version": desk["version"],
        "accept": confirm,
        "visits": [
            {k: v[k] for k in ("key", "signature")}
            for v in desk["visits"]
            if v["number"] in numbers and not v["reason"]
        ],
    }


def alerts(c):
    return c.all("SELECT * FROM outbox WHERE event_key LIKE 'desk-board:%' AND delivered IS NOT NULL")


def test_board_private_default_and_admin_level_independent(run):
    def scenario(c):
        sign(c, "admin")
        here(c, True)
        assert tasks.can_board(c) and tasks.board_count(c) == 0
        assert len(tasks.read(c, ["board"])["people"]) == 1
        sign(c, "second")
        here(c, free=True)
        assert len(tasks.read(c, ["desk"])["people"]) == 2
        sign(c, "member")
        b = tasks.read(c, ["board"])
        assert b["count"] == 0 and len(b["people"]) == 1
        assert set(b["people"][0]) == {"name", "until", "free"}
        assert "Ольга" in b["people"][0]["name"]
        for path in (["desk"], ["state"], ["meta"], ["person", "1"]):
            with pytest.raises(Problem):
                tasks.read(c, path)
        with pytest.raises(Problem):
            tasks.query(c, {"view": "day"})
        with pytest.raises(Problem):
            change(c, action="leave", version=1)

    run(scenario)


def test_t21_watch_survives_busy_and_retry_only_once(run):
    def scenario(c):
        sign(c, "member")
        watch(c)
        watch(c)
        assert c.one("SELECT count(*) FROM desk_watch")[0] == 1
        sign(c, "admin")
        here(c, True, True)
        sign(c, "second")
        here(c, True, True)
        tasks.tick(c)
        assert c.one("SELECT count(*) FROM outbox WHERE route='board'")[0] == 1
        here(c)
        sign(c, "admin")
        here(c, True, False)
        jobs.deliver(c)
        assert not alerts(c) and c.one("SELECT 1 FROM desk_watch")
        here(c, True, True, busy=[{"start": "now", "end": "14:12"}])
        c.now += 12 * 60
        tasks.tick(c)
        jobs.deliver(c)
        tasks.tick(c)
        jobs.deliver(c)
        assert len(alerts(c)) == 1 and not c.one("SELECT 1 FROM desk_watch")
        sign(c, "member")
        assert tasks.board_count(c) == 1
        watch(c)
        assert not tasks.read(c, ["board"])["watching"]
        c.now = BASE + 181 * 60
        tasks.tick(c)
        assert tasks.board_count(c) == 0

    run(scenario)


@pytest.mark.parametrize("stop", ["cancel", "unverified", "account", "admin_lost"])
def test_t21_pending_alert_preflight(run, stop):
    def scenario(c):
        sign(c, "member")
        uid = c.uid
        watch(c)
        sign(c, "admin")
        here(c, True, True)
        assert c.one("SELECT id FROM outbox WHERE route='board'")
        if stop == "admin_lost":
            c.sql("UPDATE grants SET staff='none' WHERE user_id=?", c.uid)
            assert not c.one("SELECT 1 FROM desk_presence")
        elif stop == "unverified":
            profile = c.user(uid)["profile"]
            c.sql("UPDATE users SET verified=NULL,profile=NULL WHERE id=?", uid)
            c.sql("UPDATE users SET verified=?,profile=? WHERE id=?", BASE, profile, uid)
        elif stop == "account":
            c.sql("UPDATE users SET archived=? WHERE id=?", c.now, uid)
        else:
            sign(c, "member")
            watch(c, False)
        jobs.deliver(c)
        assert not alerts(c)
        assert bool(c.one("SELECT 1 FROM desk_watch")) == (stop == "admin_lost")

    run(scenario)


@pytest.mark.parametrize(
    "until,busy",
    [
        ("24:00", []),
        ("13:59", []),
        ("14:01:00", []),
        ("9:05", []),
        ("14:60", []),
        ("17:00", [{"start": "13:00", "end": "14:01"}]),
        ("17:00", [{"start": "14:00", "end": "16:00"}, {"start": "15:00", "end": "16:30"}]),
    ],
)
def test_presence_invalid_period(run, until, busy):
    def scenario(c):
        sign(c, "senior")
        with pytest.raises(Problem):
            here(c, True, True, until, busy)
        assert not c.one("SELECT 1 FROM desk_presence")

    run(scenario)


def test_t09_desk_race_no_partial_claim_no_interception(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, staff="tech")
        second = book(c, at=55, staff="tech")
        book(c, kind="626")
        book(c, at=-10, end=200)
        book(c, at=1 + 180)
        book(c, status="cancelled")
        preview = tasks.query(c, {"view": "desk", "until": "17:00"})
        assert [x["number"] for x in preview["visits"]] == [n, second]
        assert not c.one("SELECT * FROM desk_presence") and row(c, n)["version"] == 1
        here(c)
        a = select(tasks.read(c, ["desk"]), n)
        sign(c, "second")
        here(c)
        b = select(tasks.read(c, ["desk"]), n, second)
        sign(c, "admin")
        assert change(c, **a)["count"] == 1
        fresh = row(c, n)
        assert assigned(fresh, "opener") == c.uid and assigned(fresh, "receiver") == who(c, "tech")
        assert fresh["status"] == "approved" and fresh["starts"] == BASE + 1800
        sign(c, "second")
        with pytest.raises(Problem):
            change(c, **b)
        assert row(c, second)["version"] == 1
        v = tasks.read(c, ["desk"])["visits"][0]
        assert "коллега" in v["reason"]
        with pytest.raises(Problem):
            change(
                c, action="claim", version=1, visits=[{"key": v["key"], "signature": v["signature"]}]
            )
        assert row(c, n)["version"] == 2
        sign(c, "admin")
        change(c, action="leave", version=1)
        assert tasks.read(c, ["desk"])["remaining"][0]["number"] == n
        assert assigned(row(c, n), "opener") == c.uid
        rental_actions.act(c, n, {"version": 2, "action": "release", "slot": "opener"})
        assert not tasks.read(c, ["desk"])["remaining"]

    run(scenario)


def test_desk_busy_clashes_and_distinct_prior_notifications(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, staff="second")
        m = book(c, at=45, staff="second")
        own = book(c, at=30, staff="admin")
        here(c, busy=[{"start": "14:40", "end": "14:50"}])
        d = tasks.read(c, ["desk"])
        assert d["visits"][0]["clash"][0]["number"] == own
        assert d["visits"][-1]["busy"]
        with pytest.raises(Problem):
            change(c, **select(d, n, m))
        change(c, **select(d, n, m, confirm=True))
        assert c.one("SELECT count(*) FROM outbox WHERE recipient=?", who(c, "second"))[0] == 1
        assert c.one("SELECT count(*) FROM outbox WHERE recipient=?", who(c, "member"))[0] == 2
        assert row(c, own)["version"] == 1
        late = book(c, at=180)
        assert select(tasks.read(c, ["desk"]), late)["visits"] and row(c, late)["version"] == 1
        c.now += 180 * 60 + 1
        tasks.tick(c)
        assert not tasks.read(c, ["desk"])["active"] and assigned(row(c, m), "opener") == c.uid

    run(scenario)


def test_desk_self_drop_and_return_boundaries(run):
    def scenario(c):
        sign(c, "admin")
        for idx, permit in enumerate(({}, {"permit": {"until": BASE + 2000}}), 1):
            n = book(c, at=-30, end=60, status="issued", data=permit, staff="second")
            c.sql("UPDATE bookings SET issue_at=? WHERE id=?", BASE - 1500, n)
            c.sql(
                "INSERT INTO holdings(booking_id,unit_id,issuer,issued) VALUES(?,?,?,?)",
                n,
                idx,
                c.uid,
                BASE - 1500,
            )
        here(c, until="15:00")
        d = tasks.read(c, ["desk"])
        assert len(d["visits"]) == 1 and d["visits"][0]["action"] == "return"
        change(c, **select(d, 1))
        assert (
            assigned(row(c, 1), "opener") == who(c, "second")
            and assigned(row(c, 1), "receiver") == c.uid
        )

    run(scenario)


def plan(c, view="day", **kw):
    return tasks.query(c, {"view": view, **kw})


def orders(c, group="active", *, search=False, page=0, **f):
    return tasks.query(
        c, {"view": "search" if search else "orders", "group": group, "filters": f, "page": page}
    )


def log(c, n, version, event, actor, t):
    c.sql("INSERT INTO work_events VALUES(?,?,?,?,?,?)", n, version, event, who(c, actor), t, "{}")


def hold(c, n, unit):
    c.sql("UPDATE bookings SET issue_at=? WHERE id=?", BASE - 3600, n)
    return c.sql(
        "INSERT INTO holdings(booking_id,unit_id,issuer,issued) VALUES(?,?,?,?)",
        n,
        unit,
        who(c, "tech"),
        BASE - 3600,
    ).lastrowid


def test_split_room_week_shows_two_appointments_one_booking(run):
    def scenario(c):
        sign(c, "second")
        n = book(c, kind="628")
        c.sql("UPDATE bookings SET opener=? WHERE id=?", who(c, "admin"), n)
        week = plan(c, "week")
        assert len(week["days"]) == 7
        day = next(x for x in week["days"] if x["load"])
        assert day == {
            "date": "2027-01-21",
            "load": 2,
            "issue": 0,
            "receive": 0,
            "studio": 1,
            "free": 1,
        }
        assert [x["action"] for x in plan(c, staff=who(c, "admin"))["rows"]] == ["open"]
        free = plan(c, quick="unclaimed")["rows"]
        assert len(free) == 1 and free[0]["action"] == "receive" and free[0]["canTake"]
        b = {"key": free[0]["key"], "version": 1}
        tasks.command(c, "POST", ["take"], b)
        with pytest.raises(Problem):
            tasks.command(c, "POST", ["take"], b)
        r = row(c, n)
        assert r["opener"] == who(c, "admin") and r["receiver"] == c.uid
        assert plan(c, quick="mine")["rows"][0]["action"] == "receive"
        assert not orders(c, "unclaimed")["rows"]

    run(scenario)


def test_one_at_a_time_take_requires_new_confirmation_on_clash(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c)
        book(c, staff="admin", items={"1": 1, "3": 2})
        free = plan(c, quick="unclaimed")["rows"][0]
        assert free["clash"][0]["amount"] == 3
        b = {"key": free["key"], "version": 1, "signature": free["signature"]}
        with pytest.raises(Problem):
            tasks.command(c, "POST", ["take"], b)
        book(c, staff="admin")
        b["accept"] = True
        with pytest.raises(Problem):
            tasks.command(c, "POST", ["take"], b)
        b["signature"] = plan(c, quick="unclaimed")["rows"][0]["signature"]
        tasks.command(c, "POST", ["take"], b)
        assert row(c, n)["opener"] == c.uid and row(c, n)["receiver"] is None

    run(scenario)


def test_actual_executors_stay_in_history_after_reassignment(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, at=-90, end=-15, status="closed", staff="second")
        c.sql("UPDATE bookings SET issue_at=?,closed_at=? WHERE id=?", BASE - 5400, BASE - 900, n)
        log(c, n, 2, "issue", "admin", BASE - 5300)
        log(c, n, 3, "receive", "tech", BASE - 800)
        assert [r["action"] for r in plan(c, "tasks", mode="done")["rows"]] == ["issue"]
        sign(c, "tech")
        tasks_done = plan(c, "tasks", mode="done")["rows"]
        assert tasks_done[0]["number"] == n and tasks_done[0]["done"]
        assert [r["action"] for r in tasks_done] == ["return"]
        assert len(plan(c)["rows"]) == 2 and plan(c)["counts"]["mine"] == 1
        sign(c, "second")
        assert not plan(c, "tasks", mode="done")["rows"]

    run(scenario)


def test_t20_digest_follows_live_actions_and_preferred_sections(run):
    from app import reports_digest

    def scenario(c):
        sign(c, "admin")
        active = book(c, at=60, staff="admin")
        late = book(c, at=-1450, end=600, staff="admin")
        book(c, staff="admin", owner="admin")
        book(c, kind="626")
        submitted = book(c, status="returned", staff="admin")
        c.sql(
            "INSERT INTO report_settings VALUES(?,1,?,?)",
            "personal:" + str(c.uid),
            c.now,
            packed({"sections": ["issue", "check"]}),
        )

        def match():
            digest = reports_digest.personal(c, reports_digest.snapshot(c), c.uid, "morning")
            rows = plan(c, "digest", date=digest["day"])["rows"]
            assert {r["key"] for r in rows} == {r["key"] for r in digest["items"]}
            return {r["number"] for r in rows}

        assert match() == {late, active, submitted}
        c.sql("UPDATE bookings SET starts=starts+?,ends=ends+? WHERE id=?", DAY, DAY, active)
        c.sql("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", c.now, submitted)
        assert match() == {late}
        sign(c, "senior")
        rental_actions.act(
            c, late, {"version": 1, "action": "assign", "target": who(c, "second"), "slot": "opener"}
        )
        sign(c, "admin")
        assert not match()
        given = plan(c, "tasks", mode="given")["rows"]
        assert len(given) == 1 and given[0]["number"] == late and given[0]["successor"]
        sign(c, "second")
        assert match() == {late}

    run(scenario)


def test_advanced_filters_are_per_actor_and_visit_not_period(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, end=3 * 1440)
        c.sql(
            "UPDATE bookings SET opener=?,receiver=?,approved_by=? WHERE id=?",
            c.uid,
            who(c, "second"),
            who(c, "senior"),
            n,
        )
        f = {"from": "2027-01-22", "to": "2027-01-22"}
        assert len(orders(c, **f)["rows"]) == 1
        assert not orders(c, **f, dates="actions")["rows"]
        assert orders(
            c,
            org="Студсовет",
            memberOrg="СО",
            department="Видеоотдел",
            model="1",
            approved=str(who(c, "senior")),
        )["rows"]
        assert not orders(c, memberOrg="Студсовет")["rows"]
        friday = {"from": "2027-01-24", "to": "2027-01-24", "dates": "actions"}
        assert not orders(c, **friday, mine=True)["rows"]
        sign(c, "second")
        assert orders(c, **friday, mine=True)["rows"]
        studio = book(c, kind="626", data={"needs": ["Помощь Media Tech"]})
        assert [r["number"] for r in orders(c, help=True)["rows"]] == [studio]

    run(scenario)


def test_matching_archive_and_numeric_sort(run):
    def scenario(c):
        sign(c, "admin")
        for i in range(32):
            n = book(c, title="Вечер" if i % 2 else "Доклад", status="closed" if i >= 3 else "approved")
            if i >= 3:
                c.sql("UPDATE bookings SET closed_at=? WHERE id=?", c.now, n)
        data = orders(c, "active", search=True, query="@demo_sonya")
        assert data["counts"] == {"people": 1, "active": 3, "held": 0, "studio": 0, "archive": 29}
        assert [r["number"] for r in data["rows"]] == [1, 2, 3]
        assert orders(c, "people", search=True, query="Ясная София")["people"][0]["id"] == who(
            c, "member"
        )
        first = orders(c, "archive", sort="asc")
        second = orders(c, "archive", page=1, sort="asc")
        assert first["more"] and not second["more"]
        assert len(first["rows"]) == 20 and len(second["rows"]) == 9
        assert len(orders(c, "archive", search=True)["rows"]) == 20
        assert [x["number"] for x in first["rows"] + second["rows"]] == list(range(4, 33))
        assert len(orders(c, query="вечер")["rows"]) == 1
        assert orders(c, "archive", sort="desc")["rows"][0]["number"] == 32
        assert not orders(c, query="%' OR 1=1")["rows"]

    run(scenario)


def test_search_history_and_presets_are_separate_and_private(run):
    def scenario(c):
        sign(c, "admin")

        def pref(**b):
            return tasks.command(c, "POST", ["preferences"], b)

        for i in range(7):
            pref(action="remember", query="Тест " + str(i))
        pref(action="remember", query="тЕст 3")
        pref(action="save", label="Завтра", filters={"help": True, "sort": "desc"})
        meta = tasks.read(c, ["meta"])
        assert meta["recent"] == ["тЕст 3", "Тест 6", "Тест 5", "Тест 4", "Тест 2"]
        pid = meta["presets"][0]["id"]
        sign(c, "second")
        assert not tasks.read(c, ["meta"])["recent"] and not tasks.read(c, ["meta"])["presets"]
        with pytest.raises(Problem):
            pref(action="remove", id=pid)
        sign(c, "admin")
        pref(action="clear")
        assert not tasks.read(c, ["meta"])["recent"] and tasks.read(c, ["meta"])["presets"]
        pref(action="remove", id=pid)
        assert not tasks.read(c, ["meta"])["presets"]
        orders(c, query="🎥" * 50)
        with pytest.raises(Problem):
            orders(c, query="🎥" * 51)
        with pytest.raises(Problem):
            orders(c, sort="DROP")

    run(scenario)


def test_physical_state_partial_return_holder_card_and_forecast(run):
    def scenario(c):
        sign(c, "admin")
        ids = [r[0] for r in c.all("SELECT id FROM units WHERE model_id=12 ORDER BY number")]
        assert len(ids) == 5
        a = book(c, at=-60, end=-10, status="issued", data={"eta": BASE + 300}, items={"12": 1})
        b = book(c, at=-60, end=15, status="issued", items={"12": 2})
        hold(c, a, ids[0])
        hold(c, b, ids[1])
        part = hold(c, b, ids[2])
        c.sql("UPDATE holdings SET received=?,receiver=? WHERE id=?", c.now, c.uid, part)
        c.sql("UPDATE units SET state='repair' WHERE id=?", ids[3])
        future = book(c, items={"12": 2})

        def model():
            return next(m for m in tasks.read(c, ["state"])["models"] if m["id"] == 12)

        m = model()
        assert [u["status"] for u in m["units"]] == ["late", "issued", "prep", "repair", "free"]
        assert m["units"][0]["late"] == 600 and timestamp(m["units"][0]["ready"]) == BASE + 2100
        assert m["future"][0]["number"] == future and m["future"][0]["count"] == 2
        assert "unit" not in m["future"][0]
        assert orders(c, "held", search=True, query="УЧ-12-03")["rows"][0]["number"] == a
        assert orders(c, "held", search=True, query="DEMO-12-04")["rows"][0]["number"] == b
        assert (
            orders(c, instance=str(ids[2]), issued=who(c, "tech"), received=c.uid)["rows"][0]["number"]
            == b
        )
        c.sql("UPDATE bookings SET status='returned',submitted_at=? WHERE id=?", c.now, a)
        card = tasks.read(c, ["person", str(who(c, "member"))])
        assert (
            len(card["held"]) == 2
            and card["held"][0]["status"] == "check"
            and not card["held"][0]["late"]
        )
        c.now += 1800
        assert model()["units"][2]["status"] == "free"

    run(scenario)


def test_ended_shift_keeps_existing_unfinished_work(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, staff="admin")
        here(c, True, True)
        change(c, action="leave", version=1)
        d = tasks.read(c, ["desk"])
        assert [x["number"] for x in d["remaining"]] == [n]
        assert not d["visits"] and not d["people"]
        here(c, until="16:00")
        assert not tasks.read(c, ["desk"])["show"]

    run(scenario)


def test_partial_desk_update_does_not_duplicate_other_visit(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, at=15, end=95, staff="second")
        here(c)
        d = tasks.read(c, ["desk"])
        b = select(d, n)
        assert len(b["visits"]) == 2
        change(c, **b)
        latest = row(c, n)
        assert latest["curator"] == c.uid and latest["version"] == 2
        assert c.one("SELECT count(*) FROM booking_events WHERE booking_id=?", n)[0] == 1
        assert c.one("SELECT count(*) FROM outbox WHERE recipient=?", who(c, "second"))[0] == 1
        sign(c, "second")
        assert {r["slot"] for r in plan(c, "tasks", mode="given")["rows"]} == {"opener", "receiver"}
        assert not plan(c, "tasks")["rows"]

    run(scenario)


def test_history_pages_after_filter_and_newest_first(run):
    def scenario(c):
        sign(c, "admin")
        for i in range(25):
            n = book(c, at=-120, end=-40, status="closed")
            c.sql(
                "UPDATE bookings SET closed_at=?,issue_at=? WHERE id=?",
                BASE - 3000 + i,
                BASE - 4000 + i,
                n,
            )
            log(c, n, 2, "issue", "admin", BASE - 4000 + i)
            log(c, n, 3, "receive", "tech", BASE - 3000 + i)
        data = plan(c, "tasks", mode="done", resource="equipment")
        assert data["more"] and data["total"] == 25
        assert [r["number"] for r in data["rows"]] == list(range(25, 5, -1))
        second = plan(c, "tasks", mode="done", resource="equipment", page=1)
        assert not second["more"] and [r["number"] for r in second["rows"]] == [5, 4, 3, 2, 1]
        assert not plan(c, "tasks", mode="done", resource="626")["rows"]

    run(scenario)


def test_overnight_schedule_and_monday_boundary(run):
    def scenario(c):
        sign(c, "admin")
        book(c, at=599, end=600, staff="admin")
        assert [r["action"] for r in plan(c, date="2027-01-21")["rows"]] == ["issue"]
        assert [r["action"] for r in plan(c, date="2027-01-22")["rows"]] == ["return"]
        week = plan(c, "week", date="2027-01-24")
        assert week["days"][0]["date"] == "2027-01-18" and week["days"][-1]["date"] == "2027-01-24"
        assert not plan(c, "week", date="2027-01-25")["rows"]
        with pytest.raises(Problem):
            plan(c, date="2027-02-29")

    run(scenario)


def test_held_unassigned_return_is_only_remaining_visit(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, at=-60, end=30, status="issued")
        hold(c, n, 1)
        tasks_free = plan(c, quick="unclaimed")["rows"]
        assert len(tasks_free) == 1 and tasks_free[0]["action"] == "return" and tasks_free[0]["canTake"]
        tasks.command(c, "POST", ["take"], {"version": 1, "key": tasks_free[0]["key"]})
        assert assigned(row(c, n), "receiver") == c.uid and assigned(row(c, n), "opener") is None
        assert not orders(c, "unclaimed")["rows"]

    run(scenario)


def test_broken_search_query_never_saved_or_exposed_to_colleague(run):
    def scenario(c):
        sign(c, "admin")
        for q in ["x" * 101, "🎥" * 51, "", [], 42]:
            with pytest.raises(Problem):
                tasks.command(c, "POST", ["preferences"], {"action": "remember", "query": q})
        assert not tasks.read(c, ["meta"])["recent"]
        with pytest.raises(Problem):
            tasks.query(c, {"view": "orders", "filters": {"staff": []}})
        with pytest.raises(Problem):
            tasks.query(c, {"view": "orders", "page": True})
        with pytest.raises(Problem):
            tasks.query(c, {"view": "search", "filters": {"unknown": True}})

    run(scenario)


def assignment(c, n, slot="both", target=None):
    return tasks.query(c, {"view": "assignment", "number": n, "slot": slot, "uid": target or c.uid})


def test_booking_modal_clash_and_changed_signature_stay_atomic(run):
    from app import rental_views

    def scenario(c):
        sign(c, "admin")
        n = book(c)
        other = book(c, staff="admin", items={"1": 1, "3": 2})
        check = rental_views.details(c, n)["staff"]["assignment"]
        assert check == assignment(c, n) and check["warning"]
        assert len(check["visits"]) == 2 and check["visits"][0]["clash"][0]["number"] == other
        assert check["visits"][0]["clash"][0]["amount"] == 3
        b = {"action": "take", "version": 1, "slot": "both"}
        with pytest.raises(Problem):
            rental_actions.act(c, n, b)
        assert not row(c, n)["curator"]
        b["scheduleAck"] = check["signature"]
        book(c, staff="admin")
        with pytest.raises(Problem):
            rental_actions.act(c, n, b)
        assert not row(c, n)["curator"]
        b["scheduleAck"] = assignment(c, n)["signature"]
        rental_actions.act(c, n, b)
        assert row(c, n)["curator"] == c.uid
        check = assignment(c, n)
        assert all(x["number"] != n for v in check["visits"] for x in v["clash"])

    run(scenario)


def test_combined_approval_cannot_preempt_conflict_prompt(run):
    def scenario(c):
        sign(c, "senior")
        book(c, staff="senior")
        n = book(c, kind="626", status="pending")
        b = {"action": "approve_take", "version": 1}
        with pytest.raises(Problem) as e:
            rental_actions.act(c, n, b)
        assert e.value.status == 409 and "пересечение" in str(e.value)
        assert row(c, n)["status"] == "pending" and row(c, n)["approved_by"] is None
        rental_actions.act(c, n, {**b, "scheduleAck": assignment(c, n)["signature"]})
        assert row(c, n)["curator"] == c.uid and row(c, n)["status"] == "approved"

    run(scenario)


def test_transfer_warning_does_not_replace_recipients_consent(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, staff="admin")
        book(c, staff="tech", at=45)
        target = who(c, "tech")
        preview = assignment(c, n, "receiver", target)
        assert preview["warning"] and len(preview["visits"]) == 1
        rental_actions.act(
            c, n, {"action": "transfer", "slot": "receiver", "target": target, "version": 1}
        )
        previous = c.uid
        invite = c.one("SELECT id FROM transfers WHERE booking_id=?", n)[0]
        sign(c, "tech")
        response = {"action": "answer_transfer", "accept": True, "version": 2, "invite": invite}
        with pytest.raises(Problem):
            rental_actions.act(c, n, response)
        with pytest.raises(Problem):
            rental_actions.act(c, n, {**response, "scheduleAck": preview["signature"]})
        assert (
            row(c, n)["curator"] == previous
            and not c.one("SELECT ended FROM transfers WHERE id=?", invite)[0]
        )
        response["scheduleAck"] = assignment(c, n, "receiver")["signature"]
        rental_actions.act(c, n, response)
        assert assigned(row(c, n), "receiver") == target and assigned(row(c, n), "opener") == previous

    run(scenario)


def test_busy_intervals_never_in_booking_projection_or_unauthorized_target_query(run):
    from app import rental_views

    def scenario(c):
        sign(c, "admin")
        here(c, busy=[{"start": "14:12", "end": "14:59"}])
        candidate = c.uid
        n = book(c)
        own = assignment(c, n, "opener")
        assert own["warning"] and own["visits"][0]["busy"] is True
        assert "14:12" not in packed(own) and "14:59" not in packed(own)
        sign(c, "member")
        details = rental_views.details(c, n)
        assert "staff" not in details and "assignment" not in details and "clash" not in packed(details)
        with pytest.raises(Problem):
            assignment(c, n, "opener", candidate)
        sign(c, "tech")
        with pytest.raises(Problem):
            assignment(c, n, "opener", candidate)
        sign(c, "senior")
        b = {"action": "assign", "version": 1, "target": candidate, "slot": "opener"}
        with pytest.raises(Problem):
            rental_actions.act(c, n, b)
        check = assignment(c, n, "opener", candidate)
        rental_actions.act(c, n, {**b, "scheduleAck": check["signature"]})
        assert row(c, n)["opener"] == candidate

    run(scenario)


def test_moved_visit_confirm_or_decline_are_independent(run):
    def scenario(c):
        sign(c, "admin")
        n = book(c, staff="admin", data={"reconfirm": ["opener", "receiver"]})
        book(c, staff="admin")
        b = {"action": "confirm", "version": 1, "slot": "opener", "accept": True}
        with pytest.raises(Problem):
            rental_actions.act(c, n, b)
        rental_actions.act(c, n, {**b, "scheduleAck": assignment(c, n, "opener")["signature"]})
        rental_actions.act(
            c, n, {"action": "confirm", "version": 2, "slot": "receiver", "accept": False}
        )
        assert assigned(row(c, n), "opener") == c.uid and not assigned(row(c, n), "receiver")

    run(scenario)


def test_admin_overview_counts_only_open_equipment_visits_and_links_match(run):
    def scenario(c):
        sign(c, "member")
        with pytest.raises(Problem) as denied:
            tasks.read(c, ["overview"])
        assert denied.value.status == 404
        sign(c, "admin")
        assert not tasks.read(c, ["overview"])["receive"]
        book(c, at=10, end=200)
        book(c, at=30, end=DAY // 60 + 180, status="pending")
        book(c, at=20, end=190, status="correction")
        book(c, kind="626")
        book(c, kind="628", status="pending")
        expected = {
            "date": "2027-01-21",
            "issue": 2,
            "receive": 1,
            "pending": 1,
            "correction": 1,
            "approved": 1,
        }
        assert tasks.read(c, ["overview"]) == expected
        for key in ("issue", "receive"):
            info = plan(c, quick=key)
            assert info["total"] == info["counts"][key] == expected[key]
            assert all(item["kind"] == "equipment" and not item["done"] for item in info["rows"])
        sign(c, "senior")
        assert tasks.read(c, ["overview"]) == expected

    run(scenario)
