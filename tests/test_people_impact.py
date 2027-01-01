"""09.04. A personal level change is a compare-and-apply, not a bulk edit of bookings."""

import json

import pytest
from test_foundation import env as env
from test_tasks import book, hold

from app.http import STORE


async def manually_verified(env):
    senior, user = await env.actor("senior"), await env.actor("member")
    card = await senior.get(f"/people/{user.uid}")
    await senior.manage(user, {"action": "manual", "token": card["sync"]["manualToken"]})
    return senior, user


async def preview(senior, user, level="Стажёр"):
    result = await senior.manage(user, {"action": "level_preview", "level": level})
    return result["preview"]


def apply(plan):
    return {"action": "level", "level": plan["after"], "token": plan["token"]}


def scenario(c):
    # Three unissued applications. The responsible participant keeps access on just that booking.
    items = {"4": 1, "1": 2}
    one = book(c, items=items)
    two = book(c, status="pending", items=items)
    extra = book(c, items=items)
    c.sql("UPDATE bookings SET responsible=1 WHERE id=?", extra)
    book(c, kind="626")
    closed = book(c, status="cancelled", items=items)
    c.sql("UPDATE bookings SET closed_at=? WHERE id=?", c.now, closed)
    current = book(c, status="issued", items={"1": 1})
    unit = c.one("SELECT id FROM units WHERE model_id=1 AND number=1")[0]
    hold(c, current, unit)
    c.sql("UPDATE stock_categories SET level='Активист' WHERE id=2")
    return one, two, current


def commitments(c):
    return [
        [tuple(row) for row in c.all(f"SELECT * FROM {table} ORDER BY id")]
        for table in ("bookings", "holdings", "booking_events")
    ]


async def test_levels_cover_current_catalog_affected_bookings_actual_units_and_audit(env):
    senior, user = await manually_verified(env)
    db = env.app[STORE]
    one, two, issued = await db.call(scenario)
    original = await db.call(commitments)
    before = await user.get()
    plan = await preview(senior, user)
    assert (await user.get())["me"] == before["me"]
    assert plan["before"] == "Активист" and plan["after"] == "Стажёр" and not plan["gained"]
    assert {2, 4} <= {p["id"] for p in plan["lost"]}
    affected = plan["bookings"]
    assert [r["status"] for r in affected] == ["approved", "pending"]
    assert [r["number"] for r in affected] == [one, two]
    for row in affected:
        assert [(p["id"], p["count"]) for p in row["lost"]] == [(4, 1)]
    assert len(plan["held"]) == 1
    held = plan["held"][0]
    reference = await env.scalar("SELECT ref_no FROM bookings WHERE id=?", issued)
    assert reference != issued
    assert held["unit"] == 1 and held["number"] == reference and held["end"] and not held["returned"]
    await senior.manage(user, apply(plan))
    assert (await user.get())["me"]["profile"]["level"] == "Стажёр"
    assert await db.call(commitments) == original
    assert (await user.get("/rental/returns"))["items"][0]["number"] == issued
    change = json.loads(
        await env.scalar(
            "SELECT detail FROM audit WHERE subject=? AND actor=? AND event='Изменён уровень'",
            user.uid,
            senior.uid,
        )
    )
    assert change == {"before": "Активист", "after": "Стажёр", "reason": "Тест", "source": "manual"}
    restored = await preview(senior, user, "Активист")
    assert restored["gained"] == plan["lost"] and not restored["lost"]
    assert restored["bookings"][0]["gained"] == affected[0]["lost"]


async def test_missing_stale_or_retargeted_previews_do_not_mutate_any_profile(env):
    senior, user = await manually_verified(env)
    db = env.app[STORE]
    plan = await preview(senior, user)
    await senior.manage(user, {"action": "level", "level": "Стажёр"}, 409)
    await senior.manage(user, {**apply(plan), "level": "СО/ССФ"}, 409)
    await (await env.actor("second")).manage(user, apply(plan), 409)
    await (await env.actor("admin")).manage(user, {"action": "level_preview", "level": "Стажёр"}, 403)
    await senior.manage(await env.actor("head"), {"action": "level_preview", "level": "Стажёр"}, 403)
    await senior.manage(await env.actor("manual"), {"action": "level_preview", "level": "Стажёр"}, 422)
    await db.call(scenario)
    await senior.manage(user, apply(plan), 409)
    for sql in (
        "UPDATE bookings SET version=version+1 WHERE id=1",
        "UPDATE holdings SET received=issued+1",
        "UPDATE models SET published=0 WHERE id=4",
    ):
        plan = await preview(senior, user)
        await db.call(lambda c, query=sql: c.sql(query))
        await senior.manage(user, apply(plan), 409)
    assert (await user.get())["me"]["profile"]["level"] == "Активист"


@pytest.mark.parametrize("role", ["head", "admin", "senior", "equipment"])
async def test_independent_permissions_and_restrictions_survive_change(env, role):
    senior, user = await manually_verified(env)
    if role == "equipment":
        await senior.manage(user, {"action": "restrict", "scopes": [role], "until": None})
    else:
        await senior.manage(
            user,
            {"action": "rights", "staff": "none" if role == "head" else role, "head": role == "head"},
        )
    before = await user.get()
    plan = await preview(senior, user)
    assert not plan["gained"] and not plan["lost"]
    await senior.manage(user, apply(plan))
    state = await user.get()
    assert state["rights"] == before["rights"]
    assert state["me"]["mediaTech"] == (role in {"admin", "senior"})
    assert state["rights"]["special"] == (role != "equipment")
    assert state["me"]["profile"]["level"] == "Стажёр"


async def test_booking_uses_its_own_block_window_and_unpublished_models_stay_hidden(env):
    senior, user = await manually_verified(env)
    db = env.app[STORE]

    def block(c):
        booking = book(c, items={"4": 1})
        c.sql(
            """INSERT INTO stock_blocks(category_id,starts,until_at,reason,hidden,actor,created)
               VALUES(1,?,?,'Проверка',1,?,?)""",
            c.now - 1,
            c.now + 60,
            senior.uid,
            c.now,
        )
        return booking

    number = await db.call(block)
    plan = await preview(senior, user)
    assert 4 not in {p["id"] for p in plan["lost"]}
    assert [b["number"] for b in plan["bookings"]] == [number]
    await db.call(lambda c: c.sql("UPDATE models SET published=0 WHERE id=4"))
    await senior.manage(user, apply(plan), 409)
    assert not (await preview(senior, user))["bookings"]
