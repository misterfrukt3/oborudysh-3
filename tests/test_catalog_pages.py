"""15.10 and 03.01–03.04. Only fresh local sessions with synthetic stock."""

import json

import pytest

from app import stock_engine
from app.common import Problem, iso, packed
from tools.benchmark_pilot import DAY, NOW, isolated, order


@pytest.fixture
def member():
    with isolated() as p:
        p.sign_in("member")
        p.sign_in("senior")
        yield p


def plan(p, **args):
    return p.request("member", "planning", {"kind": "equipment", **args})


def rows(result):
    return {m["id"]: m for m in result["models"]}


def synthetic(c):
    for i in range(145):
        mid = c.sql(
            """INSERT INTO models(category_id,name,full,brand,description,guide,contents,tags,specs,
               photo,level,published,rental_limit) VALUES(7,?,?,?,?,?,?,?,?,?,'СО/ССФ',1,2)""",
            f"Проба {i}",
            f"Учебная модель {i}",
            "Учебный производитель",
            "Подробное описание",
            "Скрываемая до открытия памятка",
            "Кабель и футляр",
            packed(["Псевдоним"]),
            packed({"Разъём": "Сверхбыстрый порт"}),
            "data:image/jpeg;base64," + "A" * 8000,
        ).lastrowid
        c.sql("INSERT INTO units(model_id,number) VALUES(?,1),(?,2)", mid, mid)
    return mid


def test_large_catalogue_returns_only_current_page_and_no_search_text(member, monkeypatch):
    p = member
    last = p.store.run(synthetic)
    projects = []
    original = stock_engine.project

    def track(model, *a, **kw):
        projects.append(model["id"])
        return original(model, *a, **kw)

    monkeypatch.setattr(stock_engine, "project", track)
    first = plan(p)
    page = first["catalog"]
    assert page["page"] == 0 and page["size"] == len(first["models"]) == 12
    assert page["ids"] == projects == list(rows(first))
    assert page["total"] == 165 and "Память и кабели" in page["categories"]
    assert len(packed(first).encode()) < 10000
    assert not any("available" in m for m in first["models"])
    assert not any(
        set(m)
        & {
            "search",
            "tags",
            "specs",
            "guide",
            "guideUrl",
            "description",
            "contents",
            "mount",
            "battery",
        }
        for m in first["models"]
    )
    seen = []
    for number in range(14):
        result = plan(p, view="catalog", page=number)
        index = result["catalog"]
        assert index["page"] == number and index["categories"] == page["categories"]
        assert index["ids"] == list(rows(result)) and len(index["ids"]) <= 12
        assert not any(
            s in packed(result)
            for s in (
                "Подробное описание",
                "памятка",
                "футляр",
                "Сверхбыстрый",
                "Псевдоним",
                "data:image/",
            )
        )
        seen += index["ids"]
    assert len(seen) == len(set(seen)) == page["total"]
    assert seen[-1] == last and plan(p, page=14)["models"] == []
    detail = plan(p, model=last, items={"1": 1})
    by_id = rows(detail)
    assert set(by_id) == {1, last}
    assert by_id[last]["photo"].startswith("data:") and by_id[last]["guide"]
    assert by_id[last]["specs"] == {"Разъём": "Сверхбыстрый порт"}
    assert "search" not in by_id[last] and "specs" not in by_id[1]


@pytest.mark.parametrize(
    ("q", "ids"),
    [
        ("  Ａ７ｍ４ ", {1}),
        ("СОНИ", {1, 2, 3, 4, 15}),
        ("Sony   E", {1, 2, 4, 15}),
        ("4K", {1, 4, 5, 15}),
        ("петля", {6}),
        ("24 - 70", {2}),
        ("USB C", {12, 13}),
        ("DEMO-01-01", set()),
        ("отсутствующее-название", set()),
    ],
)
def test_server_search_ignores_case_spaces_and_punctuation(member, q, ids):
    result = plan(member, q=q)
    assert set(result["catalog"]["ids"]) == set(rows(result)) == ids
    assert "search" not in rows(result).get(1, {})


def test_properties_search_and_category_apply_before_pagination(member):
    p = member
    p.store.run(synthetic)
    match = plan(p, category="Память и кабели", q="СВЕРХбыстрый", page=1)
    assert match["catalog"]["total"] == 145 and len(rows(match)) == 12
    assert all(r["category"] == "Память и кабели" for r in match["models"])
    assert not any("search" in m or "specs" in m for m in match["models"])
    no_match = plan(p, q="Сони", category="Память и кабели")
    assert no_match["catalog"]["total"] == 0 and "Камеры" in no_match["catalog"]["categories"]
    assert not no_match["models"]
    assert plan(p, q="Псевдоним", category="Память и кабели")["catalog"]["total"] == 145


def test_cart_selection_keeps_out_of_page_entries_and_only_compatible_extras(member):
    p = member
    chosen = {"1": 1, "19": 1}
    filtered = plan(p, items=chosen, q="петля")
    assert filtered["catalog"]["ids"] == [6] and set(rows(filtered)) == {1, 6, 19}
    cart = plan(p, view="cart", items=chosen)
    assert set(rows(cart)) == {1, 2, 19}
    assert rows(cart)[1]["mount"] == rows(cart)[2]["mount"]
    kits = plan(p, view="kits")
    assert set(rows(kits)) == set(range(1, 21))
    assert all(m["photo"].startswith("/art/") and "available" in m for m in kits["models"])
    assert not any(
        set(m) & {"specs", "tags", "search", "guide", "contents", "description"} for m in kits["models"]
    )
    assert rows(filtered)[1]["allowed"] and not rows(plan(p))[15]["allowed"]


def test_timed_page_model_cart_and_kit_agree_on_actual_amount(member):
    p = member
    p.request("senior", "rental/bookings", order(items={"1": 1}))
    times = {"start": iso(NOW + DAY), "end": iso(NOW + DAY + 3600)}
    for selection in (
        {},
        {"model": 1},
        {"q": "петля", "items": {"1": 1}},
        {"view": "cart", "items": {"1": 1}},
        {"view": "kits"},
    ):
        result = plan(p, **selection, **times)
        assert rows(result)[1]["available"] == 1
    calendar = plan(p, model=1, items={"1": 1}, month="2027-01-01", **times)
    assert len(calendar["days"]) == 42 and calendar["timeline"]
    assert set(rows(calendar)) == {1}


def test_visibility_checked_for_all_views_even_by_known_id(member):
    p = member

    def hide(c):
        c.sql("UPDATE models SET published=0 WHERE id=1")
        c.sql("UPDATE stock_categories SET visible=0 WHERE id=2")
        c.sql("UPDATE models SET archived=? WHERE id=4", c.now)
        c.sql(
            """INSERT INTO stock_blocks(model_id,starts,reason,hidden,actor,created)
                 VALUES(3,?,'Служебное закрытие',1,?,?)""",
            c.now,
            p.uid("senior"),
            c.now,
        )

    hide_ids = {1, 2, 3, 4, 17, 20}
    p.store.run(hide)
    for extra in ({}, {"view": "kits"}, {"view": "cart"}, {"q": "Сони"}, {"model": 1}, {"model": 3}):
        result = plan(p, items={str(k): 1 for k in hide_ids}, **extra)
        assert not (set(rows(result)) & hide_ids)
        assert "Служебное закрытие" not in packed(result)
        if "catalog" in result:
            assert "Объективы" not in result["catalog"]["categories"]


@pytest.mark.parametrize(
    "args",
    [
        {"page": True},
        {"page": -1},
        {"page": 1.5},
        {"q": ["q"]},
        {"category": "я" * 101},
        {"model": 2, "q": "Сони"},
        {"view": "unknown"},
        {"view": "kits", "category": "Камеры"},
    ],
)
def test_invalid_catalog_parameters(member, args):
    with pytest.raises(Problem) as e:
        plan(member, **args)
    assert e.value.status in (400, 422)


def test_property_edit_and_escaped_unicode_do_not_require_client_catalog_cache(member):
    p = member
    assert not plan(p, q="Петлёвка")["models"]
    p.store.run(
        lambda c: (
            c.sql(
                "UPDATE models SET tags=?,specs=? WHERE id=19",
                json.dumps(["Петлёвка"]),
                json.dumps({"Предел": "Одиннадцать"}),
            ).rowcount
        )
    )
    for q in ["петлевка", "одиннадцать"]:
        result = plan(p, q=q)
        assert set(rows(result)) == {19}
        assert "tags" not in rows(result)[19] and "specs" not in rows(result)[19]
    p.store.run(lambda c: c.sql("UPDATE models SET tags='[]' WHERE id=19").rowcount)
    assert not plan(p, q="Петлёвка")["models"]


def test_live_count_before_dates_keeps_full_pool_and_excludes_blocked_models(member):
    p = member
    p.request("senior", "rental/bookings", order(items={"1": 1}))
    assert rows(plan(p))[1]["availableNow"] == 2
    p.now = NOW + DAY
    p.sign_in("member")
    for options in ({}, {"model": 1}, {"view": "cart", "items": {"1": 2}}, {"view": "kits"}):
        models = rows(plan(p, **options))
        assert models[1]["availableNow"] == 1
        assert models[1]["total"] == models[1].get("available", 2) == 2
        for model in models.values():
            if not model["allowed"]:
                assert "availableNow" not in model
    timed = rows(plan(p, start=iso(p.now + 3600), end=iso(p.now + 5400)))
    assert timed[1]["available"] == 1 and "availableNow" not in timed[1]
    p.now += 2 * 3600 + 29 * 60
    assert rows(plan(p))[1]["availableNow"] == 1
    p.now += 60
    assert rows(plan(p))[1]["availableNow"] == 2
