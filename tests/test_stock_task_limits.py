"""UTF-16 boundaries through service.execute, including XLSX review and re-opening records."""

from uuid import uuid4

import pytest

from app.common import Problem, units
from app.stock_excel import workbook
from tools.benchmark_pilot import isolated


@pytest.fixture
def pilot():
    with isolated() as p:
        p.sign_in("senior")
        p.sign_in("admin")
        yield p


def chars(n):
    value = "🎥" * (n // 2) + "я" * (n % 2)
    assert units(value) == n
    return value


def invalid(p, path, body, *, actor="senior", method="POST"):
    with pytest.raises(Problem) as e:
        p.request(actor, path, body, method=method)
    assert e.value.status == 422


def test_search_history_bookmarks_and_live_search(pilot):
    p = pilot
    q = chars(100)
    for endpoint, body in (
        ("tasks/query", {"view": "search", "filters": {"query": q}}),
        ("tasks/query", {"view": "orders", "filters": {"query": q}}),
        ("tasks/preferences", {"action": "remember", "query": q}),
        ("tasks/preferences", {"action": "save", "label": q, "filters": {"query": q}}),
    ):
        p.request("admin", endpoint, body)
        if "filters" in body:
            invalid(p, endpoint, {**body, "filters": {"query": q + "я"}}, actor="admin")
        else:
            invalid(p, endpoint, {**body, "query": q + "я"}, actor="admin")
    invalid(p, "tasks/preferences", {"action": "save", "label": q + "я", "filters": {}}, actor="admin")
    meta = p.request("admin", "tasks/meta")
    assert meta["recent"] == [q]
    assert len(meta["presets"]) == 1
    assert meta["presets"][0]["label"] == meta["presets"][0]["filters"]["query"] == q


def test_desk_clock_requires_exact_local_minutes(pilot):
    body = {
        "view": "desk",
        "visible": True,
        "free": True,
        "until": "19:00",
        "busy": [{"start": "16:00", "end": "17:00"}],
    }
    assert pilot.request("admin", "tasks/query", body)["visits"] == []
    for key in ("until", "start", "end"):
        for bad in ("19:000", "9:00", "24:00", "19:🎥"):
            draft = (
                {**body, key: bad}
                if key == "until"
                else {**body, "busy": [{**body["busy"][0], key: bad}]}
            )
            invalid(pilot, "tasks/query", draft, actor="admin")


def test_category_and_model_accept_same_attribute_length_and_literal_commas(pilot):
    p = pilot
    fields = [f"{n:02d}, " + chars(116) for n in range(20)]
    tags = [f"{n:02d}, " + chars(116) for n in range(60)]
    assert units(", ".join(fields)) == 2438 and units(", ".join(tags)) == 7318
    cat = p.request(
        "senior", "stock/categories", {"data": {"name": "Учебные характеристики", "fields": fields}}
    )
    model = {
        "categoryId": cat["number"],
        "name": "Учебная модель",
        "brand": "Учебная",
        "full": "Вариант А",
        "specs": {fields[0]: chars(180)},
        "tags": tags,
        "limit": 999999,
    }
    m = p.request("senior", "stock/models", {"data": model})
    path = f"stock/models/{m['number']}"
    for patch in (
        {"specs": {fields[0] + "я": "Данные"}},
        {"specs": {fields[0]: chars(181)}},
        {"tags": [tags[0] + "я"]},
        {"tags": [*tags, "лишнее"]},
        {"limit": 1000000},
    ):
        invalid(p, path, {"version": m["version"], "data": patch}, method="PUT")
    invalid(
        p,
        "stock/categories/" + str(cat["number"]),
        {"version": cat["version"], "data": {"fields": [fields[0] + "я"]}},
        method="PUT",
    )
    reopened = p.request("senior", path)
    assert next(c["fields"] for c in reopened["categories"] if c["id"] == cat["number"]) == fields
    assert reopened["model"]["tags"] == tags
    assert reopened["model"]["specs"] == model["specs"]


@pytest.mark.parametrize(
    ("field", "size"),
    [
        ("name", 100),
        ("full", 180),
        ("brand", 80),
        ("contents", 500),
        ("description", 800),
        ("guide", 1000),
        ("mount", 80),
        ("battery", 80),
    ],
)
def test_model_update_does_not_replace_valid_text_on_overflow(pilot, field, size):
    p = pilot
    path = "stock/models/1"
    original = p.request("senior", path)["model"]
    value = "А" + chars(size - 1)
    result = p.request(
        "senior", path, {"version": original["version"], "data": {field: value}}, method="PUT"
    )
    invalid(p, path, {"version": result["version"], "data": {field: value + "я"}}, method="PUT")
    assert p.request("senior", path)["model"][field] == value


@pytest.mark.parametrize(
    ("action", "field", "size"),
    [("move", "place", 120), ("note", "note", 500), ("problem", "reason", 500)],
)
def test_passport_text_and_replayed_receipt(pilot, action, field, size):
    p = pilot
    path = "stock/units/1"
    version = p.request("admin", path)["unit"]["version"]
    value = ("А\n" if action != "move" else "АБ") + chars(size - 2)
    body = {"action": action, "version": version, field: value}
    if action == "note":
        body["pin"] = True
    invalid(p, path, {**body, field: value + "я"}, actor="admin")
    key = uuid4().hex
    receipt = p.request("admin", path, body, key=key)
    assert p.request("admin", path, body, key=key) == receipt
    u = p.request("admin", path)["unit"]
    if action != "problem":
        assert u["place" if action == "move" else "pinned"] == value
    assert (
        p.store.run(
            lambda c: c.one("SELECT count(*) FROM stock_events WHERE unit_id=1 AND note=?", value)[0]
        )
        == 1
    )


def preview(p, **changes):
    cells = [
        "",
        "Модель проверочная",
        "Звук",
        "Бренд",
        "",
        "000001",
        "УЧ-900",
        "УЧ-901",
        "Полка 1",
        "Готов",
        "Кабель",
        "",
        "",
        0,
    ]
    for col, value in changes.items():
        cells[ord(col) - ord("A")] = value
    source = workbook([cells])
    result = p.request("senior", "stock/import/preview", {"file": source})
    return result["rows"][0], {"file": source, "token": result["token"], "selected": [2]}


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("F", "0000001"),
        ("F", " 000001"),
        ("C", "Звук" + " " * 77),
        ("D", chars(80) + " "),
        ("L", "2027-01-18 "),
        ("M", " 2027-01-18"),
        ("F", "1234567"),
        ("I", chars(120) + " "),
        ("I", chars(121)),
        ("G", chars(101)),
        ("H", " " + chars(100)),
        ("K", chars(500) + " "),
        ("B", "А" + chars(120)),
    ],
)
def test_excel_no_shortening_or_trimming_to_fit(pilot, column, value):
    p = pilot
    row, body = preview(p, **{column: value})
    assert row["status"] == "error" and units(row["name"]) <= 100
    if column == "B":
        assert row["name"] == "Строка 2"
    with pytest.raises(Problem):
        p.request("senior", "stock/import/apply", body)
    assert not p.store.run(lambda c: c.one("SELECT id FROM units WHERE inventory='УЧ-900'"))


def test_excel_exact_limits_survive_application(pilot):
    p = pilot
    contents = "А\n" + chars(498)
    row, body = preview(p, F="999999", I=chars(120), K=contents)
    assert row["number"] == 999999 and row["status"] == "newModel"
    assert p.request("senior", "stock/import/apply", body)["changed"] == 1
    saved = p.store.run(
        lambda c: tuple(c.one("SELECT number,place,contents FROM units WHERE inventory='УЧ-900'"))
    )
    assert saved == (999999, chars(120), contents)


def test_excel_whitespace_only_identifiers_do_not_create_false_duplicates(pilot):
    cells = [
        "",
        "Учебная модель",
        "Звук",
        "Бренд",
        "",
        "000001",
        " ",
        " ",
        "Полка 1",
        "Готов",
        "",
        "",
        "",
        0,
    ]
    source = workbook([cells, [*cells[:5], "2", *cells[6:]]])
    result = pilot.request("senior", "stock/import/preview", {"file": source})
    assert [r["status"] for r in result["rows"]] == ["newModel", "newModel"]
    body = {"file": source, "token": result["token"], "selected": [2, 3]}
    assert pilot.request("senior", "stock/import/apply", body)["changed"] == 2
