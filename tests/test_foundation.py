"""Functional integration tests for the isolated v3 service with controllable server time."""

import asyncio
import json
import secrets
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app import auth, jobs
from app.common import ROOT, iso
from app.http import SECRET, STORE, create_app

FIRST = 1_820_000_000
FORM = {
    "last": "О’Нил",
    "first": "Яна-Алиса",
    "org": ["Media BMSTU", "СО"],
    "unit": ["Видеоотдел", "Фотоотдел"],
    "level": "Стажёр",
}
REG = "/registration/actions"
PREFIX = "/api/v3"


class Actor:
    def __init__(self, env, session):
        self.env = env
        self.h = {"Authorization": "Bearer " + session["token"], "X-CSRF-Token": session["csrf"]}
        self.uid = session["account"]

    async def get(self, path="/bootstrap", status=200):
        return await self.env.req("GET", path, headers=self.h, status=status)

    async def cmd(self, path, body, status=200, *, key=None, method="POST"):
        headers = {**self.h, "Idempotency-Key": key or uuid4().hex}
        return await self.env.req(method, path, body, headers=headers, status=status)

    async def enroll(self):
        for action in ("start", "accept"):
            boot = await self.get()
            b = {"action": action, "version": boot["me"]["version"]}
            if action == "accept":
                b["versions"] = {d["id"]: d["version"] for d in boot["rules"]}
            await self.cmd(REG, b)
        return await self.get()

    async def submit(self, data=None):
        b = await self.enroll()
        return await self.cmd(
            REG,
            {
                "action": "submit",
                "version": b["me"]["version"],
                "scenario": "manual",
                "data": data or FORM,
            },
        )

    async def settings(self, data, status=200):
        current = await self.get("/settings")
        return await self.cmd(
            "/settings", {"version": current["version"], "data": data}, status, method="PUT"
        )

    async def manage(self, who, data, status=200):
        p = await self.get("/people/" + str(who.uid))
        return await self.cmd(
            "/people/" + str(who.uid) + "/actions",
            {"version": p["version"], "reason": "Тест", **data},
            status,
        )


class Env:
    def __init__(self):
        self.now = FIRST

    async def req(self, method, path, body=None, headers=None, status=200):
        hdr = {"Origin": str(self.client.make_url("/").origin()), **(headers or {})}
        r = await self.client.request(method, PREFIX + path, json=body, headers=hdr)
        assert r.status == status, (method, path, r.status)
        data = await r.json()
        assert "no-store" in r.headers["Cache-Control"]
        if status >= 400:
            assert {"message", "code", "request_id"} <= set(data)
        return data

    async def actor(self, actor="new", **extra):
        user = {**auth.ACTORS[actor], **extra}
        text = auth.sign_fixture(self.app[SECRET], user, self.now)
        s = await self.req("POST", "/session", {"initData": text, "transport": "memory"})
        return Actor(self, s)

    async def tick(self):
        await self.app[STORE].call(jobs.tick)

    async def scalar(self, sql, *params):
        return await self.app[STORE].call(lambda c: c.one(sql, *params)[0])


@pytest.fixture
async def env(tmp_path):
    e = Env()
    e.app = create_app(tmp_path / "local.sqlite", clock=lambda: e.now, demo=True, background=False)
    async with TestClient(TestServer(e.app)) as browser:
        e.client = browser
        yield e


@pytest.mark.parametrize(
    ("age", "expected"), [(-1, 401), (0, 200), (299, 200), (300, 200), (301, 401), (86400, 401)]
)
async def test_auth_date_and_raw_not_returned(age, expected, env):
    text = auth.sign_fixture(env.app[SECRET], auth.ACTORS["anna"], env.now - age)
    data = await env.req("POST", "/session", {"initData": text}, status=expected)
    assert text not in str(data) and "initData" not in str(data)
    if expected != 200:
        assert data["code"] == "EXPIRED_INIT"
        assert await env.scalar("SELECT count(*) FROM sessions") == 0


@pytest.mark.parametrize(
    "kind",
    ["empty", "wrong_issuer", "duplicate", "changed", "bot", "no_id", "negative_id", "invalid_nick"],
)
async def test_invalid_init_data_never_identifies_account(env, kind):
    person = auth.ACTORS["new"].copy()
    if kind == "bot":
        person["is_bot"] = True
    if kind == "no_id":
        person.pop("id")
    if kind == "negative_id":
        person["id"] = -1
    if kind == "invalid_nick":
        person["username"] = "неверный ник"
    raw = auth.sign_fixture(
        secrets.token_hex(32) if kind == "wrong_issuer" else env.app[SECRET], person, env.now
    )
    if kind == "empty":
        raw = ""
    if kind == "duplicate":
        raw += "&auth_date=" + str(env.now)
    if kind == "changed":
        raw = raw.replace("demo_ilya", "other_ilya")
    data = await env.req("POST", "/session", {"initData": raw}, status=401)
    assert data["code"] == "BAD_INIT"
    assert await env.scalar("SELECT count(*) FROM sessions") == 0


async def test_session_origin_csrf_and_age(env):
    a = await env.actor()
    v = (await a.get())["me"]["version"]
    b = {"version": v, "action": "start"}
    for extra in (
        {"Origin": "https://other.invalid"},
        {"Origin": "null"},
        {"X-CSRF-Token": ""},
        {"X-CSRF-Token": "wrong"},
    ):
        await env.req("POST", REG, b, {**a.h, "Idempotency-Key": uuid4().hex, **extra}, 403)
    await env.req("POST", REG, b, a.h, 422)
    await env.req("GET", "/bootstrap?user_id=1", headers=a.h, status=422)
    assert (await a.get())["stage"] == "intro"
    env.now += auth.SESSION_TTL - 1
    await a.get()
    env.now += 1
    await a.get(status=401)
    await a.cmd(REG, b, 401)
    assert (await (await env.actor()).get())["stage"] == "intro"


async def test_same_id_preserves_profile_when_telegram_username_and_display_change(env):
    a = await env.actor("member")
    old = (await a.get())["me"]
    updated = await env.actor("member", username="test_other", first_name="Смена")
    new = (await updated.get())["me"]
    assert a.uid == updated.uid and old["profile"] == new["profile"] and new["username"] == "test_other"
    clear = await env.actor("member", username=None)
    assert (await clear.get())["rights"]["member"]
    assert not (await clear.get())["me"]["username"]


async def test_missing_nick_and_both_rechecks(env):
    a = await env.actor("missing")
    b = await a.enroll()
    assert b["stage"] == "username" and b["match"] is None
    await a.cmd(
        REG,
        {"action": "submit", "scenario": "manual", "version": b["me"]["version"], "data": FORM},
        409,
    )
    assert (await (await env.actor("missing")).get())["stage"] == "username"
    fixed = await env.actor("missing", username="new_test")
    assert a.uid == fixed.uid and (await fixed.get())["stage"] == "manual"


async def test_rules_history_mandatory_and_optional_consent(env):
    m, s = await env.actor("member"), await env.actor("senior")
    original = (await m.get())["rules"]
    assert {d["id"] for d in original} == {"equipment", "626", "628"}
    path = "/settings/rules/626"
    publication = {"version": 1, "summary": "Тест", "body": "Новая редакция", "required": False}
    await m.cmd(path, publication, 403)
    await s.cmd(path, publication)
    assert (await m.get())["stage"] == "member"
    await s.cmd(path, publication, 409)
    await s.cmd(path, {**publication, "version": 2, "required": True})
    b = await m.get()
    assert b["stage"] == "rules" and not b["rights"]["member"]
    await s.get("/settings", 403)
    await m.cmd(
        REG,
        {
            "action": "accept",
            "version": b["me"]["version"],
            "versions": {r["id"]: r["version"] for r in original},
        },
        409,
    )
    for user in (s, m):
        b = await user.get()
        await user.cmd(
            REG,
            {
                "action": "accept",
                "version": b["me"]["version"],
                "versions": {r["id"]: r["version"] for r in b["rules"]},
            },
        )
        assert (await user.get())["stage"] == "member"
    assert await env.scalar("SELECT count(*) FROM consents WHERE user_id=?", m.uid) == 4
    docs = (await s.get("/settings"))["documents"]
    assert len(docs) == 5 and next(d for d in docs if d["version"] == 3)["author"]


async def test_exact_match_rechecked_before_confirm(env):
    a, s = await env.actor("auto"), await env.actor("senior")
    b = await a.enroll()
    assert b["stage"] == "match" and b["me"]["profile"] is None
    original = {"action": "confirm", "version": b["me"]["version"], "matchToken": b["match"]["token"]}
    table = await s.get("/test-table")
    next(r for r in table["data"]["rows"] if r[0] == "r11")[4] = "Иван"
    await s.cmd("/test-table", table, method="PUT")
    await a.cmd(REG, original, 409)
    b = await a.get()
    assert b["match"]["data"]["first"] == "Иван"
    key = uuid4().hex
    b = {**original, "matchToken": b["match"]["token"]}
    r = await a.cmd(REG, b, key=key)
    assert r == await a.cmd(REG, b, key=key)
    await a.cmd(REG, b, 409)
    after = await a.get()
    assert after["stage"] == "member" and after["me"]["source"] == "sheet"
    assert after["me"]["profile"]["org"] == ["СО", "ССФ"] and not after["rights"]["special"]


@pytest.mark.parametrize("scenario", ["nick", "duplicate", "new"])
async def test_unreliable_no_foreign_fields_or_escalation(env, scenario):
    a = await env.actor(scenario)
    b = await a.enroll()
    assert not b["match"] and b["stage"] == "manual"
    assert not any(name in str(b) for name in ("Чужакова", "Горный", "Клёнов"))
    for data in (
        {**FORM, "staff": "senior"},
        {**FORM, "username": "demo_anna"},
        {**FORM, "head": True},
        {**FORM, "level": "production"},
        {**FORM, "mediaTech": True},
        {**FORM, "telegram_id": 1},
    ):
        await a.cmd(
            REG,
            {"version": b["me"]["version"], "action": "submit", "scenario": "manual", "data": data},
            422,
        )
    assert not (await a.get())["rights"]["special"]


async def test_form_errors_unicode_normalization_conditional_fields(env):
    a = await env.actor()
    b = await a.enroll()
    base = {"version": b["me"]["version"], "action": "submit", "scenario": "manual"}
    err = await a.cmd(
        REG, {**base, "data": {"last": "  ", "first": "12345", "middle": "!!!", "org": []}}, 422
    )
    assert set(err["fields"]) == {"first", "last", "middle", "org", "level"}
    err = await a.cmd(
        REG, {**base, "data": {**FORM, "org": ["Media BMSTU", "Другая"], "unit": []}}, 422
    )
    assert set(err["fields"]) == {"unit", "other"}
    await a.cmd(
        REG,
        {
            **base,
            "data": {
                **FORM,
                "first": "  Anne    Marie  ",
                "last": "李",
                "org": ["СО"],
                "other": "скрыто",
            },
        },
    )
    d = (await a.get())["application"]["data"]
    assert d == {"first": "Anne Marie", "last": "李", "org": ["СО"], "level": "СО/ССФ"}


async def test_late_never_auto_verifies_and_reminders_are_unique(env):
    author = await env.actor()
    info = await author.submit()
    b = await author.get()
    assert b["application"]["dueAt"] == iso(FIRST + 12 * 3600)
    env.now += 12 * 3600
    await asyncio.gather(env.tick(), env.tick())
    author = await env.actor()
    b = await author.get()
    assert b["application"]["late"] and b["stage"] == "waiting" and not b["me"]["verified"]
    assert await env.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'late:%'") == 2
    await author.cmd(REG, {"action": "confirm", "version": b["me"]["version"]}, 409)
    assert (await author.get())["application"]["number"] == info["number"]
    env.now += 180 * 60
    await env.tick()
    assert await env.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'late:%'") == 4


async def test_denial_resubmit_approval_does_not_infer_staff(env):
    a, s = await env.actor(), await env.actor("senior")
    response = await a.submit({**FORM, "unit": ["Прод"], "level": "Активист"})
    p = f"/applications/{response['number']}/actions"
    await s.cmd(p, {"action": "approve", "version": 1}, 422)
    await s.cmd(p, {"action": "reject", "version": 1, "reason": " "}, 422)
    await s.cmd(p, {"action": "reject", "version": 1, "reason": "Проверь отдел", "fields": ["unit"]})
    app = (await a.get())["application"]
    assert app["status"] == "rejected" and not (await a.get())["rights"]["member"]
    await a.cmd(p, {"action": "resubmit", "version": app["version"], "data": app["data"]}, 422)
    posted = await a.cmd(
        p,
        {
            "action": "resubmit",
            "version": app["version"],
            "data": app["data"],
            "explanation": "Это мой отдел",
        },
    )
    reviewed = await s.get(f"/applications/{response['number']}")
    assert reviewed["version"] == posted["version"]
    await s.cmd(
        p,
        {
            "action": "approve",
            "version": posted["version"],
            "level": "Стажёр",
            "reason": "Проверено",
            "reviewToken": reviewed["matches"]["reviewToken"],
        },
    )
    after = await a.get()
    assert len(after["application"]["history"]) == 2 and after["application"]["number"] == app["number"]
    assert after["me"]["profile"]["level"] == "Стажёр"
    assert not after["rights"]["admin"] and not after["rights"]["special"]
    assert "Проверено" not in json.dumps(after["application"], ensure_ascii=False)


async def test_versioned_profile_change_and_table_refresh(env):
    a, s = await env.actor("member"), await env.actor("senior")
    b = await a.get()
    data = {**b["me"]["profile"], "first": "Светлана"}
    await a.cmd("/me/changes", {"version": 1, "data": data}, 422)
    data.pop("level")
    change = await a.cmd("/me/changes", {"version": 1, "data": data})
    t = await s.get("/test-table")
    next(r for r in t["data"]["rows"] if r[0] == "r10")[8] = "Стажёр"
    await s.cmd("/test-table", t, method="PUT")
    await s.cmd("/sync", {})
    p = f"/applications/{change['number']}/actions"
    await s.cmd(p, {"action": "approve", "version": 1, "reason": "Проверено"}, 409)
    b = await a.get()
    assert b["application"]["stale"] and b["me"]["profile"]["level"] == "Стажёр"
    revised = await a.cmd(
        p,
        {"action": "resubmit", "data": data, "version": 1, "profileVersion": b["me"]["profileVersion"]},
    )
    await s.cmd(p, {"action": "approve", "version": revised["version"], "reason": "Проверено"})
    await s.cmd("/sync", {})
    profile = (await a.get())["me"]["profile"]
    assert profile["first"] == "Светлана" and profile["level"] == "Стажёр"


async def test_role_changes_keep_previous_level_and_start_page_permissions(env):
    s, admin, p = await env.actor("senior"), await env.actor("admin"), await env.actor("member")
    await admin.manage(p, {"action": "rights", "staff": "admin", "mediaTech": True, "head": False}, 403)
    await p.cmd("/me/preferences", {"version": 1, "start": "people"}, 403, method="PUT")
    await s.manage(p, {"action": "rights", "staff": "admin", "mediaTech": False, "head": False})
    b = await p.get()
    assert b["rights"]["special"] and b["rights"]["admin"] and b["me"]["mediaTech"]
    await p.cmd("/me/preferences", {"version": b["me"]["version"], "start": "people"}, method="PUT")
    assert (await (await env.actor("member")).get())["me"]["start"] == "people"
    await s.manage(p, {"action": "rights", "staff": "admin", "mediaTech": False, "head": True})
    b = await p.get()
    assert b["rights"]["special"] and b["me"]["label"] == "Глава"
    await s.manage(p, {"action": "rights", "staff": "admin", "mediaTech": False, "head": False})
    b = await p.get()
    assert b["me"]["label"] == "Активист" and b["rights"]["admin"] and b["rights"]["special"]
    await s.manage(p, {"action": "rights", "staff": "none", "mediaTech": False, "head": False})
    assert (await p.get())["me"]["start"] == "home"
    await p.get("/people", 403)
    await s.manage(p, {"action": "rights", "staff": "none", "mediaTech": True, "head": False}, 422)


async def test_restrictions_expiry_archive_and_manual_level(env):
    s, h, m = await env.actor("senior"), await env.actor("head"), await env.actor("manual")
    await s.manage(h, {"action": "level", "level": "Активист"}, 403)
    await s.manage(m, {"action": "level", "level": "Активист"}, 422)
    assert (await m.get())["me"]["label"] == "СО/ССФ"
    await s.manage(
        h, {"action": "restrict", "scopes": ["equipment", "626"], "until": iso(env.now + 90)}
    )
    b = await h.get()
    assert not b["rights"]["special"] and len(b["me"]["restrictions"]) == 2
    await s.manage(h, {"action": "lift", "restriction": b["me"]["restrictions"][0]["id"]})
    assert (await h.get())["rights"]["special"]
    env.now += 90
    await asyncio.gather(env.tick(), h.get(), env.tick())
    assert not (await h.get())["me"]["restrictions"]
    assert await env.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'expired:%'") == 1
    await s.manage(h, {"action": "archive"})
    assert (await h.get())["stage"] == "locked"
    await s.manage(h, {"action": "restore"})
    b = await h.get()
    assert b["stage"] == "member" and not b["me"]["head"] and b["me"]["label"] == "Стажёр"


async def test_configuration_next_open_shared_contacts_and_service_modes(env):
    new, s = await env.actor(), await env.actor("senior")
    await new.submit()
    contacts = [{"name": "Икс", "username": "demo_x"}, {"name": "Игрек", "username": "demo_y"}]
    await s.settings({"contacts": contacts})
    assert (await new.get())["config"]["contacts"] == contacts
    await s.settings({"contacts": []})
    b = await new.get()
    assert not b["config"]["contacts"] and b["config"]["fallback"]["username"]
    await s.settings({"levels": ["production"]}, 422)
    modes = (await s.get("/settings"))["data"]["modes"]
    modes["service"] = {
        "mode": "admin",
        "reason": "Пауза",
        "from": iso(env.now + 15),
        "until": iso(env.now + 90),
    }
    await s.settings({"modes": modes})
    assert (await new.get())["stage"] == "waiting"
    env.now += 15
    assert (await new.get())["stage"] == "locked"
    await s.get("/settings")
    env.now += 75
    assert (await new.get())["stage"] == "waiting"
    await env.app[STORE].call(
        lambda c: c.sql("INSERT INTO maintenance VALUES(1,?,?)", "Тест", c.now + 60)
    )
    assert (await s.get())["stage"] == "maintenance"
    await s.get("/people", 503)
    await s.cmd("/sync", {}, 503)
    env.now += 60
    await s.get("/settings")


async def test_excluded_public_routes_do_not_exist(env):
    a = await env.actor("senior")
    for route in (
        "bookings",
        "catalog",
        "models",
        "studios",
        "media-trip",
        "migrateold",
        "users/search",
        "digest",
        "addadmin",
        "deladmin",
    ):
        await a.get("/" + route, 404)
        await a.cmd("/" + route, {}, 404)
    for route in (
        "/.env",
        "/app/http.py",
        "/var/foundation.sqlite",
        "/fixtures/actors.json",
        "/prototype/",
        "/obob",
        "/api/v2/me",
        "/guide/other.sqlite",
        "/guide/.env",
    ):
        assert (await env.client.get(route)).status == 404


async def test_output_shapes_documented_by_openapi(env):
    spec = json.loads((ROOT / "docs/openapi.json").read_text())
    a = await env.actor("senior")
    for path in (
        "/bootstrap",
        "/registration",
        "/settings",
        "/people",
        "/applications",
        "/changes",
        "/sync",
    ):
        data = await a.get(path)
        doc = spec["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        schema = spec["components"]["schemas"][doc.split("/")[-1]]
        assert not set(schema.get("required", [])) - set(data)
    assert "get" in spec["paths"]["/rental/booking/{number}"]
    assert "post" in spec["paths"]["/rental/bookings"]
    assert not any(p.split("/")[1] in ("booking", "bookings") for p in spec["paths"])
