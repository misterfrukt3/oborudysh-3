"""Apply a withdrawal or restriction in the same transaction as the selected follow-up actions."""

import asyncio
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_rental import change, order, reserve, see
from test_work import issue
from test_work import w as w

from app import talk
from app.http import STORE


def rights(role="none", **overrides):
    return {"action": "rights", "staff": role, "mediaTech": False, "head": False, **overrides}


async def view(s, u):
    return (await s.get(f"/people/{u.uid}"))["impact"]


def plan(impact, **targets):
    return {"version": impact["version"], "targets": targets}


async def test_split_visits_transfer_appeal_and_disable_old_access(env):
    s, a, t, m = await asyncio.gather(*(env.actor(k) for k in ("senior", "admin", "tech", "member")))
    b = await change(a, await reserve(m), "approve_take")
    await change(a, b, "transfer", slot="receiver", target=t.uid)
    n = (await m.cmd("/talk/ask", {"topic": "other", "text": "Нужна помощь", "confirm": True}))[
        "number"
    ]
    await a.cmd(f"/talk/{n}", {"action": "work", "version": 1})
    impact = await view(s, a)
    assert {j["key"] for j in impact["jobs"]} == {"opener:1", "receiver:1", f"talk:{n}"}
    assert "impact" not in await t.get(f"/people/{a.uid}")
    await s.manage(
        a, rights(plan=plan(impact, **{"opener:1": s.uid, "receiver:1": t.uid, f"talk:{n}": t.uid}))
    )
    saved = (await see(s, b))["staff"]
    assert (saved["opener"], saved["receiver"], saved["curator"]) == (s.uid, t.uid, None)
    assert not saved["invitations"]
    assert await env.scalar(f"SELECT assigned FROM talk_threads WHERE id={n}") == t.uid
    await a.get(f"/talk/{n}", 404)
    await see(a, b, 404)
    await a.cmd(
        "/rental/booking/1", {"action": "assign", "target": a.uid, "version": b["version"]}, 403
    )
    assert not (await a.get())["rights"]["admin"]


async def test_regrant_supersedes_manual_channel_job_and_second_withdrawal_gets_fresh_notice(env):
    s, a = await env.actor("senior"), await env.actor("admin")
    await s.manage(a, rights())
    first = (await view(s, a))["check"]
    assert first
    await s.manage(a, rights("admin"))
    assert not (await view(s, a))["check"]
    await s.manage(a, rights())
    second = (await view(s, a))["check"]
    assert second > first
    payload = {"version": (await s.get(f"/people/{a.uid}"))["version"], "action": "channel_check"}
    await s.cmd(f"/people/{a.uid}/actions", {**payload, "check": first}, 409)
    assert (
        await env.scalar(
            f"SELECT count(*) FROM outbox WHERE event_key='channel-check:{second}' AND recipient={s.uid}"
        )
        == 1
    )
    await s.cmd(f"/people/{a.uid}/actions", {**payload, "check": second})
    assert not (await view(s, a))["check"]


async def test_senior_downgrade_protects_complaint_and_retains_regular_assignments(env):
    s, p, a, t, m = await asyncio.gather(
        *(env.actor(k) for k in ("senior", "second", "admin", "tech", "member"))
    )
    b = await change(p, await reserve(m), "approve_take")
    n = (
        await m.cmd(
            "/talk/ask",
            {
                "topic": "complaint",
                "text": "Проверить действия",
                "subject": a.uid,
                "confirm": True,
                "anonymous": True,
            },
        )
    )["number"]
    await p.cmd(f"/talk/{n}", {"action": "work", "version": 1})
    imp = await view(s, p)
    assert not any(j["except"] for j in imp["jobs"])
    assert "Проверить действия" not in str(imp)
    await s.manage(p, rights("admin", plan=plan(imp, **{f"talk:{n}": t.uid})), 409)
    assert (await p.get())["rights"]["senior"]
    await s.manage(p, rights("admin", plan=plan(imp, **{f"talk:{n}": s.uid})))
    assert not (await p.get())["rights"]["senior"]
    await p.get(f"/talk/{n}", 404)
    assert (await see(p, b))["staff"]["curator"] == p.uid
    # An anonymous transfer invites the selected senior without identifying the author.
    opened = await s.get(f"/talk/{n}")
    assert opened["handler"] is None and opened["status"] == "waiting"
    await env.app[STORE].call(talk.tick)
    inbox = (await s.get("/talk/bot"))["items"]
    invites = [i for i in inbox if i.get("number") == n and "подключиться" in i["title"]]
    assert len(invites) == 1 and invites[0]["route"] == f"talk/{n}"
    await s.cmd(f"/talk/{n}", {"action": "work", "version": opened["version"]})
    assert await env.scalar(f"SELECT assigned FROM talk_threads WHERE id={n}") == s.uid
    assert invites[0] not in (await s.get("/talk/bot"))["items"]


@pytest.mark.parametrize(("anonymous", "role"), [(True, "admin"), (False, "none")])
async def test_promoted_subject_cannot_receive_complaint_during_handoff(env, anonymous, role):
    actor, reviewer, subject, author = await asyncio.gather(
        *(env.actor(k) for k in ("senior", "second", "admin", "member"))
    )
    n = (
        await author.cmd(
            "/talk/ask",
            {
                "topic": "complaint",
                "text": "Проверка передачи жалобы",
                "subject": subject.uid,
                "anonymous": anonymous,
                "confirm": True,
            },
        )
    )["number"]
    path = f"/talk/{n}"
    key = f"talk:{n}"
    await reviewer.cmd(path, {"action": "work", "version": 1})
    before = await view(actor, reviewer)
    await actor.manage(subject, rights("senior"))
    await actor.manage(author, rights("senior"))
    current = await view(actor, reviewer)
    assert {author.uid, subject.uid} <= {u["id"] for u in current["team"] if u["senior"]}
    excluded = current["jobs"][0]["except"]
    assert set(excluded) == ({subject.uid} if anonymous else {author.uid, subject.uid})
    assert "Проверка передачи жалобы" not in str(current)
    assert before["version"] != current["version"]
    for impact in (before, current):
        await actor.manage(reviewer, rights(role, plan=plan(impact, **{key: subject.uid})), 409)
    assert (await reviewer.get())["rights"]["senior"]
    active = await reviewer.get(path)
    assert active["handler"]["id"] == reviewer.uid and active["status"] == "working"
    await subject.get(path, 404)
    if not anonymous:
        await actor.manage(reviewer, rights(role, plan=plan(current, **{key: author.uid})), 409)
    await env.app[STORE].call(talk.tick)
    original_inbox = (await author.get("/talk/bot"))["items"]
    assert len(original_inbox) == 1 and original_inbox[0]["number"] == n
    selected = author.uid if anonymous else actor.uid
    await actor.manage(reviewer, rights(role, plan=plan(current, **{key: selected})))
    await reviewer.get(path, 404)
    await subject.get(path, 404)
    saved = await actor.get(path)
    assert saved["version"] == active["version"] + 1
    await env.app[STORE].call(talk.tick)
    assert not any(i.get("number") == n for i in (await subject.get("/talk/bot"))["items"])
    if anonymous:
        assert saved["handler"] is None and saved["status"] == "waiting"
        assert saved["author"] is None
        assert (await author.get("/talk/bot"))["items"] == original_inbox
        assert not await env.scalar(
            "SELECT count(*) FROM talk_delivery WHERE thread=? AND recipient=? AND audience='staff'",
            n,
            author.uid,
        )
        await actor.cmd(path, {"action": "work", "version": saved["version"]})
        assert (await actor.get(path))["handler"]["id"] == actor.uid
    else:
        assert saved["handler"]["id"] == actor.uid


async def test_version_conflict_rolls_back_but_urgent_release_is_available(env):
    s, a, m = await env.actor("senior"), await env.actor("admin"), await env.actor("member")
    b = await change(a, await reserve(m), "approve_take")
    imp = await view(s, a)
    await change(m, b, "edit", note="Перемена")
    await s.manage(a, rights(plan=plan(imp, **{"opener:1": s.uid})), 409)
    assert (await a.get())["rights"]["admin"]
    await s.manage(a, rights(plan={"version": imp["version"], "urgent": True}))
    state = (await see(s, b))["staff"]
    assert not state["opener"] and not state["receiver"] and not state["curator"]


async def test_issued_gear_retains_actual_employee_and_releases_future_return(w):
    await issue(w)
    imp = await view(w.senior, w.admin)
    assert [j["key"] for j in imp["jobs"]] == ["receiver:1"]
    await w.senior.manage(w.admin, rights(plan={"urgent": True}))
    b = await w.senior.get("/rental/booking/1")
    assert b["staff"]["receiver"] is None
    assert await w.scalar("SELECT count(*) FROM holdings WHERE issuer=" + str(w.admin.uid)) == 2
    assert len((await view(w.senior, w.user))["own"][0]["held"]) == 2
    await w.admin.get("/work/1", 404)


async def test_account_restriction_can_only_cancel_explicit_future_bookings(env):
    s, m, other = await env.actor("senior"), await env.actor("member"), await env.actor("head")
    b = await change(s, await reserve(m), "approve_take")
    keep = await reserve(m, order("626"))
    drop = await reserve(m, order("628"))
    foreign = await reserve(other, order(day="2027-09-07"))
    imp = await view(s, m)
    assert {r["number"] for r in imp["own"]} == {b["number"], keep["number"], drop["number"]}
    assert {(r["kind"], r["displayNo"]) for r in imp["own"]} == {
        ("equipment", 1),
        ("626", 1),
        ("628", 1),
    }
    payload = {"action": "restrict", "scopes": ["account"], "until": None, "plan": plan(imp)}
    await s.manage(m, {**payload, "cancel": [b["number"], foreign["number"]]}, 409)
    assert (await m.get())["rights"]["member"]
    assert not (await see(s, b))["closed"]
    data = {
        **payload,
        "cancel": [drop["number"]],
        "version": (await m.get())["me"]["version"],
        "reason": "Основание",
    }
    key = uuid4().hex
    assert await s.cmd(f"/people/{m.uid}/actions", data, key=key) == await s.cmd(
        f"/people/{m.uid}/actions", data, key=key
    )
    assert (await see(s, drop))["status"] == "cancelled"
    assert (await see(s, keep))["status"] == "pending"
    assert (await see(s, b))["status"] == "approved"
    assert (await see(s, foreign))["status"] == "pending"
    assert not (await m.get())["rights"]["active"]


@pytest.mark.parametrize("bad_cancel", [[True], ["1"], [1, 1], None])
async def test_reject_invalid_cancel_selection(env, bad_cancel):
    s, m = await env.actor("senior"), await env.actor("member")
    await s.manage(m, {"action": "restrict", "scopes": ["all"], "cancel": bad_cancel}, 422)
