"""03.07, 03.14, 04.04, 06.01. No network services, real HTTP, independent sessions."""

from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import MON, at, change, order, reserve, see

from app.common import iso, timestamp
from app.schedule import DAY

DRAFT = "/rental/draft"
STUDIO_DAY = "2027-09-13"
WHEN = {"start": at(MON, "14:00"), "end": at(MON, "16:00")}


async def cart(member, items, times=WHEN, **options):
    return await member.cmd(
        "/planning", {"kind": "equipment", "view": "cart", "items": items, **times, **options}
    )


def stock(data):
    return {entry["id"]: entry for entry in data["models"]}


async def test_short_cart_adds_only_visible_available_alternatives_for_the_whole_period(env):
    user, owner = await env.actor("member"), await env.actor("senior")
    selected = {"1": 2, "10": 1}
    full = await cart(user, selected)
    assert 4 not in stock(full) and 5 not in stock(full)
    await reserve(owner, order(items={"1": 1}, title="Чужая закрытая информация"))
    # One alternative is free at the start but booked before the requested return.
    await reserve(owner, order(start="15:30", end="16:30", items={"5": 2}, draftVersion=1))
    proposed = await cart(user, selected)
    variants = stock(proposed)
    assert variants[1]["available"] == 1 and variants[4]["available"] == 1
    assert variants[10]["available"] == stock(full)[10]["available"]
    assert not {5, 15, 16}.intersection(variants)
    assert "Чужая закрытая информация" not in str(proposed)
    assert not any(
        {"inventory", "serial", "holder", "bookings"} & row.keys() for row in variants.values()
    )
    assert (await user.get(DRAFT))["data"] is None
    assert await env.scalar("SELECT count(*) FROM bookings") == 2

    # A new reservation wins between preview and confirmation. No partial reservation.
    moved = {"1": 1, "4": 1, "10": 1}
    await user.cmd(DRAFT, {"version": 0, "data": {"items": moved, **WHEN}}, method="PUT")
    await reserve(owner, order(items={"4": 1}, draftVersion=2))
    assert 4 not in stock(await cart(user, selected))
    rejected = await reserve(user, order(items=moved, draftVersion=1), 409)
    assert rejected["code"] == "STOCK_SHORTAGE"
    assert (await user.get(DRAFT))["data"]["items"] == moved
    assert await env.scalar("SELECT count(*) FROM bookings") == 3


async def test_preparation_visibility_level_and_edit_exclusion_also_apply_to_substitutes(env):
    owner, user = await env.actor("senior"), await env.actor("member")
    old = await reserve(user, order(items={"1": 1}))
    await reserve(owner, order(start="12:00", end="13:31", items={"4": 1}))
    proposed = stock(await cart(user, {"1": 2}))
    assert 5 in proposed and 4 not in proposed and 15 not in proposed
    assert 4 in stock(await cart(user, {"1": 2}, {"start": at(MON, "14:01"), "end": WHEN["end"]}))
    # An administrator editing an ordinary user's booking does not confer their own access.
    edit = stock(await cart(owner, {"1": 3}, exclude=old["number"]))
    assert edit[1]["available"] == 2 and 5 in edit and 15 not in edit
    assert 15 in stock(await cart(owner, {"1": 3}))
    assert 5 not in stock(await cart(user, {"1": 2}, exclude=old["number"]))


@pytest.mark.parametrize(("mid", "incompatible"), [(2, 17), (3, 18)])
async def test_no_incompatible_lens_or_battery_even_in_undated_cart(env, mid, incompatible):
    user = await env.actor("member")
    for dates in ({}, WHEN):
        rows = stock(await cart(user, {str(mid): 7}, dates))
        assert mid in rows and incompatible not in rows


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_one_linked_draft_no_reservation_and_exact_opening_minute(env, kind):
    user = await env.actor("member")
    studio = await reserve(user, order(kind, "15:17", "16:17", STUDIO_DAY))
    target = order(start="15:17", end="16:17", day=STUDIO_DAY, linked=studio["number"])
    times = {key: target[key] for key in ("start", "end")}
    data = {k: v for k, v in target.items() if k != "kind"}
    plan = await cart(user, {}, times)
    opens = timestamp(target["start"]) - 7 * DAY
    assert plan["code"] == "TOO_EARLY" and plan["opensAt"] == iso(opens)
    assert "06.09.2027 в 15:17 мск" in plan["error"]
    admin = await env.actor("admin")
    assert "opensAt" not in await cart(admin, {}, times)

    key = uuid4().hex
    body = {"version": 0, "data": data, "studioVersion": studio["version"]}
    first = await user.cmd(DRAFT, body, method="PUT", key=key)
    assert await user.cmd(DRAFT, body, method="PUT", key=key) == first
    draft = await user.get(DRAFT)
    assert first["version"] == draft["version"] == 1 and draft["data"] == data
    assert timestamp(draft["expires"]) == env.now + 10 * DAY
    assert (await reserve(user, {**target, "draftVersion": 1}, 422))["code"] == "TOO_EARLY"
    assert await env.scalar("SELECT count(*) FROM bookings") == 1
    assert not (await see(user, studio))["closed"]
    env.now = opens - 1
    user = await env.actor("member")
    assert await user.get(DRAFT) == draft
    assert (await cart(user, data["items"], times))["code"] == "TOO_EARLY"
    env.now += 1
    assert "opensAt" not in await cart(user, data["items"], times)
    gear = await reserve(user, {**target, "draftVersion": 1})
    assert (await see(user, gear))["links"][0]["number"] == studio["number"]
    assert (await user.get(DRAFT))["data"] is None
    assert not (await see(user, studio))["closed"]


async def test_copy_from_a_stale_closed_or_foreign_booking_or_an_older_draft_is_atomic(env):
    user, second = await env.actor("member"), await env.actor("member")
    studio = await reserve(user, order("626", day=STUDIO_DAY))
    own = {"items": {"9": 2}, "note": "Сохранить это"}
    await second.cmd(DRAFT, {"version": 0, "data": own}, method="PUT")
    before = await user.get(DRAFT)
    body = {"version": 1, "studioVersion": studio["version"], "data": {"linked": studio["number"]}}
    await user.cmd(DRAFT, {**body, "version": 0}, 409, method="PUT")
    await user.cmd(DRAFT, {**body, "studioVersion": True}, 422, method="PUT")
    await user.cmd(DRAFT, {**body, "data": None}, 422, method="PUT")
    stranger = await env.actor("senior")
    await stranger.cmd(DRAFT, {**body, "version": 0}, 404, method="PUT")
    changed = await change(second, studio, "cancel")
    await user.cmd(DRAFT, body, 409, method="PUT")
    await user.cmd(DRAFT, {**body, "studioVersion": changed["version"]}, 409, method="PUT")
    assert await user.get(DRAFT) == before
    assert await env.scalar("SELECT count(*) FROM rental_drafts") == 1
    env.now += 10 * DAY
    user = await env.actor("member")
    assert (await user.get(DRAFT))["data"] is None
    await user.cmd(DRAFT, {"version": 1, "data": own}, 409, method="PUT")
