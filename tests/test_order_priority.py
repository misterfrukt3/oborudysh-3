"""04.09, 12.09.1 и Т20. Общая очередь и ожидание по последней подаче."""

from test_reports import at
from test_reports import db as db

from app.common import packed


def sample(db):
    db.now = at(10)
    ids = []
    for ref, age, delay in [(100, 25, 48), (101, 13, 28), (102, 1, 4), (103, 1, 8)]:
        ids.append(
            db.booking(
                ref_no=ref,
                title="Проверка очереди " + str(ref),
                start=at(10 + delay),
                end=at(11 + delay),
                status="pending",
                created=at(10 - age),
                data=packed({"submittedAt": at(10 - age)}),
            )
        )
    return ids


def orders(db, group="first", *, actor="admin", page=0, **filters):
    return db.request(
        actor, "/tasks/query", {"view": "orders", "group": group, "filters": filters, "page": page}
    )


def refs(db, group="first", **kw):
    return [r["displayNo"] for r in orders(db, group, **kw)["rows"]]


def test_thresholds_apply_before_pagination_with_stable_filters_and_explicit_sort(db):
    sample(db)
    rows = orders(db)["rows"]
    assert [r["displayNo"] for r in rows] == [102, 100, 103, 101]
    assert [r.get("decisionPriority") for r in rows] == ["urgent", "priority", None, "waiting"]
    assert [r.get("waitingHours") for r in rows] == [1, 25, None, 13]
    assert [r["urgent"] for r in rows] == [True, False, False, False]
    assert refs(db, "attention") == [102, 100]
    assert refs(db, "priority") == []
    assert refs(db, sort="nearest") == [102, 103, 101, 100]
    assert refs(db, sort="asc") == [100, 101, 102, 103]
    assert refs(db, "active", status="pending") == [102, 100, 103, 101]
    assert refs(db, "attention", query="№100") == [100]
    for i in range(25):
        db.booking(start=at(20 + i), end=at(21 + i), status="pending")
    assert refs(db)[:2] == [102, 100]
    assert len(set(refs(db) + refs(db, page=1))) == 29


def test_exact_boundaries_then_live_config_and_no_priority_for_other_kinds(db):
    db.now = at(10)
    for ref, age, delay in [(100, 12, 10), (101, 24, 12), (102, 0, 6)]:
        db.booking(
            ref_no=ref, status="pending", start=at(10 + delay), end=at(11 + delay), created=at(10 - age)
        )
    db.booking("626", status="pending", created=at(-19))
    db.booking("628", status="pending", created=at(-19))
    db.booking(status="approved", created=at(-19))
    db.booking(status="correction", created=at(-19), due=at(11))
    assert refs(db, "attention") == [101]
    assert [r.get("decisionPriority") for r in orders(db, kind="equipment")["rows"]] == [
        "priority",
        None,
        "waiting",
    ]
    db.now += 1
    assert refs(db, "attention") == [102, 101]
    config = db.request("senior", "/rental/config")
    config["data"]["priority"] = {"waiting": 13, "late": 25, "soon": 4}
    db.request(
        "senior", "/rental/config", {"version": config["version"], "data": config["data"]}, method="PUT"
    )
    assert refs(db, "attention") == []
    rows = orders(db, "active")["rows"]
    assert [(r["displayNo"], r["decisionPriority"]) for r in rows if "decisionPriority" in r] == [
        (101, "waiting")
    ]


def test_decisions_match_summary_stale_flag_and_current_access(db):
    old, waiting, _, _ = sample(db)
    db.sql("UPDATE bookings SET data=? WHERE id=?", packed({"repeat": True, "submittedAt": at(9)}), old)
    db.sql(
        "UPDATE bookings SET data=?,approved_at=? WHERE id=?",
        packed({"repeat": True, "submittedAt": at(9)}),
        at(7),
        waiting,
    )
    db.booking("626", opener="admin", data=packed({"reconfirm": ["opener"]}))
    summary = db.request("senior", "personal/morning")
    assert summary["decisionRoute"] == "orders/decisions"
    queue = orders(db, "decisions", actor="senior")["items"]
    assert queue == [v for v in summary["items"] if v.get("senior")]
    assert {v["route"]: v["count"] for v in queue} == {
        "orders/first": 3,
        "orders/repeat": 1,
        "orders/priority": 1,
    }
    for item in queue:
        assert len(refs(db, item["route"].split("/")[1])) == item["count"]
    assert refs(db, "repeat") == [101]
    assert refs(db, "attention") == [102]
    db.request("member", "/tasks/query", {"view": "orders", "group": "decisions"}, status=404)
    db.request("admin", "/tasks/query", {"view": "orders", "group": "decisions"}, status=404)
    assert "decisionRoute" not in db.request("admin", "personal/morning")
    db.request(
        "senior",
        f"/rental/booking/{old}",
        {"action": "cancel_staff", "version": 1, "reason": "Отмена примера"},
    )
    assert orders(db, "decisions", actor="senior")["items"][0]["count"] == 2


def test_no_active_decisions_no_stale_button(db):
    assert orders(db, "decisions", actor="senior")["items"] == []
    assert "decisionRoute" not in db.request("senior", "personal/morning")


def test_filtered_search_counts_people_like_the_directory_on_each_booking_tab(db):
    sample(db)
    people = db.request("admin", "/tasks/meta")["people"]
    query = next(p["name"] for p in people if p["id"] == db.ids["member"])
    for filters in ({"query": query}, {"query": query, "kind": "equipment", "status": "pending"}):

        def find(group, filters=filters):
            return db.request(
                "admin", "/tasks/query", {"view": "search", "group": group, "filters": filters}
            )

        direct = find("people")
        assert direct["counts"]["people"] == len(direct["people"]) > 0
        for group in ("active", "archive", "studio", "held"):
            result = find(group)
            assert result["counts"] == direct["counts"]
            assert result["people"] == []
