"""026. Снимок обмена относится к конкретной выдаче одной вещи."""

from test_foundation import env as env
from test_work import issue, photo, run, unit
from test_work import w as w

from app.http import STORE


async def test_exchange_cannot_take_or_remove_another_items_photo_after_reopening(w):
    path = await issue(w)
    first = await photo(w.admin, path, "exchange", old=6)
    assert await photo(w.admin, path, "exchange", old=6) == first
    again = await w.actor("admin")
    current = await again.get(path)
    assert current["staged"]["exchange:6"] == [first]
    assert not current["staged"].get("exchange:7")
    assert not current["staged"].get("exchange")
    assert "exchange:6" not in (await w.senior.get(path))["staged"]
    await photo(again, path, "exchange", status=422)
    await photo(again, path, "exchange", old=8, status=409)
    await photo(again, path, "receive", old=6, status=422)
    await run(again, path, "exchange", 422, old=7, units=[unit(8)], photos=[first])
    await again.cmd(
        path + "/photos",
        {"version": current["version"], "purpose": "exchange", "old": 7, "remove": first},
        404,
    )
    assert (await again.get(path))["version"] == current["version"]
    # Один и тот же кадр, выбранный явно в двух формах, имеет независимые квитанции.
    second = await photo(again, path, "exchange", old=7)
    assert second != first
    await run(again, path, "exchange", old=7, units=[unit(8)], photos=[second])
    after = await again.get(path)
    assert {h["unit"] for h in after["held"]} == {6, 8}
    assert after["log"][0]["photos"] == [second]
    assert after["staged"]["exchange:6"] == [first]
    await w.user.get(f"{path}/photos/{first}", 404)
    await w.user.get(f"{path}/photos/{second}", 404)
    await run(again, path, "exchange", old=6, units=[unit(9)], photos=[first])
    assert (await again.get(path))["log"][0]["photos"] == [first]


async def test_old_exchange_draft_is_not_guessed_even_for_a_single_item(w):
    path = await issue(w, units=(6,))
    orphan = await photo(w.admin, path, "exchange", old=6)
    # Так выглядит незавершённый снимок из 025 после обновления.
    await w.app[STORE].call(
        lambda c: c.sql("UPDATE work_photos SET exchange_holding=NULL WHERE id=?", orphan)
    )
    current = await w.admin.get(path)
    assert all(orphan not in batch for batch in current["staged"].values())
    await run(w.admin, path, "exchange", 422, old=6, units=[unit(7)], photos=[orphan])
    fresh = await photo(w.admin, path, "exchange", old=6)
    assert fresh != orphan
    await run(w.admin, path, "exchange", old=6, units=[unit(7)], photos=[fresh])
    assert await w.scalar("SELECT count(*) FROM work_photos WHERE attached IS NULL") == 1


async def test_unit_issued_again_does_not_inherit_the_previous_holding_photo(w):
    path = await issue(w)
    first = await photo(w.admin, path, "exchange", old=6)
    await run(w.admin, path, "receive", units=[6], photos=[await photo(w.admin, path)])
    w.now += 1800
    await run(w.admin, path, "extra", units=[unit(6)])
    assert not (await w.admin.get(path))["staged"].get("exchange:6")
    await run(w.admin, path, "exchange", 422, old=6, units=[unit(8)], photos=[first])
    second = await photo(w.admin, path, "exchange", old=6)
    assert first != second
