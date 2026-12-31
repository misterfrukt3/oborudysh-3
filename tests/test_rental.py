"""Б4 · проверяем операции через обычный HTTP и две независимые сессии SQLite."""

import asyncio
import json
from uuid import uuid4

import pytest
from test_foundation import env as env

from app.http import STORE
from app.schedule import parse_day

MON = "2027-09-06"
TUE = "2027-09-07"
DAY = parse_day(MON)


def at(day, time):
    return day + "T" + time + ":00+03:00"


def order(kind="equipment", start="14:00", end="16:00", day=MON, **values):
    return {
        "kind": kind,
        "start": at(day, start),
        "end": at(day, end),
        "title": "Учебные съёмки",
        "org": "Media BMSTU",
        **({"items": {"1": 1}} if kind == "equipment" else {}),
        **values,
    }


async def reserve(a, body=None, status=200, **opts):
    return await a.cmd("/rental/bookings", body or order(), status, **opts)


async def change(a, r, action, status=200, **opts):
    return await a.cmd(
        f"/rental/booking/{r['number']}", {"action": action, "version": r["version"], **opts}, status
    )


async def see(a, r, status=200):
    return await a.get(f"/rental/booking/{r['number']}", status)


async def test_t02_competing_equipment_keeps_one_draft_and_no_partial_reservation(env):
    actors = await asyncio.gather(env.actor("member"), env.actor("head"))
    for user in actors:
        await user.cmd(
            "/rental/draft", {"version": 0, "data": {"items": {"1": 2, "2": 1}}}, method="PUT"
        )

    async def attempt(user):
        res = await env.client.post(
            "/api/v3/rental/bookings",
            json=order(items={"1": 2, "2": 1}, draftVersion=1),
            headers={
                **user.h,
                "Origin": str(env.client.make_url("/").origin()),
                "Idempotency-Key": uuid4().hex,
            },
        )
        return res.status

    results = await asyncio.gather(*(attempt(a) for a in actors))
    assert sorted(results) == [200, 409]
    assert await env.scalar("SELECT count(*) FROM bookings") == 1
    assert (await actors[results.index(200)].get("/rental/draft"))["data"] is None
    assert (await actors[results.index(409)].get("/rental/draft"))["data"]["items"] == {"1": 2, "2": 1}
    check = await actors[0].cmd(
        "/planning", {"kind": "equipment", "start": at(MON, "14:15"), "end": at(MON, "15:15")}
    )
    assert next(m for m in check["models"] if m["id"] == 2)["available"] == 2


async def test_t03_t04_server_roles_and_idempotent_resubmit(env):
    m, other, admin, senior = await asyncio.gather(
        *(env.actor(a) for a in ["member", "head", "admin", "senior"])
    )
    k = uuid4().hex
    b = order(items={"1": 2})
    r = await reserve(m, b, key=k)
    assert await reserve(m, b, key=k) == r
    info = (await see(m, r))["modelInfo"]
    assert set(info) == {"1"}
    assert info["1"]["photo"].startswith("/art/equipment-") and info["1"]["category"]
    assert set(info["1"]) == {"photo", "category"}
    await reserve(m, b, 409)
    await see(other, r, 404)
    await change(other, r, "edit", 404, note="Чужие данные")
    await change(m, r, "approve", 403)
    r = await change(admin, r, "approve_take")
    assert (await see(m, r))["status"] == "approved"
    assert "staff" not in await see(m, r)
    for prop in ({"title": "Второе событие"}, {"org": "СО"}, {"responsible": True}):
        await change(m, r, "edit", 422, **prop)
    smaller = await change(m, r, "edit", items={"1": 1})
    await change(admin, r, "release", 409)
    assert (await see(admin, smaller))["approved"]
    more = await change(m, smaller, "edit", items={"1": 1, "2": 1})
    d = await see(admin, more)
    assert not d["approved"] and d["staff"]["curator"] == admin.uid and d["status"] == "pending"
    await senior.manage(admin, {"action": "rights", "staff": "none", "head": False, "mediaTech": False})
    await see(admin, more, 404)
    await change(admin, more, "approve", 403)


async def test_t14_independent_linked_reservations_and_locked_fields(env):
    m = await env.actor("member")
    room = await reserve(m, order("626"))
    await reserve(m, order(linked=room["number"], org="ССК"), 422)
    gear = await reserve(m, order(linked=room["number"]))
    assert (await see(m, gear))["links"][0]["number"] == room["number"]
    await change(m, gear, "cancel")
    admin, senior = await asyncio.gather(env.actor("admin"), env.actor("senior"))
    assert not (await see(m, room))["closed"]
    assert (await see(m, gear))["links"][0]["canCancel"] is True
    assert (await see(m, room))["links"][0]["canCancel"] is False
    assert (await see(admin, gear))["links"][0]["canCancel"] is False
    assert (await see(senior, gear))["links"][0]["canCancel"] is True
    await reserve(m, order("626"), 409)
    await change(m, room, "cancel")
    assert (await see(m, gear))["links"][0]["canCancel"] is False
    await reserve(m, order("626"))


@pytest.mark.parametrize(
    ("room", "start", "end", "status"),
    [
        ("626", "13:59", "14:59", 422),
        ("626", "14:00", "14:29", 422),
        ("626", "15:17", "15:47", 200),
        ("628", "09:00", "19:00", 200),
        ("628", "21:01", "21:31", 422),
    ],
)
async def test_room_intervals(env, room, start, end, status):
    await reserve(await env.actor("member"), order(room, start, end), status)


async def test_studio_day_only_reserves_on_submission_and_private_blocks(env):
    m, h, senior = await asyncio.gather(env.actor("member"), env.actor("head"), env.actor("senior"))
    for _ in range(2):
        model = await m.cmd(
            "/planning", {"kind": "626", "day": TUE, "start": at(TUE, "09:00"), "end": at(TUE, "19:00")}
        )
        assert model["error"] == "" and not model["rooms"]["626"]["busy"]
    await reserve(m, order("626", "09:00", "15:00", TUE))
    await reserve(h, order("626", "15:14", "17:00", TUE), 409)
    await reserve(h, order("626", "15:15", "17:00", TUE))
    await reserve(h, order("628", "14:00", "16:00", TUE))
    await senior.cmd(
        "/rental/blocks",
        {
            "room": "628",
            "start": at(TUE, "16:15"),
            "end": at(TUE, "18:00"),
            "reason": "Только для команды",
        },
    )
    await reserve(m, order("628", "17:00", "18:00", TUE), 409)
    d = await m.get("/rental/day/" + TUE)
    assert "Только для команды" not in json.dumps(d, ensure_ascii=False)
    assert "number" not in d["628"]["busy"][0] and d["626"]["busy"][0]["mine"]
    assert "Только для команды" in json.dumps(await senior.get("/rental/config"), ensure_ascii=False)


async def test_studio_deadlines_and_reapproval(env):
    m, admin, s = await asyncio.gather(env.actor("member"), env.actor("admin"), env.actor("senior"))
    await reserve(m, order("628", needs=["Помощь Media Tech"]), 422)
    r = await reserve(m, order("626"))
    await change(admin, r, "approve", 403)
    r = await change(s, r, "approve_take")
    r = await change(m, r, "edit", needs=["Белый фон"])
    assert (await see(m, r))["status"] == "pending"
    r = await change(s, r, "approve")
    r = await change(m, r, "edit", needs=[])
    assert (await see(m, r))["status"] == "approved"
    r = await change(s, r, "correct", reason="Уточни свет")
    env.now += 8 * 3600 - 1
    r = await change(m, r, "edit", note="Свой свет")
    env.now += 2
    await env.tick()
    assert (await see(m, r))["status"] == "pending"
    r = await change(s, r, "correct", reason="Проверь время")
    env.now += 8 * 3600
    await env.tick()
    m = await env.actor("member")
    assert (await see(m, r))["status"] == "expired"
    await change(m, r, "edit", 409, note="Новые данные")
    await reserve(m, order("626"))


async def test_schedule_exact_window_and_custom_sundays(env):
    m = await env.actor("member")
    s = await env.actor("senior")
    sat = "2027-09-04"
    sun = "2027-09-05"
    await reserve(m, order("628", "18:31", "19:01", sat), 422)
    await reserve(m, order("628", "18:30", "19:00", sat))
    await reserve(m, order(day=sun), 422)
    await reserve(m, {**order(day=sat), "end": at(MON, "14:00")})
    cfg = await s.get("/rental/config")
    cfg["data"]["equipment"]["exceptions"][sun] = {"issue": "12:00–15:00"}
    await s.cmd("/rental/config", {"version": cfg["version"], "data": cfg["data"]}, method="PUT")
    await reserve(m, order(day=sun, draftVersion=1), 422)
    await reserve(m, {**order(day=sun, draftVersion=1), "end": at(MON, "14:00")})
    env.now = DAY + 12 * 3600
    m = await env.actor("member")
    await reserve(m, order(day="2027-09-13", start="12:01", draftVersion=2), 422)
    await reserve(
        m,
        {**order(day="2027-09-13", start="12:00", draftVersion=2), "end": at("2027-09-20", "12:01")},
        422,
    )
    await reserve(
        m, {**order(day="2027-09-13", start="12:00", draftVersion=2), "end": at("2027-09-20", "12:00")}
    )


async def test_offers_transfer_and_contact(env):
    m, s, a, h = await asyncio.gather(*(env.actor(a) for a in ("member", "senior", "admin", "head")))
    r = await reserve(m, order(items={"1": 2}))
    r = await change(a, r, "approve_take")
    r = await change(
        a,
        r,
        "propose",
        reason="Сменим время",
        options=[{"start": at(TUE, "10:00"), "end": at(TUE, "14:00")}],
    )
    other = await reserve(h, order(day=TUE, start="10:00", end="12:00", items={"1": 2}))
    await change(m, r, "accept_offer", 409, index=0)
    assert (await see(m, r))["status"] == "approved"
    await change(h, other, "cancel")
    r = await change(m, r, "accept_offer", index=0)
    assert not (await see(m, r))["reconfirm"]
    r = await change(a, r, "approve")
    r = await change(a, r, "transfer", slot="receiver", target=s.uid)
    assert (await see(a, r))["staff"]["receiver"] == a.uid
    inv = (await see(s, r))["staff"]["invitations"][0]
    r = await change(s, r, "answer_transfer", invite=inv["id"], accept=True)
    view = await see(a, r)
    assert view["staff"]["receiver"] == s.uid and view["staff"]["opener"] == a.uid
    r = await change(m, r, "edit", start=at(TUE, "11:00"), end=at(TUE, "15:00"))
    assert set((await see(m, r))["reconfirm"]) == {"opener", "receiver"}


async def test_cart_delete_replay_cannot_clear_a_newer_shoot_or_restore_a_deleted_cart(env):
    first, second = await env.actor("member"), await env.actor("member")
    path = "/rental/draft"
    cart = {"version": 0, "data": {"items": {"1": 1}}}
    saved = await first.cmd(path, cart, method="PUT")
    key = uuid4().hex
    deletion = {"version": saved["version"], "data": None}
    receipt = await second.cmd(path, deletion, key=key, method="PUT")
    assert receipt["version"] == saved["version"] + 1
    await first.cmd(path, {**cart, "version": saved["version"]}, 409, method="PUT")
    assert (await first.get(path))["data"] is None
    newer = {"version": receipt["version"], "data": {"items": {"2": 1}, "title": "Интервью"}}
    created = await first.cmd(path, newer, method="PUT")
    assert await first.cmd(path, deletion, key=key, method="PUT") == receipt
    await second.cmd(path, deletion, 409, method="PUT")
    snapshot = await second.get(path)
    assert snapshot["version"] == created["version"] and snapshot["data"] == newer["data"]
    assert (await first.get("/rental"))["draft"] == snapshot


async def test_levels_draft_tombstone_kit_owner_and_emoji_limit(env):
    m, a, h = await asyncio.gather(*(env.actor(x) for x in ("member", "admin", "head")))
    # Both staff roles now have access to special equipment without a second switch.
    await reserve(a, order(day=TUE, items={"15": 1}))
    await reserve(m, order(items={"15": 1}, responsible=True), 403)
    await reserve(h, order(items={"15": 1}))
    await reserve(m, order(note="🎥" * 201), 422)
    data = order(note="🎥" * 200)
    data.pop("kind")
    await m.cmd("/rental/draft", {"version": 0, "data": data}, method="PUT")
    await m.cmd("/rental/draft", {"version": 0, "data": data}, 409, method="PUT")
    k = await m.cmd("/rental/kits", {"name": "Мой набор", "items": data["items"]})
    await a.cmd("/rental/kits", {"id": k["number"], "version": 1, "remove": True}, 404)
    assert not any(v["name"] == "Мой набор" for v in (await a.get("/rental/kits"))["items"])
    env.now += 10 * 86400
    m = await env.actor("member")
    d = await m.get("/rental/draft")
    assert d["data"] is None and d["version"] == 2
    await m.cmd("/rental/draft", {"version": 1, "data": data}, 409, method="PUT")
    await env.tick()
    assert await m.get("/rental/draft") == d


async def test_full_account_restriction_still_has_return_only(env):
    m, s = await asyncio.gather(env.actor("member"), env.actor("senior"))
    r = await reserve(m)
    await env.app[STORE].call(
        lambda c: (
            c.sql(
                "UPDATE bookings SET status='issued',issue_at=? WHERE id=?", c.now, r["number"]
            ).rowcount
        )
    )
    await s.manage(m, {"action": "restrict", "scopes": ["account"], "until": None})
    assert (await m.get("/rental/returns"))["items"][0]["number"] == r["number"]
    await m.get("/rental/kits", 403)
    await see(m, r, 403)
    await reserve(m, order(draftVersion=1), 403)


async def test_studio_week_is_fixed_to_moscow_and_never_contains_identifying_details(env):
    owner, other, senior = await env.actor("member"), await env.actor("head"), await env.actor("senior")
    original = await reserve(owner, order("626", "09:00", "15:00", TUE))
    await senior.cmd(
        "/rental/blocks",
        {
            "room": "628",
            "start": at(TUE, "16:15"),
            "end": at(TUE, "18:00"),
            "reason": "Только для команды",
        },
    )
    for actor in [owner, other, senior]:
        daily = await actor.cmd("/planning", {"kind": "626", "day": TUE})
        assert "week" not in daily
        full = await actor.cmd("/planning", {"kind": "626", "day": TUE, "week": True})
        assert full["rooms"] == daily["rooms"]
        week = full["week"]
        assert list(week) == [f"2027-09-{i:02}" for i in range(6, 13)]
        assert all(set(rooms) == {"626", "628"} for rooms in week.values())
        assert week[TUE]["626"]["busy"][0]["mine"] is (actor == owner)
        assert week[TUE]["628"]["busy"][0]["blocked"]
        for room in ("626", "628"):
            for key in ("free", "hours"):
                assert week[TUE][room][key] == daily["rooms"][room][key]
            assert set(week[TUE][room]["busy"][0]) == {"start", "end", "gap", "mine", "blocked"}
    again = await other.cmd("/planning", {"kind": "628", "day": "2027-09-12", "week": True})
    assert again["week"][TUE]["626"]["busy"] and len(again["week"]) == 7
    edit = await owner.cmd(
        "/planning", {"kind": "626", "day": MON, "week": True, "exclude": original["number"]}
    )
    assert not edit["week"][TUE]["626"]["busy"]
    await other.cmd("/planning", {"kind": "equipment", "week": True}, 422)
    await other.cmd("/planning", {"kind": "626", "week": "all"}, 422)
    assert await env.scalar("SELECT count(*) FROM bookings") == 1
