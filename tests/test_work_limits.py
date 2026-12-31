"""2.27. Границы полей фактической передачи через HTTP на временной базе."""

from uuid import uuid4

from test_foundation import env as env
from test_work import book, issue, photo, run, unit
from test_work import w as w

# Внутренние пробелы, перенос и последняя буква должны пережить запись целиком.
PLACE = "🎥" * 59 + " Я"
NOTE = "🎥" * 248 + "\n  Я"
COMMENT = "🎥" * 198 + "\n  Я"


async def test_conditions_put_after_lost_reply_has_one_version_and_one_audit_event(w):
    path = "/work/settings"
    initial = await w.senior.get(path)
    body = {**initial, "places": [{"place": "Зал 3", "instruction": "Оставь на стойке"}]}
    log = "SELECT count(*) FROM audit WHERE event='Изменены условия самостоятельной сдачи'"
    before = await w.scalar(log)
    key = uuid4().hex
    receipt = await w.senior.cmd(path, body, method="PUT", key=key)
    assert receipt["version"] == initial["version"] + 1
    later = await w.actor("senior")
    assert await later.cmd(path, body, method="PUT", key=key) == receipt
    await later.cmd(path, {**body, "maximum": 2}, 409, method="PUT", key=key)
    await (await w.actor("second")).cmd(path, body, 409, method="PUT")
    assert await later.get(path) == {**body, "version": receipt["version"]}
    assert await w.scalar(log) == before + 1


async def test_settings_validate_original_input_before_stripping_and_keep_old_values(w):
    path = "/work/settings"
    initial = await w.senior.get(path)
    place = {"place": PLACE, "instruction": NOTE}
    await w.senior.cmd(path, {**initial, "places": [place]}, method="PUT")
    current = await w.senior.get(path)
    assert current["places"] == [place]
    for field in place:
        invalid = {**place, field: " " + place[field]}
        body = {**current, "places": [{"place": "Новая полка"}, invalid]}
        await w.senior.cmd(path, body, 422, method="PUT")
        assert await w.senior.get(path) == current


async def test_equipment_issue_validates_label_before_lookup_and_keeps_nested_notes(w):
    path = await book(w, items={"3": 1})
    base = unit(6)
    await run(w.admin, path, "issue", 422, units=[{**base, "number": 1_000_000}])
    failure = await run(w.admin, path, "issue", 409, units=[{**base, "number": 999_999}])
    assert failure["code"] == "UNIT_CHANGED"
    pic = await photo(w.admin, path, "issue")
    selected = {**base, "condition": NOTE, "photo": pic, "left": NOTE}
    for key in ("condition", "left"):
        await run(w.admin, path, "issue", 422, units=[{**selected, key: NOTE + " "}], photos=[pic])
    await run(w.admin, path, "issue", 422, units=[selected], photos=[pic], note=NOTE + " ")
    assert (await w.admin.get(path))["held"] == []
    await run(w.admin, path, "issue", units=[selected], photos=[pic], note=NOTE)
    held = (await w.user.get(path))["held"][0]
    assert held["left"] == held["condition"] == NOTE
    assert (await w.admin.get(path))["log"][0]["note"] == NOTE


async def test_exchange_checks_location_even_without_a_damage_report_and_can_be_retried(w):
    path = await issue(w)
    picture = await photo(w.admin, path, "exchange", old=6)
    initial = await w.admin.get(path)
    body = {
        "action": "exchange",
        "version": initial["version"],
        "old": 6,
        "units": [unit(8)],
        "photos": [picture],
        "damage": "",
        "location": "",
    }
    key = uuid4().hex
    await w.admin.cmd(path, {**body, "location": " " + PLACE}, 422, key=key)
    assert await w.admin.get(path) == initial
    result = await w.admin.cmd(path, body, key=key)
    assert await w.admin.cmd(path, body, key=key) == result
    assert {h["unit"] for h in (await w.admin.get(path))["held"]} == {7, 8}


async def test_return_cannot_record_an_oversized_label_in_an_unrelated_issue(w):
    path = await issue(w)
    pic = await photo(w.admin, path)
    initial = await w.admin.get(path)
    case = {"unit": 6, "kind": "fault", "description": NOTE, "location": PLACE}
    for change in ({"description": " " + NOTE}, {"location": PLACE + " "}, {"number": 1_000_000}):
        await run(w.admin, path, "receive", 422, issues=[{**case, **change}], photos=[pic])
        assert await w.admin.get(path) == initial
    await run(w.admin, path, "receive", issues=[case], photos=[pic])
    result = await w.admin.get(path)
    assert len(result["issues"]) == 1
    assert [h["unit"] for h in result["held"]] == [7]


async def test_studio_submit_and_inspection_have_different_comment_limits(w):
    path = await book(w, kind="626")
    await run(w.admin, path, "open")
    pic = await photo(w.user, path, "submit")
    await run(w.user, path, "submit", 422, note=COMMENT + " ", photos=[pic])
    await run(w.user, path, "submit", note=COMMENT, photos=[pic])
    initial = await w.senior.get(path)
    assert initial["submissionNote"] == COMMENT
    await run(w.senior, path, "studio", 422, outcome="note", note=" " + NOTE)
    assert await w.senior.get(path) == initial
    await run(w.senior, path, "studio", outcome="note", note=NOTE)
    assert (await w.senior.get(path))["status"] == "closed"


async def test_refusal_counts_spaces_and_does_not_replace_the_original_issue_note(w):
    path = await issue(w)
    await run(w.admin, path, "extra", units=[unit(8)], note=NOTE)
    initial = await w.senior.get(path)
    event = initial["reviews"][0]["id"]
    await run(w.senior, path, "review", 422, event=event, accept=False, reason=" " + COMMENT)
    assert await w.senior.get(path) == initial
    await run(w.senior, path, "review", event=event, accept=False, reason=COMMENT)
    assert (await w.user.get(path))["toReturn"][0]["reason"] == COMMENT
    log = (await w.senior.get(path))["log"]
    assert next(item["note"] for item in log if item["id"] == event) == NOTE
