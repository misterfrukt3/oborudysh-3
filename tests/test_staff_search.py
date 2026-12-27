"""Public search through the local service. The existing registry remains an independent reference."""

from collections import Counter

import pytest

from app import tasks_orders
from app.common import Problem
from tools.benchmark_pilot import RARE, STAFF, count_sql, isolated, seed


@pytest.fixture
def history():
    with isolated() as p:
        active = p.store.run(seed, 60)
        for role in (*STAFF, "member", "tech"):
            p.sign_in(role)
        yield p, active


def numbers(page):
    return [row["number"] for row in page["rows"]]


@pytest.mark.parametrize("role", STAFF)
def test_staff_search_single_pass_with_empty_or_rare_result(history, role, monkeypatch):
    p, active = history
    visits = Counter()
    original = tasks_orders._booking_match

    def track(terms, n, title, org, kind):
        visits[kind, n] += 1
        return original(terms, n, title, org, kind)

    monkeypatch.setattr(tasks_orders, "_booking_match", track)
    for query, expected in ((RARE.upper(), [1]), ("Тестбезсовпадений", [])):
        visits.clear()
        result = p.orders(role, "search", query=query)
        assert numbers(result) == expected
        assert result["counts"]["archive"] == len(expected)
        assert len(visits) == 180 + len(active) and max(visits.values()) == 1
        body = {"view": "search", "group": "archive", "page": 0, "filters": {"query": query}}
        # Counts trace the entire service request, including access checks and each brief.
        assert count_sql(p, role, "tasks/query", body) <= 10 + 4 * len(expected)


@pytest.mark.parametrize("sort", list(tasks_orders.SORTS))
def test_sorting_including_ties_empty_pages_and_counts(history, sort):
    p, _ = history
    all_ids = []
    for page in range(10):
        params = {"query": "АРХИВ", "sort": sort}
        result = p.orders("admin", "search", page=page, **params)
        control = p.orders("admin", "orders", page=page, **params)
        assert result["rows"] == control["rows"]
        assert result["counts"] == {"people": 0, "held": 0, "active": 0, "studio": 0, "archive": 180}
        assert result["more"] == (page < 8)
        assert len(result["rows"]) == (20 if page < 9 else 0)
        all_ids.extend(numbers(result))
    assert sorted(all_ids) == list(range(1, 181))


def test_each_group_and_action_filter_keeps_same_counts_when_out_of_range(history):
    p, active = history
    for group, keys in (
        ("people", []),
        ("active", ["ready"]),
        ("held", ["held"]),
        ("studio", ["626", "628"]),
        ("archive", []),
    ):
        params = {
            "query": "Пилот",
            "staff": p.uid("tech"),
            "dates": "actions",
            "from": "2027-01-21",
            "to": "2027-01-21",
        }
        result = p.orders("senior", "search", group, **params)
        assert result["counts"] == {"people": 0, "held": 1, "active": 1, "studio": 2, "archive": 0}
        assert set(numbers(result)) == {active[k] for k in keys}
        beyond = p.orders("senior", "search", group, 4, **params)
        assert beyond["counts"] == result["counts"] and not beyond["rows"] and not beyond["more"]


def test_author_and_booking_words_can_mix_but_different_equipment_cannot(history):
    p, _ = history
    member = p.request("member", "bootstrap")["me"]
    last = member["profile"]["last"]
    assert p.orders("admin", "search", "people", query="@" + member["username"])["people"][0][
        "id"
    ] == p.uid("member")
    filters = {
        "query": "АРХИВ  " + last,
        "memberOrg": member["profile"]["org"][0],
        "department": member["profile"]["unit"][0],
        "model": 3,
        "issued": p.uid("tech"),
    }
    result = p.orders("admin", "search", **filters)
    assert result["counts"]["archive"] == 20
    assert result["rows"] == p.orders("admin", "orders", **filters)["rows"]
    assert all(r["applicant"] == p.uid("member") for r in result["rows"])
    p.store.run(
        lambda c: (
            c.sql(
                """UPDATE bookings SET title='СЪЁМКА Straße', items='{"1":1,"3":1}' WHERE id=1"""
            ).rowcount
        )
    )
    serial = p.store.run(lambda c: c.one("SELECT serial FROM units WHERE model_id=3 AND number=1")[0])
    assert numbers(p.orders("admin", "search", query="съемка STRASSE")) == [1]
    assert p.orders("admin", "search", query="NP-FZ100 " + serial)["counts"]["archive"] == 60
    for query in ("СЪЁМКА " + serial, "ILCE-7M4 NP-FZ100", "Внутренний маркер"):
        assert not p.orders("admin", "search", query=query)["rows"]


def test_people_visibility_and_immediate_access_revocation(history):
    p, _ = history
    username = p.request("member", "bootstrap")["me"]["username"]
    p.store.run(
        lambda c: c.sql("UPDATE users SET archived=? WHERE id=?", c.now, p.uid("member")).rowcount
    )
    # Archived profiles stay out of the people directory. Existing enrollment history remains searchable.
    result = p.orders("admin", "search", "people", query=username)
    assert result["people"] == [] and result["counts"]["archive"] == 60
    p.store.run(
        lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", p.uid("admin")).rowcount
    )
    with pytest.raises(Problem) as denied:
        p.orders("admin", "search", query=RARE)
    assert denied.value.status == 404
    assert numbers(p.orders("senior", "search", query=RARE)) == [1]
