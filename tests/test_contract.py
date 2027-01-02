"""Reproducible, offline API checks against the actual local HTTP adapter and temporary stores."""

import json
import re
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_foundation import FORM
from test_foundation import env as env
from test_gateway import HEADERS
from test_gateway import tg as tg

from app import BUILD, auth
from app.http import STORE
from tools import backup, contract

SPEC = json.loads(contract.OUTPUT.read_text(encoding="utf-8"))
PATHS = SPEC["paths"]
SCHEMAS = SPEC["components"]["schemas"]


def resolve(node):
    if "$ref" not in node:
        return node
    target = SPEC
    assert node["$ref"].startswith("#/")
    for segment in node["$ref"].split("/")[1:]:
        target = target[segment]
    return target


def check_references(node):
    if isinstance(node, dict):
        resolve(node)
        for value in node.values():
            check_references(value)
    elif isinstance(node, list):
        for value in node:
            check_references(value)


def test_openapi_bytes_routes_and_components():
    assert contract.OUTPUT.read_bytes() == contract.render().encode("utf-8")
    assert SPEC["openapi"] == "3.1.0"
    assert SPEC["servers"] == [{"url": "/api/v3"}]
    assert SPEC["info"]["x-storage-schema"] == len(backup.migrations()) == 33
    assert SPEC["info"]["version"] == BUILD
    check_references(SPEC)
    assert len({re.sub(r"{\w+}", "{}", p) for p in PATHS}) == len(PATHS)
    seen = set()
    for path, methods in PATHS.items():
        for method, op in methods.items():
            assert method in {"get", "post", "put"}
            assert op["operationId"] not in seen
            seen.add(op["operationId"])
            assert op["summary"] and op["x-access"]
            assert "200" in op["responses"]
            for status, response in op["responses"].items():
                schema = resolve(response)["content"]["application/json"]["schema"]
                if status != "200":
                    assert resolve(schema) == SCHEMAS["Error"]
            params = [resolve(p) for p in op["parameters"]]
            assert {p["name"] for p in params if p["in"] == "path" and p["required"]} == set(
                re.findall(r"{(\w+)}", path)
            )
            assert ("requestBody" in op) == (method != "get")
            outside = path in ("/local/launch", "/health")
            if outside:
                assert op["servers"] == [{"url": "/"}]
            else:
                assert "servers" not in op
            auth_required = not outside and path != "/session"
            rules = op.get("security", SPEC["security"])
            if auth_required:
                assert {"cookie": [], "csrf": []} in rules
                assert ({"memory": [], "csrf": []} if method != "get" else {"memory": []}) in rules
            else:
                assert not rules
            headers = {p["name"] for p in params if p["in"] == "header" and p["required"]}
            assert ("Origin" in headers) == (method != "get")
            keyed = (
                method != "get"
                and auth_required
                and path not in ("/planning", "/tasks/query", "/test-roles")
            )
            assert ("Idempotency-Key" in headers) == keyed
            assert op["x-idempotency"] == (
                "reset" if path == "/training/reset" else "receipt" if keyed else "none"
            )
    assert SPEC["components"]["securitySchemes"]["training"]["name"] == "X-Training-Session"
    assert PATHS["/test-roles"]["post"]["security"] == contract.WRITE_AUTH
    assert "trainee" in SCHEMAS["PhoneRole"]["properties"]["actor"]["enum"]
    # Capture both reads and commands. An accidentally dropped extension or page fails even
    # when the generated JSON was committed alongside the generator.
    by_module = Counter(k.split("/")[1] for k, v in PATHS.items() for _ in v)
    assert {
        k: by_module[k]
        for k in (
            "stock",
            "rental",
            "planning",
            "work",
            "tasks",
            "talk",
            "reports",
            "sim",
            "training",
            "backups",
        )
    } == {
        "stock": 16,
        "rental": 18,
        "planning": 1,
        "work": 8,
        "tasks": 11,
        "talk": 28,
        "reports": 43,
        "sim": 18,
        "training": 3,
        "backups": 2,
    }


def lookup(method, path):
    candidates = [
        (p, methods[method])
        for p, methods in PATHS.items()
        if method in methods and re.fullmatch(re.sub(r"{\w+}", "[^/]+", p), path)
    ]
    assert candidates, (method, path)
    # A literal path takes precedence over a templated one such as /talk/{number}.
    return min(candidates, key=lambda pair: pair[0].count("{"))[1]


def matches(value, schema):
    """Check the subset used in this document, without external schema registries."""
    schema = resolve(schema)
    if "anyOf" in schema:
        return any(matches(value, sub) for sub in schema["anyOf"])
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    actual = {
        str: "string",
        bool: "boolean",
        int: "integer",
        float: "number",
        type(None): "null",
        dict: "object",
        list: "array",
    }[type(value)]
    kinds = schema.get("type", [actual])
    if actual not in ([kinds] if isinstance(kinds, str) else kinds):
        return False
    if isinstance(value, dict):
        if len(value) > schema.get("maxProperties", len(value)):
            return False
        props = schema.get("properties", {})
        if not set(schema.get("required", [])) <= value.keys():
            return False
        return all(
            matches(v, props.get(k, schema.get("additionalProperties", {}))) for k, v in value.items()
        )
    if isinstance(value, list):
        return all(matches(v, schema.get("items", {})) for v in value)
    if isinstance(value, str):
        if schema.get("format") == "date-time" and not datetime.fromisoformat(value).tzinfo:
            return False
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return False
        return len(value) <= schema.get("maxLength", len(value))
    if actual == "integer":
        return schema.get("minimum", value) <= value <= schema.get("maximum", value)
    return True


def validate_http(method, path, status, result, body=None):
    operation = lookup(method.lower(), path)
    if status == 200 and method != "GET":
        request = operation["requestBody"]["content"]["application/json"]["schema"]
        assert matches(body, request), (method, path, "request", request)
    response = resolve(operation["responses"][str(status)])["content"]["application/json"]["schema"]
    assert matches(result, response), (method, path, status, response)


@pytest.fixture
async def pilot(env, monkeypatch):
    request = env.req

    async def check(method, path, body=None, headers=None, status=200):
        result = await request(method, path, body, headers, status)
        validate_http(method, path, status, result, body)
        return result

    monkeypatch.setattr(env, "req", check)
    return env


async def test_real_responses_from_all_modules(pilot):
    senior = await pilot.actor("senior")
    member = await pilot.actor("member")
    for path in (
        "/bootstrap",
        "/registration",
        "/changes",
        "/settings",
        "/applications",
        "/people",
        f"/people/{member.uid}",
        "/sync",
        "/test-table",
        "/backups",
        "/stock",
        "/stock/models/1",
        "/stock/units/1",
        "/stock/export",
        "/rental",
        "/rental/mine",
        "/rental/returns",
        "/rental/draft",
        "/rental/kits",
        "/rental/config",
        "/rental/policy",
        "/rental/day/2027-01-05",
        "/rental/refusals",
        "/work/settings",
        "/work/problems",
        "/tasks/desk",
        "/tasks/meta",
        "/tasks/overview",
        "/tasks/state",
        f"/tasks/person/{member.uid}",
        "/talk",
        "/talk/counters",
        "/talk/ask",
        "/talk/settings",
        "/talk/bot",
        "/talk/stats",
        "/talk/broadcasts",
        "/talk/broadcasts/find/1",
        "/talk/broadcasts/selected/1-2-3",
        "/talk/find/61",
        "/reports/inbox",
        "/reports/personal",
        "/reports/personal/morning",
        "/reports/digest",
        "/reports/summary/today",
        "/reports/channel",
        "/reports/reminders",
        "/reports/scores",
        "/reports/scores/export",
        "/reports/scores/export/-/-/-/-/-",
        "/reports/scorestatus",
        "/reports/checks",
        "/reports/deliveries",
        "/reports/stats",
        "/reports/stats/overview/2027-01-01/2027-01-02/all/-/-",
        "/reports/excel/overview/2027-01-01/2027-01-02/all/-/-/2026-12-30/2026-12-31",
        "/sim",
        "/sim/start",
        "/sim/start/studio_626",
        "/sim/chatid",
        "/sim/chatid/group",
        "/sim/forward/channel",
        "/sim/forward/hidden",
        "/sim/test",
        "/sim/backup",
        "/sim/checks",
        "/sim/digest/tomorrow",
        "/sim/scorestatus",
        "/training",
    ):
        await senior.get(path)
    for path, body in (
        ("/sync", {}),
        ("/reports/test", {"sample": "morning"}),
        ("/reports/personal", {"period": "morning"}),
        ("/sim/test", {"sample": "personal"}),
        ("/sim/membersync", {}),
        ("/sim/scoresync", {}),
        ("/talk/bot", {"action": "open", "text": "Как начать?"}),
    ):
        await senior.cmd(path, body)
    q = await member.cmd("/talk/ask", {"topic": "other", "text": "Как начать?", "confirm": True})
    await member.get("/talk/" + str(q["number"]))
    await member.get("/talk/" + str(q["number"]) + "/unread")
    await member.get("/reports/checks", 403)
    await member.get("/rental/booking/9999", 404)


async def test_pilot_21_photo_permissions_work_term_parts_and_cart(pilot):
    from test_rental import order
    from test_talk_media import picture, uri

    senior, member = await pilot.actor("senior"), await pilot.actor("member")
    room = "/rental/studios/626/photo"
    before = await senior.get("/rental/config")
    assert before["photos"]["626"] == {"version": 0, "available": False}
    await senior.cmd(room, {"version": 0, "image": uri(picture())}, method="PUT")
    assert (await member.get(room + "/1"))["image"].startswith("data:image/jpeg;base64,")
    await senior.cmd(room, {"version": 1, "image": None}, method="PUT")
    await member.get(room + "/1", 404)
    await member.get(f"/people/{senior.uid}/photo/1", 404)
    cfg = await senior.get("/work/settings")
    assert cfg["retentionMonths"] == 12
    await senior.cmd(
        "/work/settings", {**cfg, "retentionMonths": 5, "confirmShortening": True}, method="PUT"
    )
    model = (await senior.get("/stock/models/8"))["model"]
    assert model["packageParts"][0]["quantity"] == 2
    when = order("626", day="2027-09-13")
    studio = await member.cmd("/rental/bookings", when)
    cart = {"start": when["start"], "end": when["end"], "items": {"8": 2}}
    result = await member.cmd("/planning", {"kind": "equipment", "view": "cart", **cart})
    assert result["code"] == "TOO_EARLY" and result["opensAt"]
    await member.cmd(
        "/rental/draft",
        {
            "version": 0,
            "data": {**cart, "linked": studio["number"]},
            "studioVersion": studio["version"],
        },
        method="PUT",
    )


async def test_authentication_headers_and_idempotency_exceptions(pilot):
    client = pilot.client
    origin = str(client.make_url("/").origin())
    body = {"actor": "senior"}
    response = await client.post("/local/launch", json=body, headers={"Origin": origin})
    assert response.status == 200
    launch = await response.json()
    validate_http("POST", "/local/launch", 200, launch, body)
    response = await client.post("/api/v3/session", json=launch, headers={"Origin": origin})
    assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
    session = await response.json()
    validate_http("POST", "/session", 200, session, launch)
    assert "token" not in session
    cookie = response.cookies[auth.COOKIE]
    assert cookie["secure"] and cookie["httponly"] and cookie["samesite"] == "None"
    headers = {"Cookie": auth.COOKIE + "=" + cookie.value}
    await pilot.req("GET", "/bootstrap", headers=headers, status=403)
    headers["X-CSRF-Token"] = session["csrf"]
    await pilot.req("GET", "/bootstrap", headers=headers)
    await pilot.req("GET", "/bootstrap", status=401)
    await pilot.req("POST", "/session", {"initData": "invalid"}, status=401)
    s = await pilot.actor("senior")
    bearer = {"Authorization": s.h["Authorization"]}
    await pilot.req("GET", "/bootstrap", headers=bearer)
    for path, body in (("/planning", {"kind": "equipment"}), ("/tasks/query", {"view": "orders"})):
        await pilot.req("POST", path, body, headers=bearer, status=403)
        await pilot.req("POST", path, body, headers=s.h)
        key = uuid4().hex
        await s.cmd(path, body, key=key)
        await s.get("/operations/" + key, 404)
    await pilot.req("POST", "/sync", {}, headers=s.h, status=422)
    key = uuid4().hex
    res = await s.cmd("/sync", {}, key=key)
    assert res == await s.cmd("/sync", {}, key=key) == await s.get("/operations/" + key)
    await s.cmd("/sim/scoresync", {}, 409, key=key)
    await s.cmd("/reports/test", {"sample": "x" * (128 * 1024)}, 413)
    foreign = await pilot.actor("second")
    await foreign.get("/operations/" + key, 404)


async def test_legacy_registration_and_real_card_versions(pilot):
    pilot.now = int(datetime(2027, 1, 5, 11, tzinfo=UTC).timestamp())
    candidate = await pilot.actor("new")
    senior = await pilot.actor("senior")
    ready = await candidate.enroll()
    draft = await candidate.get("/registration/drafts/manual")
    await candidate.cmd("/registration/drafts/manual", {**draft, "data": FORM}, method="PUT")
    a = await candidate.cmd(
        "/registration/actions",
        {"action": "submit", "version": ready["me"]["version"], "scenario": "manual", "data": FORM},
    )
    await senior.get("/applications")
    await senior.get("/applications/" + str(a["number"]))
    await candidate.get("/applications/" + str(a["number"]))
    member = await pilot.actor("member")
    boot = await member.get()
    booking = await member.cmd(
        "/rental/bookings",
        {
            "kind": "equipment",
            "title": "Учебная заявка",
            "items": {"3": 1},
            "org": boot["me"]["profile"]["org"][0],
            "start": "2027-01-06T14:00:00+03:00",
            "end": "2027-01-06T17:00:00+03:00",
        },
    )
    path = "/rental/booking/" + str(booking["number"])
    await member.get(path)
    await senior.get(path)
    await member.get("/rental")
    await member.get("/rental/mine")
    await member.cmd("/planning", {"view": "mine"})
    await member.get("/talk/chat/" + str(booking["number"]))
    await member.get("/work/" + str(booking["number"]))
    await senior.get("/work/" + str(booking["number"]))
    stale = {"action": "cancel", "version": 0, "reason": "Проверка"}
    await member.cmd(path, stale, 409)
    await member.cmd(path, {**stale, "version": booking["version"]})


async def test_training_reset_invalidates_the_old_session(pilot, monkeypatch):
    monkeypatch.setattr(backup, "VAR", pilot.app[STORE].path.parent)
    s = await pilot.actor("senior")
    await s.cmd("/backups", {})
    await s.cmd("/sim/backup", {})
    await s.get("/backups")
    state = await s.get("/training")
    assert state["resettable"]
    result = await s.cmd("/training/reset", {"version": state["version"], "confirm": True})
    assert result["fresh"] is True
    await s.get("/bootstrap", 401)


async def test_paginated_planning_does_not_confuse_cart_items_with_page_rows(pilot):
    member = await pilot.actor("member")
    filters = {"kind": "equipment", "view": "catalog", "page": 0}
    page = await member.cmd("/planning", filters)
    catalog = page["catalog"]
    assert catalog["page"] == 0 and catalog["size"] > 0 and catalog["ids"]
    assert catalog["ids"] == [m["id"] for m in page["models"]]
    selected = catalog["ids"][0]
    cart = {str(selected): 1}
    narrow = await member.cmd("/planning", {**filters, "q": "НетТакогоНазвания", "items": cart})
    assert narrow["catalog"]["ids"] == [] and [m["id"] for m in narrow["models"]] == [selected]
    for view in ("kits", "cart"):
        rows = await member.cmd("/planning", {"kind": "equipment", "view": view, "items": cart})
        assert "catalog" not in rows and selected in {m["id"] for m in rows["models"]}
    await member.cmd("/planning", {**filters, "model": selected}, 422)
    details = await member.cmd("/planning", {"kind": "equipment", "model": selected})
    assert "catalog" not in details and details["models"][0]["id"] == selected


async def test_health_is_on_the_gateway_root_only(tg, pilot):
    _, client, _, _ = tg
    response = await client.get("/health", headers=HEADERS)
    assert response.status == 200
    validate_http("GET", "/health", 200, await response.json())
    assert (await client.post("/local/launch", json={"actor": "senior"}, headers=HEADERS)).status == 404
    assert (await pilot.client.get("/health")).status == 404
