"""Signed sessions and durable exchange jobs. No web server or real transports."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
import requests
from test_connected import ADMIN, SENIOR, USER, actor
from test_connected import lab as lab
from test_sheets_adapter import HEADER, PERSON, booking, response
from test_sheets_adapter import account as account
from test_sheets_adapter import load as load
from test_sheets_adapter import wire as wire

from app import auth, bot_exchange, bot_queue, connected, directory, jobs, reports_scores, service
from app.common import MB, Problem
from app.sheets_http import single_writer


async def login(lab, tid, *, nick=None):
    identity = actor(tid)
    if nick:
        identity["username"] = nick
    init = auth.sign_fixture(lab.bot.token, identity, lab.now)
    session, _ = await lab.store.call(
        auth.login, {"initData": init, "transport": "memory"}, lab.bot.token, True
    )

    async def api(path, body=None, *, key=None, method=None):
        return await lab.store.call(
            service.execute,
            session["token"],
            "memory",
            session["csrf"],
            method or ("GET" if body is None else "POST"),
            path,
            body or {},
            key or uuid4().hex,
        )

    return api


def result(lab, job=None):
    return json.loads(
        lab.scalar(
            "SELECT result FROM bot_exchange WHERE (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
            job,
            job,
        )
    )


def unstaff(lab):
    lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[SENIOR])


def directory_reply(wire):
    return response({"spreadsheetId": wire.src, "sheets": [wire.tabs["Люди"]]})


def score(lab):
    lab.run(reports_scores.add, "bonus-fixture", lab.ids[ADMIN], "bonus", 125)


async def test_private_commands_deduplicate_and_deliver_to_current_senior_only(lab, wire, load):
    client = load()
    score(lab)
    for command in ("/membersync", "/scoresync", "/scorestatus"):
        await lab.accept(command, USER)
        await lab.accept(command, ADMIN)
        await lab.accept(command, SENIOR, chat="group")
    await lab.all()
    assert not lab.bot.messages and not lab.scalar("SELECT count(*) FROM bot_exchange")
    await lab.accept("/scorestatus")
    await lab.all()
    assert "Баллы" in lab.bot.messages[-1][1] and "Итоги заявок" in lab.bot.messages[-1][1]
    assert not wire.calls and not lab.scalar("SELECT count(*) FROM bot_exchange")
    for command in ("/membersync", "/scoresync"):
        event = await lab.accept(command)
        await lab.adapter.accept([event])
    assert lab.scalar("SELECT count(*) FROM bot_exchange") == 2
    assert not wire.calls
    await lab.all()
    assert len(lab.bot.messages) == 3
    due = lab.scalar("SELECT next_check FROM sync_state")
    assert due == lab.now
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab, 1)["changed"] == 0 and not result(lab, 1)["error"]
    # A successful /membersync started at the due instant already covered that slot.
    assert lab.scalar("SELECT next_check FROM sync_state") == due + 1800
    assert wire.calls.count("GET") == 1
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab, 2) == {"sent": 1, "failed": 0, "waiting": 0}
    calls = list(wire.calls)
    assert not await bot_exchange.run_once(lab.store, client)
    assert wire.calls == calls
    assert lab.scalar("SELECT count(*) FROM sync_runs") == 1
    assert lab.scalar("SELECT count(*) FROM bot_exchange") == 2
    lab.run(bot_queue.notices)
    await lab.all()
    assert {dest for dest, _, _ in lab.bot.messages} == {SENIOR}
    assert any("Сверка завершена" in t for _, t, _ in lab.bot.messages)
    assert any("Выгружено" in t for _, t, _ in lab.bot.messages)
    assert len(wire.batches) == 1 and len(wire.values("Баллы")) == 2
    assert not lab.scalar("SELECT count(*) FROM report_sheet")


@pytest.mark.parametrize("kind", ["membersync", "scoresync"])
async def test_demotion_after_enqueue_blocks_claim_and_pending_private_replies(lab, wire, load, kind):
    await lab.accept("/scorestatus")
    await lab.accept("/" + kind)
    assert lab.scalar("SELECT count(*) FROM bot_exchange") == 1
    unstaff(lab)
    assert not await bot_exchange.run_once(lab.store, load())
    assert result(lab)["error"] and not wire.calls
    assert not lab.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'sheet-job:%'")
    await lab.all()
    assert not lab.bot.messages


async def test_demotion_during_read_rejects_changes_and_discards_result(lab, wire, load):
    await lab.accept("/membersync")
    initial = lab.scalar("SELECT data FROM mock_sheet")

    def during_read():
        unstaff(lab)
        return directory_reply(wire)

    wire.before = during_read
    assert await bot_exchange.run_once(lab.store, load())
    assert set(result(lab)) == {"error"}
    assert lab.scalar("SELECT data FROM mock_sheet") == initial
    assert not lab.scalar("SELECT count(*) FROM sync_runs")
    lab.run(bot_queue.notices)
    await lab.all()
    assert not lab.bot.messages


async def test_accepted_write_survives_demotion_before_response_without_disclosing_totals(
    lab, wire, load
):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    score(lab)
    await lab.accept("/scoresync")
    wire.after = lambda: unstaff(lab)
    assert await bot_exchange.run_once(lab.store, client)
    assert set(result(lab)) == {"error"}
    assert lab.scalar("SELECT state FROM report_exports") == "sent"
    lab.run(bot_queue.notices)
    await lab.all()
    assert not lab.bot.messages
    assert not await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT count(*) FROM bot_exchange WHERE kind='scoresync'") == 1
    assert len(wire.batches) == 1


async def test_demotion_after_completion_blocks_undelivered_notice(lab, wire, load):
    await lab.accept("/membersync")
    await lab.all()
    assert await bot_exchange.run_once(lab.store, load())
    lab.run(bot_queue.notices)
    assert lab.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'sheet-job:%'") == 1
    unstaff(lab)
    await lab.all()
    assert len(lab.bot.messages) == 1
    assert lab.scalar("SELECT discarded FROM outbox WHERE event_key LIKE 'sheet-job:%'") is not None


@pytest.mark.parametrize("mutation", ["columns", "scope", "disable"])
async def test_changed_request_context_invalidates_inflight_snapshot(lab, wire, load, mutation):
    api = await login(lab, SENIOR)
    uid = lab.ids[USER]
    if mutation == "scope":
        response_body = await api(
            f"people/{uid}/actions",
            {"version": lab.scalar("SELECT version FROM users WHERE id=?", uid), "action": "sync"},
        )
    else:
        response_body = await api("sync", {})
    original = lab.scalar("SELECT data FROM mock_sheet")

    def change():
        if mutation == "columns":
            lab.sql(
                """UPDATE settings SET version=version+1,data=json_set(data,'$.sync.columns.first','Новое имя')"""
            )
        elif mutation == "scope":
            lab.sql("UPDATE users SET version=version+1 WHERE id=?", uid)
        else:
            lab.store.links = replace(lab.links, directory=False)
        return directory_reply(wire)

    wire.before = change
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    assert set(result(lab, response_body["job"])) == {"error"}
    assert lab.scalar("SELECT data FROM mock_sheet") == original
    assert not lab.scalar("SELECT count(*) FROM sync_runs")
    if mutation == "columns":
        wire.before = None
        await api("sync", {})
        assert await bot_exchange.run_once(lab.store, client)
        assert not result(lab)["error"]
        assert "Новое имя" in json.loads(lab.scalar("SELECT data FROM mock_sheet"))["header"]


async def test_disconnected_directions_never_fall_back_to_demo_success(lab, wire, load):
    score(lab)
    lab.store.links = replace(lab.links, directory=False, reports=False)
    lab.sql("UPDATE sync_state SET next_check=?", lab.now)
    lab.sql("UPDATE safety_state SET due=?", lab.now + 86400)
    lab.run(jobs.tick)
    api = await login(lab, SENIOR)
    assert (await api("bootstrap"))["integrations"]["directory"] is False
    for path in ("sync", "reports/scoresync", "sim/scoresync", "sim/membersync"):
        with pytest.raises(Problem) as denied:
            await api(path, {})
        assert denied.value.code in {"EXCHANGE_DISABLED", "NOT_FOUND", "FORBIDDEN"}
    await lab.accept("/scoresync")
    await lab.accept("/membersync")
    assert not await bot_exchange.run_once(lab.store, load())
    assert not lab.scalar("SELECT count(*) FROM report_sheet")
    assert not lab.scalar("SELECT count(*) FROM bot_exchange")
    assert not lab.scalar("SELECT count(*) FROM sync_runs")
    assert lab.scalar("SELECT state FROM report_exports") == "waiting"
    assert not wire.calls


async def test_api_receipt_current_rights_and_background_score_retry(lab, wire, load):
    score(lab)
    lab.run(booking, lab.ids[USER])
    api = await login(lab, SENIOR)
    viewer = await login(lab, ADMIN)
    for path in ("sync", "reports/scoresync"):
        with pytest.raises(Problem) as denied:
            await viewer(path, {})
        assert denied.value.status == 403
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT kind FROM bot_exchange") == "membersync"
    wire.before = lambda: response(wire.token.encode(), 403)
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab) == {"failed": 2, "sent": 0, "waiting": 2}
    assert lab.scalar("SELECT owner FROM bot_exchange WHERE kind='scoresync'") is None
    status = await api("reports/scorestatus")
    assert [r["error"] for r in status["exchange"]] == [1, 1]
    assert wire.token not in str(status) and wire.dst not in str(status)
    assert not await bot_exchange.run_once(lab.store, client)
    wire.before = None
    key = uuid4().hex
    job = await api("reports/scoresync", {}, key=key)
    assert await api("reports/scoresync", {}, key=key) == job
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab, job["job"]) == {"sent": 2, "waiting": 0, "failed": 0}
    assert not await bot_exchange.run_once(lab.store, client)
    assert len(wire.batches) == 2 and not lab.scalar("SELECT count(*) FROM report_sheet")
    unstaff(lab)
    with pytest.raises(Problem) as denied:
        await api("reports/scoresync", {}, key=key)
    assert denied.value.status == 403


async def accept_rules(api):

    async def act(action, **fields):
        state = await api("bootstrap")
        return await api(
            "registration/actions", {"action": action, "version": state["me"]["version"], **fields}
        )

    await act("start")
    rules = (await api("bootstrap"))["rules"]
    await act("accept", versions={r["id"]: r["version"] for r in rules})
    return act


async def enroll(lab):
    tid = uuid4().int % (2**47) + 2**47
    api = await login(lab, tid, nick="demo_test")
    act = await accept_rules(api)
    before = await api("bootstrap")
    assert before["stage"] == "manual" and before["matchReason"] == "nick"
    assert not before["match"] and PERSON[0] not in str(before)
    assert PERSON[-1] not in str(before)
    form = {"last": "Пример", "first": "Учебный", "org": [MB], "unit": ["Видео"], "level": "Стажёр"}
    assert (await act("submit", scenario="manual", data=form))["status"] == "approved"
    return tid, api


async def test_bootstrap_signed_identity_and_auto_role_refresh_on_original_id(lab, wire, load):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT actor FROM sync_runs") is None
    assert lab.scalar("SELECT last_success FROM sync_state") == lab.now
    assert not await bot_exchange.run_once(lab.store, client)
    tid, api = await enroll(lab)
    active = await api("bootstrap")
    assert active["me"]["source"] == "sheet" and active["me"]["label"] == "Активист"
    assert "integrations" not in active and not active["rights"]["special"]
    new = await login(lab, tid, nick="demo_changed")
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Руководитель", PERSON[4]]])
    lab.now = lab.scalar("SELECT next_check FROM sync_state") - 1
    assert not await bot_exchange.run_once(lab.store, client)
    lab.now += 1
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab)["changed"] == 1 and not result(lab)["issues"]
    head = await new("bootstrap")
    assert head["me"]["username"] == "demo_changed"
    assert head["me"]["label"] == "Глава" and head["rights"]["special"]
    assert not head["rights"]["admin"] and not head["me"]["mediaTech"]
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Стажёр", PERSON[4]]])
    uid = head["me"]["id"]
    senior = await login(lab, SENIOR)
    target = await senior(f"people/{uid}/actions", {"action": "sync", "version": head["me"]["version"]})
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab, target["job"])["changed"] == 1
    assert lab.scalar("SELECT scope FROM sync_runs ORDER BY id DESC LIMIT 1") == uid
    after = await new("bootstrap")
    assert after["me"]["label"] == "Стажёр" and not after["rights"]["special"]


@pytest.mark.parametrize("failure", ["access", "empty", "incompatible"])
async def test_error_preserves_verified_members_but_blocks_new_nick_and_recovers(
    lab, wire, load, failure
):
    valid = [HEADER, PERSON, ["Пример Другой", "next_person", "Видео", "Активист", "-"]]
    wire.tab("Люди", valid)
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    _, api = await enroll(lab)
    old = lab.scalar("SELECT snapshot FROM sync_state")
    old_time = lab.scalar("SELECT last_success FROM sync_state")
    old_data = json.loads(lab.scalar("SELECT data FROM mock_sheet"))

    fresh = await login(lab, uuid4().int % (2**46) + 2**46, nick="next_person")
    await accept_rules(fresh)
    assert (await fresh("bootstrap"))["matchReason"] == "nick"
    if failure == "access":
        wire.before = lambda: response(wire.token.encode(), 403)
    elif failure == "empty":
        wire.tab("Люди", [HEADER])
    else:
        wire.tab("Люди", [HEADER, [*PERSON[:2], "Неизвестный отдел", *PERSON[3:]]])
    lab.now = lab.scalar("SELECT next_check FROM sync_state")
    assert await bot_exchange.run_once(lab.store, client)
    error = result(lab)["error"]
    assert error and wire.src not in error and wire.token not in error and PERSON[0] not in error
    assert lab.scalar("SELECT error FROM sync_state")
    assert lab.scalar("SELECT snapshot FROM sync_state") == old
    assert lab.scalar("SELECT last_success FROM sync_state") == old_time
    assert json.loads(lab.scalar("SELECT data FROM mock_sheet")) == old_data | {"available": False}
    assert (await fresh("bootstrap"))["matchReason"] == "unavailable"
    assert (await api("bootstrap"))["me"]["label"] == "Активист"
    assert (
        lab.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'sync-error:%' AND staff_only=1")
        == 1
    )
    assert lab.scalar("SELECT next_check FROM sync_state") == lab.now + 300
    wire.before = None
    wire.tab("Люди", valid)
    lab.now += 299
    assert not await bot_exchange.run_once(lab.store, client)
    lab.now += 1
    assert await bot_exchange.run_once(lab.store, client)
    assert not result(lab)["error"] and (await fresh("bootstrap"))["matchReason"] == "nick"
    assert not lab.scalar("SELECT error FROM sync_state")


async def test_rebind_requires_fresh_read_and_rejects_old_session(lab, wire, load):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    _, api = await enroll(lab)
    assert lab.scalar("SELECT json_extract(data,'$.available') FROM mock_sheet") == 1
    lab.run(connected.bind, lab.links)
    with pytest.raises(Problem) as denied:
        await api("bootstrap")
    assert denied.value.status == 401
    assert lab.scalar("SELECT json_extract(data,'$.available') FROM mock_sheet") == 0
    assert await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT json_extract(data,'$.available') FROM mock_sheet") == 1
    assert lab.scalar("SELECT count(*) FROM directory_links") == 1


async def test_lease_expiry_late_snapshot_cannot_undo_newer_job(lab, wire, load):
    await lab.accept("/membersync")
    lost = lab.run(bot_exchange.claim)
    old = await load().read_directory(lost["columns"])
    lab.now += 899
    assert not await bot_exchange.run_once(lab.store, load())
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Глава", PERSON[4]]])
    lab.now += 1
    assert await bot_exchange.run_once(lab.store, load())
    fresh = lab.scalar("SELECT data FROM mock_sheet")
    assert "Глава" in fresh
    lab.run(bot_exchange.finish, lost, old, None)
    assert lab.scalar("SELECT data FROM mock_sheet") == fresh
    assert lab.scalar("SELECT count(*) FROM sync_runs") == 1
    assert lab.scalar("SELECT count(*) FROM outbox WHERE event_key LIKE 'sheet-job:%'") == 1


async def test_connected_mapping_cannot_reinterpret_cached_names(lab, load):
    senior = await login(lab, SENIOR)
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    settings = await senior("settings")
    sync = settings["data"]["sync"]
    cols = sync["columns"]
    cols["first"], cols["last"] = cols["last"], cols["first"]
    await senior("settings", {"data": {"sync": sync}, "version": settings["version"]}, method="PUT")
    with pytest.raises(directory.SheetUnavailable):
        lab.run(directory.read_sheet)
    assert lab.scalar("SELECT next_check FROM sync_state") == lab.now
    await senior("sync", {})
    assert await bot_exchange.run_once(lab.store, client)
    assert next(iter(lab.run(directory.read_sheet)[0].values()))["data"]["first"] == "Учебный"


async def test_connected_settings_cannot_allow_unimportable_columns(lab):
    senior = await login(lab, SENIOR)
    settings = await senior("settings")
    sync = settings["data"]["sync"]
    sync["columns"].pop("faculty")
    with pytest.raises(Problem) as err:
        await senior("settings", {"data": {"sync": sync}, "version": settings["version"]}, method="PUT")
    assert err.value.status == 422


@pytest.mark.parametrize("reason", ["unaccepted_rules", "reports_disabled", "binding_changed"])
async def test_manual_report_loses_permission_before_claim(lab, wire, load, reason):
    score(lab)
    senior = await login(lab, SENIOR)
    job = await senior("reports/scoresync", {})
    if reason == "unaccepted_rules":
        lab.sql("DELETE FROM consents WHERE user_id=?", lab.ids[SENIOR])
    elif reason == "binding_changed":
        lab.store.links = replace(lab.links, bot_id=lab.links.bot_id + 1)
    else:
        lab.store.links = replace(lab.links, reports=False)
    assert not await bot_exchange.run_once(lab.store, load())
    assert set(result(lab, job["job"])) == {"error"}
    assert not wire.calls
    assert lab.scalar("SELECT state FROM report_exports") == "waiting"
    assert not lab.scalar("SELECT count(*) FROM report_sheet")


async def test_busy_publisher_waits_with_no_fake_receipt_and_eventually_retries(lab, wire, load):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    score(lab)
    with single_writer():
        assert await bot_exchange.run_once(lab.store, client)
    assert set(result(lab)) == {"error"} and not wire.batches
    assert lab.scalar("SELECT state FROM report_exports") == "error"
    assert not lab.scalar("SELECT count(*) FROM report_sheet")
    due = lab.scalar("SELECT retry FROM report_exports")
    assert due > lab.now
    lab.now = due - 1
    assert not await bot_exchange.run_once(lab.store, client)
    lab.now += 1
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab) == {"sent": 1, "waiting": 0, "failed": 0}
    assert len(wire.batches) == 1


async def test_lost_reply_and_manual_retry_from_bot_leave_single_remote_score(lab, wire, load):
    def lose():
        raise requests.Timeout(wire.token)

    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    score(lab)
    wire.after = lose
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab) == {"sent": 0, "waiting": 1, "failed": 1}
    wire.after = None
    await lab.accept("/scoresync")
    assert await bot_exchange.run_once(lab.store, client)
    assert result(lab) == {"sent": 1, "waiting": 0, "failed": 0}
    assert len(wire.batches) == 1 and len(wire.values("Баллы")) == 2
    assert lab.scalar("SELECT attempts FROM report_exports") == 2
    assert not lab.scalar("SELECT count(*) FROM report_sheet")
    lab.run(bot_queue.notices)
    await lab.all()
    assert all(wire.token not in text and wire.dst not in text for _, text, _ in lab.bot.messages)
