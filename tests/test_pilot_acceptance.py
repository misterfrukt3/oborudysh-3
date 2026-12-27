"""Приёмка Б5.5 через локальный service.execute. Никаких HTTP-клиентов и фоновых задач."""

from uuid import uuid4

import pytest

from app.common import Problem, iso, packed
from tools.benchmark_pilot import (
    DAY,
    KINDS,
    NOW,
    OWNERS,
    RARE,
    STAFF,
    benchmark,
    count_sql,
    isolated,
    order,
    seed,
)


@pytest.mark.parametrize("chats", [False, True])
def test_service_measurement_checks_resource_numbers_across_partial_pages(chats):
    # 183 records: a three-row tail and ties split by the 20-row page size.
    result = benchmark(61, 1, chats)
    assert result["unchanged"]
    assert result["total_closed"] == 183
    assert result["threads"] == (183 if chats else 0)
    for role in STAFF:
        assert result["checks"][role]["orders_page"] == 20
        assert result["checks"][role]["search_page"] == 20


@pytest.fixture
def pilot():
    with isolated() as p:
        for actor in (*OWNERS, "tech", "head"):
            p.sign_in(actor)
        yield p


@pytest.fixture(scope="module")
def history():
    # Только чтение. В отличие от одиночного замера проверяем все страницы до конца.
    with isolated() as p:
        for actor in (*OWNERS, "head"):
            p.sign_in(actor)
        active = p.store.run(seed, 1000)
        yield p, active


def denied(p, role, path, body=None, *, status=404, **kwargs):
    with pytest.raises(Problem) as exc:
        p.request(role, path, body, **kwargs)
    assert exc.value.status == status


def numbers(rows):
    return [r["number"] for r in rows]


@pytest.mark.parametrize("role", OWNERS)
def test_history_all_pages_once_only_own_including_staff(history, role):
    p, active = history
    boot, home, counters = p.home(role)
    assert home["total"] == (4 if role == "member" else 0)
    assert len(home["items"]) == min(home["total"], 3)
    assert set(numbers(home["items"])) <= set(active.values())
    assert "Архив " not in packed([boot, home, counters])
    assert "Синтетическое сообщение" not in packed([boot, home, counters])
    found, cursor = [], None
    while True:
        batch = p.mine(role, cursor=cursor)
        ids = numbers(batch["items"])
        assert all(r["closed"] and r["mine"] and "staff" not in r for r in batch["items"])
        assert len(ids) == 20
        found.extend(ids)
        if batch["next"] is None:
            break
        assert ids and batch["next"] == ids[-1] and (cursor is None or batch["next"] < cursor)
        cursor = batch["next"]
    assert found == list(range(2998 + OWNERS.index(role), 0, -3))
    assert numbers(p.mine(role, q=RARE.upper())["items"]) == ([1] if role == "member" else [])
    assert not p.mine(role, cursor=found[-1])["items"]
    assert not p.mine(role, q="Безрезультатный поиск")["items"]


@pytest.mark.parametrize("role", STAFF)
def test_register_all_pages_numeric_sort_and_filtered_search(history, role):
    p, _ = history
    for view, query, expected in (
        ("orders", "", list(range(1, 3001))),
        ("search", "пленка", [n for n in range(2, 3001) if ((n - 1) // 3) % 10 == 0]),
    ):
        seen = []
        for page in range(len(expected) + 1):
            batch = p.orders(role, view, page=page, query=query, sort="asc")
            assert batch["page"] == page and batch["counts"]["archive"] == len(expected)
            assert all(x["closed"] for x in batch["rows"])
            ids = numbers(batch["rows"])
            assert ids and ids == expected[len(seen) : len(seen) + 20]
            seen.extend(ids)
            if not batch["more"]:
                break
        assert seen == expected
        after = p.orders(role, view, page=page + 1, query=query, sort="asc")
        assert after["rows"] == [] and not after["more"]
    for page in (-1, True, 1.5, "1"):
        denied(p, role, "tasks/query", {"view": "orders", "page": page}, status=422)


@pytest.mark.parametrize("role", STAFF)
def test_search_groups_ownership_serial_and_cross_links(history, role):
    p, active = history
    for group, wanted in (("active", ["ready"]), ("held", ["held"]), ("studio", ["626", "628"])):
        batch = p.orders(role, "search", group, query="Пилот")
        assert batch["counts"] == {"people": 0, "active": 1, "held": 1, "studio": 2, "archive": 0}
        assert set(numbers(batch["rows"])) == {active[k] for k in wanted}
        for row in batch["rows"]:
            card = p.request(role, f"rental/booking/{row['number']}")
            assert card["kind"] == row["kind"] and card["staff"]["owner"]["id"] == p.uid("member")
    assert numbers(p.orders(role, "search", query=RARE)["rows"]) == [1]
    person = p.request("member", "bootstrap")["me"]
    for term in (person["profile"]["last"], "@" + person["username"]):
        result = p.orders(role, "search", "people", query=term)
        assert [x["id"] for x in result["people"]] == [p.uid("member")]
        assert result["counts"]["archive"] == 1000
    assert p.orders(role, "search", user=p.uid("member"), kind="equipment")["counts"]["archive"] == 334
    tags = p.store.run(
        lambda c: tuple(c.one("SELECT inventory,serial FROM units WHERE model_id=3 AND number=1"))
    )
    for tag in tags:
        result = p.orders(role, "search", "held", query=tag)
        assert numbers(result["rows"]) == [active["held"]]
        assert result["counts"]["archive"] == 1000
    person_view = p.request(role, f"tasks/person/{p.uid('member')}")
    assert person_view["archive"] == 1000 and len(person_view["held"]) == 1
    assert set(numbers(person_view["active"])) == set(active.values())


def test_t03_restrict_direct_links_and_private_history(history):
    p, active = history
    assert p.mine("head") == {"items": [], "next": None}
    for path in ("tasks/meta", "tasks/desk", "tasks/state", f"tasks/person/{p.uid('member')}"):
        denied(p, "member", path)
    for view in ("orders", "search", "day", "tasks", "desk", "digest"):
        denied(p, "member", "tasks/query", {"view": view})
    for n in (1, active["ready"], active["held"]):
        for prefix in ("rental/booking", "work", "talk/chat"):
            denied(p, "head", f"{prefix}/{n}")
        denied(p, "head", f"rental/booking/{n}", {"action": "cancel", "version": 1})
    own = p.request("member", "rental/booking/1")
    assert own["movements"] and "staff" not in own and "Внутренний маркер" not in packed(own)
    for role in STAFF:
        staff = p.request(role, "rental/booking/1")["staff"]
        assert staff["history"][0]["detail"]["service"] == "Внутренний маркер"


def test_stats_period_and_privilege(history):
    p, _ = history
    path = "reports/stats/overview/2027-01-19/2027-01-19/all/-/-"
    for role in ("member", "admin"):
        denied(p, role, path, status=403)
    result = p.request("senior", path)
    assert result["from"] == result["to"] == "2027-01-19"
    metrics = {name: n for name, n, *_ in result["metrics"]}
    assert metrics["Подано"] == metrics["Завершено"] == 3
    assert metrics["Оборудование"] == metrics["Брони 626"] == metrics["Брони 628"] == 1


@pytest.mark.parametrize("role", OWNERS)
def test_home_does_not_enumerate_closed_threads(history, role):
    p, active = history
    _, _, counters = p.home(role)
    extras = set(map(int, counters["bookings"])) - set(active.values())
    assert not extras, f"{role}: в счётчиках {len(extras)} архивных номеров"


@pytest.mark.parametrize(
    "role,view",
    [
        ("member", "mine"),
        ("admin", "orders"),
        ("senior", "orders"),
        ("admin", "search"),
        ("senior", "search"),
    ],
)
def test_archive_page_contract(history, role, view):
    p, _ = history
    if view == "mine":
        count = len(p.mine(role)["items"])
    else:
        count = len(p.orders(role, view, query="Архив")["rows"])
    assert count == 20


def test_catalog_initial_request_defers_details(history):
    p, _ = history
    models = p.request("member", "planning", {"kind": "equipment"})["models"]
    assert models and all(x["name"] and x["category"] for x in models)
    details = sum(bool(x.get("specs") or x.get("guide")) for x in models)
    assert details == 0
    opened = p.request("member", "planning", {"kind": "equipment", "model": 1})["models"]
    assert [x["id"] for x in opened if x.get("guide") or x.get("specs")] == [1]


def test_search_history_scope_clear_and_revocation(pilot):
    p = pilot
    active = p.store.run(seed, 3)
    path = "tasks/preferences"
    key = uuid4().hex
    for i in range(7):
        p.request("admin", path, {"action": "remember", "query": f"Фильтр {i}"})
    body = {"action": "remember", "query": "Мой фильтр"}
    p.request("admin", path, body, key=key)
    assert p.request("admin", "tasks/meta")["recent"] == [
        "Мой фильтр",
        "Фильтр 6",
        "Фильтр 5",
        "Фильтр 4",
        "Фильтр 3",
    ]
    assert p.request("senior", "tasks/meta")["recent"] == []
    p.request("senior", path, {"action": "remember", "query": "Своя запись"})
    p.request("admin", path, {"action": "clear"})
    assert p.request("admin", "tasks/meta")["recent"] == []
    assert p.request("senior", "tasks/meta")["recent"] == ["Своя запись"]
    receipt = "operations/" + key
    assert p.request("admin", receipt)["ok"]
    p.store.run(lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", p.uid("admin")))
    assert not p.request("admin", "bootstrap")["rights"]["admin"]
    for route in ("tasks/meta", "tasks/desk", f"rental/booking/{active['ready']}", receipt):
        denied(p, "admin", route)
    denied(p, "admin", "tasks/query", {"view": "search", "group": "archive"})
    denied(p, "admin", path, body, key=key, status=403)
    assert numbers(p.mine("admin")["items"]) == [8, 5, 2]


def test_t10_anonymous_complaint_search_and_downgrade(pilot):
    p = pilot
    active = p.store.run(seed, 0)
    marker = "Невидимаядеталь"
    body = {"topic": "complaint", "text": marker, "confirm": True, "anonymous": True}
    denied(p, "member", "talk/ask", {**body, "subject": p.uid("senior")}, status=422)
    n = p.request("member", "talk/ask", {**body, "subject": p.uid("admin")})["number"]
    path = f"talk/{n}"
    by_text = "talk/find/" + marker.encode().hex()
    for role in ("head", "admin", "tech"):
        denied(p, role, path)
        assert not p.request(role, by_text)["items"]
        assert marker not in packed(p.request(role, "talk"))
        assert p.request(role, "talk/counters")["waiting"] == 0
    for role in ("member", "senior"):
        assert marker in packed(p.request(role, path))
    assert not p.request("senior", path)["author"]
    nick = p.request("member", "bootstrap")["me"]["username"]
    assert not p.request("senior", "talk/find/" + nick.encode().hex())["items"]
    person = p.request("senior", f"tasks/person/{p.uid('member')}")
    assert set(numbers(person["active"])) == set(active.values()) and marker not in packed(person)
    p.store.run(lambda c: c.sql("UPDATE grants SET staff='admin' WHERE user_id=?", p.uid("senior")))
    denied(p, "senior", path)
    assert not p.request("senior", by_text)["items"]
    assert not p.request("senior", "talk/counters")["waiting"]


def test_last_thirty_messages_no_skip_or_internal_note(pilot):
    p = pilot
    n = p.request("member", "talk/ask", {"topic": "other", "text": "0", "confirm": True})["number"]
    path = f"talk/{n}"
    for i in range(1, 61):
        p.request("member", path, {"version": i, "action": "send", "text": str(i)})
    p.request("admin", path, {"version": 61, "action": "note", "text": "Служебное"})
    for role in OWNERS:
        messages = [str(i) for i in range(61)] + ([] if role == "member" else ["Служебное"])
        page = p.request(role, path)
        for offset in range(0, len(messages), 30):
            end = len(messages) - offset
            assert [m["text"] for m in page["messages"]] == messages[max(0, end - 30) : end]
            assert page["earlier"] == (end > 30)
            if page["earlier"]:
                page = p.request(role, f"{path}/before/{page['messages'][0]['id']}")
    hidden = p.request("admin", path)["messages"][-1]["id"]
    denied(p, "member", f"{path}/before/{hidden}")


@pytest.mark.parametrize("kind", KINDS)
def test_t22_first_decision_after_edit_stays_first(pilot, kind):
    p = pilot
    n = p.request("member", "rental/bookings", order(kind))["number"]
    path = f"rental/booking/{n}"
    assert numbers(p.orders("admin", group="first")["rows"]) == [n]
    change = (
        {"items": {"1": 1, "2": 1}}
        if kind == "equipment"
        else {"start": iso(NOW + DAY + 60), "end": iso(NOW + DAY + 7200)}
    )
    p.request("member", path, {"action": "edit", "version": 1, **change})
    card = p.request("member", path)
    assert card["status"] == "pending" and card["next"] and not card["approved"]
    first = numbers(p.orders("admin", group="first")["rows"])
    repeat = numbers(p.orders("admin", group="repeat")["rows"])
    alerts = p.store.run(
        lambda c: c.one("SELECT count(*) FROM outbox WHERE message LIKE '%повторное согласование%'")[0]
    )
    assert first == [n] and not repeat and not alerts
    assert "повторн" not in card["label"].lower()


def test_mine_model_filter_uses_bounded_number_of_statements(history):
    p, _ = history
    model = p.store.run(lambda c: c.one("SELECT name FROM models WHERE id=3")[0])
    # У первого автора техника встречается через два дня, его номера растут с шагом три.
    expected = list(range(2998, 0, -9))
    cursor = None
    for start in range(0, len(expected), 20):
        page = p.mine("member", q=model.upper(), cursor=cursor)
        assert numbers(page["items"]) == expected[start : start + 20]
        cursor = page["next"]
        assert bool(cursor) == (start + 20 < len(expected))

    # Одинаковый пустой результат в двух срезах. Отдельный SELECT на каждую бронь нарушит равенство.
    body = {"view": "mine", "history": True, "q": "Нетсовпадений"}
    tiny = count_sql(p, "member", "planning", {**body, "cursor": 7})
    full = count_sql(p, "member", "planning", {**body, "cursor": 3001})
    assert 0 < full == tiny
