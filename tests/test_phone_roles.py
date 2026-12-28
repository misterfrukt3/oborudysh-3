"""A signed test guest and a separate training database. Only the loopback TestServer is used."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_gateway import HEADERS, NOW, ORIGIN, USER, FakeBot, tg_login
from test_independent_access import DECISION, FORM, REGISTER, accept_rules

from app import auth, people
from app.common import Problem
from app.http import STORE, create_app
from app.phone import PhoneRoles
from app.telegram import Gateway, activate, admit, next_message
from tools import backup

API = "/api/v3"
SWITCH = "/test-roles"
TRAINING = "X-Training-Session"


class Session:
    def __init__(self, client, headers):
        self.client = client
        self.headers = headers

    def child(self, token):
        return Session(self.client, {**self.headers, TRAINING: token})

    async def request(self, path, body=None, *, expected=200, key=None, method=None):
        headers = self.headers.copy()
        if body is not None:
            headers["Idempotency-Key"] = key or uuid4().hex
        async with self.client.request(
            method or ("GET" if body is None else "POST"),
            API + path,
            headers=headers,
            json=body,
            allow_redirects=False,
        ) as res:
            assert res.status == expected, (path, res.status, expected)
            payload = await res.json()
            if expected >= 400:
                assert "session" not in payload and "boot" not in payload and "me" not in payload
            return payload

    async def get(self, path="/bootstrap", expected=200):
        return await self.request(path, expected=expected)

    async def write(self, path, data, *, key=None, expected=200):
        return await self.request(path, data, expected=expected, key=key)

    async def select(self, actor, **extra):
        result = await self.write(SWITCH, {"actor": actor, **extra})
        assert result["boot"]["phoneRole"] == actor
        token = result["session"]
        assert isinstance(token, str) and bool(token) == (actor != "self")
        child = self.child(token) if token else self
        current = await child.get()
        assert current["phoneRole"] == actor
        assert current["me"]["id"] == result["boot"]["me"]["id"]
        assert current["rights"] == result["boot"]["rights"]
        return child


async def login(t, person=USER):
    session = await tg_login(t.gateway, t.client, person)
    return Session(
        t.client,
        {
            **HEADERS,
            "Authorization": "Bearer " + session["token"],
            "X-CSRF-Token": session["csrf"],
        },
    )


@pytest.fixture
async def phone(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    path = tmp_path / "test.sqlite"
    roles = PhoneRoles(path.parent)
    g = Gateway(origin=ORIGIN)
    t = SimpleNamespace(roles=roles, gateway=g, now=NOW)
    app = create_app(path, gateway=g, phone=roles, clock=lambda: t.now, background=False)
    t.store = app[STORE]
    async with TestClient(TestServer(app)) as client:
        t.client = client
        bot = FakeBot()
        await t.store.call(activate, bot.id)
        g.bot, g.bot_name, g.live = bot, "unit_test_bot", True
        assert await t.store.call(admit, USER, "manual")
        t.parent = await login(t)
        try:
            yield t
        finally:
            await roles.disable()


async def submit(account, first, key=None):
    form = await accept_rules(account)
    assert form["stage"] == "manual"
    return await account.write(
        REGISTER,
        {
            "action": "submit",
            "scenario": "manual",
            "version": form["me"]["version"],
            "data": {**FORM, "first": first},
        },
        key=key,
    )


async def approve(senior, number):
    path = f"/applications/{number}"
    card = await senior.get(path)
    await senior.write(
        path + "/actions",
        {
            **DECISION,
            "version": card["version"],
            "reviewToken": card["matches"]["reviewToken"],
        },
    )


async def local_review(t, number):
    app = create_app(t.store.path, demo=True, reviewer=True, background=False, clock=lambda: t.now)
    async with TestClient(TestServer(app)) as client:
        headers = {"Origin": str(client.make_url("/").origin())}
        launch = await client.post("/local/launch", headers=headers, json={"actor": "senior"})
        assert launch.status == 200
        response = await client.post(
            API + "/session", headers=headers, json={**await launch.json(), "transport": "memory"}
        )
        assert response.status == 200
        auth_data = await response.json()
        headers.update(
            {"Authorization": "Bearer " + auth_data["token"], "X-CSRF-Token": auth_data["csrf"]}
        )
        await approve(Session(client, headers), number)


async def test_mac_grant_by_application_is_scoped_to_its_author(phone):
    p = phone.parent
    other = {**USER, "id": USER["id"] + 1, "username": "demo_visiting"}
    assert await phone.store.call(admit, other, "manual")
    guest = await login(phone, other)
    await submit(guest, "Елена")
    mine = await submit(p, "Олег")
    for path in ("/bootstrap", "/changes"):
        assert "phoneRole" not in await p.get(path)
    await p.write(SWITCH, {"actor": "senior"}, expected=404)
    with pytest.raises(Problem) as pending:
        await phone.roles.grant(phone.store, mine["number"])
    assert pending.value.status == 404
    await local_review(phone, mine["number"])
    assert (await p.get())["rights"]["member"]
    await phone.roles.grant(phone.store, mine["number"])
    for path in ("/bootstrap", "/changes"):
        assert (await p.get(path))["phoneRole"] == "self"
        assert "phoneRole" not in await guest.get(path)
    await guest.write(SWITCH, {"actor": "senior"}, expected=404)
    senior = await p.select("senior")
    assert (await senior.get())["rights"]["senior"]
    assert not (await p.get())["rights"]["admin"]
    async with phone.client.post("/local/launch", headers=HEADERS, json={"actor": "senior"}) as res:
        assert res.status == 404


async def test_phone_role_requires_both_sessions_and_original_csrf(phone):
    await phone.roles.enable(phone.store, USER["id"])
    p = phone.parent
    no_csrf = Session(phone.client, {k: v for k, v in p.headers.items() if k != "X-CSRF-Token"})
    await no_csrf.write(SWITCH, {"actor": "senior"}, expected=403)
    senior = await p.select("senior")
    token = senior.headers[TRAINING]
    await Session(phone.client, HEADERS).child(token).get("/people", 401)
    await no_csrf.child(token).write(
        "/training/advance", {"version": 1, "target": "hour"}, expected=403
    )
    other = {**USER, "id": USER["id"] + 2, "username": "demo_visiting"}
    assert await phone.store.call(admit, other, "manual")
    guest = await login(phone, other)
    await guest.child(token).get("/people", 401)
    assert (await senior.get("/training"))["offset"] == 0
    await p.get("/people", 403)
    await p.get("/training", 404)
    await p.child(uuid4().hex).get("/bootstrap", 401)


async def test_two_webviews_share_a_scenario_but_not_role_credentials(phone):
    await phone.roles.enable(phone.store, USER["id"])
    init = auth.sign_fixture(phone.gateway.bot.token, USER, NOW)
    async with phone.client.post(
        API + "/session", headers=HEADERS, json={"initData": init, "transport": "cookie"}
    ) as response:
        assert response.status == 200
        cookie = response.cookies[auth.COOKIE].value
        session = await response.json()
    headers = {
        **HEADERS,
        "Cookie": auth.COOKIE + "=" + cookie,
        "X-CSRF-Token": session["csrf"],
    }
    other_window = Session(phone.client, headers)
    guest = await phone.parent.select("member")
    senior = await other_window.select("senior")
    await guest.get("/applications", 403)
    await senior.get("/applications")
    await phone.parent.child(senior.headers[TRAINING]).get("/applications", 403)
    await other_window.child(guest.headers[TRAINING]).get("/bootstrap", 403)
    stale = Session(
        phone.client, {**senior.headers, "X-CSRF-Token": phone.parent.headers["X-CSRF-Token"]}
    )
    await stale.get("/bootstrap", 403)
    state = await senior.get("/training")
    await senior.write("/training/advance", {"version": state["version"], "target": "hour"})
    assert (await guest.get())["training"]["offset"] == 3600
    await other_window.select("self")
    await senior.get("/changes", 401)
    assert (await guest.get("/changes"))["phoneRole"] == "member"


@pytest.mark.parametrize("restriction", ["archive", "account"])
async def test_parent_access_is_rechecked_for_both_open_and_new_roles(phone, restriction):
    await phone.roles.enable(phone.store, USER["id"])
    session = await phone.parent.select("senior")
    uid = (await phone.parent.get())["me"]["id"]

    def revoke(c):
        if restriction == "archive":
            c.sql("UPDATE users SET archived=? WHERE id=?", c.now, uid)
        else:
            c.sql(
                "INSERT INTO restrictions(user_id,scope,reason,created,actor) VALUES(?,'account','Проверка',?,?)",
                uid,
                c.now,
                uid,
            )

    await phone.store.call(revoke)
    await session.get("/changes", 401)
    await phone.parent.write(SWITCH, {"actor": "senior"}, expected=404)
    assert "phoneRole" not in await phone.parent.get()


async def test_local_revoke_waits_for_current_commit_and_delivery(phone, monkeypatch):
    from app import service

    await phone.roles.enable(phone.store, USER["id"])
    session = await phone.parent.select("senior")
    state = await session.get("/training")
    writing = asyncio.Event()
    release = asyncio.Event()
    original = phone.roles.room.call

    async def pause(func, *args):
        data = await original(func, *args)
        if func is service.execute and args[4] == "training/advance":
            writing.set()
            await release.wait()
        return data

    monkeypatch.setattr(phone.roles.room, "call", pause)
    operation = asyncio.create_task(
        session.write("/training/advance", {"version": state["version"], "target": "hour"})
    )
    await asyncio.wait_for(writing.wait(), 3)
    revoke = asyncio.create_task(phone.roles.disable())
    try:
        await asyncio.sleep(0)
        assert not revoke.done()
    finally:
        release.set()
    await asyncio.gather(operation, revoke)
    assert phone.roles.room is None
    await session.get("/changes", 401)


async def test_role_matrix_and_return_to_original_profile(phone):
    await phone.roles.enable(phone.store, USER["id"])
    p = phone.parent
    before = await p.get()
    previous = None
    ids = set()
    for alias, staff, special in (
        ("member", "none", False),
        ("trainee", "none", False),
        ("manual", "none", False),
        ("head", "none", True),
        ("tech", "admin", True),
        ("admin", "admin", False),
        ("second", "senior", False),
        ("senior", "senior", False),
    ):
        current = await p.select(alias)
        boot = await current.get()
        assert boot["stage"] == "member"
        assert boot["me"]["staff"] == staff
        assert boot["me"]["head"] is (alias == "head")
        assert boot["me"]["mediaTech"] is (alias == "tech")
        assert boot["rights"]["special"] is special
        assert boot["rights"]["senior"] is (staff == "senior")
        assert boot["rights"]["admin"] is (staff != "none")
        assert boot["me"]["id"] not in ids
        ids.add(boot["me"]["id"])
        changes = await current.get("/changes")
        assert changes["uid"] == boot["me"]["id"] and changes["phoneRole"] == alias
        await current.get("/applications", 200 if staff == "senior" else 403)
        if previous:
            await previous.get("/changes", 401)
        previous = current
    back = await p.select("self")
    await previous.get("/people", 401)
    after = await back.get()
    for field in ("stage", "me", "rights", "application", "inbox"):
        assert before[field] == after[field]
    assert "training" not in after


async def test_registration_modes_reopen_and_expired_init(phone):
    await phone.roles.enable(phone.store, USER["id"])
    p = phone.parent
    for alias in ("anna", "trainee", "new", "nick", "duplicate", "auto"):
        actor = await p.select(alias)
        assert not (await actor.get())["rights"]["admin"]
    missing = await p.select("missing")
    first = await accept_rules(missing)
    assert first["stage"] == "username"
    corrected = await p.select("missing", found=True)
    again = await corrected.get()
    assert again["me"]["id"] == first["me"]["id"]
    assert again["me"]["username"] and again["stage"] != "username"
    bad = await p.write(SWITCH, {"actor": "expired"}, expected=401)
    assert bad["code"] == "EXPIRED_INIT"
    assert (await p.get())["stage"] == "intro"


async def test_same_application_number_and_receipt_key_are_isolated(phone):
    p = phone.parent
    key = uuid4().hex
    original = await submit(p, "Антон", key)
    await phone.roles.enable(phone.store, USER["id"])
    before = await p.get()
    author = await p.select("new")
    fiction = await submit(author, "Кирилл", key)
    assert fiction["number"] == original["number"]
    path = f"/applications/{fiction['number']}"
    assert (await author.get(path))["data"]["first"] == "Кирилл"
    assert (await p.get(path))["data"]["first"] == "Антон"
    senior = await p.select("senior")
    await author.get(path, 401)
    await senior.get("/operations/" + key, 404)
    card = await senior.get(path)
    assert card["data"]["first"] == "Кирилл"
    await approve(senior, fiction["number"])
    reopened = await p.select("new")
    verified = await reopened.get()
    assert verified["stage"] == "member" and verified["me"]["profile"]["first"] == "Кирилл"
    assert verified["inbox"]
    assert await reopened.get("/operations/" + key) == fiction
    assert (await p.get())["application"] == before["application"]
    assert (await p.get(path))["status"] == "pending"
    assert await p.get("/operations/" + key) == original


async def test_training_booking_approval_issue_and_notifications_use_only_local_data(phone):
    await phone.roles.enable(phone.store, USER["id"])
    p = phone.parent
    author = await p.select("member")
    initial = await author.get()
    now = datetime.fromisoformat(initial["now"]).astimezone(timezone(timedelta(hours=3)))
    day = now.date() + timedelta(days=2 if now.weekday() == 5 else 1)
    r = await author.write(
        "/rental/bookings",
        {
            "kind": "equipment",
            "title": "Учебная съёмка",
            "org": "Media BMSTU",
            "items": {"1": 1},
            "start": f"{day}T14:00:00+03:00",
            "end": f"{day}T16:00:00+03:00",
        },
    )
    path = f"/rental/booking/{r['number']}"
    work = f"/work/{r['number']}"
    other = await p.select("head")
    await other.get(path, 404)
    await other.get(work, 404)
    admin = await p.select("admin")
    booking = await admin.get(path)
    await admin.write(path, {"action": "approve_take", "version": booking["version"]})
    senior = await p.select("senior")
    timeline = await senior.get("/training")
    await senior.write(
        "/training/advance", {"version": timeline["version"], "target": f"start-{r['number']}"}
    )
    admin = await p.select("admin")
    session = await admin.get(work)
    assert "issue" in session["actions"]
    device = next(m for m in session["models"] if m["id"] == 1)["units"][0]
    await admin.write(
        work,
        {
            "action": "issue",
            "version": session["version"],
            "units": [{"id": device["id"], "number": device["number"], "model": 1}],
        },
    )
    author = await p.select("member")
    assert (await author.get(path))["status"] == "issued"
    assert (await author.get(work))["held"][0]["number"] == device["number"]
    assert (await author.get())["inbox"]
    assert await phone.store.call(next_message) is None
    for table in ("bookings", "holdings", "outbox", "applications"):
        assert await phone.store.call(lambda c, t=table: c.one(f"SELECT count(*) FROM {t}")[0]) == 0
    assert not phone.gateway.bot.messages and not phone.gateway.bot.menu
    assert (await p.get())["now"] == initial["now"]


async def test_training_reset_invalidates_scenario_without_revoking_parent(phone):
    await phone.roles.enable(phone.store, USER["id"])
    p = phone.parent
    senior = await p.select("senior")
    generation = (await senior.get())["training"]["generation"]
    setup = await senior.get("/training")
    assert setup["resettable"]
    await senior.write("/training/advance", {"version": setup["version"], "target": "hour"})
    await senior.write("/sim/test", {"sample": "studio"})
    assert len((await senior.get("/reports/inbox"))["messages"]) == 1
    row = await senior.get("/training")
    assert row["offset"] == 3600
    cleared = await senior.write("/training/reset", {"version": row["version"], "confirm": True})
    assert cleared["fresh"]
    await senior.get("/changes", 401)
    assert (await p.get())["phoneRole"] == "self"
    restored = await p.select("senior")
    assert (await restored.get())["training"]["generation"] != generation
    assert (await restored.get("/training"))["offset"] == 0
    assert not (await restored.get("/reports/inbox"))["messages"]
    assert not phone.gateway.bot.messages and await phone.store.call(next_message) is None


async def test_disable_and_parent_expiry_revoke_existing_windows(phone):
    p = phone.parent
    await phone.roles.enable(phone.store, USER["id"])
    senior = await p.select("senior")
    await phone.roles.disable()
    await senior.get("/bootstrap", 401)
    await p.write(SWITCH, {"actor": "member"}, expected=404)
    assert "phoneRole" not in await p.get("/changes")
    await phone.roles.enable(phone.store, USER["id"])
    again = await p.select("senior")
    await senior.get("/bootstrap", 401)
    phone.now += auth.SESSION_TTL + 1
    await p.get("/bootstrap", 401)
    await again.get("/applications", 401)
    await p.write(SWITCH, {"actor": "self"}, expected=401)


async def test_restart_keeps_only_the_selected_host_account_and_training_data(phone):
    await phone.roles.enable(phone.store, USER["id"])
    session = await phone.parent.select("senior")
    original = (await session.get())["training"]["generation"]
    state = await session.get("/training")
    await session.write("/training/advance", {"version": state["version"], "target": "hour"})
    await phone.roles.shutdown()
    file = phone.roles.file
    assert file.stat().st_mode & 0o777 == 0o600
    restarted = PhoneRoles(file.parent)
    assert restarted.owner == phone.roles.owner
    assert restarted.room is None
    local = SimpleNamespace(roles=restarted, gateway=phone.gateway, now=phone.now)
    app = create_app(
        phone.store.path,
        gateway=phone.gateway,
        phone=restarted,
        clock=lambda: local.now,
        background=False,
    )
    async with TestClient(TestServer(app)) as client:
        local.client = client
        new = await login(local)
        reopened = await new.select("senior")
        assert (await reopened.get())["training"] == {"generation": original, "offset": 3600}
        await session.get("/changes", 401)
        await Session(client, session.headers).get("/changes", 401)
        other = {**USER, "id": USER["id"] + 3, "username": "demo_guest_2"}
        assert await phone.store.call(admit, other, "manual")
        with pytest.raises(Problem) as denied:
            await restarted.enable(phone.store, other["id"])
        assert denied.value.status == 409
        assert restarted.owner == phone.roles.owner
    file.chmod(0o644)
    assert not PhoneRoles(file.parent).owner
    file.chmod(0o600)
    file.write_text('{"room":"../bad"}')
    assert not PhoneRoles(file.parent).owner


@pytest.mark.parametrize("alias", ["../", "root", "", None, 1, [], {}])
async def test_invalid_selector_cannot_replace_or_promote_an_active_role(phone, alias):
    await phone.roles.enable(phone.store, USER["id"])
    original = await phone.parent.select("trainee")
    await phone.parent.write(SWITCH, {"actor": alias}, expected=404)
    await phone.parent.write(SWITCH, {"actor": "tech", "found": True}, expected=422)
    await phone.parent.write(SWITCH, {"actor": "senior", "user": 2}, expected=422)
    assert not (await original.get())["rights"]["admin"]
    assert (await original.get())["phoneRole"] == "trainee"
    assert not (await phone.parent.get())["rights"]["member"]


async def verified_owner(t):
    registration = await submit(t.parent, "Олег")
    await local_review(t, registration["number"])
    await t.roles.grant(t.store, registration["number"])
    original = await t.parent.get()
    assert original["phoneRole"] == "self" and original["stage"] == "member"
    assert original["me"]["profile"]["level"] == DECISION["level"]
    return original


def personal_order(original, model="1"):
    now = datetime.fromisoformat(original["now"]).astimezone(timezone(timedelta(hours=3)))
    day = now.date() + timedelta(days=2 if now.weekday() == 5 else 1)
    return {
        "kind": "equipment",
        "title": "Съёмка со своей анкетой",
        "org": "Media BMSTU",
        "items": {model: 1},
        "start": f"{day}T14:00:00+03:00",
        "end": f"{day}T16:00:00+03:00",
    }


async def test_personal_roles_need_both_host_permission_and_approved_registration(phone):
    p = phone.parent
    await p.write(SWITCH, {"actor": "me-senior"}, expected=404)
    await phone.roles.enable(phone.store, USER["id"])
    await p.write(SWITCH, {"actor": "me-member"}, expected=403)
    mine = await submit(p, "Олег")
    await p.write(SWITCH, {"actor": "me-senior"}, expected=403)
    await local_review(phone, mine["number"])
    other = {**USER, "id": USER["id"] + 3, "username": "demo_visiting"}
    assert await phone.store.call(admit, other, "manual")
    guest = await login(phone, other)
    another = await submit(guest, "Алёна")
    await local_review(phone, another["number"])
    assert (await guest.get())["rights"]["member"]
    assert "phoneRole" not in await guest.get("/changes")
    await guest.write(SWITCH, {"actor": "me-senior"}, expected=404)
    senior = await p.select("me-senior")
    await guest.child(senior.headers[TRAINING]).get("/applications", 401)
    await guest.get("/applications", 403)


@pytest.mark.parametrize(
    "alias,level,staff",
    [
        ("me-trainee", "Стажёр", "none"),
        ("me-member", "Активист", "none"),
        ("me-manual", "СО/ССФ", "none"),
        ("me-head", None, "none"),
        ("me-admin", None, "admin"),
        ("me-tech", None, "admin"),
        ("me-senior", None, "senior"),
        ("me-senior-tech", None, "senior"),
    ],
)
async def test_personal_role_keeps_identity_and_own_booking_in_one_window(phone, alias, level, staff):
    p = phone.parent
    original = await verified_owner(phone)
    second = await login(phone)
    order = personal_order(original)
    receipt = await p.write("/rental/bookings", order)
    path = f"/rental/booking/{receipt['number']}"
    actor = await p.select(alias)
    boot = await actor.get()
    me, rights = boot["me"], boot["rights"]
    assert boot["demo"] is False and "training" not in boot
    assert boot["stage"] == "member" and rights["member"]
    for key in ("id", "username", "firstName", "verified", "registeredAt", "photo"):
        assert me[key] == original["me"][key]
    profile = original["me"]["profile"]
    assert {k: v for k, v in me["profile"].items() if k != "level"} == {
        k: v for k, v in profile.items() if k != "level"
    }
    if level:
        assert me["label"] == level
    assert me["staff"] == staff
    assert me["head"] is (alias == "me-head")
    assert me["mediaTech"] is (alias in ("me-tech", "me-senior-tech"))
    assert rights["admin"] is (staff != "none")
    assert rights["senior"] is (staff == "senior")
    assert rights["special"] is (alias in ("me-head", "me-tech", "me-senior-tech"))
    changes = await actor.get("/changes")
    assert changes["phoneRole"] == alias and changes["uid"] == me["id"]
    assert changes["senior"] is rights["senior"]
    await actor.get("/people", 200 if rights["admin"] else 403)
    await actor.get("/applications", 200 if rights["senior"] else 403)
    await actor.get("/training", 404)
    await actor.get("/sim", 404)
    card = await actor.get(path)
    assert card["title"] == order["title"] and card["canCancel"]
    assert ("staff" in card) is rights["admin"]
    plan = await actor.write(
        "/planning",
        {"kind": "equipment", "view": "cart", "items": {"1": 1, "4": 1, "15": 1, "16": 1}},
    )
    allowed = {m["id"]: m["allowed"] for m in plan["models"]}
    assert allowed[15] is rights["special"] and allowed[16] is rights["senior"]
    if level:
        assert allowed[1] is (level != "СО/ССФ")
        assert allowed[4] is (level == "Активист")
    for plain in (p, second):
        baseline = await plain.get()
        assert baseline["phoneRole"] == "self"
        assert baseline["me"] == original["me"] and baseline["rights"] == original["rights"]
        await plain.get("/applications", 403)
        assert "staff" not in await plain.get(path)
    await p.select("self")
    await actor.get(path, 401)
    assert (await p.get())["me"] == original["me"]


async def test_role_can_book_for_self_only_while_active_then_switch_both_ways(phone):
    original = await verified_owner(phone)
    p = phone.parent
    body = personal_order(original, "15")
    await p.write("/rental/bookings", body, expected=403)
    senior = await p.select("me-senior")
    await senior.write("/rental/bookings", body, expected=403)
    tech = await p.select("me-tech")
    await senior.get("/applications", 401)
    booking = await tech.write("/rental/bookings", body)
    path = f"/rental/booking/{booking['number']}"
    assert (await p.get(path))["title"] == body["title"]
    assert (await p.get())["rights"] == original["rights"]
    fictional = await p.select("member")
    await tech.get(path, 401)
    await fictional.get(path, 404)
    assert (await fictional.get("/rental"))["total"] == 0
    head = await p.select("me-head")
    await fictional.get("/rental", 401)
    assert (await head.get(path))["canCancel"]
    await p.select("self")
    await head.get(path, 401)
    assert (await p.get("/rental"))["total"] == 1
    assert (await p.get())["me"] == original["me"]


async def test_personal_senior_decision_persists_but_the_grant_does_not(phone):
    original = await verified_owner(phone)
    p = phone.parent
    other = {**USER, "id": USER["id"] + 4, "username": "demo_visitor"}
    assert await phone.store.call(admit, other, "manual")
    guest = await login(phone, other)
    pending = await submit(guest, "Роман")
    path = f"/applications/{pending['number']}"
    await p.get(path, 404)
    senior = await p.select("me-senior")
    await approve(senior, pending["number"])
    assert (await guest.get())["stage"] == "member"
    await p.select("self")
    await senior.get(path, 401)
    await p.get(path, 404)
    assert (await p.get())["me"] == original["me"]
    assert not phone.gateway.bot.messages


@pytest.mark.parametrize("view_blocked", [False, True])
async def test_restoring_owner_does_not_restore_an_old_preview(phone, view_blocked):
    original = await verified_owner(phone)
    uid = original["me"]["id"]
    session = await phone.parent.select("me-senior")
    await session.get("/applications")

    def change(c, action):
        c.signed_in(c.one("SELECT user_id FROM grants WHERE staff='senior'")[0])
        return people.manage(
            c, uid, {"version": c.user(uid)["version"], "action": action, "reason": "Проверка доступа"}
        )

    await phone.store.call(change, "archive")
    if view_blocked:
        await session.get("/changes", 401)
    await phone.store.call(change, "restore")
    await session.get("/applications", 401)
    await phone.parent.get("/applications", 403)
    fresh = await phone.parent.select("me-senior")
    await fresh.get("/applications")
    await session.get("/applications", 401)


async def test_me_role_start_is_temporary_and_retry_does_not_change_it(phone):
    original = await verified_owner(phone)
    me = original["me"]
    other = await login(phone)
    role = await phone.parent.select("me-senior")
    first = uuid4().hex

    async def choose(page, key=None):
        return await role.request(
            "/me/preferences", {"version": me["version"], "start": page}, method="PUT", key=key
        )

    receipt = await choose("settings", first)
    assert (await role.get())["me"]["start"] == "settings"
    await choose("queue")
    assert await choose("settings", first) == receipt
    assert (await role.get())["me"]["start"] == "queue"
    assert (await other.get())["me"]["start"] == me["start"]
    await role.write(
        f"/people/{me['id']}/actions",
        {"action": "rights", "staff": "senior", "version": me["version"]},
        expected=403,
    )
    await phone.parent.select("self")
    saved = await phone.store.snapshot(
        lambda c: tuple(c.one("SELECT start_page,version FROM users WHERE id=?", me["id"]))
    )
    assert saved == (me["start"], me["version"])
    resumed = await phone.parent.select("me-senior")
    assert (await resumed.get())["me"]["start"] == me["start"]
