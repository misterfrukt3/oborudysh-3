"""Начало работы, новая база и точные сценарии регистрации Б4 без внешних адаптеров."""

import tempfile
from datetime import UTC, datetime
from uuid import uuid4

from test_pilot_acceptance import denied, numbers
from test_pilot_acceptance import pilot as pilot

from app import reports_scores, safety, store
from app.common import MB
from tools import backup, recovery
from tools.benchmark_pilot import NOW, isolated, order, seed

REG = "registration/actions"
PROFILE = {"first": "Участник", "last": "Тестовый", "org": [MB], "unit": ["Видеоотдел"]}
FORM = {**PROFILE, "level": "Активист"}


def step(p, role, action, **data):
    version = p.request(role, "bootstrap")["me"]["version"]
    return p.request(role, REG, {"action": action, "version": version, **data})


def enrolled(p, role):
    p.sign_in(role)
    step(p, role, "start")
    rules = p.request(role, "bootstrap")["rules"]
    step(p, role, "accept", versions={d["id"]: d["version"] for d in rules})
    return p.request(role, "bootstrap")


def test_t01_matching_nickname_is_not_a_booking_permission(pilot):
    p = pilot
    startup = enrolled(p, "nick")
    assert startup["stage"] == "manual" and not startup["match"] and not startup["rights"]["member"]
    denied(p, "nick", "rental/bookings", order(), status=403)
    assert not p.store.run(lambda c: c.one("SELECT 1 FROM bookings"))


def test_t13_excluded_actions_dont_modify_current_bookings(pilot):
    p = pilot
    n = p.request("member", "rental/bookings", order())["number"]
    original = p.request("member", f"rental/booking/{n}")
    for path in ("media-trip", "media-trip/1", "migrateold", "migrateold_preview", "offerstatus"):
        denied(p, "senior", path)
        denied(p, "senior", path, {})
    assert original == p.request("member", f"rental/booking/{n}")
    assert p.store.run(lambda c: c.one("SELECT count(*) FROM bookings")[0]) == 1


def test_t15_disputed_match_cannot_book_after_expiry(pilot):
    p = pilot
    start = enrolled(p, "anna")
    assert start["stage"] == "match"
    step(p, "anna", "branch", scenario="wrong")
    n = step(p, "anna", "submit", scenario="wrong", data=FORM)["number"]
    p.now += 12 * 3600 + 1
    denied(p, "anna", "bootstrap", status=401)
    p.sign_in("anna")
    for action in (
        {"action": "back"},
        {"action": "back"},
        {"action": "confirm", "matchToken": start["match"]["token"]},
    ):
        boot = p.request("anna", "bootstrap")
        assert boot["stage"] == "waiting" and boot["application"]["number"] == n
        denied(p, "anna", REG, {"version": boot["me"]["version"], **action}, status=409)
    denied(p, "anna", "rental/bookings", order(), status=403)


def test_t16_unit_only_change_and_explanation_preserve_number(pilot):
    p = pilot
    assert enrolled(p, "new")["stage"] == "manual"
    n = step(p, "new", "submit", scenario="manual", data=FORM)["number"]
    path = f"applications/{n}"
    cmd = path + "/actions"
    for fields, change, reason in [
        (["unit"], {"unit": ["Фотоотдел"]}, ""),
        (["first", "unit"], {}, "Сведения подтверждены учебной группой"),
    ]:
        original = p.request("senior", path)
        p.request(
            "senior",
            cmd,
            {
                "action": "return",
                "version": original["version"],
                "reason": "Уточни данные",
                "fields": fields,
            },
        )
        correction = p.request("new", path)
        assert correction["status"] == "correction"
        attempt = {"action": "resubmit", "version": correction["version"], "data": correction["data"]}
        denied(p, "new", cmd, attempt, status=422)
        revised = {**attempt, "data": {**correction["data"], **change}, "explanation": reason}
        assert p.request("new", cmd, revised)["number"] == n
        reviewed = p.request("senior", path)
        latest = reviewed["history"][-1]
        assert set(latest["diff"]) == set(change) and latest["explanation"] == reason
    p.request(
        "senior",
        cmd,
        {
            "action": "approve",
            "version": latest["version"],
            "reason": "Проверено",
            "level": "Стажёр",
            "reviewToken": reviewed["matches"]["reviewToken"],
        },
    )
    boot = p.request("new", "bootstrap")
    assert boot["stage"] == "member" and boot["me"]["profile"]["level"] == "Стажёр"
    assert boot["me"]["profile"]["unit"] == ["Фотоотдел"]
    assert len(p.request("senior", path)["history"]) == 3


def test_t17_branch_drafts_relogin_and_conflict(pilot):
    p = pilot
    assert enrolled(p, "anna")["stage"] == "match"
    for branch in ("wrong", "other"):
        step(p, "anna", "branch", scenario=branch)
        path = "registration/drafts/" + branch
        payload = {"version": 0, "baseVersion": 0, "data": {**FORM, "note": "Черновик " + branch}}
        p.request("anna", path, payload, method="PUT")
        denied(p, "anna", path, payload, method="PUT", status=409)
        step(p, "anna", "back")
    p.sign_in("anna")
    for branch in ("wrong", "other"):
        step(p, "anna", "branch", scenario=branch)
        assert (
            p.request("anna", "registration/drafts/" + branch)["data"]["note"] == "Черновик " + branch
        )
        step(p, "anna", "back")


def test_t18_replay_changes_after_error_and_reject(pilot):
    p = pilot
    old = p.request("tech", "bootstrap")
    version = old["me"]["profileVersion"]
    denied(p, "tech", "me/changes", {"version": version, "data": {**PROFILE, "first": ""}}, status=422)
    key, data = uuid4().hex, {"version": version, "data": PROFILE}
    saved = p.request("tech", "me/changes", data, key=key)
    p.sign_in("tech")
    assert saved == p.request("tech", "me/changes", data, key=key)
    assert numbers(p.request("senior", "applications")["items"]) == [saved["number"]]
    path = f"applications/{saved['number']}"
    cmd = path + "/actions"
    first = p.request("senior", path)
    assert first["history"][0]["diff"]["first"][1] == PROFILE["first"]
    p.request(
        "senior",
        cmd,
        {"action": "return", "version": first["version"], "fields": ["first"], "reason": "Проверь имя"},
    )
    corrected = {**PROFILE, "first": "Исправлено"}
    p.request(
        "tech",
        cmd,
        {"action": "resubmit", "version": p.request("tech", path)["version"], "data": corrected},
    )
    last = p.request("senior", path)
    assert last["data"] == corrected and len(last["history"]) == 2
    p.request(
        "senior", cmd, {"action": "reject", "version": last["version"], "reason": "Нет подтверждения"}
    )
    assert p.request("tech", path)["status"] == "rejected"
    new = p.request("tech", "bootstrap")
    assert new["rights"] == old["rights"] and new["me"]["profile"] == old["me"]["profile"]


def test_1506_new_database_without_accounts_or_demo_inventory():
    # Только инициализация схемы в таком же одноразовом каталоге, без входа или запуска приложения.
    with isolated(demo=False) as p:
        assert not p.store.run(lambda c: c.one("SELECT 1 FROM users UNION ALL SELECT 1 FROM bookings"))
        sample = p.store.run(
            lambda c: tuple(
                c.one(
                    """SELECT (SELECT count(*) FROM models),
               (SELECT count(*) FROM units),
               (SELECT count(*) FROM stock_events), (SELECT count(*) FROM kits)"""
                )
            )
        )
        assert sample == (0, 0, 0, 0)


def test_1506_t12_coexisting_number_14_after_export_retry(pilot):
    p = pilot
    p.store.run(seed, 14, False)
    # Обе строки вымышлены. Номер на экране совпал, происхождение и ключи разные.
    old = ("legacy:14", "Заявки", '{"number":14,"source":"Учебный архив"}', NOW - 1)
    p.store.run(lambda c: c.sql("INSERT INTO report_sheet VALUES(?,?,?,?)", *old))
    p.store.run(lambda c: c.sql("INSERT INTO report_faults VALUES('final',1,'lost',1)"))
    p.store.run(reports_scores.sync, True)
    assert (
        p.store.run(lambda c: c.one("SELECT count(*) FROM report_exports WHERE state='error'")[0]) == 1
    )
    p.now += 300
    p.store.run(reports_scores.sync, True)
    assert p.store.run(lambda c: c.one("SELECT count(*) FROM report_sheet")[0]) == 43
    assert (
        p.store.run(lambda c: tuple(c.one("SELECT * FROM report_sheet WHERE key='legacy:14'"))) == old
    )
    assert p.store.run(
        lambda c: tuple(
            c.one(
                """SELECT json_extract(content,'$.number'),json_extract(content,'$.id'),
                   json_extract(content,'$.displayNo') FROM report_sheet
           WHERE key='v3:equipment:42' AND sheet='Заявки'"""
            )
        )
    ) == (14, 42, 14)
    assert not p.store.run(lambda c: c.one("SELECT 1 FROM report_exports WHERE state!='sent'"))


def sandbox_backups(p, monkeypatch):
    folder = p.store.path.parent
    assert folder.name.startswith("aux-acceptance-")
    monkeypatch.setattr(backup, "VAR", folder)
    monkeypatch.setattr(backup, "_now", lambda: datetime.fromtimestamp(p.now, UTC))
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_1507_1508_api_replay_then_weekly(pilot, monkeypatch):
    p = pilot
    sandbox_backups(p, monkeypatch)
    for role in ("member", "admin"):
        denied(p, role, "backups", status=403)
        denied(p, role, "backups", {}, status=403)
    p.request("member", "rental/bookings", order())
    key = uuid4().hex
    first = p.request("senior", "backups", {}, key=key)
    assert first["snapshot"]["bookings"] == 1
    assert p.request("senior", "backups", {}, key=key) == first
    assert p.request("senior", "backups")["manual"] == first["snapshot"]
    assert len(list(backup._history("pilot", "manual"))) == 1
    p.request("senior", "backups", {})
    p.now += safety.WEEK - 1
    p.store.run(safety.tick)
    assert not list(backup._history("pilot", "weekly"))
    p.now += 1
    for _ in range(4):
        p.store.run(safety.tick)
        p.store.run(safety.tick)
        p.now += safety.WEEK
    assert len(list(backup._history("pilot", "manual"))) == 2
    assert len(list(backup._history("pilot", "weekly"))) == 3
    p.sign_in("senior")
    info = p.request("senior", "backups")
    assert info["weekly"]["bookings"] == 1 and not info["failed"]


def test_1509_preflight_and_reconciliation_of_previous_schema(pilot, monkeypatch):
    folder = sandbox_backups(pilot, monkeypatch)
    path = folder / "earlier.sqlite"
    scripts = recovery.migrations()
    previous = folder / "previous"
    directory = previous / "app" / "migrations"
    directory.mkdir(parents=True)
    for name, sql in scripts[:-1]:
        (directory / name).write_text(sql, encoding="utf-8")
    with monkeypatch.context() as change:
        change.setattr(store, "ROOT", previous)
        store.setup(path, demo=True, now=NOW)
    saved = safety.before_start(path)
    assert saved and backup.verify(saved)["report"]["version"] == len(scripts) - 1
    assert backup.inspect_instance("earlier")["version"] == len(scripts) - 1
    store.setup(path, demo=True, now=NOW)
    safety.ready(path, saved)
    assert backup.inspect_instance("earlier", against=saved)["version"] == len(scripts)
    assert safety.before_start(path) is None


def test_1516_training_time_is_independent_of_login_and_backups(pilot, monkeypatch):
    p = pilot
    sandbox_backups(p, monkeypatch)
    n = p.request("member", "rental/bookings", order())["number"]
    p.request("admin", f"rental/booking/{n}", {"action": "approve_take", "version": 1})
    due = p.request("senior", "backups")["due"]
    clock = p.request("senior", "training")
    assert clock["wall"] == clock["now"] and clock["offset"] == 0
    choices = {x["key"]: x["at"] for x in clock["times"]}
    assert choices[f"start-{n}"] == order()["start"]
    assert choices[f"return-{n}"] == order()["end"]
    assert {"hour", "tomorrow", f"late-{n}"} <= choices.keys()
    key = uuid4().hex
    path = "training/advance"
    payload = {"version": clock["version"], "target": f"start-{n}"}
    for role in ("member", "admin"):
        denied(p, role, "training", status=403)
        denied(p, role, path, payload, status=403)
    result = p.request("senior", path, payload, key=key)
    assert result["now"] == order()["start"]
    assert p.request("senior", path, payload, key=key) == result
    denied(p, "senior", path, payload, status=409)
    after = p.request("senior", "training")
    assert after["wall"] == clock["wall"] and after["now"] == result["now"]
    assert p.request("senior", "backups")["due"] == due
    assert p.request("member", f"rental/booking/{n}")["number"] == n


def test_1520_restore_demo_only_with_verified_copy(pilot, monkeypatch):
    p = pilot
    sandbox_backups(p, monkeypatch)
    n = p.request("member", "rental/bookings", order())["number"]
    path = "training/reset"
    clock = p.request("senior", "training")
    body = {"version": clock["version"], "confirm": True}
    denied(p, "admin", path, body, status=403)
    denied(p, "senior", path, {**body, "confirm": False}, status=422)

    def fail_verification(*args, **kwargs):
        raise OSError("Имитируем сбой проверки")

    with monkeypatch.context() as failed:
        failed.setattr(backup, "verify", fail_verification)
        denied(p, "senior", path, body, status=503)
    assert p.request("member", f"rental/booking/{n}")["number"] == n
    assert p.request("senior", path, body)["fresh"]
    for role in ("admin", "member", "senior"):
        denied(p, role, "bootstrap", status=401)
    p.sign_in("member")
    assert p.request("member", "rental")["total"] == 0
    assert not p.store.run(lambda c: c.one("SELECT 1 FROM bookings"))
    assert not p.store.run(lambda c: c.one("PRAGMA foreign_key_check"))
    saved = next(iter(backup._history("pilot", "manual")))
    assert backup.verify(saved["name"])["report"]["tables"]["bookings"]["rows"] == 1


def test_1501_1502_lookup_in_simulator_leaves_no_case_or_settings_change(pilot):
    p = pilot
    p.sign_in("new")

    def snapshot(c):
        return [
            tuple(tuple(row) for row in c.all(f"SELECT * FROM {table} ORDER BY rowid"))
            for table in ("settings", "talk_threads", "channel_sim", "outbox")
        ]

    before = p.store.run(snapshot)
    private = {p.request(role, "sim/chatid/private")["chatId"] for role in ("new", "member")}
    assert len(private) == 2
    for context in ("group", "channel"):
        source = p.request("new", f"sim/chatid/{context}")
        assert source["chatId"] and source == p.request("member", f"sim/forward/{context}")
    assert "chatId" not in p.request("member", "sim/forward/hidden")
    denied(p, "new", "sim/forward", {"connect": True})
    assert p.store.run(snapshot) == before


def test_1503_1504_1505_old_links_never_resolve_to_an_active_number(pilot):
    p = pilot
    n = p.request("member", "rental/bookings", order())["number"]
    current = f"sim/start/booking_{n}"
    path = f"rental/booking/{n}"
    before = p.request("member", path)
    assert p.request("member", current)["route"] == f"booking/{n}"
    denied(p, "head", current)
    removed = {"offerstatus", "migrateold", "migrateold_preview"}
    assert removed.isdisjoint(p.request("senior", "sim")["commands"])
    for route in sorted(removed) + [f"offer/{n}", f"question/{n}", f"start/offer_{n}"]:
        denied(p, "senior", "sim/" + route)
        denied(p, "senior", "sim/" + route, {})
    assert p.request("member", path) == before


def test_1507_simulated_command_and_admin_panel_share_last_success(pilot, monkeypatch):
    p = pilot
    sandbox_backups(p, monkeypatch)
    path = "sim/backup"
    denied(p, "admin", path, {}, status=403)
    saved = p.request("senior", path, {})["snapshot"]
    assert set(saved) == {"at", "size", "version", "bookings"}
    assert p.request("senior", "backups")["manual"] == saved

    def fail_write(*args, **kwargs):
        raise OSError("Имитируем отказ записи")

    with monkeypatch.context() as failed:
        failed.setattr(backup, "_save", fail_write)
        denied(p, "senior", path, {}, status=503)
    assert p.request("senior", path)["manual"] == saved
    assert len(list(backup._history("pilot", "manual"))) == 1
