"""04.08 and 06.05 · preserve the organizer without changing the author's access."""

import json

import pytest
from test_foundation import env as env
from test_rental import order, reserve, see
from test_tasks import orders, sign

from app import reports_channel, reports_stats, tasks_orders
from app.common import MB, OTHER, packed
from app.http import STORE

CLUB = "Клуб кино"
NEW_CLUB = "Студия «Парус»"


def rename(c, uid, name):
    profile = json.loads(c.one("SELECT profile FROM users WHERE id=?", uid)[0])
    profile.update(org=[MB, OTHER], other=name)
    c.sql("UPDATE users SET profile=? WHERE id=?", packed(profile), uid)
    c.changed()


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
@pytest.mark.parametrize("submitted", [CLUB, OTHER])
async def test_booking_keeps_the_approved_name_when_profile_changes(env, kind, submitted):
    author, staff = await env.actor("member"), await env.actor("senior")
    db = env.app[STORE]
    await db.call(rename, author.uid, CLUB)
    await reserve(author, order(kind, org=NEW_CLUB), 422)
    receipt = await reserve(author, order(kind, org=submitted))
    for actor in (author, staff):
        assert (await see(actor, receipt))["org"] == CLUB

    await db.call(rename, author.uid, NEW_CLUB)
    assert (await see(author, receipt))["org"] == CLUB
    await reserve(author, order(kind, org=CLUB), 422)

    def check(c):
        sign(c, "senior")
        n = receipt["number"]
        row = c.one("SELECT * FROM bookings WHERE id=?", n)
        assert json.loads(row["data"])["orgs"] == [MB, CLUB]
        assert CLUB in str(reports_channel.card(c, row))
        assert CLUB in reports_stats.config(c)["orgs"]
        assert {CLUB, NEW_CLUB} <= set(tasks_orders.metadata(c)["organizations"])
        assert [r["number"] for r in orders(c, org=CLUB, memberOrg=NEW_CLUB)["rows"]] == [n]
        assert not orders(c, org=NEW_CLUB)["rows"]
        assert not orders(c, memberOrg=CLUB)["rows"]
        group = "active" if kind == "equipment" else "studio"
        for term in (CLUB, "Парус"):
            matches = orders(c, group, query=term, search=True)
            assert [r["number"] for r in matches["rows"]] == [n]

    await db.call(check)
    await see(await env.actor("head"), receipt, 404)


async def test_saved_organizer_requires_a_new_choice_after_membership_change(env):
    author = await env.actor("member")
    db = env.app[STORE]
    await db.call(rename, author.uid, CLUB)
    studio = await reserve(author, order("626", org=CLUB))
    gear = order(org=CLUB, linked=studio["number"])
    data = {k: v for k, v in gear.items() if k != "kind"}
    await author.cmd("/rental/draft", {"version": 0, "data": data}, method="PUT")
    await db.call(rename, author.uid, NEW_CLUB)
    await reserve(author, {**gear, "draftVersion": 1}, 422)
    assert (await author.get("/rental/draft"))["data"] == data
    receipt = await reserve(author, {**gear, "draftVersion": 1, "org": NEW_CLUB})
    assert (await see(author, receipt))["org"] == NEW_CLUB
    assert (await see(author, studio))["org"] == CLUB
