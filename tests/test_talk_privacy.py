"""Only the local delivery simulator and disposable SQLite fixtures are used."""

import pytest
from test_talk import local as local


def invitations(local, user):
    return [x["route"] for x in local.call(user, "bot")["items"] if "подключиться" in x["title"]]


def test_anonymous_assignment_does_not_identify_a_staff_author(local):
    n = local.ask(who="admin", anonymous=True)
    local.action("tech", n, "work")
    local.tick()
    views = []
    for candidate in ("admin", "senior"):
        previous = local.call("tech", n)["version"]
        result = local.action("tech", n, "transfer", to=local.ids[candidate])
        assert result["number"] == n and result["version"] == previous + 1
        before = local.store.run(lambda c: c.revision())
        local.tick()
        assert local.store.run(lambda c: c.revision()) == before + 1
        view = local.call("tech", n)
        assert view.pop("version") == previous + 1
        assert view["handler"] is None and view["status"] == "waiting"
        views.append(
            (view, local.call("tech"), local.call("tech", "bot"), local.call("tech", "counters"))
        )
        assert not invitations(local, "admin")
        assert not local.call("admin", "counters")["staffUnread"]
        if candidate == "admin":
            assert not local.query(
                "SELECT recipient FROM talk_delivery WHERE event_key LIKE 'invite:%'"
            )
    assert views[0] == views[1]
    assert invitations(local, "senior") == [f"talk/{n}"]
    local.action("senior", n, "work")
    assert local.call("tech", n)["handler"]["id"] == local.ids["senior"]
    assert not invitations(local, "senior")


def test_suppressed_invitation_still_leaves_a_live_queue(local):
    n = local.ask(who="admin", anonymous=True)
    local.action("tech", n, "transfer", to=local.ids["admin"])
    local.action("admin", n, "send", text="Дополнение")
    local.tick()
    assert local.call("tech", "counters")["waiting"] == 1
    assert any("Новое сообщение автора" in i["title"] for i in local.call("tech", "bot")["items"])
    local.action("tech", n, "send", text="Ответ")
    assert local.call("admin", n)["handler"]["id"] == local.ids["tech"]
    assert not local.call("senior", "counters")["waiting"]


@pytest.mark.parametrize("reason", ["reassigned", "revoked", "closed", "skipped", "answered"])
def test_confidential_invitation_rechecks_access_and_work_before_retry(local, reason):
    n = local.ask(topic="complaint", subject=local.ids["admin"], anonymous=True)
    local.query("UPDATE grants SET staff='senior' WHERE user_id=?", local.ids["admin"])
    for who in ("admin", "tech"):
        local.call("senior", n, {"action": "transfer", "to": local.ids[who], "version": 1}, status=422)
    local.query("INSERT INTO talk_faults VALUES('bot',?)", local.ids["second"])
    local.action("senior", n, "transfer", to=local.ids["second"])
    local.tick()
    assert not invitations(local, "second")
    if reason == "reassigned":
        local.action("senior", n, "transfer", to=local.ids["senior"])
    elif reason == "revoked":
        local.query("UPDATE grants SET staff='admin' WHERE user_id=?", local.ids["second"])
    elif reason == "closed":
        local.action("senior", n, "close")
        local.action("member", n, "continue", text="Снова вопрос")
    elif reason == "skipped":
        local.action("senior", n, "skip")
    else:
        local.action("senior", n, "send", text="Отвечаю")
    local.query("DELETE FROM talk_faults")
    local.now += 20
    local.tick()
    assert not invitations(local, "second")
    assert not local.call("admin", "bot")["items"]
    assert not local.call("tech", "bot")["items"]
    if reason == "reassigned":
        assert invitations(local, "senior") == [f"talk/{n}"]


def failed_addressed_delivery(local):
    room = local.booking("member", "626")
    other = local.booking("manual", "626")
    req = {"mode": "groups", "text": "Встреча в студии 626", "filters": {"booking": [room, other]}}
    n = local.call("senior", "broadcasts", req)["number"]
    path = f"broadcasts/{n}"
    local.query("INSERT INTO talk_faults VALUES('broadcast',?)", local.ids["member"])
    local.call("senior", path, {"action": "send", "version": 1, "confirm": True})
    local.query("DELETE FROM talk_faults")
    preview = local.call("senior", path)
    assert preview["failed"] == 1 and preview["delivered"] == 1
    return room, path, {"action": "retry", "version": 2, "confirm": True}


@pytest.mark.parametrize("cause", ["moved", "missing_snapshot"])
def test_addressed_retry_refuses_an_outdated_message(local, cause):
    room, path, retry = failed_addressed_delivery(local)
    if cause == "moved":
        local.query("UPDATE bookings SET kind='628' WHERE id=?", room)
    else:
        local.query("UPDATE talk_broadcasts SET data=json_remove(data,'$.bookingRefs')")
    before = local.call("senior", path)
    local.call("senior", path, retry, status=409)
    assert local.call("senior", path) == before
    assert not local.call("member", "bot")["items"]
    assert len(local.call("manual", "bot")["items"]) == 1
    assert local.query("SELECT count(*) FROM outbox") == [(0,)]


def test_addressed_retry_rechecks_sender_and_recipient(local):
    _, path, retry = failed_addressed_delivery(local)
    local.query("UPDATE grants SET staff='admin' WHERE user_id=?", local.ids["senior"])
    local.call("senior", path, retry, status=403)
    local.query("UPDATE grants SET staff='senior' WHERE user_id=?", local.ids["senior"])
    local.query("UPDATE users SET archived=? WHERE id=?", local.now, local.ids["member"])
    before = local.call("senior", path)
    assert before["failed"] == 1 and not before["retryable"]
    version = local.store.run(lambda c: c.revision())
    for extra in ({}, {"retryIds": [local.ids["member"]]}, {"retryIds": []}):
        local.call("senior", path, {**retry, **extra}, status=409)
        assert local.call("senior", path) == before
        assert local.store.run(lambda c: c.revision()) == version
    assert local.query(
        "SELECT attempts,delivered FROM talk_recipients WHERE recipient=?", local.ids["member"]
    ) == [(1, None)]
    assert not local.call("member", "bot")["items"]
    assert len(local.call("manual", "bot")["items"]) == 1
    assert local.query("SELECT count(*) FROM outbox") == [(0,)]
    assert local.query(
        "SELECT attempts FROM talk_recipients WHERE recipient=?", local.ids["manual"]
    ) == [(1,)]
