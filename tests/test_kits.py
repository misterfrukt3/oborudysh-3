"""03.11–13, 19.08. Проверки через HTTP на отдельной базе без внешних сервисов."""

from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import order, reserve, see

from app.http import STORE

KITS = "/rental/kits"
DRAFT = "/rental/draft"
PRIVATE = {"name": "Мой репортаж", "items": {"1": 1, "7": 1}}
SHARED = {**PRIVATE, "description": "Для съёмки лекции", "shared": True}


async def by_id(actor, kid):
    return next((k for k in (await actor.get(KITS))["items"] if k["id"] == kid), None)


async def test_personal_edit_delete_versioned_copy_never_reserves(env):
    owner = await env.actor("member")
    assert [r["name"] for r in (await owner.get(KITS))["items"]] == [
        "Интервью",
        "Репортаж",
        "Запись лекции",
    ]
    first = await owner.cmd(KITS, PRIVATE)
    kid = first["number"]
    assert first["version"] == 1
    assert (await owner.get(DRAFT))["data"] is None
    assert await env.scalar("SELECT count(*) FROM bookings") == 0
    target = {"id": kid, "version": 1}
    await owner.cmd(KITS, PRIVATE, 409)
    await owner.cmd(KITS, {**target, "name": "Новая съёмка"})
    await owner.cmd(KITS, {**target, "remove": True}, 409)
    persisted = await by_id(owner, kid)
    assert persisted == {
        **target,
        "version": 2,
        "name": "Новая съёмка",
        "items": PRIVATE["items"],
        "description": "",
        "shared": False,
        "published": False,
    }
    await owner.cmd(KITS, {**target, "version": 2, "items": {"1": 2, "11": 1}})
    assert (await by_id(owner, kid))["items"] == {"1": 2, "11": 1}
    r = await reserve(owner, order(items={"1": 1}, kit=kid))
    assert (await by_id(owner, kid))["items"]["1"] == 2
    await owner.cmd(KITS, {**target, "version": 3, "remove": True})
    assert await by_id(owner, kid) is None
    assert (await see(owner, r))["items"] == {"1": 1}
    await owner.cmd(KITS, {**target, "version": 4, "name": "Восстановить"}, 404)


@pytest.mark.parametrize("role", ["manual", "admin", "senior"])
async def test_private_invisible_to_anyone_else_even_senior(env, role):
    owner, other = await env.actor("member"), await env.actor(role)
    kid = (await owner.cmd(KITS, PRIVATE))["number"]
    assert await by_id(other, kid) is None
    await other.cmd("/planning", {"kind": "equipment", "view": "kits", "kit": kid}, 404)
    for changes in ({"remove": True}, {"name": "Чужой"}, {"items": {"2": 1}}, {"published": True}):
        await other.cmd(KITS, {"id": kid, "version": 1, **changes}, 404)
    await other.cmd(DRAFT, {"version": 0, "data": {"kit": kid, "items": {"1": 1}}}, 404, method="PUT")
    await reserve(other, order(kit=kid, org=(await other.get())["me"]["profile"]["org"][0]), 404)
    assert (await by_id(owner, kid))["version"] == 1


async def test_planning_checks_the_current_kit_without_applying_it(env):
    owner = await env.actor("member")
    kid = (await owner.cmd(KITS, PRIVATE))["number"]
    body = {"kind": "equipment", "view": "kits", "kit": kid, "items": {"1": 1}}
    plan = await owner.cmd("/planning", body)
    assert plan["kitVersion"] == 1 and any(m["id"] == 1 for m in plan["models"])
    await owner.cmd(KITS, {"id": kid, "version": 1, "items": {"1": 2}})
    assert (await owner.cmd("/planning", body))["kitVersion"] == 2
    await owner.cmd("/planning", {**body, "view": "catalog"}, 422)
    await owner.cmd("/planning", {**body, "model": 1}, 422)
    await owner.cmd(KITS, {"id": kid, "version": 2, "remove": True})
    await owner.cmd("/planning", body, 404)
    assert (await owner.get(DRAFT))["data"] is None
    assert await env.scalar("SELECT count(*) FROM bookings") == 0


async def test_shared_requires_explicit_publication_and_rechecks_access_on_replay(env):
    senior, editor, other = (
        await env.actor("senior"),
        await env.actor("second"),
        await env.actor("admin"),
    )
    await other.cmd(KITS, SHARED, 403)
    kid = (await editor.cmd(KITS, SHARED))["number"]
    base = {"id": kid, "shared": True}
    assert (await by_id(senior, kid))["published"] is False
    assert await by_id(other, kid) is None
    await editor.cmd(KITS, {"id": kid, "version": 1, "name": "Нет признака"}, 422)
    await senior.cmd(KITS, {**base, "version": 1, "name": "Семинар"})
    assert await by_id(other, kid) is None
    activate = {**base, "version": 2, "published": True}
    op = uuid4().hex
    result = await editor.cmd(KITS, activate, key=op)
    assert await editor.cmd(KITS, activate, key=op) == result
    assert await editor.get("/operations/" + op) == result
    assert await env.scalar("SELECT gate FROM operation_results WHERE key=?", op) == "senior"
    assert (await by_id(other, kid))["description"] == SHARED["description"]
    for change in ({"remove": True}, {"name": "Подмена"}, {"items": {"1": 2}}, {"published": False}):
        await other.cmd(KITS, {"id": kid, "version": 3, **change}, 403)
        await other.cmd(KITS, {**base, "version": 3, **change}, 403)
    await senior.manage(
        editor, {"action": "rights", "staff": "admin", "mediaTech": False, "head": False}
    )
    await editor.cmd(KITS, activate, 403, key=op)
    await editor.cmd(KITS, {"id": kid, "version": 2, "published": True}, 404, key=op)
    await editor.get("/operations/" + op, 404)
    await senior.cmd(KITS, {**base, "version": 3, "published": False})
    assert await by_id(editor, kid) is None
    await senior.cmd(KITS, {**base, "version": 4, "remove": True})
    assert await by_id(senior, kid) is None


async def test_copy_survives_unpublish_but_does_not_inherit_special_access(env):
    senior, member = await env.actor("senior"), await env.actor("member")
    content = {"1": 1, "15": 1}
    kid = (await senior.cmd(KITS, {**SHARED, "published": True, "items": content}))["number"]
    copy = {"kit": kid, "items": content}
    await member.cmd(DRAFT, {"version": 0, "data": copy}, method="PUT")
    await senior.cmd(
        KITS, {"shared": True, "id": kid, "version": 1, "published": False, "items": {"7": 1}}
    )
    assert (await member.get(DRAFT))["data"] == copy
    await reserve(member, order(**copy, draftVersion=1, responsible=True), 403)
    await reserve(member, order(items={"1": 3}, kit=kid, draftVersion=1), 409)
    assert (await member.get(DRAFT))["data"] == copy
    r = await reserve(member, order(items={"1": 2}, kit=kid, draftVersion=1))
    assert (await see(member, r))["items"] == {"1": 2}
    assert (await by_id(senior, kid))["items"] == {"7": 1}
    await member.cmd(DRAFT, {"version": 2, "data": copy}, 404, method="PUT")


async def test_kit_input_cannot_smuggle_metadata_or_change_ownership(env):
    editor = await env.actor("senior")
    for field in (
        "responsible",
        "start",
        "end",
        "title",
        "org",
        "note",
        "units",
        "approved",
        "own",
        "linked",
    ):
        await editor.cmd(KITS, {**PRIVATE, field: True}, 422)
    for extra in (
        {"items": {}},
        {"items": {"1": 0}},
        {"items": {"1": True}},
        {"items": {"1": 1.5}},
        {"items": {"10000": 1}},
        {"items": {"1": 1000000}},
        {"name": " "},
        {"shared": 1},
        {"published": 1},
        {"remove": True},
        {"remove": "false"},
    ):
        await editor.cmd(KITS, {**PRIVATE, **extra}, 422)
    kid = (await editor.cmd(KITS, PRIVATE))["number"]
    target = {"id": kid, "version": 1}
    await editor.cmd(KITS, {**target, "published": True}, 403)
    await editor.cmd(KITS, {**target, "shared": True}, 422)
    assert (await by_id(editor, kid))["version"] == 1


async def test_hidden_model_is_retained_only_for_existing_kit_or_own_booking(env):
    owner, other = await env.actor("member"), await env.actor("admin")
    await reserve(owner)
    kid = (await owner.cmd(KITS, PRIVATE))["number"]
    await env.app[STORE].call(lambda c: c.sql("UPDATE models SET published=0 WHERE id=1").rowcount)
    await owner.cmd(KITS, {"id": kid, "version": 1, "name": "Архив"})
    assert (await by_id(owner, kid))["items"] == PRIVATE["items"]
    await owner.cmd(KITS, {"name": "Из заявки", "items": {"1": 1}})
    await other.cmd(KITS, PRIVATE, 422)
    await owner.cmd(KITS, {"id": kid, "version": 2, "items": {"1": 2}}, 422)
