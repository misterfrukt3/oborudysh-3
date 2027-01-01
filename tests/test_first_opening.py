"""First connected opening, with a synthetic directory and no external transport."""

from contextlib import closing
from uuid import uuid4

import pytest

from app import auth, bot_queue, connected, directory, schedule, service, sheets_directory
from app.common import MB, Problem, iso, packed
from app.sheets_grid import Grid
from app.store import Store

NOW = schedule.parse_day("2027-01-19") + 8 * 3600
LINKS = bot_queue.Links(742001, directory=True)
SLOT = {
    "start": "2027-01-22T11:00:00+03:00",
    "end": "2027-01-22T13:00:00+03:00",
    "title": "Съёмка",
    "org": "Клуб примеров",
}


@pytest.fixture
def store(tmp_path, monkeypatch):
    rows = [
        ["ФИО", "ТГ", "Отделы Media BMSTU", "Роль Media BMSTU", "Организации"],
        ["Пример Учебный", "@demo_test", "Фото, Дизайн", "Ментор", "Клуб примеров, Клуб света"],
        ["Образец Тест", "example_member", "—", "—", "Клуб примеров"],
    ]
    monkeypatch.setattr(sheets_directory, "read_grid", lambda *a, **kw: Grid(1, 3, 5, rows))
    with closing(Store(tmp_path / "clean.sqlite", demo=False, clock=lambda: NOW)) as db:
        db.links = LINKS
        yield db


def start(c):
    connected.bind(c, LINKS)
    cfg = sheets_directory.Directory.parse("example", {})
    sheet = sheets_directory.snapshot(None, cfg, c.cfg["sync"]["columns"])
    assert directory.import_sheet(c, sheet) == 2
    directory.sync(c, scheduled=True)


def login(db, *, operator=False):
    tid, nick, first, last = (
        (752001, "demo_test", "Учебный", "Пример")
        if operator
        else (752002, "example_member", "Тест", "Образец")
    )
    secret = uuid4().hex
    actor = {"id": tid, "username": nick, "first_name": first}
    body = {"initData": auth.sign_fixture(secret, actor, NOW), "transport": "memory"}
    session, token = db.run(auth.login, body, secret, True)

    def api(path="bootstrap", data=None, method=None):
        verb = method or ("GET" if data is None else "POST")
        return db.run(
            service.execute, token, "memory", session["csrf"], verb, path, data or {}, uuid4().hex
        )

    def act(action, **kw):
        return api("registration/actions", {"action": action, "version": api()["me"]["version"], **kw})

    if api()["stage"] == "intro":
        act("start")
        act("accept", versions={r["id"]: r["version"] for r in api()["rules"]})
        form = {"first": first, "last": last, "org": [MB], "unit": ["Фотоотдел"], "level": "Активист"}
        act("submit", scenario="manual", draftVersion=0, data=form)
    assert api()["stage"] == "member"
    return api


def save(api, kind, **changes):
    cfg = api("rental/config")
    cfg["data"][kind].update(changes)
    return api("rental/config", {"data": cfg["data"], "version": cfg["version"]}, "PUT")


def test_clean_catalog_first_application_and_restart(store):
    store.run(start)
    for table in ("users", "bookings", "models", "units", "kits", "stock_events"):
        assert not store.run(lambda c, t: c.one(f"SELECT 1 FROM {t} LIMIT 1"), table)
    assert store.run(lambda c: c.one("SELECT count(*) FROM stock_categories")[0]) == 7
    applicant = login(store)
    policy = applicant("rental/policy")["data"]
    for kind in schedule.KINDS:
        rule = policy[kind]
        assert rule["mode"] == "pause" and rule["reason"]
        assert rule["from"] is rule["until"] is None
        if kind in schedule.ROOMS:
            assert not any(rule[key] for key in ("location", "equipment", "instructions", "needs"))
        items = {"items": {"1": 1}} if kind == "equipment" else {}
        with pytest.raises(Problem) as denied:
            applicant("rental/bookings", {**SLOT, "kind": kind, **items})
        assert denied.value.status == 409 and str(denied.value) == rule["reason"]
    assert not store.run(lambda c: c.one("SELECT 1 FROM bookings"))
    assert not login(store, operator=True)()["rights"]["admin"]
    store.run(connected.first_senior, 752001)
    store.run(start)
    senior = login(store, operator=True)
    applicant = login(store)
    assert not applicant("planning", {"kind": "equipment"})["models"]
    model = senior(
        "stock/models",
        {
            "data": {
                "categoryId": 5,
                "name": "Свет",
                "full": "Ручной свет",
                "brand": "Пример",
                "description": "Источник света",
                "contents": "Свет и блок питания",
                "photo": "/art/equipment-light.svg",
                "published": True,
            }
        },
    )
    mid = model["number"]
    senior(f"stock/models/{mid}/units", {"version": model["version"], "numbers": [1], "place": "Рубка"})
    order = {**SLOT, "items": {str(mid): 1}}
    query = {k: order[k] for k in ("items", "start", "end")}
    assert applicant("planning", {"kind": "equipment"})["pauses"]["equipment"]["reason"]
    paused = applicant("planning", {"kind": "equipment", "month": "2027-01-18", "model": mid, **query})
    assert not paused["suggestions"] and not paused["timeline"]
    assert paused["days"]["2027-01-22"]["issue"]
    assert {d["state"] for d in paused["days"].values()} == {"schedule", "closed"}
    draft = applicant("rental/draft", {"version": 0, "data": order}, "PUT")
    with pytest.raises(Problem, match="Приём заявок"):
        applicant("rental/bookings", {**order, "kind": "equipment", "draftVersion": draft["version"]})
    assert applicant("rental/draft")["data"] == order
    save(senior, "equipment", mode="open")
    plan = applicant("planning", {"kind": "equipment", **query})
    assert not plan["error"] and plan["models"][0]["available"] == 1
    result = applicant(
        "rental/bookings", {**order, "kind": "equipment", "draftVersion": draft["version"]}
    )
    assert result["number"] == 1 and applicant("rental/draft")["data"] is None
    assert applicant("planning", {"kind": "equipment", **query})["models"][0]["available"] == 0
    before = senior("rental/config")
    assert all(before["data"][room]["mode"] == "pause" for room in schedule.ROOMS)
    store.run(start)
    assert login(store, operator=True)("rental/config") == before


def test_each_room_can_open_separately_only_with_complete_details(store):
    store.run(start)
    login(store, operator=True)
    store.run(connected.first_senior, 752001)
    senior = login(store, operator=True)
    member = login(store)
    for change in (
        {"mode": "open"},
        {"mode": "admin"},
        {"from": SLOT["start"]},
        {"until": SLOT["end"]},
    ):
        with pytest.raises(Problem) as invalid:
            save(senior, "626", **change)
        assert invalid.value.status == 422 and "626" in invalid.value.fields["location"]
    save(senior, "626", mode="admin", location="Корпус", equipment="Фон", instructions="Убери фон")
    preview = {"kind": "626", "start": SLOT["start"], "end": SLOT["end"]}
    assert not senior("planning", preview)["error"]
    with pytest.raises(Problem) as denied:
        member("rental/bookings", {**SLOT, "kind": "626"})
    assert denied.value.status == 409
    save(senior, "626", mode="open")
    week = member("planning", {"kind": "628", "day": "2027-01-22", "week": True})
    assert set(week["pauses"]) == {"628"} and week["pauses"]["628"]["reason"]
    assert week["rooms"]["626"]["free"]
    assert week["rooms"]["628"]["hours"] and not week["rooms"]["628"]["free"]
    assert not any(d["628"]["free"] for d in week["week"].values())
    assert member("rental/bookings", {**SLOT, "kind": "626"})["number"] == 1
    with pytest.raises(Problem, match="Приём заявок"):
        member("rental/bookings", {**SLOT, "kind": "628"})


@pytest.mark.parametrize("scope", ["service", "626"])
def test_timed_pause_keeps_existing_booking_editable(store, scope):
    store.run(start)
    login(store, operator=True)
    store.run(connected.first_senior, 752001)
    senior = login(store, operator=True)
    member = login(store)
    save(senior, "626", mode="open", location="Корпус", equipment="Фон", instructions="Убери фон")
    member("rental/bookings", {**SLOT, "kind": "626"})
    pause = {"mode": "pause", "reason": "Переучёт", "from": iso(NOW + 60), "until": iso(NOW + 120)}
    if scope == "service":
        config = senior("settings")
        modes = {**config["data"]["modes"], "service": pause}
        senior("settings", {"version": config["version"], "data": {"modes": modes}}, "PUT")
    else:
        save(senior, scope, **pause)
    query = {"kind": "626", "day": "2027-01-22", "week": True}
    assert member("planning", query)["rooms"]["626"]["free"]
    store.clock = lambda: NOW + 60
    for api in (member, senior):
        plan = api("planning", query)
        assert plan["pauses"]["626"] == {"reason": "Переучёт", "until": iso(NOW + 120)}
        assert plan["rooms"]["626"]["hours"] and plan["rooms"]["626"]["busy"]
        assert not plan["rooms"]["626"]["free"]
        reason = api("planning", {"kind": "equipment"})["pauses"]["equipment"]["reason"]
        assert (reason == "Переучёт") == (scope == "service")
        with pytest.raises(Problem, match="Переучёт"):
            api("rental/bookings", {**SLOT, "kind": "626"})
    edit = member("planning", {**query, "exclude": 1})
    assert "pauses" not in edit and edit["rooms"]["626"]["free"]
    changed = member("rental/booking/1", {"version": 1, "action": "edit", "note": "Свет"})
    assert changed["version"] == 2
    store.clock = lambda: NOW + 120
    reopened = member("planning", query)
    assert "626" not in reopened["pauses"] and reopened["rooms"]["626"]["free"]


def test_prepared_schedule_is_preserved_on_first_binding(store):
    data = schedule.initial()
    data["626"].update(location="Подготовленная студия", minimum=47)
    store.run(lambda c: c.sql("INSERT INTO rental_config VALUES(1,7,?)", packed(data)).rowcount)
    store.run(connected.bind, LINKS)
    assert store.run(lambda c: tuple(c.one("SELECT version,data FROM rental_config"))) == (
        7,
        packed(data),
    )


@pytest.mark.parametrize("demo", [True, False])
def test_demo_and_invitation_stand_keep_their_schedule(tmp_path, demo):
    with closing(
        Store(tmp_path / "stand.sqlite", demo=demo, training_inventory=not demo, clock=lambda: NOW)
    ) as db:
        assert db.run(schedule.settings) == schedule.initial()
        assert not db.run(lambda c: c.one("SELECT 1 FROM rental_config"))
        assert db.run(lambda c: c.one("SELECT 1 FROM models"))


@pytest.mark.parametrize(
    "change",
    ["unavailable", "moved", "other_id", "duplicate_id", "not_active", "discrepancy", "detached"],
)
def test_first_appointment_rechecks_bound_identity_without_changing_member_access(store, change):
    """The original membership survives a dispute. A new staff appointment must wait."""
    import json
    from dataclasses import replace

    store.run(start)
    applicant = login(store, operator=True)
    before = applicant()
    uid = before["me"]["id"]
    tid = 752001
    assert before["me"]["source"] == "sheet" and not before["rights"]["admin"]
    original = store.run(lambda c: c.one("SELECT data FROM mock_sheet")[0])
    data = json.loads(original)
    first, second = data["rows"]
    if change == "unavailable":
        data["available"] = False
    elif change == "moved":
        first[0], first[1] = "different-key", tid
    elif change == "other_id":
        first[1] = tid + 100
    elif change == "duplicate_id":
        second[1] = tid
    elif change == "not_active":
        first[8] = "Неактивный"
    elif change == "discrepancy":
        store.run(lambda c: directory.discrepancy(c, c.user(uid), "Уточнить связь"))
    elif change == "detached":
        store.links = replace(LINKS, directory=False)
    store.run(lambda c: c.sql("UPDATE mock_sheet SET data=?", packed(data)).rowcount)
    with pytest.raises(ValueError):
        store.run(connected.first_senior, tid)
    after = applicant()
    assert after["rights"]["member"] and not after["rights"]["admin"]
    assert before["me"]["profile"] == after["me"]["profile"]
    assert not store.run(lambda c: c.one("SELECT 1 FROM outbox WHERE event_key='first-senior'"))
    store.links = LINKS
    store.run(lambda c: c.sql("UPDATE mock_sheet SET data=?", original).rowcount)
    store.run(lambda c: directory.sync(c, scheduled=True))
    store.run(connected.first_senior, tid)
    assert applicant()["rights"]["senior"]
