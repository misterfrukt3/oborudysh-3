"""Перенос и передача отдельных визитов. Временный HTTP-стенд с учебными аккаунтами."""

import asyncio
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import DAY, MON, TUE, at, change, order, reserve, see
from test_work import run, unit

from app.common import timestamp
from app.http import STORE


async def propose(staff, row, kind="equipment", start="11:15", end="13:15"):
    return await change(
        staff,
        row,
        "propose",
        reason="Обсудим удобное время",
        options=[{"kind": kind, "start": at(TUE, start), "end": at(TUE, end)}],
    )


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_keep_time_is_separate_from_approval_and_needs_current_authority(env, kind):
    author, admin, other, senior = [
        await env.actor(alias) for alias in ("member", "admin", "tech", "senior")
    ]
    staff = admin if kind == "equipment" else senior
    r = await propose(staff, await reserve(author, order(kind)), kind)
    assert (await see(staff, r))["staff"]["canKeepTime"]
    assert not (await see(other, r))["staff"]["canKeepTime"]
    await change(author, r, "keep_time", 403)
    await change(other, r, "keep_time", 403)
    await change(staff, r, "keep_time", 422, start=at(TUE, "10:00"))
    await change(staff, r, "approve", 409)
    await change(staff, r, "approve_take", 409)
    updated = await change(author, r, "edit", note="Оставим прежние часы")
    await change(staff, r, "keep_time", 409)
    before = await see(author, updated)
    assert before["offer"] and "staff" not in before
    path = f"/rental/booking/{r['number']}"
    command = {"action": "keep_time", "version": updated["version"]}
    key = uuid4().hex
    kept = await staff.cmd(path, command, key=key)
    assert await staff.cmd(path, command, key=key) == kept
    after = await see(author, kept)
    assert not after["offer"] and not after["approved"] and after["status"] == "pending"
    assert not after["action"]
    for field in ("number", "start", "end", "items", "note", "kind", "org", "opener", "receiver"):
        assert after[field] == before[field]
    assert (
        await env.scalar(
            "SELECT count(*) FROM outbox WHERE recipient=? AND route=? AND message LIKE '%Оставили исходное время%'",
            author.uid,
            f"booking/{r['number']}",
        )
        == 1
    )
    await change(staff, kept, "keep_time", 409)
    await change(author, kept, "accept_offer", 409, index=0)
    approved = await change(staff, kept, "approve")
    assert (await see(author, approved))["status"] == "approved"


async def test_keeping_approved_equipment_rechecks_schedule_and_notifies_each_staff_once(env):
    env.now = DAY + 13 * 3600
    member, admin, tech, senior = [
        await env.actor(alias) for alias in ("member", "admin", "tech", "senior")
    ]
    r = await reserve(member, order(items={"3": 1}))
    r = await change(admin, r, "approve_take")
    r = await change(senior, r, "assign", slot="receiver", target=tech.uid)
    r = await propose(senior, r)
    original = await see(admin, r)
    path = f"/work/{r['number']}"
    env.now += 3600
    assert "issue" not in (await admin.get(path))["actions"]
    await run(admin, path, "issue", 409, units=[unit(6)])
    cfg = await senior.get("/rental/config")
    cfg["data"]["equipment"]["exceptions"][MON] = {"receive": ""}
    cfg.update(
        await senior.cmd(
            "/rental/config", {"data": cfg["data"], "version": cfg["version"]}, method="PUT"
        )
    )
    await change(admin, r, "keep_time", 422)
    assert (await see(member, r))["offer"]
    del cfg["data"]["equipment"]["exceptions"][MON]
    await senior.cmd("/rental/config", {"data": cfg["data"], "version": cfg["version"]}, method="PUT")
    kept = await change(admin, r, "keep_time")
    after = await see(admin, kept)
    assert after["approved"] == original["approved"] and after["status"] == "approved"
    assert after["staff"]["opener"] == admin.uid and after["staff"]["receiver"] == tech.uid
    assert after["staff"]["history"][0]["event"] == "Оставили исходное время"
    notices = await env.app[STORE].call(
        lambda c: c.all("SELECT * FROM outbox WHERE message LIKE '%Оставили исходное время%'")
    )
    assert len(notices) == 3
    assert {m["recipient"]: m["staff_only"] for m in notices} == {
        member.uid: 0,
        tech.uid: 2,
        senior.uid: 2,
    }
    assert all("14:00 мск" in m["message"] and "16:00 мск" in m["message"] for m in notices)
    await run(admin, path, "issue", units=[unit(6)])
    issued = await see(admin, kept)
    await change(admin, issued, "keep_time", 409)
    assert not issued["staff"]["canCancel"]
    await change(senior, issued, "cancel_staff", 409, reason="Сотрудник занят", teamUnavailable=True)
    transferred = await change(tech, issued, "transfer", slot="both", target=admin.uid)
    assert (await see(admin, transferred))["staff"]["invitations"][0]["slot"] == "receiver"
    assert "взять приём техники" in await env.scalar(
        "SELECT message FROM outbox WHERE event_key LIKE 'transfer:%' AND recipient=?", admin.uid
    )


async def test_keep_time_does_not_confirm_staff_or_restore_previous_decision(env):
    env.now = DAY + 13 * 3600
    author, admin, senior = [await env.actor(alias) for alias in ("member", "admin", "senior")]
    r = await change(admin, await reserve(author, order(items={"3": 1})), "approve_take")
    r = await change(author, r, "edit", start=at(MON, "14:30"), end=at(MON, "16:00"))
    r = await propose(admin, r)
    r = await change(senior, r, "keep_time")
    d = await see(author, r)
    assert set(d["reconfirm"]) == {"opener", "receiver"} and not d["approved"]
    r = await change(senior, r, "approve")
    await run(senior, f"/work/{r['number']}", "issue", 409, units=[unit(6)])
    r = await propose(admin, r)
    r = await change(senior, r, "assign", target=senior.uid)
    assert not (await see(admin, r))["staff"]["canKeepTime"]
    await change(admin, r, "keep_time", 403)
    await change(senior, r, "keep_time")


async def test_keep_time_missing_room_and_arrival_at_opening(env):
    env.now = DAY + 13 * 3600
    author, senior = await env.actor("member"), await env.actor("senior")
    r = await change(senior, await reserve(author, order("626")), "approve_take")
    r = await propose(senior, r, "628")
    block = await senior.cmd(
        "/rental/blocks",
        {"room": "626", "start": at(MON, "14:00"), "end": at(MON, "15:00"), "reason": "Ремонт"},
    )
    assert (await change(senior, r, "keep_time", 409))["code"] == "OCCUPIED"
    assert (await see(author, r))["offer"]
    await senior.cmd("/rental/blocks", {"remove": block["number"]})
    env.now += 3600
    path = f"/work/{r['number']}"
    await run(senior, path, "open", 409)
    assert (await see(senior, r))["staff"]["canKeepTime"]
    r = await change(senior, r, "keep_time")
    await run(senior, path, "open")
    assert (await see(author, r))["issued"]


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_taken_offer_gives_rechecked_windows_including_preparation_and_preserves_links(env, kind):
    author, other, senior = [await env.actor(alias) for alias in ("member", "head", "senior")]
    original = await reserve(author, order("626", "09:00", "11:00", TUE, needs=["Белый фон"]))
    gear = await reserve(author, order(day=TUE, linked=original["number"]))
    equipment = await see(author, gear)
    r = await change(senior, original, "approve_take")
    r = await propose(senior, r, kind)
    before = await see(author, r)
    occupied = await reserve(other, order(kind, "11:15", "13:15", TUE))
    for _ in range(2):
        error = await change(author, r, "accept_offer", 409, index=0)
        assert error["code"] == "OCCUPIED"
        assert await see(author, r) == before
        query = {**before["offer"]["options"][0], "exclude": r["number"], "needs": before["needs"]}
        plan = await author.cmd("/planning", query)
        assert plan["code"] == "OCCUPIED" and plan["suggestions"]
        assert all(x["start"] != before["start"] or kind != before["kind"] for x in plan["suggestions"])
        for item in plan["suggestions"]:
            assert timestamp(item["end"]) - timestamp(item["start"]) == 7200
            assert not (await author.cmd("/planning", {**query, **item}))["error"]
        assert "number" not in next(b for b in plan["rooms"][kind]["busy"] if not b["mine"])
    choice = next(
        x for x in plan["suggestions"] if timestamp(x["start"]) == timestamp(at(TUE, "13:30"))
    )
    await reserve(other, order("626", "09:00", "11:00", TUE), 409)
    assert not (await see(other, occupied))["closed"]
    updated = await change(author, r, "edit", kind=kind, **choice)
    after = await see(author, updated)
    assert after["status"] == "pending" and after["start"] == choice["start"] and not after["offer"]
    assert set(after["reconfirm"]) == {"opener", "receiver"} and after["needs"] == ["Белый фон"]
    equipment_after = await see(author, gear)
    for field in ("kind", "status", "version", "items", "start", "end"):
        assert equipment_after[field] == equipment[field]


async def test_occupied_last_eligible_day_still_offers_nearby_earlier_times(env):
    env.now = DAY + 13 * 3600
    author, senior = await env.actor("member"), await env.actor("senior")
    r = await reserve(author, order("626", "14:00", "16:00", MON))
    last = "2027-09-20"
    option = {"kind": "628", "start": at(last, "11:00"), "end": at(last, "13:00")}
    r = await change(senior, r, "propose", reason="Проверим другой зал", options=[option])
    await senior.cmd(
        "/rental/blocks",
        {"room": "628", "start": at(last, "09:00"), "end": at(last, "21:30"), "reason": "Зал закрыт"},
    )
    await change(author, r, "accept_offer", 409, index=0)
    query = {**option, "exclude": r["number"]}
    plan = await author.cmd("/planning", query)
    assert plan["suggestions"] and all(
        env.now <= timestamp(x["start"]) < timestamp(option["start"]) for x in plan["suggestions"]
    )
    for period in plan["suggestions"]:
        assert not (await author.cmd("/planning", {**query, **period}))["error"]
    assert (await see(author, r))["offer"]


async def test_concurrent_accept_and_keep_commit_only_one_version(env):
    author, senior = await env.actor("member"), await env.actor("senior")
    r = await change(senior, await reserve(author, order("626")), "approve_take")
    r = await propose(senior, r, "628")

    async def attempt(actor, action, **kwargs):
        response = await env.client.post(
            f"/api/v3/rental/booking/{r['number']}",
            headers={
                **actor.h,
                "Origin": str(env.client.make_url("/").origin()),
                "Idempotency-Key": uuid4().hex,
            },
            json={"action": action, "version": r["version"], **kwargs},
        )
        return response.status

    results = await asyncio.gather(
        attempt(author, "accept_offer", index=0), attempt(senior, "keep_time")
    )
    assert sorted(results) == [200, 409]
    d = await see(author, r)
    assert d["version"] == r["version"] + 1 and not d["offer"]
    assert (d["kind"], d["status"]) == (
        ("628", "pending") if results[0] == 200 else ("626", "approved")
    )


@pytest.mark.parametrize(
    ("kind", "slot", "task"),
    [
        ("equipment", "opener", "выдачу техники"),
        ("equipment", "receiver", "приём техники"),
        ("equipment", "both", "выдачу и приём техники"),
        ("626", "opener", "открытие студии"),
        ("628", "receiver", "приём студии"),
        ("628", "both", "открытие и приём студии"),
    ],
)
async def test_transfer_invitation_identifies_the_exact_visit(env, kind, slot, task):
    author, admin, senior = [await env.actor(alias) for alias in ("member", "admin", "senior")]
    r = await change(senior, await reserve(author, order(kind)), "approve_take")
    r = await change(senior, r, "transfer", target=admin.uid, slot=slot)
    d = await see(admin, r)
    inv = d["staff"]["invitations"][0]
    message = await env.scalar(
        "SELECT message FROM outbox WHERE event_key=? AND recipient=? AND route=? AND staff_only=2",
        f"transfer:{inv['id']}",
        admin.uid,
        f"booking/{r['number']}",
    )
    assert task in message and f"№{d['displayNo']}" in message and d["title"] in message
    assert "14:00 мск" in message and "16:00 мск" in message
    assert inv["slot"] == slot and d["staff"]["opener"] == d["staff"]["receiver"] == senior.uid
    after = await see(admin, await change(admin, r, "answer_transfer", invite=inv["id"], accept=True))
    for visit in ("opener", "receiver"):
        assert after["staff"][visit] == (admin.uid if slot in ("both", visit) else senior.uid)


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_team_cancellation_is_staff_only_and_not_a_decline(env, kind):
    author, admin, senior = [await env.actor(alias) for alias in ("member", "admin", "senior")]
    r = await change(senior, await reserve(author, order(kind)), "approve_take")
    assert (await see(senior, r))["staff"]["canCancel"]
    assert not (await see(admin, r))["staff"]["canCancel"]
    reason = "На месте не будет сотрудников"
    await change(author, r, "cancel", 422, teamUnavailable=True)
    await change(senior, r, "decline", 422, teamUnavailable=True, reason=reason)
    await change(admin, r, "cancel_staff", 403, teamUnavailable=True, reason=reason)
    await change(author, r, "cancel_staff", 403, teamUnavailable=True, reason=reason)
    await change(senior, r, "cancel_staff", 422, teamUnavailable=1, reason=reason)
    await change(senior, r, "cancel_staff", 422, teamUnavailable=True)
    after = await change(senior, r, "cancel_staff", teamUnavailable=True, reason=reason)
    card = await see(author, after)
    assert card["reason"] == reason and card["status"] == "cancelled"
    assert "teamUnavailable" not in card and "staff" not in card
    event = (await see(senior, after))["staff"]["history"][0]
    assert event["event"] == "Бронь отменена" and event["detail"]["teamUnavailable"] is True
    assert event["detail"]["reason"] == reason
    other = await reserve(author, order(kind, **({"draftVersion": 1} if kind == "equipment" else {})))
    normal = await change(senior, other, "cancel_staff", reason="Заявка продублирована")
    assert "teamUnavailable" not in (await see(senior, normal))["staff"]["history"][0]["detail"]
