"""02.04 — what was actually handed out and which models find a personal booking."""

import json

import pytest
from test_foundation import env as env
from test_work import book, photo, run, unit
from test_work import w as w

from app.http import STORE


async def find(actor, text, history=True, **filters):
    result = await actor.cmd("/planning", {"view": "mine", "q": text, "history": history, **filters})
    return result["items"]


def camera(i):
    return {"id": i, "model": 4 if i == 11 else 1, "number": 1 if i == 11 else i}


async def shoot(w):
    path = await book(w, items={"1": 2})
    key = int(path.rsplit("/", 1)[1])
    await w.app[STORE].call(
        lambda c: (
            c.sql(
                """UPDATE bookings SET data=json_set(data,'$.initialItems',json(items)) WHERE id=?""",
                key,
            ).rowcount
        )
    )
    await run(w.admin, path, "issue", units=[camera(1), camera(2)])
    await run(
        w.admin,
        path,
        "exchange",
        old=1,
        units=[camera(11)],
        photos=[await photo(w.admin, path, "exchange", old=1)],
    )
    (change,) = (await w.admin.get(path))["reviews"]
    await run(w.admin, path, "review", event=change["id"], accept=True)
    return path, key


async def receive(w, path, *ids):
    await run(w.admin, path, "receive", units=list(ids), photos=[await photo(w.admin, path)])


async def test_real_kit_from_all_returns_skips_replaced_camera_without_hiding_its_movement(w):
    path, key = await shoot(w)
    await receive(w, path, 11)
    assert (await w.user.get(f"/rental/booking/{key}"))["items"] == {"1": 1}
    await receive(w, path, 2)
    for who in [w.user, w.admin]:
        card = await who.get(f"/rental/booking/{key}")
        assert card["items"] == {"1": 1, "4": 1}
        assert card["amount"] == 2
        assert [(x["model"], x["number"], x["exchanged"]) for x in card["movements"]] == [
            ("Sony α7 IV", 1, True),
            ("Sony α7 IV", 2, False),
            ("Sony α7S III", 1, False),
        ]
        assert all(x["received"] and x["receiver"] for x in card["movements"])
    (summary,) = await find(w.user, "")
    assert summary["amount"] == 2
    assert (await w.scalar("SELECT items FROM bookings WHERE id=1")) == "{}"
    assert not await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL")


@pytest.mark.parametrize("query", ["Sony α7S III", "A7S3", "соНИ", "A7M4", "ILCE-7M4", "α7 iv"])
async def test_personal_model_search_includes_partial_and_full_returns_but_only_own_history(w, query):
    path, key = await shoot(w)
    await receive(w, path, 11)
    assert [row["number"] for row in await find(w.user, query, False)] == [key]
    await receive(w, path, 2)
    assert [row["number"] for row in await find(w.user, query)] == [key]
    assert not await find(w.user, query, False)
    assert not await find(w.user, query, kind="626")
    assert not await find(w.user, query, state="cancelled")
    assert not await find(w.user, query, cursor=key)
    assert not await find(w.other, query)
    assert not await find(w.admin, query)
    await w.other.get(f"/rental/booking/{key}", 404)


async def test_two_exchanges_preserve_one_slot_and_three_movements(w):
    path = await book(w, items={"3": 1})
    await run(w.admin, path, "issue", units=[unit(6)])
    for old, new in ((6, 7), (7, 8)):
        await run(
            w.admin,
            path,
            "exchange",
            old=old,
            units=[unit(new)],
            photos=[await photo(w.admin, path, "exchange", old=old)],
        )
    await receive(w, path, 8)
    card = await w.user.get("/rental/booking/1")
    assert card["items"] == {"3": 1} and card["amount"] == 1
    assert [m["exchanged"] for m in card["movements"]] == [True, True, False]


async def test_did_not_issue_requested_kit_uses_real_units_and_no_private_search_fields(w):
    path = await book(w, items={"3": 2})
    await run(w.admin, path, "issue", units=[unit(6), unit(3)])
    await receive(w, path, 6, 3)

    def mark(c):
        c.sql("UPDATE units SET inventory='ВнутреннийИнвентарь',serial='СкрытыйСерийный' WHERE id=3")
        c.sql("UPDATE models SET published=0 WHERE id=2")

    await w.app[STORE].call(mark)
    card = await w.user.get("/rental/booking/1")
    assert card["items"] == {"3": 1, "2": 1} and card["amount"] == 2
    assert "2" not in card["modelInfo"]
    assert len(await find(w.user, "Sony 24–70 мм")) == 1
    assert len(await find(w.user, "АККУМ")) == 1
    for private in ["ВнутреннийИнвентарь", "СкрытыйСерийный", "стекло"]:
        assert not await find(w.user, private)
        assert private.casefold() not in json.dumps(card, ensure_ascii=False).casefold()


async def test_approval_waiting_for_new_composition_does_not_restore_returned_units(w):
    path = await book(w, items={"3": 1})
    await run(w.admin, path, "issue", units=[unit(6)])
    await run(w.admin, path, "extra", units=[unit(7)])
    await receive(w, path, 6, 7)
    before = await w.user.get("/rental/booking/1")
    assert before["status"] == "problem" and before["items"] == {} and before["amount"] == 0
    (decision,) = (await w.admin.get(path))["reviews"]
    await run(w.admin, path, "review", event=decision["id"], accept=True)
    after = await w.user.get("/rental/booking/1")
    assert after["status"] == "closed" and after["items"] == {"3": 2} and after["amount"] == 2


async def test_history_finds_receipt_label_after_renaming_and_changing_the_sticker(w):
    path = await book(w, items={"3": 1})
    await run(w.admin, path, "issue", units=[unit(6)])
    await receive(w, path, 6)

    def revise(c):
        c.sql("UPDATE models SET name='Запасной аккумулятор', full='', tags='[]' WHERE id=3")
        c.sql("UPDATE units SET number=72 WHERE id=6")

    await w.app[STORE].call(revise)
    (movement,) = (await w.user.get("/rental/booking/1"))["movements"]
    assert (movement["model"], movement["number"]) == ("Sony NP-FZ100", 1)
    for q in ["NP-FZ100", "запасной аккумулятор", "#1"]:
        assert len(await find(w.user, q)) == 1
        assert not await find(w.other, q)
    assert not await find(w.user, "#72")


async def test_legacy_history_supports_items_saved_before_handovers_were_recorded(w):
    await book(w, items={"1": 2})

    def legacy(c):
        c.sql(
            """UPDATE bookings SET closed_at=?,status='closed',
              data=json_set(data,'$.agreedItems',json(items)),items='{}' WHERE id=1""",
            c.now,
        )

    await w.app[STORE].call(legacy)
    (row,) = await find(w.user, "A7M4")
    assert row["amount"] == 2
    assert (await w.user.get("/rental/booking/1"))["items"] == {"1": 2}
    assert not await find(w.other, "A7M4")
