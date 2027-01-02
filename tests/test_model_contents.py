"""03.08. Model-level contents, independent of names, kit templates and individual stickers."""

import json
import shutil
from contextlib import closing
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import order, reserve, see
from test_stock_engine import NOW, accept, book, issue
from test_stock_engine import exercise as exercise
from test_stock_registry import get, model

from app import stock, store

PARTS = [{"name": "Переходник", "quantity": 3}, {"name": "Пенал", "quantity": 1}]
SAMPLE = [{"name": "Световая трубка", "quantity": 2}, {"name": "Длинная сумка", "quantity": 1}]
MODEL = {
    "name": "Звук 3+1",
    "full": "Кабельный комплект",
    "categoryId": 4,
    "brand": "Учебный",
    "description": "Для интервью",
    "packageParts": PARTS,
    "published": True,
    "limit": 2,
}


async def planned(member, mid, **options):
    result = await member.cmd("/planning", {"kind": "equipment", **options})
    return next(m for m in result["models"] if m["id"] == mid)


async def test_create_rename_search_draft_and_book_whole_units(env):
    senior, member = await env.actor("senior"), await env.actor("member")
    saved = await senior.cmd("/stock/models", {"data": MODEL})
    mid = saved["number"]
    path = "/stock/models/" + str(mid)
    added = await senior.cmd(
        path + "/units", {"version": saved["version"], "numbers": [1, 2], "place": "Полка"}
    )
    await senior.cmd(
        path,
        {"version": added["version"], "data": {"name": "Аудио", "full": "Полевой звук"}},
        method="PUT",
    )
    items = {str(mid): 2}
    for opts in ({"q": "Переходник"}, {"view": "cart", "items": items}, {"view": "kits"}):
        m = await planned(member, mid, **opts)
        assert m["name"] == "Аудио" and m["packageParts"] == PARTS and m["total"] == 2
        assert not set(m) & {"contents", "units", "serial", "inventory", "specs"}
    detail = await planned(member, mid, model=mid)
    assert detail["packageParts"] == PARTS
    assert detail["contents"] == "Переходник × 3, Пенал × 1"
    await member.cmd("/rental/draft", {"version": 0, "data": {"items": items}}, method="PUT")
    await member.cmd("/rental/kits", {"name": "В поле", "items": items})
    assert (await member.get("/rental/draft"))["data"] == {"items": items}
    assert await env.scalar("SELECT count(*) FROM bookings") == 0
    await reserve(member, order(items={str(mid): 3}, draftVersion=1), 409)
    booking = await reserve(member, order(items=items, draftVersion=1))
    assert (await see(member, booking))["items"] == items
    assert await env.scalar("SELECT count(*) FROM units WHERE model_id=?", mid) == 2


async def test_distinct_parts_with_identical_plain_text_are_saved_and_logged(env):
    senior = await env.actor("senior")
    one = [{"name": "Кабель × 2, Сумка", "quantity": 1}]
    two = [{"name": "Кабель", "quantity": 2}, {"name": "Сумка", "quantity": 1}]
    saved = await senior.cmd("/stock/models", {"data": {**MODEL, "packageParts": one}})
    path = f"/stock/models/{saved['number']}"
    await senior.cmd(path, {"version": saved["version"], "data": {"packageParts": two}}, method="PUT")
    updated = await senior.get(path)
    assert updated["model"]["packageParts"] == two
    assert updated["model"]["version"] == saved["version"] + 1
    assert updated["history"][0]["detail"]["diff"]["contents"] == [
        '"Кабель × 2, Сумка" × 1',
        '"Кабель" × 2, "Сумка" × 1',
    ]


async def test_changes_are_versioned_and_only_seniors_can_reconfigure(env):
    senior, editor = await env.actor("senior"), await env.actor("second")
    admin, member = await env.actor("admin"), await env.actor("member")
    path = "/stock/models/8"
    original = (await admin.get(path))["model"]
    assert original["packageParts"] == SAMPLE
    body = {"version": original["version"], "data": {"packageParts": PARTS}}
    for person in (admin, member):
        await person.cmd("/stock/models", {"data": MODEL}, 403)
        await person.cmd(path, body, 403, method="PUT")
    operation = uuid4().hex
    change = await editor.cmd(path, body, method="PUT", key=operation)
    assert await editor.cmd(path, body, method="PUT", key=operation) == change
    await senior.cmd(path, {**body, "data": {"packageParts": []}}, 409, method="PUT")
    updated = await senior.get(path)
    assert updated["model"]["packageParts"] == PARTS
    assert updated["model"]["specs"] == {}
    assert updated["history"][0]["detail"]["diff"]["contents"][0] == original["contents"]
    await senior.manage(
        editor, {"action": "rights", "staff": "admin", "mediaTech": False, "head": False}
    )
    await editor.cmd(path, body, 403, method="PUT", key=operation)
    # A legacy edit cannot silently replace a structured list with unrelated free text.
    await senior.cmd(
        path, {"version": change["version"], "data": {"contents": "Чехол"}}, 422, method="PUT"
    )
    await senior.cmd(
        path,
        {"version": change["version"], "data": {"packageParts": [], "contents": "Чехол"}},
        method="PUT",
    )
    item = await planned(member, 8, model=8)
    assert item["name"] == "amaran PT4c" and not item.get("packageParts")
    assert item["contents"] == "Чехол"
    assert (await admin.get(path))["model"]["packageParts"] == []


async def test_user_edited_properties_survive_the_first_sample_composition_edit(env):
    senior = await env.actor("senior")
    path = "/stock/models/8"
    first = (await senior.get(path))["model"]
    assert first["specs"] == {}  # copying the model cannot reintroduce the old counts
    specs = {"Световых трубок": "Уточнить", "Мощность": "20 Вт"}
    change = await senior.cmd(
        path, {"version": first["version"], "data": {"name": "Пара", "specs": specs}}, method="PUT"
    )
    renamed = (await senior.get(path))["model"]
    assert renamed["packageParts"] == SAMPLE and renamed["specs"] == specs
    raw = json.loads(await env.scalar("SELECT specs FROM models WHERE id=8"))
    assert raw == {**specs, "Длинных сумок": "1"}
    await senior.cmd(
        path, {"version": change["version"], "data": {"packageParts": PARTS}}, method="PUT"
    )
    edited = (await senior.get(path))["model"]
    assert edited["specs"] == {"Световых трубок": "Уточнить", "Мощность": "20 Вт"}


async def test_validate_parts_as_a_single_change_without_truncation(env):
    senior = await env.actor("senior")
    path = "/stock/models/8"
    initial = (await senior.get(path))["model"]
    boundary = "К" + "🎥" * 59 + "Б"
    for invalid in (
        None,
        {},
        [None],
        [{"quantity": 1}],
        [{"name": "Кабель"}],
        [{"name": "  ", "quantity": 1}],
        [{"name": "---", "quantity": 1}],
        [{"name": boundary + "Я", "quantity": 1}],
        [{"name": "Кабель", "quantity": 1, "id": 7}],
        [*PARTS, {"name": "  пЕНал ", "quantity": 2}],
        [{"name": f"№{i}", "quantity": 1} for i in range(21)],
        [{"name": str(i) + boundary[1:], "quantity": 1} for i in range(5)],
        *([{"name": "Кабель", "quantity": q}] for q in (True, 0, -1, 0.1, "3", 1000000)),
    ):
        await senior.cmd(
            path,
            {"version": initial["version"], "data": {"packageParts": invalid, "name": "Подмена"}},
            422,
            method="PUT",
        )
    assert (await senior.get(path))["model"] == initial
    parts = [{"name": boundary, "quantity": 999999}]
    await senior.cmd(
        path, {"version": initial["version"], "data": {"packageParts": parts}}, method="PUT"
    )
    assert (await senior.get(path))["model"]["packageParts"] == parts


def test_issue_contains_one_sticker_and_its_original_contents(exercise):
    def run(c):
        model(c, 8, packageParts=PARTS)
        booking = book(c, NOW, NOW + 7200, {"8": 1})
        unit = stock.issue_inventory(c, booking)[8]["units"][0]
        assert unit["contents"] == "Переходник × 3, Пенал × 1"
        hold = issue(c, booking, unit["id"], NOW)
        model(c, 8, packageParts=SAMPLE)
        assert c.one("SELECT count(*) FROM holdings WHERE received IS NULL")[0] == 1
        accept(c, hold, NOW + 600)
        passport = get(c, f"units/{unit['id']}")["unit"]
        event = next(e for e in passport["events"] if e["event"] == "Выдано")
        assert event["detail"]["contents"] == unit["contents"]
        assert passport["issues"] == 1 and not passport["booking"]

    exercise(run)


@pytest.mark.parametrize("demo", [False, True])
def test_upgrade_only_configures_the_original_training_passport(tmp_path, monkeypatch, demo):
    migrations = tmp_path / "app" / "migrations"
    migrations.mkdir(parents=True)
    for file in (store.ROOT / "app" / "migrations").glob("*.sql"):
        if int(file.name[:3]) < 33:
            shutil.copy(file, migrations)
    path = tmp_path / "before.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(store, "ROOT", tmp_path)
        store.setup(path, demo=demo, now=NOW)
    with closing(store.connect(path)) as db:
        if demo:
            db.execute("UPDATE models SET name='Пара',full='Комплект света' WHERE id=8")
        else:
            db.execute("INSERT INTO models(id,category_id,name) VALUES(8,5,'amaran PT4c')")
        original = [tuple(row) for row in db.execute("SELECT * FROM models ORDER BY id")]
    store.setup(path, demo=demo, now=NOW)
    store.setup(path, demo=demo, now=NOW)
    with closing(store.connect(path)) as db:
        assert original == [tuple(row) for row in db.execute("SELECT * FROM models ORDER BY id")]
        contents = {mid: json.loads(parts) for mid, parts in db.execute("SELECT * FROM model_contents")}
        assert contents == ({8: SAMPLE} if demo else {})
