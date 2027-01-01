"""09.04. A live access warning never mutates the reservation or an issued kit."""

import pytest
from test_foundation import env as env
from test_people_impact import apply, manually_verified, preview
from test_rental import change, order, reserve, see
from test_work import book, photo, run
from test_work import w as w

from app.http import STORE

REASON = "Нужен уровень «Активист»."


async def refresh(senior, level):
    table = await senior.get("/test-table")
    next(r for r in table["data"]["rows"] if r[0] == "r10")[8] = level
    await senior.cmd("/test-table", table, method="PUT")
    return await senior.cmd("/sync", {})


async def test_profile_refresh_leaves_draft_intact_and_rechecks_selected_models(env):
    user, senior = await env.actor("member"), await env.actor("senior")
    data = order(items={"1": 1, "4": 1}, note="Принесу свой штатив")
    kind = data.pop("kind")
    await user.cmd("/rental/draft", {"version": 0, "data": data}, method="PUT")
    before = await user.get("/rental/draft")
    await refresh(senior, "Стажёр")
    plan = await user.cmd(
        "/planning", {"kind": kind, "view": "cart", **{k: data[k] for k in ("start", "end", "items")}}
    )
    assert plan["code"] == "STOCK_DENIED" and set(plan["fields"]) == {"4"}
    selectable = {m["id"]: m["allowed"] for m in plan["models"]}
    assert selectable[1] and not selectable[4]
    await reserve(user, {"kind": kind, **data, "draftVersion": before["version"]}, 403)
    assert await user.get("/rental/draft") == before
    assert not await env.scalar("SELECT count(*) FROM bookings")


@pytest.mark.parametrize("approved", [False, True])
async def test_sheet_change_projects_owner_access_without_changing_decision(env, approved):
    user, admin, senior, other = [await env.actor(k) for k in ("member", "admin", "senior", "head")]
    items = {"1": 1, "4": 1, "2": 2}
    r = await reserve(user, order(items=items))
    if approved:
        r = await change(admin, r, "approve_take")
    before = await see(user, r)
    assert "accessConflicts" not in before
    assert (await refresh(senior, "Стажёр"))["changed"] == 1
    assert (await senior.cmd("/sync", {}))["changed"] == 0
    for who in (user, admin, senior):
        card = await see(who, r)
        assert card["accessConflicts"] == {"4": REASON}
        assert card["models"]["4"] == "Sony α7S III"
        assert card["canEdit"] and card["items"] == items
        assert "недоступные позиции" in card["next"]
        for field in ("version", "approved", "status", "opener", "receiver", "start", "end"):
            assert card[field] == before[field]
        assert ("staff" in card) == (who is not user)
    await see(other, r, 404)
    if not approved:
        error = await change(admin, r, "approve", 403)
        assert error["code"] == "STOCK_DENIED" and set(error["fields"]) == {"4"}
    # An owner may remove a model. A curator may replace it with an allowed one.
    replacement = {"1": 1, "2": 2} if approved else {"1": 1, "2": 2, "5": 1}
    r = await change(user if approved else admin, r, "edit", items=replacement)
    card = await see(admin, r)
    assert "accessConflicts" not in card and card["items"] == replacement
    assert card["approved"] == before["approved"]
    if not approved:
        await change(admin, r, "approve")
    assert (await see(user, r))["status"] == "approved"


async def test_category_clearance_special_booking_and_profile_recovery(env):
    senior, user = await manually_verified(env)
    db = env.app[STORE]
    await db.call(lambda c: c.sql("UPDATE stock_categories SET level='Активист' WHERE id=2"))
    r = await reserve(user, order(items={"1": 1, "2": 2, "4": 1}))
    special = await reserve(
        user, order(start="17:00", end="18:00", items={"4": 1}, responsible=True, draftVersion=1)
    )
    room = await reserve(user, order("626"))
    await senior.manage(user, apply(await preview(senior, user)))
    assert (await see(user, r))["accessConflicts"] == {"2": REASON, "4": REASON}
    for booking in (special, room):
        assert "accessConflicts" not in await see(senior, booking)
    await senior.manage(user, apply(await preview(senior, user, "Активист")))
    assert "accessConflicts" not in await see(user, r)
    await change(senior, r, "approve")


async def test_correction_keeps_deadline_and_private_reason_out_of_access_notice(env):
    user, senior = await env.actor("member"), await env.actor("senior")
    r = await reserve(user, order(items={"4": 1}))
    r = await change(senior, r, "correct", reason="Уточни состав")
    before = await see(user, r)
    await refresh(senior, "Стажёр")
    card = await see(user, r)
    assert card["accessConflicts"] == {"4": REASON}
    assert card["due"] == before["due"] and card["next"] == before["next"]
    assert card["canEdit"] and not (await see(senior, r))["canEdit"]
    r = await change(user, r, "edit", items={"1": 1})
    assert "accessConflicts" not in await see(senior, r)
    await senior.manage(
        user, {"action": "restrict", "scopes": ["equipment"], "until": None, "reason": "Служебное"}
    )
    card = await see(user, r)
    assert set(card["accessConflicts"]) == {"1"} and "Служебное" not in str(card)
    assert "До восстановления доступа" in card["next"]
    r = await change(user, r, "cancel")
    assert "accessConflicts" not in await see(senior, r)


async def test_cannot_issue_restricted_model_but_may_receive_issued_equipment(w):
    path = await book(w, items={"4": 1})
    card = path.replace("/work/", "/rental/booking/")
    unit = await w.scalar("SELECT id FROM units WHERE model_id=4 AND number=1")
    units = [{"id": unit, "number": 1, "model": 4}]
    await refresh(w.senior, "Стажёр")
    assert (await w.admin.get(card))["accessConflicts"] == {"4": REASON}
    await run(w.admin, path, "issue", 409, units=units)
    assert not await w.scalar("SELECT count(*) FROM holdings")
    await refresh(w.senior, "Активист")
    await run(w.admin, path, "issue", units=units)
    await refresh(w.senior, "Стажёр")
    for who in (w.user, w.admin, w.senior):
        issued = await who.get(card)
        assert "accessConflicts" not in issued
        assert issued["canReturn"] and issued["items"] == {"4": 1}
    await run(w.admin, path, "receive", photos=[await photo(w.admin, path)], units=[unit])
    assert (await w.user.get(card))["status"] == "closed"
