"""05.07–05.10. Обязательные кадры и лимиты на временных базах через HTTP."""

import json

import pytest
from test_foundation import env as env
from test_work import book, image, issue, photo, run, unit
from test_work import w as w

from app.common import iso


async def configure(w, limit):
    settings = await w.senior.get("/work/settings")
    await w.senior.cmd("/work/settings", {**settings, "maximum": limit}, method="PUT")


def condition(uid, picture):
    return {**unit(uid), "condition": "Потёртость на корпусе", "photo": picture}


def damage(uid, picture):
    return {
        "unit": uid,
        "kind": "damage",
        "description": "Сломан разъём",
        "location": "Рубка",
        "photo": picture,
    }


@pytest.mark.parametrize("limit", [1, 2, 3, 5])
async def test_exchange_reserves_one_general_one_damage_and_one_replacement_frame(w, limit):
    await configure(w, limit)
    path = await issue(w)
    pictures = [await photo(w.admin, path, "exchange", color=i, old=6) for i in range(max(limit, 3))]
    await photo(w.admin, path, "exchange", color=33, old=6, status=422)
    assert await photo(w.admin, path, "exchange", color=1, old=6) == pictures[1]
    original = await w.admin.get(path)
    report = {"old": 6, "damage": "Трещина корпуса", "location": "Рубка"}
    for chosen, replacement in (
        (pictures[:2], pictures[1]),
        ([pictures[0], pictures[1], pictures[1]], pictures[1]),
        (pictures, 99999),
    ):
        await run(
            w.admin, path, "exchange", 422, **report, photos=chosen, units=[condition(8, replacement)]
        )
    if limit < 3:
        # Черновик вмещает три снимка. Без замечания к новой вещи достаточно двух.
        await run(w.admin, path, "exchange", 422, **report, photos=pictures, units=[unit(8)])
        await run(
            w.admin, path, "exchange", 422, old=6, photos=pictures, units=[condition(8, pictures[2])]
        )
    assert await w.admin.get(path) == original
    await run(w.admin, path, "exchange", **report, photos=pictures, units=[condition(8, pictures[2])])
    card = await w.admin.get(path)
    assert card["log"][0]["photos"] == pictures
    assert len(card["issues"]) == 1
    case = await w.admin.get(f"/work/problems/{card['issues'][0]['id']}")
    assert [p["id"] for p in case["photos"]] == [pic for pic in pictures if pic != pictures[2]]
    assert {h["unit"] for h in card["held"]} == {7, 8}
    await w.user.get(f"{path}/photos/{pictures[0]}", 404)
    await w.user.get(f"{path}/photos/{pictures[1]}", 404)
    assert (await w.user.get(f"{path}/photos/{pictures[2]}"))["id"] == pictures[2]


@pytest.mark.parametrize("damaged", [True, False])
async def test_two_frames_when_only_one_item_needs_a_condition_photo(w, damaged):
    await configure(w, 1)
    path = await issue(w)
    pictures = [await photo(w.admin, path, "exchange", color=i, old=6) for i in range(2)]
    await run(w.admin, path, "exchange", 422, old=6, photos=pictures, units=[unit(8)])
    if damaged:
        report = {"damage": "Трещина", "location": "На стойке", "units": [unit(8)]}
    else:
        report = {"units": [condition(8, pictures[1])]}
    await run(w.admin, path, "exchange", old=6, photos=pictures, **report)


@pytest.mark.parametrize("self_drop", [False, True])
@pytest.mark.parametrize("limit", [1, 2])
async def test_partial_return_with_three_damaged_units_requires_distinct_closeups(w, self_drop, limit):
    await configure(w, limit)
    path = await issue(w, units=(6, 7, 8, 9))
    submitted = []
    if self_drop:
        await run(w.admin, path, "permit", place="Рубка", until=iso(w.now + 600))
        submitted = [await photo(w.user, path, "submit", color=i) for i in range(limit)]
        await photo(w.user, path, "submit", color=9, status=422)
        await run(w.user, path, "submit", photos=submitted)
    # Потенциально повреждены все четыре. В действительности проверяем только три.
    capacity = 4 + int(not self_drop)
    staged = [await photo(w.admin, path, color=20 + i) for i in range(capacity)]
    await photo(w.admin, path, color=40, status=422)
    initial = await w.admin.get(path)
    chosen = staged[:-1]
    reports = [damage(6 + i, chosen[i]) for i in range(3)]
    for pictures, last in (
        (staged, chosen[2]),  # лишний кадр сверх настройки
        (chosen[:-1], chosen[2]),  # без общего кадра или без третьего крупного плана
        (chosen, chosen[1]),  # второй крупный план пытаются привязать дважды
        (chosen, None),
        (chosen, staged[-1]),  # кадр в черновике не вошёл в подтверждаемую передачу
        (chosen, submitted[0] if self_drop else 99999),
    ):
        await run(
            w.admin,
            path,
            "receive",
            422,
            photos=pictures,
            issues=[*reports[:2], damage(8, last)],
        )
    assert await w.admin.get(path) == initial
    await run(w.admin, path, "receive", photos=chosen, issues=reports)
    card = await w.admin.get(path)
    assert [h["unit"] for h in card["held"]] == [9]
    assert len(card["issues"]) == 3
    event = json.loads(await w.scalar("SELECT detail FROM work_events WHERE event='receive'"))
    assert event["issues"] == reports and event["photos"] == chosen
    assert event["submittedPhotos"] == submitted and event["remaining"] == [9]
    for issue_case in card["issues"]:
        case = await w.admin.get(f"/work/problems/{issue_case['id']}")
        closeup = next(item["photo"] for item in reports if item["unit"] == case["unit"])
        assert [p["id"] for p in case["photos"]] == [closeup, *chosen[3:], *submitted]
    assert not card["submitted"] and not card["permit"]
    # Для оставшейся вещи требуется собственный приём. Снимки прошлой передачи не подходят.
    await run(w.admin, path, "receive", 422, units=[9])
    await run(w.admin, path, "receive", 422, units=[9], photos=[chosen[0]])
    await run(w.admin, path, "receive", units=[9], photos=[staged[-1]])
    assert not (await w.admin.get(path))["held"]


@pytest.mark.parametrize("purpose", ["issue", "extra"])
@pytest.mark.parametrize("limit", [1, 2])
async def test_issue_extra_require_one_frame_per_condition_on_an_available_unit(w, purpose, limit):
    await configure(w, limit)
    path = await issue(w, units=(6,)) if purpose == "extra" else await book(w)
    card = await w.admin.get(path)
    base = {"version": card["version"], "purpose": purpose}
    endpoint = path + "/photos"
    marked = [7, 8, 9]
    request = {**base, "conditionUnits": marked}
    pictures = [await photo(w.admin, path, purpose, color=i) for i in range(limit)]
    await photo(w.admin, path, purpose, color=70, status=422)
    for bad_ids, status in (([], 422), ([7, 8, 7], 422), ([7, 8, 99999], 409), ([7, True], 422)):
        await w.admin.cmd(endpoint, {**base, "conditionUnits": bad_ids, "image": image(70)}, status)
    if purpose == "extra":
        await w.admin.cmd(endpoint, {**request, "conditionUnits": [6, 7, 8], "image": image(70)}, 409)
    await w.admin.cmd(endpoint, {**request, "remove": pictures[0]}, 422)
    for i in range(limit, 3):
        response = await w.admin.cmd(endpoint, {**request, "image": image(i)})
        pictures.append(response["number"])
    await w.admin.cmd(endpoint, {**request, "image": image(70)}, 422)
    initial = await w.admin.get(path)
    entries = [condition(uid, pic) for uid, pic in zip(marked, pictures, strict=True)]
    for replacement in (unit(9), condition(9, pictures[1]), condition(9, 99999)):
        await run(
            w.admin,
            path,
            purpose,
            422,
            units=[*entries[:2], replacement],
            photos=pictures,
        )
    await run(
        w.admin, path, purpose, 422, units=[entries[0], condition(8, pictures[0])], photos=pictures[:1]
    )
    assert await w.admin.get(path) == initial
    await run(w.admin, path, purpose, units=entries, photos=pictures)
    after = await w.user.get(path)
    assert {h["unit"]: h["photos"] for h in after["held"] if h["condition"]} == {
        row["id"]: [row["photo"]] for row in entries
    }


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_author_cannot_request_extra_attachments_or_bypass_a_new_limit(w, kind):
    if kind == "equipment":
        path = await issue(w)
        await run(w.admin, path, "permit", place="Рубка", until=iso(w.now + 600))
    else:
        path = await book(w, kind=kind)
    pictures = [await photo(w.user, path, "submit", color=i) for i in range(2)]
    await configure(w, 1)
    card = await w.user.get(path)
    await w.user.cmd(
        path + "/photos",
        {
            "version": card["version"],
            "purpose": "submit",
            "image": image(80),
            "conditionUnits": [6, 7, 8],
        },
        422,
    )
    await run(w.user, path, "submit", 422, photos=pictures)
    await run(w.user, path, "submit", photos=pictures[:1])
    assert (await w.admin.get(path))["submittedPhotos"] == pictures[:1]


async def test_receive_optional_photos_still_fit_within_the_setting(w):
    path = await issue(w)
    pictures = [await photo(w.admin, path, color=i) for i in range(5)]
    await photo(w.admin, path, color=6, status=422)
    await run(w.admin, path, "receive", units=[7], issues=[damage(6, pictures[3])], photos=pictures)
    assert (await w.admin.get(path))["log"][0]["photos"] == pictures
