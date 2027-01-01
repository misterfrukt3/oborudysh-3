"""04.13, 04.16, 04.19–20 и 06.08–11. Только временные синтетические заявки."""

import pytest
from test_foundation import env as env
from test_rental import MON, TUE, at, change, order, reserve, see

from app.common import iso, timestamp
from app.http import STORE


@pytest.mark.parametrize("kind", ["626", "628"])
@pytest.mark.parametrize("remaining", [8 * 3600, 8 * 3600 - 1, 2 * 3600])
async def test_studio_correction_rechecks_cutoff_without_changing_booking(env, kind, remaining):
    starts = timestamp(at(TUE, "15:00"))
    env.now = starts - 8 * 3600 - 1
    author, staff = await env.actor("member"), await env.actor("senior")
    row = await reserve(author, order(kind, "15:00", "17:00", TUE))
    row = await change(staff, row, "approve_take")
    before = await see(staff, row)
    assert before["staff"]["canDecide"]
    env.now = starts - remaining
    denied = await change(staff, row, "correct", 409, reason="Уточни свет")
    assert (
        "8 часов" in denied["message"]
        and "чате" in denied["message"]
        and "перенос" in denied["message"]
    )
    after = await see(staff, row)
    assert after["approved"] and after["staff"]["canPropose"] and not after["due"]
    assert before["staff"]["history"] == after["staff"]["history"]
    assert before["version"] == after["version"]
    await reserve(await env.actor("head"), order(kind, "15:00", "17:00", TUE), 409)
    await change(
        staff,
        row,
        "propose",
        reason="Согласуем перенос",
        options=[{"start": at(TUE, "17:30"), "end": at(TUE, "19:30")}],
    )


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_studio_correction_preserves_all_eight_hours_before_opening(env, kind):
    starts = timestamp(at(TUE, "15:00"))
    env.now = starts - 8 * 3600 - 1
    author, staff = await env.actor("member"), await env.actor("senior")
    row = await reserve(author, order(kind, "15:00", "17:00", TUE))
    row = await change(staff, row, "correct", reason="Уточни свет")
    detail = await see(author, row)
    assert detail["canEdit"] and timestamp(detail["due"]) == env.now + 8 * 3600
    assert detail["due"] == detail["when"] == iso(starts - 1)
    env.now = starts - 2
    author = await env.actor("member")
    updated = await change(author, row, "edit", note="Свой свет")
    env.now = starts
    await env.tick()
    assert (await see(author, updated))["status"] == "pending"
    await change(author, updated, "edit", 409, note="После открытия")


async def test_equipment_correction_close_to_pickup_still_grants_eight_hours(env):
    env.now = timestamp(at(TUE, "13:00"))
    author, staff = await env.actor("member"), await env.actor("admin")
    row = await reserve(author, order(day=TUE))
    row = await change(staff, row, "correct", reason="Проверь состав")
    env.now += 2 * 3600
    detail = await see(author, row)
    assert detail["canEdit"] and timestamp(detail["due"]) == timestamp(at(TUE, "21:00"))
    assert detail["when"] == detail["due"]
    await change(author, row, "edit", note="Оставь текущий состав")


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_legacy_correction_keeps_reserve_until_original_expiry(env, kind):
    starts = timestamp(at(TUE, "15:00"))
    expiry = timestamp(at(TUE, "21:00"))
    env.now = starts - 9 * 3600
    author, staff = await env.actor("member"), await env.actor("senior")
    row = await reserve(author, order(kind, "15:00", "17:00", TUE))
    row = await change(staff, row, "correct", reason="Проверь фон")
    # Simulate the deadline stored by pilot.18. Neither time nor status is migrated.
    await env.app[STORE].call(
        lambda c: c.sql("UPDATE bookings SET due=? WHERE id=?", expiry, row["number"])
    )
    env.now = starts - 1
    author = await env.actor("member")
    before = await see(author, row)
    assert before["canEdit"] and not before["urgent"]
    assert before["when"] == iso(starts) and before["due"] == iso(expiry)
    assert "15:00 мск" in before["next"] and "21:00 мск" in before["next"]
    assert (await author.get("/rental"))["items"][0]["next"] == before["next"]
    env.now = starts
    await env.tick()
    current = await see(author, row)
    assert not current["canEdit"] and current["urgent"] and current["status"] == "correction"
    assert current["due"] == iso(expiry) and "чате" in current["next"]
    assert "15:00 мск" in current["next"] and "21:00 мск" in current["next"]
    await change(author, row, "edit", 409, note="Поздняя правка")
    await reserve(await env.actor("head"), order(kind, "15:00", "17:00", TUE), 409)
    env.now = expiry
    await env.tick()
    assert (await see(await env.actor("member"), row))["status"] == "expired"


async def plan_for(author, row):
    before = await see(author, row)
    query = {
        **before["offer"]["options"][0],
        "exclude": row["number"],
        "view": "cart",
        "items": before["items"],
    }
    plan = await author.cmd("/planning", query)
    assert 1 <= len(plan["suggestions"]) <= 3
    assert "days" not in plan and "timeline" not in plan
    for candidate in plan["suggestions"]:
        assert timestamp(candidate["end"]) - timestamp(candidate["start"]) == 7200
        assert candidate["start"] != before["start"]
        fresh = await author.cmd("/planning", {**query, **candidate})
        assert not fresh["error"] and all("Согласуй" not in text for text in fresh["warnings"])
    assert await see(author, row) == before
    return plan


async def test_gear_alternatives_preserve_stock_and_links_through_two_conflicts(env):
    author, other, tech, admin = [await env.actor(key) for key in ("member", "head", "tech", "admin")]
    linked = await reserve(author, order("626", "11:00", "13:00", TUE))
    items = {"1": 2, "2": 3}
    row = await reserve(
        author, order("equipment", "14:45", "16:45", TUE, items=items, linked=linked["number"])
    )
    row = await change(admin, row, "approve_take")
    row = await change(
        admin,
        row,
        "propose",
        reason="Подберём время",
        options=[{"start": at(TUE, "11:15"), "end": at(TUE, "13:15")}],
    )
    before = await see(author, row)
    # Model 1 frees up at 13:45, but model 2 still needs preparation until 14:30.
    await reserve(other, order("equipment", "11:15", "13:15", TUE, items={"1": 1}))
    await reserve(tech, order("equipment", "13:15", "14:00", TUE, items={"2": 1}))
    assert (await change(author, row, "accept_offer", 409, index=0))["code"] == "STOCK_SHORTAGE"
    plan = await plan_for(author, row)
    choice = plan["suggestions"][0]
    assert plan["code"] == "STOCK_SHORTAGE"
    assert choice["start"] == iso(timestamp(at(TUE, "14:30")))
    # The first suggestion overlaps our own original reservation. Another user
    # can still occupy a different, earlier part of that proposed window.
    await reserve(other, order("equipment", "13:45", "14:15", TUE, items={"1": 1}, draftVersion=1))
    denied = await change(author, row, "edit", 409, **choice)
    assert denied["code"] == "STOCK_SHORTAGE" and await see(author, row) == before
    await reserve(admin, order("equipment", "15:00", "16:00", TUE, items={"2": 1}), 409)
    fresh = await plan_for(author, row)
    assert choice not in fresh["suggestions"]
    updated = await change(author, row, "edit", **fresh["suggestions"][0])
    after = await see(author, updated)
    assert not after["offer"] and after["status"] == "pending" and after["items"] == items
    assert set(after["reconfirm"]) == {"opener", "receiver"}
    assert (await see(author, linked))["version"] == linked["version"]


async def test_equipment_last_booking_day_offers_earlier_time_including_preparation(env):
    env.now = timestamp(at(MON, "13:00"))
    author, other, admin = [await env.actor(key) for key in ("member", "head", "admin")]
    row = await reserve(author, order(items={"1": 2}))
    last = "2027-09-13"
    row = await change(
        admin,
        row,
        "propose",
        reason="Время сменилось",
        options=[{"start": at(last, "12:00"), "end": at(last, "14:00")}],
    )
    await reserve(other, order("equipment", "12:00", "17:00", last))
    await change(author, row, "accept_offer", 409, index=0)
    plan = await plan_for(author, row)
    assert plan["suggestions"][0]["start"] == iso(timestamp(at(last, "09:30")))
    assert all(
        env.now <= timestamp(t["start"]) < timestamp(at(last, "12:00")) for t in plan["suggestions"]
    )


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_staff_history_tracks_studio_needs_and_invitation_before_decision(env, kind):
    author, admin, senior = [await env.actor(key) for key in ("member", "admin", "senior")]
    row = await reserve(author, order(kind, needs=["Помощь Media Tech"], assistance="Поставить свет"))
    row = await change(senior, row, "approve_take")
    row = await change(senior, row, "transfer", slot="receiver", target=admin.uid)
    staff = (await see(admin, row))["staff"]
    assert (
        staff["receiver"] == senior.uid
        and staff["history"][-1]["detail"]["assistance"] == "Поставить свет"
    )
    invitation = staff["history"][0]["detail"]
    assert invitation["slot"] == "receiver" and invitation["target"] == admin.uid
    assert invitation["targetName"] == next(t["name"] for t in staff["team"] if t["id"] == admin.uid)
    if kind == "626":
        # Older invitations only stored the recipient ID. They should remain
        # readable even if the colleague is no longer on the active team.
        await env.app[STORE].call(
            lambda c: c.sql(
                """UPDATE booking_events SET detail=json_remove(detail, '$.targetName')
                   WHERE booking_id=? AND version=?""",
                row["number"],
                row["version"],
            )
        )
    assert "staff" not in await see(author, row)
    row = await change(
        admin, row, "answer_transfer", invite=staff["invitations"][0]["id"], accept=False
    )
    reaction = (await see(senior, row))["staff"]["history"][0]
    assert reaction["actor"] == invitation["targetName"] and reaction["detail"]["slot"] == "receiver"
    row = await change(author, row, "edit", needs=["Белый фон"], assistance="Свой свет")
    changed = (await see(senior, row))["staff"]["history"][0]["detail"]["changes"]
    assert changed["needs"] == [["Помощь Media Tech"], ["Белый фон"]]
    assert changed["assistance"] == ["Поставить свет", "Свой свет"]
    row = await change(author, row, "edit", needs=[])
    deleted = (await see(senior, row))["staff"]["history"][0]["detail"]["changes"]
    assert deleted["needs"] == [["Белый фон"], []]
    assert deleted["assistance"] == ["Свой свет", ""]
    public = await see(author, row)
    assert "staff" not in public and "Поставить свет" not in str(public)
    await senior.manage(admin, {"action": "rights", "staff": "none", "head": False, "mediaTech": False})
    await see(admin, row, 404)
    history = (await see(senior, row))["staff"]["history"]
    sent = next(event for event in history if event["event"] == "Предложена передача")
    assert sent["detail"]["targetName"] == invitation["targetName"]


async def test_equipment_offer_uses_current_pickup_and_return_exceptions(env):
    env.now = timestamp(at(MON, "13:00"))
    author, admin, senior = [await env.actor(key) for key in ("member", "admin", "senior")]
    row = await reserve(author, order(items={"1": 2}))
    row = await change(
        admin,
        row,
        "propose",
        reason="Время сменилось",
        options=[{"start": at(TUE, "11:15"), "end": at(TUE, "13:15")}],
    )
    before = await see(author, row)

    async def restrict(pickup):
        cfg = await senior.get("/rental/config")
        # Monday has just enough space for the original booking. On Tuesday
        # only a single start minute meets both exceptions and the pickup horizon.
        cfg["data"]["equipment"].update(
            days=1,
            exceptions={
                MON: {"issue": "14:00–14:01", "receive": "15:59–16:00"},
                TUE: {"issue": pickup, "receive": "14:00–15:00"},
            },
        )
        await senior.cmd(
            "/rental/config", {"data": cfg["data"], "version": cfg["version"]}, method="PUT"
        )

    await restrict("09:00–12:00")
    assert (await change(author, row, "accept_offer", 422, index=0))["code"] == "SCHEDULE"
    plan = await plan_for(author, row)
    assert plan["code"] == "SCHEDULE"
    assert plan["suggestions"] == [
        {"start": iso(timestamp(at(TUE, "12:00"))), "end": iso(timestamp(at(TUE, "14:00")))}
    ]
    await restrict("")
    query = {
        **before["offer"]["options"][0],
        "view": "cart",
        "items": before["items"],
        "exclude": row["number"],
    }
    unavailable = await author.cmd("/planning", query)
    assert unavailable["code"] == "SCHEDULE" and unavailable["suggestions"] == []
    assert await see(author, row) == before
