"""Initial connected-installation check. No real directory, credentials, or Telegram."""

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from test_first_opening import LINKS, NOW, start
from test_first_opening import store as store

from app import auth, connected, directory, service
from app.common import MB
from app.store import Store

TID = 752001
PERSON = {"id": TID, "username": "demo_test", "first_name": "Учебный"}
DATA = {"last": "Пример", "first": "Учебный", "org": [MB], "unit": ["Фотоотдел"], "level": "Стажёр"}


def one(store, sql, *params):
    return store.run(lambda c: c.one(sql, *params)[0])


def update(store, sql, *params):
    store.run(lambda c: c.sql(sql, *params).rowcount)


def login(store, actor=PERSON):
    secret = uuid4().hex
    body = {"initData": auth.sign_fixture(secret, actor, int(store.clock())), "transport": "memory"}
    session, token = store.run(auth.login, body, secret, True)

    def api(path="bootstrap", body=None):
        return store.run(
            service.execute,
            token,
            "memory",
            session["csrf"],
            "GET" if body is None else "POST",
            path,
            body or {},
            uuid4().hex,
        )

    return api


def pending(store, typo=False):
    store.run(start)
    raw = json.loads(one(store, "SELECT data FROM mock_sheet"))
    if not typo:
        # The directory has not completed its initial refresh yet.
        store.run(connected.bind, LINKS)
    api = login(store)

    def act(action, **kw):
        return api("registration/actions", {"action": action, "version": api()["me"]["version"], **kw})

    act("start")
    act("accept", versions={r["id"]: r["version"] for r in api()["rules"]})
    data = {**DATA, "first": "Учебник"} if typo else DATA
    response = act("submit", scenario="manual", draftVersion=0, data=data)
    assert response["status"] == "pending" and api()["stage"] == "waiting"
    if typo:
        api(
            f"applications/{response['number']}/actions",
            {"action": "resubmit", "version": 1, "data": DATA, "draftVersion": 0},
        )
        assert api()["application"]["version"] == 2
    client = SimpleNamespace(read_directory=AsyncMock(return_value=raw))
    return client, api


@pytest.mark.parametrize("typo,explicit", [(False, False), (True, False), (False, True)])
async def test_bootstrap_read_again_never_assigns_staff_or_loses_application_versions(
    store, typo, explicit
):
    client, api = pending(store, typo)
    raw = client.read_directory.return_value
    if explicit:
        raw["rows"][0][1] = TID
    with pytest.raises(ValueError):
        store.run(connected.first_senior, TID)
    await connected.recheck_first(store, client, TID)
    view = api()
    assert view["stage"] == "member" and not view["rights"]["admin"]
    assert view["me"]["profile"]["level"] == "Активист"
    assert view["me"]["source"] == "sheet"
    assert view["application"]["status"] == "approved"
    assert len(view["application"]["history"]) == 1 + int(typo)
    assert not one(store, "SELECT count(*) FROM reviews")
    assert one(store, "SELECT count(*) FROM directory_links") == int(not explicit)
    assert (
        one(
            store,
            "SELECT count(*) FROM audit WHERE actor IS NULL AND event='Повторная сверка до первого назначения'",
        )
        == 1
    )
    assert one(store, "SELECT count(*) FROM outbox WHERE event_key LIKE 'first-recheck:%'") == 1
    with pytest.raises(ValueError):
        await connected.recheck_first(store, client, TID)
    client.read_directory.assert_awaited_once()
    store.run(connected.first_senior, TID)
    store.run(connected.bind, LINKS)
    assert login(store)()["rights"]["senior"]


@pytest.mark.parametrize(
    "mutation",
    [
        "later",
        "expired",
        "reviewed",
        "other",
        "wrong",
        "old_rules",
        "blocked",
        "unsigned",
        "changed_nick",
        "staff",
        "appointed",
        "not_the_owner",
        "not_linked",
        "archived",
        "restarted",
    ],
)
async def test_first_recheck_is_limited_to_unreviewed_manual_on_new_signed_login(store, mutation):
    client, _ = pending(store)
    if mutation == "later":
        store.clock = lambda: NOW + auth.INIT_TTL + 1
    elif mutation == "expired":
        update(store, "UPDATE sessions SET expires=?", NOW)
    elif mutation == "reviewed":
        update(
            store,
            "INSERT INTO reviews SELECT id,version,user_id,?,'return','[]','Уточнить',null FROM applications",
            NOW,
        )
    elif mutation in ("wrong", "other"):
        update(store, "UPDATE applications SET scenario=?", mutation)
    elif mutation == "old_rules":
        update(store, "DELETE FROM consents")
    elif mutation == "blocked":
        update(
            store,
            "INSERT INTO restrictions(user_id,scope,reason,actor,created) SELECT id,'all','Пауза',id,? FROM users",
            NOW,
        )
    elif mutation == "unsigned":
        update(store, "UPDATE sessions SET signed_username=NULL")
    elif mutation == "changed_nick":
        login(store, {**PERSON, "username": "another_name"})
    elif mutation == "staff":
        update(store, "UPDATE grants SET staff='senior'")
    elif mutation == "appointed":
        store.run(lambda c: c.audit(None, "Первое назначение старшего оператором"))
    elif mutation == "not_linked":
        store.links = None
    elif mutation == "archived":
        update(store, "UPDATE users SET archived=?", NOW)
    elif mutation == "restarted":
        store.run(connected.bind, LINKS)
    with pytest.raises(ValueError):
        await connected.recheck_first(store, client, TID + int(mutation == "not_the_owner"))
    client.read_directory.assert_not_awaited()
    assert one(store, "SELECT status FROM applications") == "pending"
    assert not one(store, "SELECT count(*) FROM users WHERE verified IS NOT NULL")


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate_nick",
        "duplicate_name",
        "full_name",
        "wrong_id",
        "missing",
        "offline",
        "changed",
        "login_expired",
    ],
)
async def test_first_recheck_needs_unambiguous_fresh_source_at_commit(store, mutation):
    client, _ = pending(store, True)
    old = one(store, "SELECT data FROM mock_sheet")
    raw = client.read_directory.return_value
    row, other = raw["rows"]
    if mutation == "duplicate_nick":
        other[2] = row[2].upper()
    if mutation == "duplicate_name":
        other[3:6] = row[3:6]
    if mutation == "full_name":
        row[5] = "Второе"
    if mutation == "wrong_id":
        row[1] = TID + 1
    if mutation == "offline":
        client.read_directory.side_effect = TimeoutError()
    if mutation == "missing":
        raw["complete"] = False
    if mutation in ("changed", "login_expired"):

        async def change(_):
            if mutation == "changed":
                update(store, "UPDATE applications SET version=version+1")
            else:
                store.clock = lambda: NOW + auth.INIT_TTL + 1
            return raw

        client.read_directory.side_effect = change
    with pytest.raises((ValueError, directory.SheetUnavailable, TimeoutError)):
        await connected.recheck_first(store, client, TID)
    client.read_directory.assert_awaited_once()
    assert one(store, "SELECT data FROM mock_sheet") == old
    assert one(store, "SELECT status FROM applications") == "pending"
    assert not one(store, "SELECT count(*) FROM directory_links")
    assert not one(store, "SELECT count(*) FROM grants WHERE staff!='none' OR head=1")


def test_stopped_instance_operator_recovers_then_separately_appoints(store, monkeypatch, capsys):
    client, _ = pending(store, typo=True)
    home = store.path.parent.resolve()
    home.chmod(0o700)
    store.path = store.path.rename(home / connected.FILE)
    store.path.chmod(0o600)
    client.directory_enabled = True
    client.reports_enabled = False
    monkeypatch.setattr(connected, "HERE", home)
    monkeypatch.setattr(connected.sheets, "load", lambda: client)
    monkeypatch.setattr(
        connected,
        "read_private",
        lambda _: {
            "enabled": True,
            "bot_id": LINKS.bot_id,
            "bot_name": "sample_bot",
            "origin": "https://sample.invalid",
        },
    )
    monkeypatch.setattr(
        connected, "Store", lambda path, demo: Store(path, demo=demo, clock=lambda: NOW)
    )
    monkeypatch.setattr(connected.sys.stdin, "isatty", lambda: True)

    def run(action, confirmation):
        monkeypatch.setattr(connected.sys, "argv", ["connected", action])
        answers = iter([str(TID), confirmation])
        monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
        original = os.umask(0o077)
        try:
            connected.main()
        finally:
            os.umask(original)

    run("recheck-first", "НАЗНАЧИТЬ")
    client.read_directory.assert_not_awaited()
    assert one(store, "SELECT status FROM applications") == "pending"
    with pytest.raises(SystemExit):
        run("first-senior", "НАЗНАЧИТЬ")
    run("recheck-first", "СВЕРИТЬ")
    assert one(store, "SELECT status FROM applications") == "approved"
    assert one(store, "SELECT staff FROM grants") == "none"
    run("first-senior", "НАЗНАЧИТЬ")
    assert one(store, "SELECT staff FROM grants") == "senior"
    with pytest.raises(SystemExit):
        run("recheck-first", "СВЕРИТЬ")
    client.read_directory.assert_awaited_once()
    output = capsys.readouterr().out
    assert (
        "Первый старший назначен" in output
        and PERSON["username"] not in output
        and str(TID) not in output
    )
