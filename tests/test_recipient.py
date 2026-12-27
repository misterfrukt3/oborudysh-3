"""Т22, 02.03. Решение, назначения и способ связи в независимых проекциях автора."""

from datetime import datetime

import pytest
from test_foundation import env as env
from test_rental import MON, at, change, order, reserve, see

from app.http import STORE
from app.schedule import fmt


async def views(author, booking):
    (home,) = (await author.get("/rental"))["items"]
    (mine,) = (await author.cmd("/planning", {"view": "mine"}))["items"]
    details = await see(author, booking)
    assert home == mine
    for key in ("number", "status", "label", "next", "due", "opener", "receiver", "reconfirm"):
        assert home[key] == details[key]
    assert "staff" not in home and "staff" not in details
    assert "username" not in str(home)
    return details


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_t22_independent_assignments_and_contact_updates(env, kind):
    author, receiver, senior = (
        await env.actor("member"),
        await env.actor("admin"),
        await env.actor("senior"),
    )
    booking = await reserve(author, order(kind))
    new = await views(author, booking)
    assert not new["approved"] and not new["opening"] and not new["receiving"]
    assert "срок ответа не установлен" in new["next"]
    approved = await change(senior, booking, "approve")
    take = await change(receiver, approved, "take", slot="receiver")
    partial = await views(author, take)
    assert partial["approved"] and not partial["opening"] and not partial["opener"]
    assert partial["receiving"]["name"] == partial["receiver"] and partial["receiving"]["username"]
    assert ("выдачу техники" if kind == "equipment" else "открытие студии") in partial["next"]
    both = await change(senior, take, "take", slot="opener")
    pair = await views(author, both)
    assert pair["opening"]["name"] == pair["opener"] != pair["receiver"]
    assert pair["receiving"] == partial["receiving"] and pair["approved"] == partial["approved"]
    moved = await change(author, both, "edit", start=at(MON, "14:35"), end=at(MON, "16:35"))
    after = await views(author, moved)
    assert not after["approved"] and after["status"] == "pending"
    assert after["label"] == "На повторном согласовании"
    assert set(after["reconfirm"]) == {"opener", "receiver"}
    fresh = await change(senior, moved, "approve")
    assert "подтверждения нового времени" in (await views(author, fresh))["next"]
    cleared = await change(receiver, fresh, "confirm", slot="receiver", accept=False)
    assert (await views(author, cleared))["receiving"] is None
    joined = await change(senior, cleared, "take", slot="receiver")
    updated = await views(author, joined)
    assert updated["receiving"] == updated["opening"] != partial["receiving"]
    assert updated["reconfirm"] == ["opener"]


async def test_t22_demotion_hides_old_contact_even_when_assignment_still_exists(env):
    author, receiver = await env.actor("member"), await env.actor("admin")
    approved = await change(receiver, await reserve(author), "approve_take")
    previous = await views(author, approved)
    assert previous["receiver"] and previous["opener"]
    await env.app[STORE].call(
        lambda c: c.sql("UPDATE grants SET staff='none' WHERE user_id=?", receiver.uid).rowcount
    )
    view = await views(author, approved)
    assert not any(view[k] for k in ("opener", "receiver", "opening", "receiving"))
    assert "назначения на выдачу" in view["next"]
    await see(await env.actor("manual"), approved, 404)


async def test_t22_correction_uses_real_deadline(env):
    author, senior = await env.actor("member"), await env.actor("senior")
    returned = await change(senior, await reserve(author), "correct", reason="Уточни свет")
    detail = await views(author, returned)
    due = int(datetime.fromisoformat(detail["due"]).timestamp())
    assert due == env.now + 8 * 3600 and fmt(due) in detail["next"]
    assert detail["reason"] == "Уточни свет" and not detail["approved"]
