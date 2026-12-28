"""07.06–10. User-facing references are local to the resource, links are permanent."""

import pytest
from test_tasks import BASE, book, change, here, hold, orders, plan, row, select, sign, who
from test_tasks import run as run

from app import rental_views, stock, tasks
from app.booking_core import assigned
from app.common import Problem
from tools.benchmark_pilot import count_sql, isolated, seed


def refs(page):
    return [(x["kind"], x["displayNo"], x["number"]) for x in page["rows"]]


def test_explicit_reference_scopes_all_groups_and_routes_by_permanent_id(run):
    def scenario(c):
        sign(c, "admin")
        left = book(c, kind="626", title="Синяя сцена")
        right = book(c, kind="628", title="Белая сцена")
        gear = book(c, title="Комплект")
        c.sql("UPDATE bookings SET linked=? WHERE id=?", left, gear)
        for _ in range(10):
            book(c, title="Текст №1")
        exact = [("626", 1, left), ("628", 1, right), ("equipment", 1, gear)]
        for query in ("№1", "#1", "№ 001"):
            result = orders(c, query=query)
            assert refs(result) == exact
            active = orders(c, "active", search=True, query=query)
            studio = orders(c, "studio", search=True, query=query)
            assert (
                active["counts"]
                == studio["counts"]
                == {
                    "people": 0,
                    "active": 1,
                    "held": 0,
                    "studio": 2,
                    "archive": 0,
                }
            )
            assert refs(active) == exact[2:]
            assert refs(studio) == exact[:2]
        linked = active["rows"][0]
        assert (linked["linked"], linked["linkedDisplayNo"], linked["linkedKind"]) == (left, 1, "626")
        for kind, n, internal in exact:
            card = rental_views.details(c, internal)
            assert (card["kind"], card["displayNo"], card["number"]) == (kind, n, internal)
            assert refs(orders(c, kind=kind, query="№1")) == [(kind, n, internal)]
        assert refs(orders(c, query="Студия 626 · №1")) == exact[:1]
        assert refs(orders(c, "studio", search=True, query="628 №1")) == exact[1:2]
        assert refs(orders(c, "active", search=True, query="Техника №1")) == exact[2:]
        assert not orders(c, query="№" + "9" * 99)["rows"]
        assert not orders(c, "studio", search=True, query="№3")["rows"]
        assert orders(c, "studio", search=True, query="628")["rows"][0]["number"] == right
        assert orders(c, "studio", search=True, query="№1", memberOrg="СО")["counts"]["studio"] == 2
        sign(c, "member")
        with pytest.raises(Problem) as e:
            orders(c, "studio", search=True, query="№1")
        assert e.value.status == 404

    run(scenario)


def test_booking_lookup_does_not_replace_plain_text_history_or_match_a_hidden_key(run):
    def scenario(c):
        sign(c, "admin")
        for _ in range(25):
            book(c, kind="626")
        goal = book(c, title="Проба")
        assert goal == 26
        for query in ("1", "№1"):
            tasks.command(c, "POST", ["preferences"], {"action": "remember", "query": query})
        assert tasks.read(c, ["meta"])["recent"] == ["№1", "1"]
        assert refs(orders(c, "active", search=True, query="№1")) == [("equipment", 1, goal)]
        assert not orders(c, "active", search=True, query="№26")["rows"]
        for search in (True, False):
            assert not orders(c, "active", search=search, query="26", kind="equipment")["rows"]
        sign(c, "second")
        assert not tasks.read(c, ["meta"])["recent"]

    run(scenario)


def test_current_number_and_link_follow_a_room_change_and_return(run):
    def scenario(c):
        sign(c, "admin")
        book(c, kind="628")
        current = book(c, kind="626")
        gear = book(c)
        c.sql("UPDATE bookings SET linked=? WHERE id=?", current, gear)
        for kind, number in (("628", 2), ("626", 1), ("628", 2)):
            c.sql("UPDATE bookings SET kind=? WHERE id=?", kind, current)
            match = orders(c, "studio", search=True, query=f"Студия {kind} №{number}")
            assert refs(match) == [(kind, number, current)]
            old = "628 №2" if kind == "626" else "626 №1"
            assert not orders(c, query=old)["rows"]
            link = orders(c, query="Техника №1")["rows"][0]
            assert (link["linkedKind"], link["linkedDisplayNo"], link["linked"]) == (
                kind,
                number,
                current,
            )
            visits = [r for r in plan(c)["rows"] if r["number"] == current]
            assert len(visits) == 2 and all(
                r["kind"] == kind and r["displayNo"] == number for r in visits
            )

    run(scenario)


@pytest.mark.parametrize("sort", ["asc", "desc"])
def test_sort_displayed_integers_and_keep_ties_across_pages(run, sort):
    def scenario(c):
        sign(c, "admin")
        records = []
        for kind in ("628", "equipment", "626"):
            for n in range(1, 13):
                k = book(c, kind=kind, status="closed", title="Репетиция")
                c.sql("UPDATE bookings SET closed_at=? WHERE id=?", c.now, k)
                records.append((kind, n, k))
        ordered = sorted(records, key=lambda r: (r[1] if sort == "asc" else -r[1], r[2]))
        for search in (True, False):
            pages = [
                orders(c, "archive", search=search, query="Репетиция", sort=sort, page=p)
                for p in (0, 1)
            ]
            assert [len(p["rows"]) for p in pages] == [20, 16]
            assert [p["more"] for p in pages] == [True, False]
            assert refs(pages[0]) + refs(pages[1]) == ordered
            assert refs(orders(c, "archive", query="№10", search=search, sort=sort)) == [
                r for r in ordered if r[1] == 10
            ]
        assert (
            refs(orders(c, "archive", sort="asc")) == sorted(records, key=lambda r: (r[1], r[2]))[:20]
        )

    run(scenario)


def test_desk_previous_owner_notice_and_claim_keep_distinct_keys(run):
    def scenario(c):
        sign(c, "admin")
        room = book(c, kind="626")
        c.sql("UPDATE bookings SET opener=? WHERE id=?", c.uid, room)
        booking = book(c, staff="second")
        here(c)
        d = tasks.read(c, ["desk"])
        visit = d["visits"][0]
        assert (visit["kind"], visit["displayNo"], visit["number"]) == ("equipment", 1, booking)
        clash = visit["clash"][0]
        assert (clash["kind"], clash["displayNo"], clash["number"]) == ("626", 1, room)
        assert visit["key"] != clash["key"]
        change(c, **select(d, booking, confirm=True))
        assert assigned(row(c, booking), "opener") == c.uid and row(c, room)["version"] == 1
        notice = c.one(
            "SELECT message FROM outbox WHERE recipient=? AND event_key LIKE 'desk-taken:%'",
            who(c, "second"),
        )[0]
        assert "Техника №1" in notice and f"№{booking}" not in notice
        day = plan(c)
        assert day["days"][0]["studio"] == 1
        assert {r["number"] for r in day["rows"] if r["displayNo"] == 1} == {booking, room}

    run(scenario)


def test_held_numbers_events_repairs_and_affected_list_retain_both_references(run):
    def scenario(c):
        sign(c, "admin")
        book(c, kind="626")
        book(c, kind="628")
        first = book(c, status="issued")
        second = book(c, status="issued")
        planned = book(c)
        uid = c.one("SELECT id FROM units WHERE model_id=1 AND number=1")[0]
        h = hold(c, first, uid)
        c.sql("UPDATE bookings SET issue_at=? WHERE id=?", BASE - 3600, second)
        c.sql("UPDATE holdings SET booking_id=? WHERE id=?", second, h)
        c.sql(
            """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description)
                  VALUES(?,1,?,?,'damage','Проверить')""",
            second,
            c.now,
            c.uid,
        )
        c.sql(
            """INSERT INTO stock_repairs(unit_id,booking_id,fault,destination,discovered,responsible,actor,sent,finished)
                    VALUES(?,?,'Проверка','Сервис',?,?,?,?,?)""",
            uid,
            first,
            c.now - 7200,
            c.uid,
            c.uid,
            c.now - 7200,
            c.now - 7100,
        )
        state = next(m for m in tasks.read(c, ["state"])["models"] if m["id"] == 1)
        card = tasks.read(c, ["person", str(who(c, "member"))])
        model = stock.read(c, ["models", "1"])
        passport = stock.read(c, ["units", str(uid)])["unit"]
        for unit in (state["units"][0], card["held"][0], model["units"][0], passport):
            assert (unit["id"], unit["number"], unit["booking"], unit["displayNo"]) == (
                uid,
                1,
                second,
                2,
            )
        assert [(r["number"], r["displayNo"]) for r in state["future"]] == [(planned, 3)]
        assert [(r["number"], r["displayNo"], r["kind"]) for r in card["issues"]] == [
            (second, 2, "equipment")
        ]
        assert [(r["id"], r["displayNo"]) for r in model["bookings"]] == [(second, 2), (planned, 3)]
        assert refs(orders(c, "held", search=True, query="№2")) == [("equipment", 2, second)]
        transfer = next(e for e in passport["events"] if e["event"] == "Перенос между заявками")
        assert (transfer["number"], transfer["booking"], transfer["displayNo"]) == (1, second, 2)
        assert (transfer["detail"]["previous"], transfer["previousDisplayNo"]) == (first, 1)
        assert (passport["repairs"][0]["booking_id"], passport["repairs"][0]["displayNo"]) == (first, 1)

    run(scenario)


def test_search_loads_names_and_linked_numbers_once_for_the_whole_page():
    with isolated() as p:
        p.store.run(seed, 30)
        p.sign_in("admin")
        p.store.run(
            lambda c: (
                c.sql(
                    "UPDATE bookings SET linked=id+1 WHERE closed_at IS NOT NULL AND kind='equipment'"
                ).rowcount
            )
        )
        for view in ("orders", "search"):

            def page(term, view=view):
                return {
                    "view": view,
                    "group": "archive",
                    "filters": {"query": term, "kind": "equipment"},
                }

            one = page("№1")
            full = page("Архив")
            sample = p.request("admin", "tasks/query", full)
            assert len(sample["rows"]) == 20 and all(r["linkedDisplayNo"] for r in sample["rows"])
            assert len(p.request("admin", "tasks/query", one)["rows"]) == 1
            single_count = count_sql(p, "admin", "tasks/query", one)
            page_count = count_sql(p, "admin", "tasks/query", full)
            assert page_count <= single_count + 1 and page_count <= 16


def test_directory_applicants_filter_display_number_and_kind(run):
    def scenario(c):
        sign(c, "member")
        body = {"view": "applicants", "number": 1}
        with pytest.raises(Problem) as denied:
            tasks.query(c, body)
        assert denied.value.status == 404
        sign(c, "admin")
        book(c, owner="member", kind="626")
        book(c, owner="head", kind="628")
        book(c, owner="head")
        book(c, owner="admin", title="Техника №1")
        assert tasks.query(c, body) == {"ids": sorted([who(c, "member"), who(c, "head")])}
        assert tasks.query(c, dict(body, resource="626")) == {"ids": [who(c, "member")]}
        assert tasks.query(c, dict(body, number=2)) == {"ids": [who(c, "admin")]}
        assert tasks.query(c, dict(body, number=3)) == {"ids": []}
        c.sql("UPDATE users SET archived=? WHERE id=?", c.now, who(c, "head"))
        assert tasks.query(c, body) == {"ids": [who(c, "member")]}
        for k, v in (
            ("resource", "all"),
            ("number", False),
            ("number", 0),
            ("number", 2**64),
            ("name", "*"),
        ):
            with pytest.raises(Problem):
                tasks.query(c, {**body, k: v})

    run(scenario)
