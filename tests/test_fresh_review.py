"""Full connected exchange with synthetic signed accounts and an in-memory Sheets transport."""

import json
from uuid import uuid4

import pytest
from test_connected import ADMIN, SENIOR
from test_connected import lab as lab
from test_connected_sheets import accept_rules, directory_reply, enroll, login, unstaff
from test_sheets_adapter import HEADER, PERSON, response
from test_sheets_adapter import account as account
from test_sheets_adapter import load as load
from test_sheets_adapter import wire as wire

from app import bot_exchange
from app.common import EXTERNAL, Problem, iso


async def disputed(lab, wire, load):
    tid = uuid4().int % (2**47) + 2**47
    wire.config["directory"]["columns"] = {"telegram": "ID"}
    wire.tab("Люди", [[*HEADER, "ID"], [*PERSON, tid]])
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    author = await login(lab, tid, nick="demo_test")
    senior = await login(lab, SENIOR)
    act = await accept_rules(author)
    await act("branch", scenario="wrong")
    posted = await act(
        "submit",
        scenario="wrong",
        data={"last": "Пример", "first": "Учебный", "org": ["СО"], "note": "Уточнить участие"},
    )
    path = "applications/" + str(posted["number"])
    assert "matches" not in await author(path)
    return client, author, senior, path, tid


def decision(card):
    return {
        "version": card["version"],
        "action": "approve",
        "reason": "Проверено",
        "reviewToken": card["matches"]["reviewToken"],
    }


async def test_fresh_comparison_does_not_decide_even_when_exact_and_level_required(lab, wire, load):
    client, author, senior, path, tid = await disputed(lab, wire, load)
    initial = await senior(path)
    assert initial["scenario"] == "wrong" and initial["matches"]["items"][0]["exact"]
    assert initial["matches"]["checkedAt"] == iso(lab.now)
    old = decision(initial)
    lab.now += 60
    wire.tab("Люди", [[*HEADER, "ID"], [*PERSON[:2], "Видео", "Руководитель", "-", tid]])
    pending = {"version": initial["version"]}
    key = uuid4().hex
    job = await senior("sync/" + path, pending, key=key)
    assert job == await senior("sync/" + path, pending, key=key)
    status = f"sync/jobs/{job['job']}"
    receipt = await senior(status)
    assert receipt["status"] == "waiting" and receipt["finishedAt"] is None
    assert (await senior(path)) == initial
    assert await bot_exchange.run_once(lab.store, client)
    done = await senior(status)
    assert done == {
        "job": job["job"],
        "status": "finished",
        "error": None,
        "changed": 0,
        "issues": 0,
        "finishedAt": iso(lab.now),
    }
    assert not await bot_exchange.run_once(lab.store, client)
    fresh = await senior(path)
    assert fresh["status"] == "pending" and fresh["history"] == initial["history"]
    assert fresh["matches"]["checkedAt"] == iso(lab.now)
    assert fresh["matches"]["items"][0]["head"]
    assert fresh["matches"]["reviewToken"] != old["reviewToken"]
    assert not (await author("bootstrap"))["me"]["verified"]
    assert not lab.scalar("SELECT count(*) FROM reviews")
    with pytest.raises(Problem) as stale:
        await senior(path + "/actions", old | {"level": EXTERNAL})
    assert stale.value.status == 409
    choose = decision(fresh)
    for extra in ({}, {"level": ""}, {"level": None}, {"level": "Активист"}, {"level": False}):
        with pytest.raises(Problem) as err:
            await senior(path + "/actions", choose | extra)
        assert err.value.status == 422 and "level" in err.value.fields
    with pytest.raises(Problem) as err:
        await senior(path + "/actions", choose | {"reason": " "})
    assert set(err.value.fields) == {"level", "reason"}
    assert not lab.scalar("SELECT count(*) FROM reviews")
    await senior(path + "/actions", choose | {"level": EXTERNAL})
    after = await author("bootstrap")
    assert after["me"]["source"] == "manual" and after["me"]["profile"]["level"] == EXTERNAL
    assert not after["rights"]["admin"] and not after["rights"]["special"]
    assert lab.scalar("SELECT level FROM reviews") == EXTERNAL
    with pytest.raises(Problem) as err:
        await senior("sync/" + path, {"version": fresh["version"]})
    assert err.value.status == 409


@pytest.mark.parametrize("failure", ["partial", "denied", "invalid"])
async def test_failed_check_retains_last_success_and_blocks_untrusted_match(lab, wire, load, failure):
    client, author, senior, path, tid = await disputed(lab, wire, load)
    old = await senior(path)
    raw = json.loads(lab.scalar("SELECT data FROM mock_sheet"))
    lab.now += 90
    if failure == "denied":
        wire.before = lambda: response(wire.token.encode(), 403)
    elif failure == "invalid":
        wire.tab("Люди", [[*HEADER, "ID"], [*PERSON[:2], "Чужой отдел", "Глава", "-", tid]])
    else:
        wire.tabs["Люди"]["data"][0]["startRow"] = 1

    async def refresh():
        receipt = await senior("sync/" + path, {"version": old["version"]})
        assert await bot_exchange.run_once(lab.store, client)
        return await senior(f"sync/jobs/{receipt['job']}")

    failed = await refresh()
    assert failed["status"] == "finished" and failed["error"]
    assert wire.token not in str(failed) and wire.src not in str(failed)
    now = await senior(path)
    assert now["matches"]["error"] and not now["matches"]["items"]
    assert now["matches"]["checkedAt"] == old["matches"]["checkedAt"]
    assert json.loads(lab.scalar("SELECT data FROM mock_sheet")) == raw | {"available": False}
    assert (await author("bootstrap"))["stage"] == "waiting"
    with pytest.raises(Problem) as stale:
        await senior(path + "/actions", decision(old) | {"level": EXTERNAL})
    assert stale.value.status == 409
    wire.before = None
    wire.tab("Люди", [[*HEADER, "ID"], [*PERSON, tid]])
    lab.now += 10
    assert not (await refresh())["error"]
    restored = await senior(path)
    assert restored["matches"]["checkedAt"] == iso(lab.now)
    assert restored["matches"]["items"] == old["matches"]["items"]
    assert not lab.scalar("SELECT count(*) FROM reviews")


@pytest.mark.parametrize("case", ["decision", "permissions", "columns"])
async def test_expired_review_context_during_http_drops_response(lab, wire, load, case):
    client, _, senior, path, tid = await disputed(lab, wire, load)
    job = await senior("sync/" + path, {"version": 1})
    original = lab.scalar("SELECT data FROM mock_sheet")
    wire.tab("Люди", [[*HEADER, "ID"], [*PERSON[:3], "Глава", "-", tid]])

    def interrupt():
        if case == "permissions":
            unstaff(lab)
        elif case == "columns":
            lab.sql("UPDATE settings SET data=json_set(data,'$.sync.columns.first','Новое поле')")
        else:
            lab.sql("UPDATE applications SET status='rejected',version=version+1")
        return directory_reply(wire)

    wire.before = interrupt
    assert await bot_exchange.run_once(lab.store, client)
    assert lab.scalar("SELECT data FROM mock_sheet") == original
    status = f"sync/jobs/{job['job']}"
    if case == "permissions":
        with pytest.raises(Problem) as denied:
            await senior(status)
        assert denied.value.status == 404
    else:
        assert (await senior(status))["error"]


async def test_poll_only_own_directory_jobs_and_check_target_version(lab, wire, load):
    client, author, senior, path, _ = await disputed(lab, wire, load)
    other = await login(lab, ADMIN)
    with pytest.raises(Problem) as denied:
        await other("sync/" + path, {"version": 1})
    assert denied.value.status == 403
    with pytest.raises(Problem) as stale:
        await senior("sync/" + path, {"version": 8})
    assert stale.value.status == 409
    lab.sql("UPDATE grants SET staff='senior' WHERE user_id=?", lab.ids[ADMIN])
    job = await senior("sync/" + path, {"version": 1})
    status = f"sync/jobs/{job['job']}"
    for who in [author, other]:
        with pytest.raises(Problem) as denied:
            await who(status)
        assert denied.value.status == 404
    claimed = lab.run(bot_exchange.claim)
    assert (await senior(status))["status"] == "running"
    raw = await client.read_directory(claimed["columns"])
    lab.run(bot_exchange.finish, claimed, raw, None)
    assert (await senior(status))["status"] == "finished"
    for job_id in (1, (await senior("reports/scoresync", {}))["job"]):
        with pytest.raises(Problem) as denied:
            await senior(f"sync/jobs/{job_id}")
        assert denied.value.status == 404


async def test_review_change_is_read_only_until_profile_sync_or_full_sync(lab, wire, load):
    client = load()
    assert await bot_exchange.run_once(lab.store, client)
    _, member = await enroll(lab)
    senior = await login(lab, SENIOR)
    initial = (await member("bootstrap"))["me"]
    form = {**initial["profile"], "unit": ["Видеоотдел"]}
    form.pop("level")
    change = await member("me/changes", {"version": initial["profileVersion"], "data": form})
    path = f"applications/{change['number']}"
    assert (await senior(path))["kind"] == "change"
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Глава", PERSON[4]]])

    async def run(url, body):
        receipt = await senior(url, body)
        assert await bot_exchange.run_once(lab.store, client)
        done = await senior(f"sync/jobs/{receipt['job']}")
        assert done["status"] == "finished" and not done["error"]
        return done

    lab.now += 30
    assert (await run("sync/" + path, {"version": 1}))["changed"] == 0
    assert (await member("bootstrap"))["me"] == initial
    assert not (await senior(path))["stale"]
    uid = initial["id"]
    details = await senior(f"people/{uid}")
    assert details["lastSync"] != iso(lab.now)
    assert (await run(f"people/{uid}/actions", {"action": "sync", "version": initial["version"]}))[
        "changed"
    ] == 1
    assert (await senior(f"people/{uid}"))["lastSync"] == iso(lab.now)
    assert (await member("bootstrap"))["rights"]["special"]
    assert (await senior(path))["stale"]
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Стажёр", PERSON[4]]])
    lab.now += 30
    assert (await run("sync", {}))["changed"] == 1
    assert not (await member("bootstrap"))["rights"]["special"]
    assert (await senior("sync"))["last"] == iso(lab.now)


async def test_same_snapshot_advances_freshness_without_losing_review(lab, wire, load):
    client, author, senior, path, _ = await disputed(lab, wire, load)
    before = await senior(path)
    body = {"version": before["version"]}
    key = uuid4().hex
    receipt = await senior("sync/" + path, body, key=key)
    lab.now += 30
    assert await bot_exchange.run_once(lab.store, client)
    assert await senior("sync/" + path, body, key=key) == receipt
    assert not await bot_exchange.run_once(lab.store, client)
    after = await senior(path)
    assert after["matches"] == before["matches"] | {"checkedAt": iso(lab.now)}
    assert (await author("bootstrap"))["stage"] == "waiting"
    assert not lab.scalar("SELECT count(*) FROM reviews")


async def test_decided_before_claim_skips_reader(lab, wire, load):
    client, author, senior, path, _ = await disputed(lab, wire, load)
    before = await senior(path)
    task = await senior("sync/" + path, {"version": before["version"]})
    await senior(
        path + "/actions",
        {
            "version": before["version"],
            "action": "return",
            "reason": "Проверь данные",
            "fields": ["last"],
        },
    )
    wire.before = lambda: pytest.fail("A closed review must not request the table")
    assert not await bot_exchange.run_once(lab.store, client)
    done = await senior(f"sync/jobs/{task['job']}")
    assert done["status"] == "finished" and done["error"]
    after = await senior(path)
    assert after["status"] == "correction"
    assert not (await author("bootstrap"))["rights"]["member"]
