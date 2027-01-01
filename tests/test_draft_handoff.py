"""Переход на новую версию анкеты или профиля не равен отправке черновика."""

import pytest
from test_foundation import FORM
from test_foundation import env as env


async def save_partial(author, path, original):
    draft = await author.get(path)
    assert draft["data"] is None
    # Второе автосохранение содержит незаполненное обязательное поле.
    for first in ("Алиса", ""):
        data = {**original, "first": first, "last": "Лесная", "note": "Личная правка 🎥"}
        body = {"baseVersion": draft["baseVersion"], "version": draft["version"], "data": data}
        await author.cmd(path, body, method="PUT")
        draft = await author.get(path)
        assert draft["data"] == data
    return draft


async def check_handoff(old_tab, reopened, path, saved, new_base):
    current = await reopened.get(path)
    assert current["baseVersion"] == new_base != saved["baseVersion"]
    # Запоздавшее автосохранение из старой вкладки отклоняется даже при совпадении
    # номера черновика, если версия исходной анкеты уже изменилась.
    for version in {saved["version"], current["version"]}:
        stale = {"baseVersion": saved["baseVersion"], "version": version, "data": {"first": "Ева"}}
        await old_tab.cmd(path, stale, 409, method="PUT")
    assert await reopened.get(path) == current
    assert current["data"] == saved["data"]
    data = {**current["data"], "first": "Вера"}
    body = {"baseVersion": new_base, "version": current["version"], "data": data}
    await reopened.cmd(path, body, method="PUT")
    await old_tab.cmd(path, body, 409, method="PUT")
    assert (await reopened.get(path))["data"] == data


@pytest.mark.parametrize("actor", ["new", "member"])
@pytest.mark.parametrize(("decision", "status"), [("return", "correction"), ("reject", "rejected")])
async def test_review_preserves_private_correction(env, actor, decision, status):
    author, senior = await env.actor(actor), await env.actor("senior")
    if actor == "new":
        posted = await author.submit()
    else:
        me = (await author.get())["me"]
        update = {k: v for k, v in me["profile"].items() if k != "level"}
        update["first"] = "Светлана"
        posted = await author.cmd("/me/changes", {"version": me["profileVersion"], "data": update})
    path = f"/applications/{posted['number']}"
    draft = f"/registration/drafts/application-{posted['number']}"
    before = await author.get()
    original = before["application"]["data"]
    shown = await senior.get(path)
    saved = await save_partial(author, draft, original)
    assert await senior.get(path) == shown
    await senior.get(draft, 404)
    action = {
        "action": decision,
        "version": posted["version"],
        "fields": ["first"],
        "reason": "Сверь имя",
    }
    await senior.cmd(path + "/actions", action)
    reopened = await env.actor(actor)
    app = (await reopened.get())["application"]
    assert app["status"] == status and app["review"]["action"] == decision
    assert app["review"]["fields"] == ["first"] and app["review"]["reason"] == action["reason"]
    assert app["data"] == original and [x["data"] for x in app["history"]] == [original]
    await check_handoff(author, reopened, draft, saved, app["version"])
    after = await reopened.get()
    assert after["application"] == app
    assert after["me"]["profile"] == before["me"]["profile"]
    assert after["rights"] == before["rights"]
    reviewed = await senior.get(path)
    assert reviewed["data"] == original
    assert "Личная правка" not in str(reviewed)


async def test_external_only_user_cannot_gain_activist_from_level_edit(env):
    user, senior = await env.actor("manual"), await env.actor("senior")
    before = (await user.get())["me"]
    path = "/registration/drafts/profile"
    await save_partial(user, path, {k: v for k, v in before["profile"].items() if k != "level"})
    draft = await user.get(path)
    await senior.manage(user, {"action": "level", "level": "Активист"}, 422)
    assert (await user.get())["me"] == before
    assert await user.get(path) == draft


@pytest.mark.parametrize("action", ["level", "manual"])
async def test_change_of_level_or_confirmation_source_keeps_profile_draft(env, action):
    actor = "member"
    member, senior = await env.actor(actor), await env.actor("senior")
    if action == "level":
        card = await senior.get(f"/people/{member.uid}")
        await senior.manage(member, {"action": "manual", "token": card["sync"]["manualToken"]})
    before = await member.get()
    profile = before["me"]["profile"]
    path = "/registration/drafts/profile"
    saved = await save_partial(member, path, {k: v for k, v in profile.items() if k != "level"})
    if action == "manual":
        card = await senior.get(f"/people/{member.uid}")
        assert before["me"]["source"] == "sheet"
        await senior.manage(member, {"action": action, "token": card["sync"]["manualToken"]})
        expected = profile
    else:
        plan = await senior.manage(member, {"action": "level_preview", "level": "Стажёр"})
        await senior.manage(
            member, {"action": action, "level": "Стажёр", "token": plan["preview"]["token"]}
        )
        expected = {**profile, "level": "Стажёр"}
    reopened = await env.actor(actor)
    new_base = (await reopened.get())["me"]["profileVersion"]
    await check_handoff(member, reopened, path, saved, new_base)
    after = await reopened.get()
    assert after["me"]["profile"] == expected and after["me"]["source"] == "manual"
    assert after["rights"] == before["rights"]
    assert after["application"] == before["application"]
    assert (await senior.get(f"/people/{member.uid}"))["profile"] == expected


async def test_approval_applies_only_the_submitted_version_and_retires_its_draft(env):
    author, senior = await env.actor(), await env.actor("senior")
    posted = await author.submit()
    path = f"/applications/{posted['number']}"
    draft = f"/registration/drafts/application-{posted['number']}"
    shown = await senior.get(path)
    await save_partial(author, draft, FORM)
    await senior.cmd(
        path + "/actions",
        {
            "action": "approve",
            "version": posted["version"],
            "reason": "Проверено",
            "level": FORM["level"],
            "reviewToken": shown["matches"]["reviewToken"],
        },
    )
    after = await author.get()
    assert after["me"]["profile"] == FORM
    assert after["application"]["data"] == FORM
    assert after["application"]["status"] == "approved"
    await author.get(draft, 404)
    assert not await env.scalar("SELECT count(*) FROM registration_drafts WHERE user_id=?", author.uid)


async def test_two_sheet_edits_preserve_profile_draft_and_require_current_comparison(env):
    author, senior = await env.actor("member"), await env.actor("senior")
    original = (await author.get())["me"]
    path = "/registration/drafts/profile"
    data = {k: v for k, v in original["profile"].items() if k != "level"}
    data["middle"] = "Олеговна"
    await author.cmd(
        path, {"version": 0, "baseVersion": original["profileVersion"], "data": data}, method="PUT"
    )
    versions = []
    for index, name in enumerate(("Чистова", "Озёрная"), 1):
        table = await senior.get("/test-table")
        next(row for row in table["data"]["rows"] if row[0] == "r10")[3] = name
        await senior.cmd("/test-table", table, method="PUT")
        await senior.cmd("/sync", {})
        me = (await author.get())["me"]
        versions.append(me["profileVersion"])
        assert me["profile"]["last"] == name
        saved = await author.get(path)
        assert saved["previousBase"] == original["profileVersion"]
        assert saved["data"] == data and saved["version"] == index
        assert saved["baseVersion"] == me["profileVersion"]
        data["last"] = name
        await author.cmd(
            path, {"version": index, "baseVersion": versions[-1], "data": data}, method="PUT"
        )
        assert (await author.get(path))["previousBase"] == original["profileVersion"]
    body = {"version": versions[-1], "draftVersion": 3, "data": data}
    for stale in ({}, {"comparedVersion": True}, {"comparedVersion": versions[0]}):
        await author.cmd("/me/changes", {**body, **stale}, 409)
    assert (await author.get())["application"] is None
    posted = await author.cmd("/me/changes", {**body, "comparedVersion": versions[-1]})
    assert (await senior.get(f"/applications/{posted['number']}"))["data"] == data
    assert not await env.scalar("SELECT count(*) FROM registration_drafts WHERE user_id=?", author.uid)
    assert (await author.get())["me"]["profile"] == me["profile"]


@pytest.mark.parametrize("kind", ["manual", "profile", "application"])
async def test_stale_form_cannot_submit_and_erase_a_newer_unsent_draft(env, kind):
    who = "member" if kind == "profile" else "new"
    old, active = await env.actor(who), await env.actor(who)
    scenario = kind
    if kind == "manual":
        boot = await old.enroll()
        url = "/registration/actions"
        command = {"version": boot["me"]["version"], "action": "submit", "scenario": "manual"}
        data = FORM
    elif kind == "profile":
        info = (await old.get())["me"]
        data = {k: v for k, v in info["profile"].items() if k != "level"}
        command = {"version": info["profileVersion"]}
        url = "/me/changes"
    else:
        sent = await old.submit()
        scenario = f"application-{sent['number']}"
        url = f"/applications/{sent['number']}/actions"
        command = {"version": sent["version"], "action": "resubmit"}
        data = FORM
    path = "/registration/drafts/" + scenario
    older = {**data, "first": "Полина"}
    newer = {**data, "first": "Лилия"}
    snap = await old.get(path)
    for client, form in ((old, older), (active, newer)):
        await client.cmd(path, {**snap, "data": form}, method="PUT")
        snap = await active.get(path)
    before = (await old.get())["application"]
    for version in (0, 1, True, "2"):
        fault = await old.cmd(url, {**command, "draftVersion": version, "data": older}, 409)
        assert fault["code"] == "DRAFT_CHANGED"
    assert (await active.get())["application"] == before
    assert (await active.get(path)) == snap
    await active.cmd(url, {**command, "draftVersion": snap["version"], "data": newer})
    assert (await old.get())["application"]["data"] == newer
