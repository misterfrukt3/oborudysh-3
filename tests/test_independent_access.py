"""Б5.1. Независимые сценарии через HTTP на отдельной БД для каждого теста."""

import asyncio
import json
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.http import create_app

API = "/api/v3"
REGISTER = "/registration/actions"
FORM = {
    "last": "Веснина",
    "first": "Яна",
    "org": ["Media BMSTU"],
    "unit": ["Видеоотдел"],
    "level": "Активист",
    "note": "Сверить запись Весниной в списке тестовой группы",
}
DECISION = {"action": "approve", "reason": "Участие проверено", "level": "Стажёр"}


@pytest.fixture
async def client(tmp_path):
    app = create_app(tmp_path / "test.sqlite", demo=True, background=False)
    async with TestClient(TestServer(app)) as browser:
        yield browser


async def request(client, method, path, *, headers=None, body=None, expected=200):
    origin = str(client.make_url("/").origin())
    async with client.request(
        method,
        path,
        headers={"Origin": origin, **(headers or {})},
        json=body,
        allow_redirects=False,
    ) as response:
        payload = await response.json()
        valid = (expected,) if isinstance(expected, int) else expected
        assert response.status in valid, (method, path, response.status, payload.get("code"))
        if response.status >= 400:
            assert all(payload.get(k) for k in ("code", "message", "request_id"))
            assert FORM["note"] not in json.dumps(payload, ensure_ascii=False)
        return payload


class Account:
    def __init__(self, client, session):
        self.client = client
        self.auth = {"Authorization": f"Bearer {session['token']}"}
        self.csrf = session["csrf"]

    async def get(self, path, expected=200):
        return await request(self.client, "GET", API + path, headers=self.auth, expected=expected)

    async def write(self, path, body, *, key=None, expected=200, method="POST"):
        headers = {
            **self.auth,
            "X-CSRF-Token": self.csrf,
            "Idempotency-Key": key or str(uuid4()),
        }
        return await request(
            self.client,
            method,
            API + path,
            headers=headers,
            body=body,
            expected=expected,
        )


async def login(client, actor):
    launch = await request(client, "POST", "/local/launch", body={"actor": actor})
    session = await request(
        client,
        "POST",
        API + "/session",
        body={"initData": launch["initData"], "transport": "memory"},
    )
    return Account(client, session)


async def accept_rules(account):
    boot = await account.get("/bootstrap")
    assert boot["stage"] == "intro" and not boot.get("match")
    await account.write(REGISTER, {"action": "start", "version": boot["me"]["version"]})
    rules = await account.get("/bootstrap")
    assert rules["stage"] == "rules" and not rules.get("match")
    versions = {doc["id"]: doc["version"] for doc in rules["rules"]}
    assert len(versions) == 3
    await account.write(
        REGISTER,
        {
            "action": "accept",
            "version": rules["me"]["version"],
            "versions": versions,
        },
    )
    return await account.get("/bootstrap")


async def submit_manual(client):
    author = await login(client, "new")
    manual = await accept_rules(author)
    assert manual["stage"] == "manual"
    result = await author.write(
        REGISTER,
        {
            "action": "submit",
            "scenario": "manual",
            "data": FORM,
            "version": manual["me"]["version"],
        },
    )
    return author, f"/applications/{result['number']}"


@pytest.mark.parametrize(
    "actor,staff,head,tech,special",
    [
        ("member", "none", False, False, False),
        ("head", "none", True, False, True),
        ("admin", "admin", False, False, False),
        ("tech", "admin", False, True, True),
        ("senior", "senior", False, False, False),
    ],
)
async def test_independent_roles(client, actor, staff, head, tech, special):
    user = await login(client, actor)
    boot = await user.get("/bootstrap")
    me, rights = boot["me"], boot["rights"]
    assert (me["staff"], me["head"], me["mediaTech"]) == (staff, head, tech)
    assert rights["admin"] is (staff != "none")
    assert rights["senior"] is (staff == "senior")
    assert rights["special"] is special
    await user.get("/people", 200 if staff != "none" else 403)
    for path in ("/applications", "/settings", "/sync"):
        await user.get(path, 200 if staff == "senior" else 403)


@pytest.mark.parametrize("actor", ["member", "admin", "tech", "head"])
async def test_private_application_and_receipt(client, actor):
    author = await login(client, "new")
    start = await accept_rules(author)
    key = str(uuid4())
    result = await author.write(
        REGISTER,
        {
            "action": "submit",
            "scenario": "manual",
            "data": FORM,
            "version": start["me"]["version"],
        },
        key=key,
    )
    path = f"/applications/{result['number']}"
    original = await author.get(path)
    assert original["data"]["note"] == FORM["note"]
    await author.get(f"/operations/{key}")
    viewer = await login(client, actor)
    await viewer.get(path, 404)
    await viewer.get(f"/operations/{key}", 404)
    senior = await login(client, "senior")
    seen = await senior.get(path)
    assert "matches" not in original and seen["version"] == original["version"]
    # Even possession of the current review token cannot replace staff rights.
    await viewer.write(
        path + "/actions",
        {**DECISION, "version": original["version"], "reviewToken": seen["matches"]["reviewToken"]},
        expected=(403, 404),
    )
    for endpoint in ("/bootstrap", "/registration"):
        assert FORM["note"] not in json.dumps(await viewer.get(endpoint), ensure_ascii=False)
    if actor in {"admin", "tech"}:
        owner_id = (await author.get("/bootstrap"))["me"]["id"]
        projection = await viewer.get(f"/people/{owner_id}")
        assert FORM["note"] not in json.dumps(projection, ensure_ascii=False)
    current = await author.get(path)
    assert (current["status"], current["version"]) == ("pending", original["version"])


async def test_nickname_and_separate_accounts_drafts(client):
    nick = await login(client, "nick")
    manual = await accept_rules(nick)
    assert manual["stage"] == "manual" and not manual.get("match")
    assert not manual["me"]["verified"] and manual["me"]["profile"] is None
    other = await login(client, "new")
    await accept_rules(other)
    path = "/registration/drafts/manual"
    for account, first in ((nick, "Мария"), (other, "Ева")):
        await account.write(
            path,
            {
                "version": 0,
                "baseVersion": 0,
                "data": {**FORM, "first": first},
            },
            method="PUT",
        )
    for actor, first in (("nick", "Мария"), ("new", "Ева")):
        reopened = await login(client, actor)
        assert (await reopened.get(path))["data"]["first"] == first


@pytest.mark.parametrize("scenario", ["wrong", "other"])
async def test_submitted_dispute_closes_old_match(client, scenario):
    author = await login(client, "anna")
    match = await accept_rules(author)
    assert match["stage"] == "match"
    token = match["match"]["token"]
    await author.write(
        REGISTER,
        {
            "action": "branch",
            "scenario": scenario,
            "version": match["me"]["version"],
        },
    )
    form = await author.get("/bootstrap")
    assert form["stage"] == scenario
    receipt = await author.write(
        REGISTER,
        {
            "action": "submit",
            "scenario": scenario,
            "version": form["me"]["version"],
            "data": FORM,
        },
    )
    reopened = await login(client, "anna")
    for action in ({"action": "back"}, {"action": "back"}, {"action": "confirm", "matchToken": token}):
        waiting = await reopened.get("/bootstrap")
        assert waiting["stage"] == "waiting" and not waiting.get("match")
        assert waiting["application"]["number"] == receipt["number"]
        await reopened.write(
            REGISTER,
            {**action, "version": waiting["me"]["version"]},
            expected=(200, 409) if action["action"] == "back" else (403, 409),
        )
    final = await author.get("/bootstrap")
    assert final["stage"] == "waiting" and not final["me"]["verified"]
    assert final["me"]["profile"] is None
    assert final["application"]["number"] == receipt["number"]


async def test_concurrent_retry_and_replay_after_new_session(client):
    author = await login(client, "new")
    manual = await accept_rules(author)
    command = {
        "action": "submit",
        "scenario": "manual",
        "data": FORM,
        "version": manual["me"]["version"],
    }
    key = str(uuid4())
    first, second = await asyncio.gather(
        author.write(REGISTER, command, key=key),
        author.write(REGISTER, command, key=key),
    )
    assert first == second and first["ok"] is True
    reopened = await login(client, "new")
    assert await reopened.write(REGISTER, command, key=key) == first
    await reopened.write(
        REGISTER, {**command, "data": {**FORM, "first": "Вера"}}, key=key, expected=409
    )
    senior = await login(client, "senior")
    queue = await senior.get("/applications")
    assert [app["number"] for app in queue["items"]] == [first["number"]]
    card = await senior.get(f"/applications/{first['number']}")
    assert card["version"] == first["version"] and card["data"]["first"] == FORM["first"]


async def test_disputed_form_and_decision_survive_server_restarts(tmp_path):
    """Start a new server and login again for every handoff. Only the SQLite file survives."""

    def restart():
        app = create_app(tmp_path / "dispute.sqlite", demo=True, background=False)
        return TestClient(TestServer(app))

    initial = {
        **FORM,
        "last": "Смирнова",
        "first": "Анна",
        "unit": ["Фотоотдел"],
        "note": "Сверьте отдел",
    }
    corrected = {**initial, "unit": ["Фотоотдел", "Видеоотдел"]}
    submit_key, decision_key = str(uuid4()), str(uuid4())
    async with restart() as client:
        anna = await login(client, "anna")
        match = await accept_rules(anna)
        assert match["stage"] == "match"
        await anna.write(
            REGISTER, {"action": "branch", "scenario": "wrong", "version": match["me"]["version"]}
        )
        dispute = await anna.get("/bootstrap")
        command = {
            "action": "submit",
            "scenario": "wrong",
            "version": dispute["me"]["version"],
            "data": initial,
        }
        receipt = await anna.write(REGISTER, command, key=submit_key)
        path = f"/applications/{receipt['number']}"
        actions = path + "/actions"

    async with restart() as client:
        anna = await login(client, "anna")
        assert await anna.write(REGISTER, command, key=submit_key) == receipt
        senior = await login(client, "senior")
        assert [x["number"] for x in (await senior.get("/applications"))["items"]] == [
            receipt["number"]
        ]
        card = await senior.get(path)
        assert card["status"] == "pending" and card["version"] == receipt["version"]
        await senior.write(
            actions,
            {
                "action": "return",
                "reason": "Проверь отдел",
                "fields": ["unit"],
                "version": card["version"],
            },
        )

    async with restart() as client:
        anna = await login(client, "anna")
        card = await anna.get(path)
        assert card["status"] == "correction"
        assert "Проверь отдел" in json.dumps(card, ensure_ascii=False)
        await anna.write(actions, {"action": "resubmit", "version": card["version"], "data": corrected})

    async with restart() as client:
        senior = await login(client, "senior")
        pending = await senior.get(path)
        assert pending["status"] == "pending" and pending["data"]["unit"] == corrected["unit"]
        decision = {
            **DECISION,
            "level": "Активист",
            "version": pending["version"],
            "reviewToken": pending["matches"]["reviewToken"],
        }
        outcome = await senior.write(actions, decision, key=decision_key)
        approved = await senior.get(path)

    async with restart() as client:
        senior = await login(client, "senior")
        assert await senior.write(actions, decision, key=decision_key) == outcome
        after = await senior.get(path)
        assert after["status"] == "approved" and after["version"] == approved["version"]
        assert after["history"] == approved["history"]
        anna = await login(client, "anna")
        restored = await anna.get("/bootstrap")
        assert restored["stage"] == "member" and restored["me"]["profile"]["level"] == "Активист"
        assert restored["me"]["profile"]["unit"] == corrected["unit"]
        assert not restored["rights"]["special"]
        outsider = await login(client, "member")
        await outsider.get(path, 404)
        await outsider.get(f"/operations/{submit_key}", 404)
        await outsider.get(f"/operations/{decision_key}", 404)


async def test_revocation_also_covers_open_card_and_previous_key(client):
    author, path = await submit_manual(client)
    senior, second = await login(client, "senior"), await login(client, "second")
    opened = await senior.get(path)
    key = str(uuid4())
    action = {
        "action": "return",
        "reason": "Уточни имя",
        "fields": ["first"],
        "version": opened["version"],
    }
    receipt = await senior.write(path + "/actions", action, key=key)
    assert await senior.write(path + "/actions", action, key=key) == receipt
    await senior.get(f"/operations/{key}")
    correction = await author.get(path)
    await author.write(
        path + "/actions",
        {
            "action": "resubmit",
            "version": correction["version"],
            "data": {**FORM, "first": "Аня"},
        },
    )
    pending = await senior.get(path)
    assert pending["status"] == "pending"
    staff_id = (await senior.get("/bootstrap"))["me"]["id"]
    person = await second.get(f"/people/{staff_id}")
    await second.write(
        f"/people/{staff_id}/actions",
        {
            "action": "rights",
            "version": person["version"],
            "staff": "none",
            "head": False,
            "mediaTech": False,
            "reason": "Тестовая смена завершена",
        },
    )
    await senior.write(
        path + "/actions",
        {**DECISION, "version": pending["version"], "reviewToken": pending["matches"]["reviewToken"]},
        expected=(403, 404),
    )
    await senior.write(path + "/actions", action, key=key, expected=(403, 404))
    await senior.get(f"/operations/{key}", (403, 404))
    await senior.get(path, 404)
    await senior.get("/applications", 403)
    await senior.get("/people", 403)
    await senior.get("/settings", 403)
    updated = await senior.get("/bootstrap")
    assert updated["me"]["staff"] == "none"
    assert not updated["rights"]["admin"] and not updated["rights"]["senior"]
    actual = await second.get(path)
    assert (actual["status"], actual["version"]) == ("pending", pending["version"])
    assert actual["history"] == pending["history"]


async def test_second_senior_cannot_overwrite_first_decision(client):
    author, path = await submit_manual(client)
    first, second = await login(client, "senior"), await login(client, "second")
    open_first, open_second = await first.get(path), await second.get(path)
    await first.write(
        path + "/actions",
        {
            **DECISION,
            "version": open_first["version"],
            "reviewToken": open_first["matches"]["reviewToken"],
        },
    )
    approved = await first.get(path)
    await second.write(
        path + "/actions",
        {
            "action": "reject",
            "reason": "Устаревшее решение",
            "version": open_second["version"],
        },
        expected=409,
    )
    after = await second.get(path)
    assert after["status"] == "approved" and after["version"] == approved["version"]
    assert after["history"] == approved["history"]
    boot = await author.get("/bootstrap")
    assert boot["stage"] == "member" and boot["me"]["verified"]
    assert boot["me"]["profile"]["level"] == DECISION["level"]


async def test_multiple_remarks_need_each_change_or_a_new_explanation(client):
    """Т16. Исправление имени не снимает вопрос об отделе."""
    author, path = await submit_manual(client)
    senior = await login(client, "senior")
    original = await senior.get(path)
    await senior.write(
        path + "/actions",
        {
            "action": "return",
            "fields": ["first", "unit"],
            "reason": "Уточни имя и отдел",
            "version": original["version"],
        },
    )
    correction = await author.get(path)
    assert correction["status"] == "correction"
    before_senior = await senior.get(path)
    changed = {**FORM, "first": "Анна", "note": "Новое примечание"}
    attempt = {"action": "resubmit", "version": correction["version"], "data": changed}
    await author.write(path + "/actions", {**attempt, "explanation": "   "}, expected=422)
    untouched = await senior.get(path)
    assert untouched["version"] == correction["version"]
    assert untouched["history"] == before_senior["history"]
    assert (await author.get(path))["history"] == correction["history"]
    explanation = "Принадлежность к видеоотделу подтверждена руководителем"
    await author.write(path + "/actions", {**attempt, "explanation": explanation})
    revised = await senior.get(path)
    assert revised["number"] == original["number"] and revised["status"] == "pending"
    assert revised["data"]["first"] == "Анна" and revised["data"]["unit"] == FORM["unit"]
    assert explanation in json.dumps(revised["history"], ensure_ascii=False)
    await senior.write(
        path + "/actions",
        {
            "action": "return",
            "fields": ["unit"],
            "reason": "Подтверди отдел ещё раз",
            "version": revised["version"],
        },
    )
    followup = await author.get(path)
    await author.write(
        path + "/actions",
        {
            "action": "resubmit",
            "version": followup["version"],
            "data": changed,
        },
        expected=422,
    )
    after = await senior.get(path)
    assert after["status"] == "correction" and after["version"] == followup["version"]


async def test_rejected_profile_change_retains_active_role_and_profile(client):
    """Т18. Потеря ответа и повтор с другого устройства до отказа старшего."""
    user = await login(client, "tech")
    original = await user.get("/bootstrap")
    me = original["me"]
    proposed = {k: FORM[k] for k in ("last", "first", "org", "unit")}
    assert proposed["last"] != me["profile"]["last"]
    key = str(uuid4())
    body = {"data": proposed, "version": me["profileVersion"]}
    submitted = await user.write("/me/changes", body, key=key)
    other_device = await login(client, "tech")
    assert await other_device.write("/me/changes", body, key=key) == submitted
    senior = await login(client, "senior")
    queue = await senior.get("/applications")
    assert [app["number"] for app in queue["items"]] == [submitted["number"]]
    path = f"/applications/{submitted['number']}"
    pending = await senior.get(path)
    assert pending["data"]["last"] == proposed["last"]
    for state in ("pending", "rejected"):
        if state == "rejected":
            await senior.write(
                path + "/actions",
                {
                    "action": "reject",
                    "reason": "Нет подтверждения изменения фамилии",
                    "version": pending["version"],
                },
            )
        assert (await other_device.get(path))["status"] == state
        actual = await user.get("/bootstrap")
        assert actual["stage"] == "member"
        assert actual["me"]["profile"] == me["profile"]
        assert actual["me"]["username"] == me["username"]
        assert actual["rights"] == original["rights"]


async def test_dispute_drafts_separated_and_stale_device_cannot_overwrite(client):
    """Т17. Две ветки одной регистрации и правка со старой вкладки."""
    author = await login(client, "anna")
    match = await accept_rules(author)
    drafts = "/registration/drafts/"
    for scenario, first in (("wrong", "Лидия"), ("other", "Майя")):
        await author.write(
            REGISTER,
            {
                "action": "branch",
                "scenario": scenario,
                "version": match["me"]["version"],
            },
        )
        await author.write(
            drafts + scenario,
            {
                "version": 0,
                "baseVersion": 0,
                "data": {**FORM, "first": first},
            },
            method="PUT",
        )
        current = await author.get("/bootstrap")
        await author.write(REGISTER, {"action": "back", "version": current["me"]["version"]})
        match = await author.get("/bootstrap")
        assert match["stage"] == "match"
    await author.write(
        REGISTER,
        {
            "action": "branch",
            "scenario": "wrong",
            "version": match["me"]["version"],
        },
    )
    second = await login(client, "anna")
    wrong = await second.get(drafts + "wrong")
    assert wrong["data"]["first"] == "Лидия"
    edit = {"version": wrong["version"], "baseVersion": 0}
    await author.write(
        drafts + "wrong",
        {
            **edit,
            "data": {**FORM, "first": "Мира"},
        },
        method="PUT",
    )
    await second.write(
        drafts + "wrong",
        {
            **edit,
            "data": {**FORM, "first": "Елена"},
        },
        method="PUT",
        expected=409,
    )
    assert (await second.get(drafts + "wrong"))["data"]["first"] == "Мира"
    current = await second.get("/bootstrap")
    await second.write(REGISTER, {"action": "back", "version": current["me"]["version"]})
    match = await second.get("/bootstrap")
    await second.write(
        REGISTER,
        {
            "action": "branch",
            "scenario": "other",
            "version": match["me"]["version"],
        },
    )
    assert (await second.get(drafts + "other"))["data"]["first"] == "Майя"
