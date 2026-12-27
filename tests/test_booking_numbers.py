"""Постоянные ссылки и раздельные номера брони для техники, 626 и 628."""

import asyncio
import json
import sqlite3
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import MON, TUE, at, change, order, reserve, see

from app.http import STORE


async def test_same_visible_number_distinguishes_three_cards_and_their_links(env):
    owner = await env.actor("member")
    stranger = await env.actor("manual")
    room = await reserve(owner, order("626"))
    gear = await reserve(owner, order(linked=room["number"]))
    other = await reserve(owner, order("628"))
    cards = [await see(owner, r) for r in (gear, room, other)]
    assert [(r["kind"], r["displayNo"]) for r in cards] == [("equipment", 1), ("626", 1), ("628", 1)]
    assert len({r["number"] for r in cards}) == 3
    assert (cards[0]["linked"], cards[0]["linkedDisplayNo"], cards[0]["linkedKind"]) == (
        room["number"],
        1,
        "626",
    )
    assert cards[1]["links"][0]["number"] == gear["number"]
    assert cards[1]["links"][0]["displayNo"] == 1
    assert not cards[2]["links"]
    for row in cards:
        await see(stranger, row, 404)
    for prefix in ("№", "#"):
        result = await owner.cmd("/planning", {"view": "mine", "q": prefix + "1"})
        assert {x["kind"] for x in result["items"]} == {"626", "628", "equipment"}
        assert not (await owner.cmd("/planning", {"view": "mine", "q": prefix + "2"}))["items"]
    for busy in (await stranger.get("/rental/day/" + MON))["626"]["busy"]:
        assert {"title", "number", "displayNo"}.isdisjoint(busy)
    await change(owner, other, "cancel")
    assert (await see(owner, other))["closed"]
    assert not (await see(owner, room))["closed"] and not (await see(owner, gear))["closed"]


async def test_round_trip_between_rooms_keeps_links_and_non_reusable_numbers(env):
    owner = await env.actor("member")
    first = await reserve(owner, order("626"))
    gear = await reserve(owner, order(linked=first["number"]))
    existing = await reserve(owner, order("628", day=TUE))
    moved = await change(owner, first, "edit", kind="628")
    assert moved["number"] == first["number"]
    now = await see(owner, first)
    assert (now["kind"], now["displayNo"]) == ("628", 2)
    assert (await see(owner, existing))["displayNo"] == 1
    linked = await see(owner, gear)
    assert (linked["linkedKind"], linked["linkedDisplayNo"]) == ("628", 2)
    replacement = await reserve(owner, order("626", day=TUE))
    assert (await see(owner, replacement))["displayNo"] == 2
    await change(owner, first, "edit", 409, kind="626")
    await change(owner, moved, "edit", kind="626")
    back = await see(owner, first)
    assert (back["kind"], back["displayNo"]) == ("626", 1)
    assert (await see(owner, gear))["linkedKind"] == "626"
    assert (await see(owner, await reserve(owner, order("628"))))["displayNo"] == 3
    events = await env.app[STORE].call(
        lambda c: [
            json.loads(r[0])
            for r in c.all("SELECT body FROM channel_sim WHERE target='history' ORDER BY rowid")
        ]
    )
    assert [(e["kind"], e["displayNo"]) for e in events if e["number"] == first["number"]] == [
        ("626", 1),
        ("628", 2),
        ("626", 1),
    ]
    assert (
        await env.scalar("SELECT count(*) FROM booking_numbers WHERE booking_id=?", first["number"])
        == 2
    )


async def test_same_room_concurrent_numbers_rejected_inputs_and_idempotent_retry(env):
    a, b = await asyncio.gather(env.actor("member"), env.actor("head"))
    for field in ("number", "displayNo", "ref_no"):
        await reserve(a, order("626", **{field: 184}), 422)
    key = uuid4().hex
    left, right = await asyncio.gather(
        reserve(a, order("626"), key=key), reserve(b, order("626", day=TUE))
    )
    assert (await reserve(a, order("626"), key=key)) == left
    assert {(await see(a, left))["displayNo"], (await see(b, right))["displayNo"]} == {1, 2}
    await reserve(a, order("626"), 409)
    await change(a, left, "edit", 422, displayNo=184)
    assert await env.scalar("SELECT count(*) FROM booking_numbers") == 2
    await change(a, left, "cancel")
    last = await reserve(a, order("626", start="17:00", end="19:00"))
    assert (await see(a, last))["displayNo"] == 3
    with pytest.raises(sqlite3.IntegrityError):
        await env.app[STORE].call(
            lambda c: c.sql("UPDATE bookings SET ref_no=184 WHERE id=?", last["number"])
        )
    assert (await see(a, last))["displayNo"] == 3


async def test_failed_room_move_does_not_consume_a_number(env):
    owner = await env.actor("member")
    first = await reserve(owner, order("626"))
    await reserve(owner, order("628"))
    await change(owner, first, "edit", 409, kind="628")
    assert await env.scalar("SELECT count(*) FROM booking_numbers") == 2
    await change(owner, first, "edit", kind="628", start=at(TUE, "10:00"), end=at(TUE, "12:00"))
    assert (await see(owner, first))["displayNo"] == 2
