"""Т22, 02.04, 09.13. Контакты для предстоящих визитов и история фактической передачи."""

import pytest
from test_foundation import env as env
from test_handoff import rights
from test_rental import DAY, change, order, reserve, see
from test_work import photo, run, unit

from app.common import iso, packed


async def archived(author, row):
    profile = (await author.cmd("/planning", {"view": "mine", "history": True}))["items"]
    brief = next(x for x in profile if x["number"] == row["number"])
    card = await see(author, row)
    assert brief["closed"] and not brief["reconfirm"] and "staff" not in card
    assert not card["opening"] and not card["receiving"]
    assert "username" not in packed([brief, card])
    for field in ("opener", "receiver", "status", "number", "version"):
        assert brief[field] == card[field]
    return card


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_t22_receiver_contact_tracks_change_and_withdrawal_without_private_presence(env, kind):
    env.now = DAY + 12 * 3600
    author, receiver, senior, other, stranger = [
        await env.actor(key) for key in ("member", "admin", "senior", "tech", "head")
    ]
    await receiver.cmd(
        "/tasks/desk",
        {
            "version": (await receiver.get("/tasks/desk"))["version"],
            "action": "presence",
            "visible": False,
            "free": False,
            "until": "13:25",
            "busy": [{"start": "12:01", "end": "13:16"}],
        },
    )
    row = await change(senior, await reserve(author, order(kind)), "approve")
    row = await change(receiver, row, "take", slot="receiver")
    card = await see(author, row)
    name = card["receiver"]
    contact = card["receiving"]
    assert name and contact == {"name": name, "username": (await receiver.get())["me"]["username"]}
    assert not card["opener"] and not card["opening"]
    home = (await author.get("/rental"))["items"][0]
    mine = (await author.get("/rental/mine"))["items"][0]
    assert home == mine and home["receiver"] == name and not home["opener"]
    assert "username" not in packed(home)
    for marker in ('"busy"', '"visible"', '"desk"', '"willing"', "13:16", "13:25"):
        assert marker not in packed([home, card])
    await see(stranger, row, 404)
    assert not (await stranger.get("/rental"))["items"]
    row = await change(senior, row, "assign", slot="receiver", target=other.uid)
    updated = await see(author, row)
    assert updated["receiving"] != contact and name not in packed(updated)
    assert updated["receiver"] == (await author.get("/rental"))["items"][0]["receiver"]
    await senior.manage(other, rights(plan={"urgent": True}))
    await see(other, row, 404)
    released = await see(author, row)
    assert not released["receiving"] and not released["receiver"]
    assert not (await author.get("/rental"))["items"][0]["receiver"]
    assert updated["receiving"]["username"] not in packed(released)
    cancelled = await change(author, released, "cancel")
    history = await archived(author, cancelled)
    assert not history["opener"] and not history["receiver"]


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_t22_history_names_actual_employees_after_demotion_never_planned_contacts(env, kind):
    env.now = DAY + 13 * 3600
    author, expected, actual, senior, stranger = [
        await env.actor(key) for key in ("member", "admin", "second", "senior", "head")
    ]
    gear = kind == "equipment"
    r = await reserve(author, order(kind, **({"items": {"3": 1}} if gear else {})))
    r = await change(senior, r, "approve")
    r = await change(expected, r, "take", slot="receiver")
    live = await see(author, r)
    assert live["receiver"] and not live["opener"]
    if gear:
        r = await change(senior, r, "take", slot="opener")
    path = f"/work/{r['number']}"
    env.now += 3600 + 300
    issued = iso(env.now)
    if gear:
        await run(senior, path, "issue", units=[unit(6)])
    else:
        await run(senior, path, "open")
    env.now += 2400
    received = iso(env.now)
    if gear:
        await run(actual, path, "receive", units=[6], photos=[await photo(actual, path)])
    else:
        await run(author, path, "submit", photos=[await photo(author, path, "submit")])
        await run(actual, path, "studio", outcome="accept")
    card = await archived(author, r)
    assert card["status"] == "closed" and card["issued"] == issued
    person = (await actual.get())["me"]["profile"]
    assert card["receiver"] == person["first"] + " " + person["last"]
    assert live["receiver"] not in packed(card)
    if gear:
        (movement,) = card["movements"]
        assert movement["issued"] == issued and movement["received"] == received
        assert (movement["issuer"], movement["receiver"]) == (card["opener"], card["receiver"])
    else:
        assert card["actualReceived"] == received
        assert (card["actualOpener"], card["actualReceiver"]) == (card["opener"], card["receiver"])
    await senior.manage(actual, rights(plan={"urgent": True}))
    assert await archived(author, r) == card
    await see(actual, r, 404)
    await see(stranger, r, 404)
    assert not (await stranger.cmd("/planning", {"view": "mine", "history": True}))["items"]


async def test_partial_returns_show_every_actual_employee_once(env):
    env.now = DAY + 13 * 3600
    author, admin, senior = [await env.actor(key) for key in ("member", "admin", "senior")]
    r = await reserve(author, order(items={"3": 3}))
    r = await change(admin, r, "approve_take")
    path = f"/work/{r['number']}"
    env.now += 3600
    await run(admin, path, "issue", units=[unit(6), unit(7), unit(8)])
    env.now += 1800
    await run(admin, path, "receive", units=[6, 7], photos=[await photo(admin, path)])
    assert (await see(author, r))["status"] == "issued"
    env.now += 300
    await run(senior, path, "receive", units=[8], photos=[await photo(senior, path)])
    result = await archived(author, r)
    employees = [m["receiver"] for m in result["movements"]]
    assert len(set(employees)) == 2
    assert result["receiver"] == ", ".join(dict.fromkeys(employees))
    assert result["opener"] == employees[0]
