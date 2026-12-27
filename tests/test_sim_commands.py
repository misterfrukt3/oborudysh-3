"""HTTP only. Synthetic accounts, local channels and a named temporary SQLite pilot."""

from uuid import uuid4

import pytest
from test_foundation import env as env

from app import auth
from app.http import STORE
from tools import backup


async def write(env, sql, *args):
    await env.app[STORE].call(lambda c: c.sql(sql, *args))


async def snapshot(env):
    return await env.app[STORE].call(
        lambda c: [
            tuple(tuple(row) for row in c.all(f"SELECT * FROM {table} ORDER BY rowid"))
            for table in (
                "settings",
                "bookings",
                "talk_threads",
                "channel_sim",
                "report_seen",
                "report_scores",
                "report_daily",
                "report_exports",
                "outbox",
                "report_health",
                "sync_runs",
            )
        ]
    )


async def test_public_chat_and_forward_are_pure_and_never_ask_or_configure_channels(env):
    new, member = await env.actor("new"), await env.actor("member")
    before = await snapshot(env)
    assert (await new.get("/sim/chatid"))["chatId"] == str(auth.ACTORS["new"]["id"])
    assert (await member.get("/sim/chatid/private"))["chatId"] != (await new.get("/sim/chatid"))[
        "chatId"
    ]
    for room in ("group", "channel"):
        cid = (await new.get("/sim/chatid/" + room))["chatId"]
        assert cid.startswith("-") and cid == (await member.get("/sim/forward/" + room))["chatId"]
    assert "chatId" not in await new.get("/sim/forward/hidden")
    await new.get("/sim/forward/private", 404)
    await new.get("/sim/chatid/123", 404)
    await new.cmd("/sim/forward", {"chatId": "123", "connect": True}, 404)
    assert await snapshot(env) == before


async def test_start_links_validate_visibility_and_never_change_start_or_drafts(env):
    anon, owner, other = await env.actor("new"), await env.actor("member"), await env.actor("head")
    senior = await env.actor("senior")
    hello = await anon.get("/sim/start")
    assert hello["route"] == "entry" and all(x in hello["message"] for x in ("626", "628", "регистрац"))
    await write(
        env,
        """INSERT INTO bookings(id,user_id,kind,starts,ends,title,org,created,updated)
        VALUES(12,?,'626',1,2,'Сюжет','СО',1,1)""",
        owner.uid,
    )
    await write(env, "UPDATE users SET start_page='day' WHERE id=?", senior.uid)
    for route in ("booking", "work", "chat"):
        result = await owner.get(f"/sim/start/{route}_12")
        assert result["route"] == f"{route}/12"
        assert result["bookingKind"] == "626" and result["displayNo"] == 1
        assert result["message"].startswith("Студия 626 №1.")
        await owner.get(f"/sim/start/{route}_1", 404)
        assert (await senior.get(f"/sim/start/{route}_12"))["route"] == f"{route}/12"
        for target in ("12", "13"):
            err = await other.get(f"/sim/start/{route}_{target}", 404)
            assert "Сюжет" not in str(err)
    for dest in ("studio_626", "studio_628", "model_1"):
        assert (await owner.get("/sim/start/" + dest))["route"] == dest.replace("_", "/")
    for dest in (
        "booking_012",
        "booking_0",
        "booking_12345678901234567",
        "model_99999",
        "studio_627",
        "review_1",
        "kit_1",
        "old_12",
        "admin",
        "https:",
    ):
        await owner.get("/sim/start/" + dest, 404)
    assert await env.scalar("SELECT start_page FROM users WHERE id=?", senior.uid) == "day"
    assert (await anon.get())["stage"] == "intro"


@pytest.mark.parametrize("role", ["new", "member", "head", "admin", "tech", "senior", "second"])
async def test_eligibility_checked_for_each_real_api_call(env, role):
    a = await env.actor(role)
    senior = role in ("senior", "second")
    admin = senior or role in ("admin", "tech")
    menu = (await a.get("/sim"))["commands"]
    assert "chatid" in menu and "start" in menu
    assert ("test" in menu) == admin and ("digest" in menu) == admin
    assert ("membersync" in menu) == senior and ("scorestatus" in menu) == senior
    if not admin:
        await a.get("/sim/test", 403)
        await a.get("/sim/digest/today", 403)
        await a.cmd("/sim/test", {"sample": "new"}, 403)
        await a.cmd("/sim/digest", {"period": "today"}, 403)
    if not senior:
        for path in ("scorestatus", "checks", "backup"):
            await a.get("/sim/" + path, 403)
        for path in ("backup", "membersync", "scoresync", "publish"):
            await a.cmd("/sim/" + path, {}, 403)


@pytest.mark.parametrize("flag", ["demo", "test_owner", "test_guests"])
async def test_hidden_outside_the_local_pilot(env, monkeypatch, flag):
    s = await env.actor("senior")
    if flag == "demo":
        monkeypatch.setattr(env.app[STORE], "demo", False)
        # A local fixture session itself expires at the mode boundary. Then exercise the
        # simulator guard with a synthetic session marked for the non-demo transport.
        await s.get("/sim", 401)
        await write(env, "UPDATE sessions SET transport='tg:memory' WHERE user_id=?", s.uid)
        assert not (await s.get())["demo"]
    elif flag == "test_owner":
        await write(env, "INSERT INTO test_owner VALUES(1,1)")
    else:
        await write(env, "INSERT INTO test_guests VALUES(1,1,'manual')")
    for path in ("/sim", "/sim/chatid/private", "/sim/start", "/sim/checks", "/sim/test"):
        await s.get(path, 404)
    await s.cmd("/sim/membersync", {}, 404)
    await s.cmd("/sim/test", {"sample": "studio"}, 404)
    assert await env.scalar("SELECT count(*) FROM report_runs") == 0


async def test_removed_commands_private_context_and_forged_target(env):
    s = await env.actor("senior")
    before = await snapshot(env)
    for old in (
        "offerstatus",
        "migrateold",
        "migrateold_preview",
        "membersync/apply",
        "offer/12",
        "question/12",
        "start/offer_42",
        "publish/now",
    ):
        await s.get("/sim/" + old, 404)
        await s.cmd("/sim/" + old, {}, 404)
    for name in ("membersync", "scoresync", "backup", "digest", "test"):
        await s.cmd("/sim/" + name, {"chat": "group", "target": "other", "apply": True}, 422)
    await s.cmd("/sim/test", {"sample": "missing"}, 422)
    await s.cmd("/sim/membersync", {}, 404, method="PUT")
    assert await snapshot(env) == before


async def test_all_samples_are_private_and_role_aware_without_work_side_effects(env):
    admin, senior = await env.actor("admin"), await env.actor("senior")
    examples = (await admin.get("/sim/test"))["examples"]
    assert len(examples) == 11
    before = await snapshot(env)
    for sample in examples:
        key = uuid4().hex
        msg = await admin.cmd("/sim/test", {"sample": sample}, key=key)
        assert msg["status"] == "sent" and msg["route"] == "inbox"
        assert msg == await admin.cmd("/sim/test", {"sample": sample}, key=key)
    inbox = (await admin.get("/reports/inbox"))["messages"]
    assert len(inbox) == 11 and "Общая очередь старших" not in str(inbox)
    assert not (await senior.get("/reports/inbox"))["messages"]
    await senior.cmd("/sim/test", {"sample": "personal"})
    assert "Общая очередь старших" in str(await senior.get("/reports/inbox"))
    assert not (await senior.get("/reports/channel"))["messages"]
    assert await snapshot(env) == before


async def test_digest_preview_is_personal_and_channel_requires_senior_new_token(env):
    admin, senior = await env.actor("admin"), await env.actor("senior")
    for period in ("today", "tomorrow", "2027-01-05", "open", "late", "unclaimed"):
        assert "token" in await admin.get("/sim/digest/" + period)
    await admin.get("/sim/digest/2027-02-31", 422)
    assert await env.scalar("SELECT count(*) FROM report_runs") == 0
    personal = await admin.cmd("/sim/digest", {"period": "today"})
    assert personal["status"] == "sent" and (await admin.get("/reports/inbox"))["messages"]
    assert not (await senior.get("/reports/inbox"))["messages"]
    arg = {"period": "today", "token": (await admin.get("/sim/digest"))["token"], "confirm": True}
    await admin.cmd("/sim/publish", arg, 403)
    await senior.cmd("/sim/publish", arg, 409)
    arg["token"] = (await senior.get("/sim/digest"))["token"]
    await senior.cmd("/sim/publish", {**arg, "confirm": False}, 422)
    assert not (await senior.get("/reports/channel"))["messages"]
    assert (await senior.cmd("/sim/publish", arg))["status"] == "sent"
    assert len((await senior.get("/reports/channel"))["messages"]) == 1
    assert await env.scalar("SELECT count(*) FROM report_scores") == 0


async def test_diagnostics_and_scorestatus_never_retry_or_emit(env):
    s = await env.actor("senior")
    await write(
        env,
        """INSERT INTO report_scores(id,uid,label,at,kind,amount,rate,reason)
                        VALUES('sample',?,'Участник',?,'issue',100,100,'Учебный пример')""",
        s.uid,
        env.now,
    )
    await write(env, "INSERT INTO report_faults VALUES('points',1,'down',1)")
    before = await snapshot(env)
    checks = await s.get("/sim/checks")
    assert checks["app"] and checks["db"] and checks["tableAvailable"]
    assert {t["name"] for t in checks["targets"]} == {"Рабочий канал", "Канал истории"}
    status = (await s.get("/sim/scorestatus"))["exchange"]
    assert [r["kind"] for r in status] == ["points", "final"] and status[0]["waiting"] == 1
    assert await snapshot(env) == before
    bad = await s.cmd("/sim/scoresync", {})
    assert bad["number"] and bad["sent"] == 0 and bad["waiting"] == bad["failed"] == 1
    failed = (await s.get("/sim/scorestatus"))["exchange"][0]
    assert failed["error"] == 1 and failed["lastError"] and failed["connection"] == "attention"
    good = await s.cmd("/sim/scoresync", {})
    assert good["number"] != bad["number"] and good["sent"] == 1 and good["waiting"] == 0
    assert (await s.cmd("/sim/scoresync", {}))["sent"] == 0
    assert await env.scalar("SELECT count(*) FROM report_sheet") == 1
    assert await env.scalar("SELECT attempts FROM report_exports") == 2


async def test_membersync_shares_report_and_private_receipt_revoked(env):
    senior, other = await env.actor("senior"), await env.actor("second")
    k = uuid4().hex
    result = await senior.cmd("/sim/membersync", {}, key=k)
    assert result["number"] > 0 and result["route"] == "sync" and not result["error"]
    assert result == await senior.cmd("/sim/membersync", {}, key=k)
    assert await env.scalar("SELECT count(*) FROM sync_runs") == 1
    await write(env, "UPDATE mock_sheet SET data=json_set(data,'$.available',json('false'))")
    assert not (await senior.get("/sim/checks"))["tableAvailable"]
    failure = await senior.cmd("/sim/membersync", {})
    assert failure["number"] != result["number"] and failure["error"]
    await write(env, "UPDATE grants SET staff='none' WHERE user_id=?", senior.uid)
    await senior.cmd("/sim/membersync", {}, key=k, status=403)
    await senior.get("/operations/" + k, 404)
    await other.get("/operations/" + k, 404)


async def test_backup_verification_no_path_retries_or_unverified_success(env, monkeypatch):
    s = await env.actor("senior")
    await s.cmd("/sim/backup", {}, 404)
    monkeypatch.setattr(backup, "VAR", env.app[STORE].path.parent)
    assert (await s.get("/sim/backup"))["available"]
    await s.cmd("/sim/backup", {"path": "other"}, 422)
    k = uuid4().hex
    r = await s.cmd("/sim/backup", {}, key=k)
    assert r["number"] and r["snapshot"]["size"] > 0 and ".sqlite" not in str(r)
    assert r == await s.cmd("/sim/backup", {}, key=k)
    assert len(list(backup._history("local", "manual"))) == 1
    r2 = await s.cmd("/sim/backup", {})
    assert r["number"] != r2["number"] and len(list(backup._history("local", "manual"))) == 2
    assert (await s.get("/backups"))["manual"] == r2["snapshot"]

    def broken(*args, **kwargs):
        raise OSError("Искусственный отказ")

    monkeypatch.setattr(backup, "_save", broken)
    failure = await s.cmd("/sim/backup", {}, 503)
    assert failure["code"] == "SNAPSHOT" and "Искусственный" not in str(failure)
    assert (await s.get("/sim/backup"))["manual"] == r2["snapshot"]


async def test_checks_separate_channel_retries_and_pending_personal_messages(env):
    s = await env.actor("senior")
    await write(
        env,
        """INSERT INTO channel_sim(event_key,target,created,body,attempts)
           VALUES('one','history',1,'{}',1),('two','work',1,'{}',0)""",
    )
    await write(
        env,
        """INSERT INTO outbox(event_key,recipient,created,message,route)
                     VALUES('personal',?,1,'Пример','entry')""",
        s.uid,
    )
    before = await snapshot(env)
    checks = await s.get("/sim/checks")
    assert checks["waiting"] == 3
    assert [t["retrying"] for t in checks["targets"]] == [False, True]
    assert await snapshot(env) == before


async def test_old_command_receipt_cannot_be_replayed_when_stand_is_repurposed(env):
    s = await env.actor("senior")
    k = uuid4().hex
    res = await s.cmd("/sim/membersync", {}, key=k)
    assert res["number"] > 0
    await write(env, "INSERT INTO test_owner VALUES(1,1)")
    await s.cmd("/sim/membersync", {}, key=k, status=404)
    assert await env.scalar("SELECT count(*) FROM sync_runs") == 1
