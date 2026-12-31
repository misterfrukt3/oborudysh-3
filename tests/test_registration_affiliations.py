"""Проверки анкеты, профиля и справочников через локальный HTTP на вымышленных данных."""

import json

import pytest
from test_foundation import FORM, REG
from test_foundation import env as env

from app.common import MB, packed
from app.http import STORE


async def test_two_parents_draft_review_and_resubmission(env):
    author, senior = await env.actor(), await env.actor("senior")
    boot = await author.enroll()
    cfg = boot["config"]
    assert cfg["departments"] == ["Фотоотдел", "Видеоотдел", "Прод", "Дизайн", "SMM", "VFX"]
    assert len(cfg["faculties"]) >= 3 and len(cfg["squads"]) >= 3
    faculty, second = cfg["faculties"][:2]
    squad = cfg["squads"][0]
    parents = {**FORM, "org": [MB, "ССФ", "ССО"]}
    full = {**parents, "faculty": faculty, "squad": squad}
    path = "/registration/drafts/manual"
    draft = {"version": 0, "baseVersion": 0, "data": {**parents, "faculty": faculty}}
    await author.cmd(path, draft, method="PUT")
    assert (await author.get(path))["data"] == draft["data"]
    for field in ("faculty", "squad"):
        for unexpected in ("", full[field]):
            extra = {**FORM, field: unexpected}
            error = await author.cmd(path, {**draft, "version": 1, "data": extra}, 422, method="PUT")
            assert field in error["fields"]
    assert (await author.get(path))["version"] == 1
    command = {"version": boot["me"]["version"], "action": "submit", "scenario": "manual"}
    error = await author.cmd(REG, {**command, "data": parents}, 422)
    assert set(error["fields"]) == {"faculty", "squad"}
    for field in ("faculty", "squad"):
        for bad in (None, False, [], [full[field]], "Не в справочнике", "🎥" * 61):
            rejected = await author.cmd(REG, {**command, "data": {**full, field: bad}}, 422)
            assert field in rejected["fields"]
        for unexpected in ("", full[field]):
            rejected = await author.cmd(REG, {**command, "data": {**FORM, field: unexpected}}, 422)
            assert field in rejected["fields"]
    posted = await author.cmd(REG, {**command, "data": full})
    app = "/applications/" + str(posted["number"])
    act = app + "/actions"
    assert (await senior.get(app))["data"] == full
    await senior.cmd(
        act,
        {"action": "return", "version": 1, "fields": ["faculty", "squad"], "reason": "Проверь данные"},
    )
    updated = {**full, "faculty": second}
    command = {"action": "resubmit", "version": 2, "data": updated}
    assert set((await author.cmd(act, command, 422))["fields"]) == {"squad"}
    updated["org"] = [MB, "ССФ"]
    updated.pop("squad")
    await author.cmd(act, command)
    card = await senior.get(app)
    assert card["version"] == 3 and card["history"][0]["review"]["fields"] == ["faculty", "squad"]
    assert card["history"][-1]["diff"] == {
        "faculty": [faculty, second],
        "org": [parents["org"], [MB, "ССФ"]],
        "squad": [squad, None],
    }
    await senior.cmd(
        act, {"action": "return", "version": 3, "fields": ["squad"], "reason": "Поле недоступно"}, 422
    )
    await senior.cmd(
        act,
        {
            "action": "approve",
            "version": 3,
            "level": "Стажёр",
            "reason": "Проверено",
            "reviewToken": card["matches"]["reviewToken"],
        },
    )
    after = await author.get()
    assert after["me"]["profile"] == updated and not after["rights"]["admin"]
    assert not after["rights"]["special"]


async def test_profile_only_detail_change_keeps_approved_rights_until_decision(env):
    member, senior = await env.actor("tech"), await env.actor("senior")
    old = await member.get()
    faculty, second = old["config"]["faculties"][:2]
    initial = old["me"]["profile"]
    update = {k: v for k, v in initial.items() if k != "level"}
    update["org"] = [MB, "ССФ"]
    await member.cmd("/me/changes", {"version": 1, "data": update}, 422)
    update["faculty"] = faculty
    await member.cmd(
        "/registration/drafts/profile", {"version": 0, "baseVersion": 1, "data": update}, method="PUT"
    )
    assert (await member.get("/registration/drafts/profile"))["data"] == update
    for v, value in ((1, faculty), (2, second)):
        update["faculty"] = value
        draft = {**update, "level": "Активист"}
        await member.cmd("/me/changes", {"version": v, "data": draft}, 422)
        response = await member.cmd("/me/changes", {"version": v, "data": update})
        path = "/applications/" + str(response["number"])
        shown = await member.get()
        assert shown["rights"] == old["rights"] and shown["me"]["profile"] == initial
        review = await senior.get(path)
        assert review["history"][-1]["diff"]["faculty"] == [initial.get("faculty"), value]
        await senior.cmd(path + "/actions", {"action": "approve", "version": 1, "reason": "Проверено"})
        after = await member.get()
        assert after["rights"] == old["rights"]
        initial = {**update, "level": initial["level"]}
        assert after["me"]["profile"] == initial
        await member.cmd("/me/changes", {"version": v + 1, "data": update}, 422)


async def test_first_login_missing_detail_requires_explicit_submission_and_review(env):
    senior, author = await env.actor("senior"), await env.actor("auto")
    table = await senior.get("/test-table")
    line = next(r for r in table["data"]["rows"] if r[0] == "r11")
    faculty = line[9]
    del line[9:]
    await senior.cmd("/test-table", table, method="PUT")
    boot = await author.enroll()
    assert boot["stage"] == "manual" and boot["matchReason"] == "incomplete" and not boot["match"]
    assert not boot["rights"]["member"] and not boot["me"]["verified"]
    base = {"version": boot["me"]["version"]}
    await author.cmd(REG, {**base, "action": "confirm", "matchToken": "stale"}, 409)
    form = {"last": line[3], "first": line[4], "org": line[6], "level": line[8]}
    base.update(action="submit", scenario="manual", data=form)
    assert "faculty" in (await author.cmd(REG, base, 422))["fields"]
    form["faculty"] = faculty
    app = await author.cmd(REG, base)
    path = "/applications/" + str(app["number"])
    matches = (await senior.get(path))["matches"]
    match = matches["items"][0]
    assert not match["eligible"] and match["diff"]["faculty"] == [faculty, None]
    assert not (await author.get())["rights"]["member"]
    await senior.cmd(
        path + "/actions",
        {
            "action": "approve",
            "version": 1,
            "reason": "Подтверждено",
            "level": line[8],
            "reviewToken": matches["reviewToken"],
        },
    )
    assert (await author.get())["me"]["profile"] == form
    assert not (await senior.cmd("/sync", {}))["issues"]


async def test_pending_decision_rechecks_catalog_and_settings_reject_duplicate_columns(env):
    author, senior = await env.actor(), await env.actor("senior")
    cfg = (await senior.get("/settings"))["data"]
    assert cfg["sync"]["columns"]["faculty"] == "Факультет"
    for column in ("faculty", "squad"):
        sync = cfg["sync"]
        columns = {**sync["columns"], column: sync["columns"]["level"]}
        err = await senior.settings({"sync": {**sync, "columns": columns}}, 422)
        assert set(err["fields"]) == {"columns"}
    for key in ("faculties", "squads"):
        for invalid in ([], ["Проба", "Проба"], [" "], ["🎥" * 61], ["Проба"] * 61):
            err = await senior.settings({key: invalid}, 422)
            assert key in err["fields"]
    faculty = cfg["faculties"][1]
    form = {**FORM, "org": [MB, "ССФ"], "faculty": faculty}
    app = await author.submit(form)
    await senior.settings({"faculties": [f for f in cfg["faculties"] if f != faculty]})
    path = "/applications/" + str(app["number"]) + "/actions"
    err = await senior.cmd(
        path, {"action": "approve", "version": 1, "reason": "Сверено", "level": "Стажёр"}, 422
    )
    assert "faculty" in err["fields"]
    assert not (await author.get())["me"]["verified"]


@pytest.mark.parametrize("drop_parent", [True, False])
async def test_legacy_form_original_history_and_unfilled_child_review(env, drop_parent):
    author, senior = await env.actor(), await env.actor("senior")
    form = {
        **FORM,
        "org": [MB, "ССФ"],
        "unit": ["Прод"],
        "faculty": (await author.get())["config"]["faculties"][0],
    }
    n = (await author.submit(form))["number"]
    original = {**form, "unit": ["Дизайн"]}
    original.pop("faculty")
    await env.app[STORE].call(
        lambda c: (
            c.sql("UPDATE application_versions SET data=? WHERE version=1", packed(original)).rowcount
        )
    )
    path = f"/applications/{n}"
    act = path + "/actions"
    current = await senior.get(path)
    assert current["history"][0]["data"] == original and current["data"]["unit"] == ["Дизайн"]
    await senior.cmd(
        act, {"version": 1, "action": "approve", "level": "Стажёр", "reason": "Проверено"}, 422
    )
    await senior.cmd(
        act, {"version": 1, "action": "return", "fields": ["faculty"], "reason": "Укажи факультет"}
    )
    if drop_parent:
        form["org"] = [MB]
        form.pop("faculty")
    await author.cmd(act, {"action": "resubmit", "version": 2, "data": form})
    revised = await senior.get(path)
    assert set(revised["history"][-1]["diff"]) == (
        {"org", "unit"} if drop_parent else {"faculty", "unit"}
    )
    assert (
        json.loads(await env.scalar("SELECT data FROM application_versions WHERE version=1"))
        == original
    )
    await senior.cmd(
        act,
        {
            "version": 3,
            "action": "approve",
            "level": "Стажёр",
            "reason": "Проверено",
            "reviewToken": revised["matches"]["reviewToken"],
        },
    )
    assert (await author.get())["me"]["profile"] == form


async def test_design_to_production_is_a_real_change(env):
    author, senior = await env.actor(), await env.actor("senior")
    data = {**FORM, "unit": ["Прод"]}
    n = (await author.submit(data))["number"]
    old = {**data, "unit": ["Дизайн"]}
    await env.app[STORE].call(
        lambda c: c.sql("UPDATE application_versions SET data=? WHERE version=1", packed(old)).rowcount
    )
    path = f"/applications/{n}/actions"
    await author.cmd(path, {"version": 1, "action": "resubmit", "data": old}, 409)
    await senior.cmd(
        path, {"version": 1, "action": "return", "fields": ["unit"], "reason": "Проверь отдел"}
    )
    problem = await author.cmd(path, {"version": 2, "action": "resubmit", "data": old}, 422)
    assert set(problem["fields"]) == {"unit"}
    await author.cmd(path, {"version": 2, "action": "resubmit", "data": data})
    revised = await senior.get(f"/applications/{n}")
    assert revised["history"][-1]["diff"] == {"unit": [["Дизайн"], ["Прод"]]}


async def test_exact_lookup_both_details_change_after_preview_invalidates_token(env):
    author, senior = await env.actor("auto"), await env.actor("senior")
    preview = await author.enroll()
    cfg = preview["config"]
    assert preview["match"]["data"]["faculty"] == cfg["faculties"][0]
    table = await senior.get("/test-table")
    line = next(r for r in table["data"]["rows"] if r[0] == "r11")
    line[6].append("ССО")
    line[10] = cfg["squads"][1]
    await senior.cmd("/test-table", table, method="PUT")
    current = await author.get()
    assert current["stage"] == "match" and current["match"]["data"]["squad"] == line[10]
    confirm = {
        "action": "confirm",
        "version": current["me"]["version"],
        "matchToken": current["match"]["token"],
    }
    table = await senior.get("/test-table")
    next(r for r in table["data"]["rows"] if r[0] == "r11")[9] = cfg["faculties"][2]
    await senior.cmd("/test-table", table, method="PUT")
    await author.cmd(REG, confirm, 409)
    actual = (await author.get())["match"]
    await author.cmd(REG, {**confirm, "matchToken": actual["token"]})
    member = await author.get()
    assert member["me"]["profile"] == actual["data"]
    assert member["me"]["profile"]["faculty"] == cfg["faculties"][2]
    assert member["me"]["profile"]["squad"] == line[10]
    assert (
        member["rights"]["member"] and not member["rights"]["special"] and not member["rights"]["admin"]
    )


async def test_pending_draft_keeps_design_without_filling_in_a_faculty(env):
    author = await env.actor()
    boot = await author.enroll()
    path = "/registration/drafts/manual"
    legacy = {**FORM, "org": [MB, "ССФ"], "unit": ["Дизайн"]}
    await author.cmd(path, {"version": 0, "baseVersion": 0, "data": legacy}, method="PUT")
    await env.app[STORE].call(
        lambda c: (
            c.sql(
                "UPDATE registration_drafts SET data=? WHERE user_id=?", packed(legacy), author.uid
            ).rowcount
        )
    )
    draft = await author.get(path)
    assert draft["data"] == legacy
    saved = await env.scalar("SELECT data FROM registration_drafts WHERE user_id=?", author.uid)
    assert json.loads(saved) == legacy
    failure = await author.cmd(
        REG,
        {
            "action": "submit",
            "scenario": "manual",
            "version": boot["me"]["version"],
            "data": draft["data"],
        },
        422,
    )
    assert set(failure["fields"]) == {"faculty"}


async def pending_registration(env, actor):
    author, senior = await env.actor(actor), await env.actor("senior")
    if actor == "auto":
        preview = await author.enroll()
        assert preview["stage"] == "match"
        await author.cmd(
            REG,
            {"action": "branch", "scenario": "wrong", "version": preview["me"]["version"]},
        )
        form = await author.get()
        assert form["stage"] == "wrong"
        receipt = await author.cmd(
            REG,
            {"action": "submit", "scenario": "wrong", "version": form["me"]["version"], "data": FORM},
        )
    else:
        receipt = await author.submit(FORM)
    path = f"/applications/{receipt['number']}"
    return author, senior, path


def approval(card):
    token = card["matches"]["reviewToken"]
    assert isinstance(token, str) and token
    return {
        "action": "approve",
        "version": card["version"],
        "level": "Стажёр",
        "reason": "Состав сверили",
        "reviewToken": token,
    }


async def assert_not_decided(env, author, path, original):
    account = await author.get()
    assert account["stage"] == "waiting" and not account["me"]["verified"]
    assert account["me"]["profile"] is None
    assert not any(account["rights"][key] for key in ("member", "admin", "senior", "special"))
    for card in (account["application"], await author.get(path)):
        assert "matches" not in card and "reviewToken" not in json.dumps(card)
        assert card["version"] == original["version"] and card["status"] == "pending"
        assert not card["review"] and not card["history"][-1]["review"]
    assert await env.scalar("SELECT count(*) FROM reviews") == 0
    assert await env.scalar("SELECT count(*) FROM dispute_resolutions WHERE user_id=?", author.uid) == 0


async def assert_decided_once(env, author, senior, path, shown):
    await senior.cmd(path + "/actions", approval(shown))
    account = await author.get()
    assert account["rights"]["member"] and not account["rights"]["admin"]
    assert account["me"]["profile"] == FORM and account["me"]["source"] == "manual"
    assert account["application"]["status"] == "approved"
    assert account["application"]["version"] == shown["version"] + 1
    assert "matches" not in account["application"] and "matches" not in await author.get(path)
    assert await env.scalar("SELECT count(*) FROM reviews WHERE action='approve'") == 1


async def test_initial_approval_requires_seen_comparison_even_without_candidates(env):
    author, senior, path = await pending_registration(env, "new")
    shown = await senior.get(path)
    assert shown["matches"]["items"] == []
    body = approval(shown)
    body.pop("reviewToken")
    for field in ("level", "reason"):
        failure = await senior.cmd(path + "/actions", {**body, field: ""}, 422)
        assert set(failure["fields"]) == {field}
    await senior.cmd(path + "/actions", body, 409)
    await assert_not_decided(env, author, path, shown)
    await assert_decided_once(env, author, senior, path, await senior.get(path))


@pytest.mark.parametrize(
    "actor,key,index,relation",
    [("auto", "r11", 9, "Совпадает Telegram ID"), ("nick", "r02", 10, "Только ник")],
)
async def test_initial_approval_rechecks_exact_and_weak_rows(env, actor, key, index, relation):
    author, senior, path = await pending_registration(env, actor)
    shown = await senior.get(path)
    (first,) = shown["matches"]["items"]
    assert first["key"] == key and first["relation"] == relation
    table = await senior.get("/test-table")
    line = next(r for r in table["data"]["rows"] if r[0] == key)
    config = (await senior.get())["config"]
    values = config["faculties" if index == 9 else "squads"]
    line[index] = next(v for v in values if v != line[index])
    await senior.cmd("/test-table", table, method="PUT")
    await senior.cmd(path + "/actions", approval(shown), 409)
    await assert_not_decided(env, author, path, shown)
    fresh = await senior.get(path)
    assert fresh["version"] == shown["version"]
    assert fresh["matches"]["reviewToken"] != shown["matches"]["reviewToken"]
    (current,) = fresh["matches"]["items"]
    assert current["relation"] == relation and current["token"] != first["token"]
    assert current["data"]["faculty" if index == 9 else "squad"] == line[index]
    await assert_decided_once(env, author, senior, path, fresh)


async def test_initial_approval_rechecks_loss_and_return_of_the_source(env):
    author, senior, path = await pending_registration(env, "auto")
    current = await senior.get(path)
    original = current["matches"]
    assert original["items"] and not original.get("error")
    for available in (False, True):
        table = await senior.get("/test-table")
        table["data"]["available"] = available
        await senior.cmd("/test-table", table, method="PUT")
        await senior.cmd(path + "/actions", approval(current), 409)
        await assert_not_decided(env, author, path, current)
        fresh = await senior.get(path)
        matches = fresh["matches"]
        assert matches["reviewToken"] != current["matches"]["reviewToken"]
        assert fresh["version"] == current["version"]
        if available:
            assert matches == original
        else:
            assert matches["error"] and matches["items"] == []
        current = fresh
    await assert_decided_once(env, author, senior, path, current)


async def test_initial_approval_ignores_changes_to_unrelated_rows(env):
    author, senior, path = await pending_registration(env, "nick")
    shown = await senior.get(path)
    assert [r["key"] for r in shown["matches"]["items"]] == ["r02"]
    table = await senior.get("/test-table")
    line = next(r for r in table["data"]["rows"] if r[0] == "r11")
    before = line[3]
    line[3] = "Северный"
    assert line[3] != before
    await senior.cmd("/test-table", table, method="PUT")
    assert (await senior.get(path))["matches"] == shown["matches"]
    await assert_decided_once(env, author, senior, path, shown)


@pytest.mark.parametrize("retired", ["Media Tech", "MEDIA TECH", "MediaTech"])
async def test_media_tech_never_becomes_a_department(env, retired):
    senior, author, member = await env.actor("senior"), await env.actor(), await env.actor("member")
    initial = await author.enroll()
    departments = initial["config"]["departments"]
    assert departments == ["Фотоотдел", "Видеоотдел", "Прод", "Дизайн", "SMM", "VFX"]
    err = await senior.settings({"departments": [*departments, retired]}, 422)
    assert "departments" in err["fields"]
    assert (await senior.get("/settings"))["data"]["departments"] == departments
    form = {**FORM, "unit": ["Видеоотдел", retired]}
    for path, body, method in (
        (REG, {"version": initial["me"]["version"], "action": "submit", "scenario": "manual"}, "POST"),
        ("/registration/drafts/manual", {"version": 0, "baseVersion": 0}, "PUT"),
    ):
        rejected = await author.cmd(path, {**body, "data": form}, 422, method=method)
        assert "unit" in rejected["fields"]
    assert (await author.get())["application"] is None
    who = (await member.get())["me"]
    assert who["profile"]["unit"] == ["Видеоотдел"]
    assert not who["mediaTech"]
    form.pop("level")
    rejected = await member.cmd("/me/changes", {"version": who["profileVersion"], "data": form}, 422)
    assert "unit" in rejected["fields"]
    assert not (await member.get())["rights"]["special"]


async def test_removed_department_requires_correction_and_preserves_history(env):
    author, senior = await env.actor(), await env.actor("senior")
    original = {**FORM, "unit": ["Media Tech"]}
    n = (await author.submit(FORM))["number"]
    await env.app[STORE].call(
        lambda c: (
            c.sql("UPDATE application_versions SET data=? WHERE version=1", packed(original)).rowcount
        )
    )
    path = f"/applications/{n}"
    act = path + "/actions"
    current = await senior.get(path)
    assert current["history"][0]["data"] == original and current["data"]["unit"] == []
    assert "unit" in (await senior.cmd(act, approval(current), 422))["fields"]
    await senior.cmd(
        act, {"action": "return", "version": 1, "fields": ["unit"], "reason": "Укажи отдел"}
    )
    edit = {"action": "resubmit", "version": 2}
    assert "unit" in (await author.cmd(act, {**edit, "data": original}, 422))["fields"]
    await author.cmd(act, {**edit, "data": FORM})
    revised = await senior.get(path)
    assert revised["history"][0]["data"] == original and revised["data"] == FORM
    await senior.cmd(act, approval(revised))
    approved = await author.get()
    assert approved["me"]["profile"]["unit"] == FORM["unit"]
    assert approved["rights"]["member"] and not approved["rights"]["special"]
    assert not approved["me"]["mediaTech"] and not approved["rights"]["admin"]


async def test_retired_department_on_one_row_does_not_block_another_match(env):
    senior, author, unknown = (
        await env.actor("senior"),
        await env.actor("auto"),
        await env.actor("anna"),
    )
    table = await senior.get("/test-table")
    line = next(r for r in table["data"]["rows"] if r[0] == "r01")
    line[7] = ["Media Tech"]
    await senior.cmd("/test-table", table, method="PUT")
    boot = await unknown.enroll()
    assert boot["stage"] == "manual" and boot["matchReason"] == "incomplete" and not boot["match"]
    assert not boot["rights"]["member"] and not boot["me"]["mediaTech"]
    other = await author.enroll()
    assert other["stage"] == "match" and other["match"]
