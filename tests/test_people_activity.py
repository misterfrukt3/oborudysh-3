"""09.01. Staff-only flags must agree with the person's work card and stay batched."""

import pytest
from test_tasks import book, hold, orders, sign, who
from test_tasks import run as run

from app import access, people, service, tasks
from app.common import Problem, packed
from app.store import create_user

FIELDS = ("hasEquipment", "overdue", "hasActive", "hasIssues")


def directory(c):
    result = service.read(c, "people")
    assert set(result) == {"items"}
    return {entry["id"]: entry for entry in result["items"]}


def flags(item):
    result = tuple(item[k] for k in FIELDS)
    assert all(type(v) is bool for v in result)
    return result


@pytest.mark.parametrize("role", ["admin", "senior"])
def test_partial_return_at_deadline_then_inspection_and_acceptance(run, role):
    def scenario(c):
        sign(c, role)
        owner = who(c, "member")
        units = [r[0] for r in c.all("SELECT id FROM units WHERE model_id=12 ORDER BY number")]

        def check(held, overdue, active):
            info = directory(c)
            assert flags(info[owner]) == (held, overdue, active, False)
            assert flags(info[c.uid]) == (False, False, False, False)
            card = tasks.read(c, ["person", str(owner)])
            assert bool(card["held"]) == held
            assert any(row["status"] == "late" for row in card["held"]) == overdue
            assert bool(card["active"]) == active

        check(False, False, False)
        first = book(c, at=-60, end=1, status="issued", items={"12": 2}, data={"eta": c.now + 3600})
        second = book(c, at=-60, end=60, status="issued", items={"12": 1})
        hold(c, first, units[0])
        part = hold(c, first, units[1])
        hold(c, second, units[2])
        c.sql("UPDATE holdings SET received=? WHERE id=?", c.now, part)
        check(True, False, True)
        c.now += 60
        check(True, True, True)
        c.sql("UPDATE bookings SET status='returned', submitted_at=? WHERE id=?", c.now, first)
        check(True, False, True)
        c.sql("UPDATE holdings SET received=? WHERE booking_id=?", c.now, second)
        c.sql("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", c.now, second)
        check(True, False, True)
        c.sql("UPDATE holdings SET received=? WHERE booking_id=?", c.now, first)
        c.sql("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", c.now, first)
        check(False, False, False)

    run(scenario)


def test_open_cases_are_independent_of_active_bookings_and_anonymous_chats(run):
    def scenario(c):
        sign(c, "admin")
        uid = who(c, "member")
        before = directory(c)
        c.sql(
            """INSERT INTO talk_threads(owner,topic,title,anonymous,origin,created)
               VALUES(?,'other','Скрытое обращение',1,'app',?)""",
            uid,
            c.now,
        )
        assert directory(c) == before
        studio = book(c, kind="628", title="Конфиденциальное мероприятие")
        assert flags(directory(c)[uid]) == (False, False, True, False)
        c.sql("UPDATE bookings SET status='problem' WHERE id=?", studio)
        assert flags(directory(c)[uid]) == (False, False, True, True)
        assert orders(c, problem=True)["rows"][0]["number"] == studio
        case = c.sql(
            """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description)
               VALUES(?,1,?,?,'studio','Описание инцидента')""",
            studio,
            c.now,
            c.uid,
        ).lastrowid
        c.sql("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", c.now, studio)
        result = directory(c)
        assert flags(result[uid]) == (False, False, False, True)
        assert flags(result[c.uid]) == (False, False, False, False)
        card = service.read(c, f"people/{uid}")
        assert card["hasTelegramPhoto"] is False
        assert "hasTelegramPhoto" not in result[uid]
        assert set(result[uid]) == (set(card) - {"hasTelegramPhoto"}) | set(FIELDS)
        for marker in ("Скрытое обращение", "Конфиденциальное мероприятие", "Описание инцидента"):
            assert marker not in packed(result)
        c.sql("UPDATE work_cases SET resolved=? WHERE id=?", c.now, case)
        assert flags(directory(c)[uid]) == (False, False, False, False)

    run(scenario)


def test_visibility_metadata_and_staff_counters_match_existing_projections(run):
    def scenario(c):
        sign(c, "senior")
        admin, tech, member, manual = (who(c, role) for role in ("admin", "tech", "member", "manual"))
        c.sql("INSERT INTO discrepancies VALUES(?,?,?)", member, "Уточнить имя", c.now)
        c.sql(
            "INSERT INTO staff_channel_checks(user_id,created,actor,generation) VALUES(?,?,?,1)",
            member,
            c.now,
            c.uid,
        )
        c.sql(
            """INSERT INTO restrictions(user_id,scope,reason,created,actor,until_at)
               VALUES(?,'626','Учебная пауза',?,?,?)""",
            member,
            c.now,
            c.uid,
            c.now + 60,
        )
        c.sql("UPDATE users SET archived=? WHERE id=?", c.now, manual)
        applicant = create_user(c.db, {"id": 91700000001, "first_name": "Анкета"}, c.now)
        c.sql(
            """INSERT INTO applications(number,user_id,kind,scenario,status,version,submitted,due,base_version,username)
               VALUES(1,?,'registration','manual','pending',1,?,?,0,'')""",
            applicant,
            c.now,
            c.now + 120,
        )
        book(c, staff="admin")
        split = book(c, kind="626", owner="manual")
        c.sql("UPDATE bookings SET opener=?, receiver=? WHERE id=?", admin, tech, split)
        issued = book(c, staff="tech", status="issued", end=1440)
        c.sql("UPDATE bookings SET issue_at=? WHERE id=?", c.now, issued)

        for role in ("senior", "admin"):
            sign(c, role)
            rows = directory(c)
            senior = role == "senior"
            for uid, entry in rows.items():
                reference = people.item(c, c.user(uid), senior)
                assert {k: v for k, v in entry.items() if k not in FIELDS} == reference
                assert not set(FIELDS).intersection(access.summary(c, c.user(uid)))
            assert not set(FIELDS).intersection(service.read(c, f"people/{member}"))
            assert not rows[member]["hasIssues"]
            assert (manual in rows) == (applicant in rows) == senior
            if senior:
                assert flags(rows[applicant]) == (False, False, False, False)
                assert rows[manual]["hasActive"]
                assert all(rows[member][k] for k in ("restricted", "issue", "channelCheck"))
            else:
                assert not set(rows[member]).intersection(
                    {"restricted", "issue", "channelCheck", "lastSeen"}
                )
            assert (rows[admin]["visitsToday"], rows[admin]["activeJobs"]) == (3, 2)
            assert (rows[tech]["visitsToday"], rows[tech]["activeJobs"]) == (1, 2)

        sign(c, "senior")
        c.now += 60
        assert not directory(c)[member]["restricted"]
        sign(c, "member")
        with pytest.raises(Problem) as denied:
            service.read(c, "people")
        assert denied.value.status == 403

    run(scenario)


@pytest.mark.parametrize("role", ["admin", "senior"])
def test_number_of_sql_statements_is_independent_of_directory_size(run, role):
    def scenario(c):
        sign(c, role)

        def measured():
            statements = []
            c.db.set_trace_callback(statements.append)
            try:
                result = directory(c)
            finally:
                c.db.set_trace_callback(None)
            return len(result), len(statements)

        size, queries = measured()
        for i in range(72):
            uid = create_user(c.db, {"id": 93000000000 + i, "first_name": "Тест"}, c.now)
            c.sql("UPDATE users SET verified=?,profile='{}',source='manual' WHERE id=?", c.now, uid)
            if i % 2 == 0:
                c.sql("UPDATE grants SET staff='admin' WHERE user_id=?", uid)
            book(c, kind="626", staff="tech")
        assert measured() == (size + 72, queries)

    run(scenario)
