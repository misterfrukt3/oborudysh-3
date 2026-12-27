"""02.11. Quick options never constrain manually entered Moscow minutes."""

from datetime import datetime

from test_foundation import env as env
from test_rental import order, reserve, see

from app.common import packed
from app.http import STORE
from app.schedule import KINDS, initial


async def test_quick_steps_read_old_rows_and_keep_custom_values_for_legacy_clients(env):
    senior, member = await env.actor("senior"), await env.actor("member")
    legacy = initial()
    for kind in KINDS:
        legacy[kind].pop("quickStep")
    await env.app[STORE].call(
        lambda c: c.sql("INSERT OR REPLACE INTO rental_config VALUES(1,1,?)", packed(legacy)).rowcount
    )
    view = (await member.get("/rental/policy"))["data"]
    assert all(view[k]["quickStep"] == 30 for k in KINDS)
    config = (await senior.get("/rental/config"))["data"]
    config["equipment"]["quickStep"] = 15
    config["626"]["quickStep"] = 20
    await member.cmd("/rental/config", {"version": 1, "data": config}, 403, method="PUT")
    await senior.cmd("/rental/config", {"version": 1, "data": config}, method="PUT")
    await senior.cmd("/rental/config", {"version": 2, "data": legacy}, method="PUT")
    view = (await member.get("/rental/policy"))["data"]
    assert view["equipment"]["quickStep"] == 15
    assert view["626"]["quickStep"] == 20
    assert view["628"]["quickStep"] == 30
    for invalid in [True, 0, -30, 1441, 15.5, "15"]:
        config["628"]["quickStep"] = invalid
        await senior.cmd("/rental/config", {"version": 3, "data": config}, 422, method="PUT")
    assert (await senior.get("/rental/config"))["version"] == 3
    for kind in ("equipment", "626"):
        body = order(kind, start="14:35", end="15:17")
        saved = await see(member, await reserve(member, body))
        for boundary in ("start", "end"):
            assert datetime.fromisoformat(saved[boundary]) == datetime.fromisoformat(body[boundary])
