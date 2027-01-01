"""03.10. A personal lens or battery belongs to one camera model, not to the shoot."""

import json

import pytest
from test_equipment_history import camera, receive
from test_foundation import env as env
from test_rental import change, order, reserve, see
from test_work import book, run
from test_work import w as w

from app.common import packed
from app.http import STORE

DRAFT = "/rental/draft"
TWO = {"1": 1, "4": 1}


async def test_two_cameras_survive_reopening_submission_and_removing_a_model(env):
    author = await env.actor("member")
    own = ["lens:1", "battery:1", "lens:4", "battery:4"]
    content = {"items": TWO, "own": own}
    await author.cmd(DRAFT, {"version": 0, "data": content}, method="PUT")
    second = await env.actor("member")
    assert (await second.get(DRAFT))["data"] == content
    r = await reserve(second, order(**content, draftVersion=1))
    assert (await see(author, r))["own"] == own
    r = await change(author, r, "edit", items={"1": 2})
    assert (await see(second, r))["own"] == ["lens:1", "battery:1"]
    r = await change(author, r, "edit", items=TWO)
    assert (await see(author, r))["own"] == ["lens:1", "battery:1"]
    r = await change(author, r, "edit", own=["lens:4"])
    assert (await see(second, r))["own"] == ["lens:4"]
    await change(author, r, "edit", 422, items={"1": 1}, own=["lens:4"])
    assert (await see(author, r))["items"] == TWO


@pytest.mark.parametrize(
    "own",
    [
        "lens:1",
        [None],
        [["lens:1"]],
        ["tripod:1"],
        ["lens:01"],
        ["lens:1:4"],
        ["battery:2"],  # a lens in the basket
        ["lens:5"],  # a camera outside this basket
        ["lens:1", "lens:1"],
        ["battery"],  # the old value is ambiguous for two camera models
    ],
)
async def test_invalid_marks_do_not_create_a_cart_or_reservation(env, own):
    author = await env.actor("member")
    data = {"items": {**TWO, "2": 1}, "own": own}
    await author.cmd(DRAFT, {"version": 0, "data": data}, 422, method="PUT")
    await reserve(author, order(**data), 422)
    assert (await author.get(DRAFT))["data"] is None
    assert await env.scalar("SELECT count(*) FROM bookings") == 0


async def test_preexisting_draft_and_old_single_camera_client(env):
    author = await env.actor("member")
    data = {"items": {"1": 2, "3": 1}, "own": ["lens", "battery"]}
    await env.app[STORE].call(
        lambda c: c.sql(
            "INSERT INTO rental_drafts(user_id,data,version,updated) VALUES(?,?,?,?)",
            author.uid,
            packed(data),
            3,
            c.now,
        )
    )
    saved = await author.get(DRAFT)
    assert saved["data"]["own"] == ["lens:1", "battery:1"] and saved["version"] == 3
    r = await reserve(author, order(**data, draftVersion=3))
    assert (await see(author, r))["own"] == ["lens:1", "battery:1"]
    r = await change(author, r, "edit", own=["lens"])
    assert (await see(author, r))["own"] == ["lens:1"]
    await change(author, r, "edit", 422, own=["lens", "lens:1"])
    r = await change(author, r, "edit", items={"4": 1})
    assert (await see(author, r))["own"] == []


async def approved(w, items, marks):
    path = await book(w, items=items)
    key = int(path.rsplit("/", 1)[1])
    await w.app[STORE].call(
        lambda c: c.sql(
            "UPDATE bookings SET data=json_set(data,'$.own',json(?)) WHERE id=?", packed(marks), key
        )
    )
    return path, key


async def test_legacy_offer_uses_original_camera_and_keeps_history(w):
    path, key = await approved(w, {"1": 1}, ["lens"])
    assert (await w.user.get(f"/rental/booking/{key}"))["own"] == ["lens:1"]
    await run(w.admin, path, "offer", items={"4": 1})
    view = await w.user.get(path)
    assert view["own"] == ["lens:1"]
    assert view["proposal"]["before"][0]["id"] == 1
    assert view["proposal"]["after"][0]["id"] == 4
    await run(w.user, path, "accept")
    assert (await w.admin.get(path))["own"] == []
    assert (await w.user.get(f"/rental/booking/{key}"))["items"] == {"4": 1}
    detail = json.loads(await w.scalar("SELECT detail FROM booking_events ORDER BY id DESC LIMIT 1"))
    before, after = map(json.loads, detail["changes"]["data"])
    assert before["own"] == ["lens"] and after["own"] == []
    assert after["replacementAccepted"]["before"] == {"1": 1}


@pytest.mark.parametrize("retained", [{"1": 1, "4": 1}, {"1": 1}, {"5": 1}])
async def test_review_legacy_draft_never_transfers_to_another_camera(env, retained):
    author = await env.actor("member")
    await env.app[STORE].call(
        lambda c: c.sql(
            "INSERT INTO rental_drafts(user_id,data,version,updated) VALUES(?,?,?,?)",
            author.uid,
            packed({"items": TWO, "own": ["lens", "battery"]}),
            3,
            c.now,
        )
    )
    saved = await author.get(DRAFT)
    assert saved["data"]["own"] == [] and saved["ownReview"] == ["battery", "lens"]
    assert "ownReview" not in saved["data"]
    next_data = {**saved["data"], "items": retained, "note": "Свой объектив"}
    await author.cmd(DRAFT, {"version": 3, "data": next_data}, method="PUT")
    after = await author.get(DRAFT)
    assert after["data"]["own"] == []
    assert after.get("ownReview", []) == (["battery", "lens"] if "1" in retained else [])
    if "1" in retained:
        await author.cmd(DRAFT, {"version": 4, "data": {**next_data, "own": ["lens:1"]}}, method="PUT")
        final = await author.get(DRAFT)
        assert final["ownReview"] == ["battery"]
        assert final["data"]["own"] == ["lens:1"]


async def test_old_ambiguous_booking_does_not_block_an_unrelated_comment(w):
    task, key = await approved(w, TWO, ["lens", "battery"])
    path = f"/rental/booking/{key}"
    view = await w.user.get(path)
    assert view["own"] == []
    assert view["ownReview"] == (await w.admin.get(task))["ownReview"] == ["battery", "lens"]
    await change(w.user, view, "edit", items=view["items"], own=view["own"], note="Снимаем вдвоём")
    saved = await w.user.get(path)
    assert saved["note"] == "Снимаем вдвоём" and saved["own"] == [] and saved["items"] == TWO
    assert saved["ownReview"] == ["battery", "lens"]
    await change(w.user, saved, "edit", items={"1": 1}, own=["battery:1"])
    revised = await w.user.get(path)
    assert revised["ownReview"] == ["lens"] and revised["own"] == ["battery:1"]
    await change(w.user, revised, "edit", own=["battery:1", "lens:1"])
    assert (await w.user.get(path))["ownReview"] == []


async def test_issue_removes_only_a_dropped_camera_and_return_preserves_history(w):
    path, key = await approved(w, TWO, ["lens:1", "lens:4"])
    await run(w.admin, path, "issue", units=[camera(1)])
    assert (await w.user.get(path))["own"] == ["lens:1"]
    await receive(w, path, 1)
    saved = await w.user.get(f"/rental/booking/{key}")
    assert saved["status"] == "closed"
    assert saved["items"] == {"1": 1} and saved["own"] == ["lens:1"]
