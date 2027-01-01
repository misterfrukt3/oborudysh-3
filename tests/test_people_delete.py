"""09.08. Empty registrations only. No account aliases or operational records can be recycled."""

import json
from uuid import uuid4

import pytest
from test_connected import SENIOR
from test_connected import lab as lab
from test_connected_sheets import accept_rules, login
from test_foundation import env as env

from app import bot_exchange, bot_queue, people
from app.common import EXTERNAL, Problem, fixture
from app.http import STORE
from app.people_delete import DELETED

DELETE = {"action": "delete", "kind": "test", "reason": "Проверка анкеты", "confirm": True}


async def registration(env, approve=True):
    senior, user = await env.actor("senior"), await env.actor()
    form = await user.submit()
    path = "/applications/" + str(form["number"])
    if approve:
        data = await senior.get(path)
        await senior.cmd(
            path + "/actions",
            {
                "action": "approve",
                "level": "Активист",
                "version": data["version"],
                "reason": "Проверено",
                "reviewToken": data["matches"]["reviewToken"],
            },
        )
    return senior, user, form["number"]


@pytest.mark.parametrize("approved", [True, False])
async def test_delete_discards_sessions_and_approvals_then_registration_starts_over(env, approved):
    senior, user, number = await registration(env, approved)
    second = await env.actor()
    path = f"/people/{user.uid}"
    card = await senior.get(path)
    assert card["canDelete"]
    if approved:
        assert "canDelete" not in await (await env.actor("admin")).get(path)
    for body in ({"confirm": 1}, {"confirm": False}, {"kind": "other"}, {"reason": ""}):
        await senior.manage(user, {**DELETE, **body}, 422)
    await senior.manage(user, {**DELETE, "version": card["version"] - 1}, 409)
    await (await env.actor("admin")).cmd(path + "/actions", {**DELETE, "version": card["version"]}, 403)
    body = {**DELETE, "version": card["version"]}
    for _ in range(2):
        assert (await senior.cmd(path + "/actions", body, key="empty_profile_delete"))["deleted"]
    await user.get(status=401)
    await second.get(status=401)
    await senior.get(path, 404)
    await senior.get(f"/applications/{number}", 404)
    assert await env.scalar("SELECT count(*) FROM pragma_foreign_key_check") == 0
    assert (
        await env.scalar("SELECT count(*) FROM audit WHERE event=? AND actor=?", DELETED, senior.uid)
        == 1
    )
    log = json.loads(await env.scalar("SELECT detail FROM audit WHERE event=?", DELETED))
    assert log == {"kind": "test", "reason": DELETE["reason"], "userId": user.uid, "number": number}
    assert not await env.scalar("SELECT count(*) FROM consents WHERE user_id=?", user.uid)
    assert not await env.scalar("SELECT count(*) FROM operation_results WHERE user_id=?", user.uid)
    again = await env.actor()
    boot = await again.get()
    assert boot["stage"] == "intro" and boot["needsConsent"] and not boot["application"]
    assert not boot["rights"]["member"] and not boot["me"]["profile"]
    new = await again.submit()
    assert new["status"] == "pending" and new["number"] > number and again.uid > user.uid
    await senior.get(path, 404)
    await senior.get(f"/applications/{number}", 404)
    await senior.cmd(
        f"/applications/{number}/actions",
        {"action": "approve", "version": 1, "level": "Активист", "reason": "Старая карточка"},
        404,
    )
    assert (await again.get())["application"]["status"] == "pending"


@pytest.mark.parametrize(
    "case",
    ["former_admin", "former_head", "talk", "booking", "picker", "invited", "link", "restriction"],
)
async def test_history_or_training_can_never_be_erased(env, case):
    senior, user, _ = await registration(env)
    path = f"/people/{user.uid}"
    assert (await senior.get(path))["canDelete"]
    if case.startswith("former"):
        rights = {"action": "rights", "staff": "none", "head": False}
        await senior.manage(
            user,
            {
                **rights,
                "staff": "admin" if case == "former_admin" else "none",
                "head": case == "former_head",
            },
        )
        await senior.manage(user, rights)
    elif case == "restriction":
        await senior.manage(user, {"action": "restrict", "scopes": ["equipment"], "until": None})
        rid = (await senior.get(path))["restrictions"][0]["id"]
        await senior.manage(user, {"action": "lift", "restriction": rid})
    else:

        def seed(c):
            if case == "talk":
                c.sql(
                    """INSERT INTO talk_threads(owner,topic,title,anonymous,origin,created)
                    VALUES(?,'other','Проверка',1,'app',?)""",
                    user.uid,
                    c.now,
                )
            elif case == "booking":
                c.sql(
                    """INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
                   VALUES(?,'626',1,2,1,1,'Тест','ССФ','cancelled',2)""",
                    user.uid,
                )
            elif case == "link":
                c.sql(
                    "INSERT INTO directory_links SELECT 'linked',telegram_id FROM users WHERE id=?",
                    user.uid,
                )
            elif case == "picker":
                c.sql("UPDATE sessions SET transport='local:phone' WHERE user_id=?", user.uid)
            elif case == "invited":
                c.sql("INSERT INTO test_owner VALUES(1,1)")

        await env.app[STORE].call(seed)
    assert not (await senior.get(path))["canDelete"]
    await senior.manage(user, DELETE, 403)
    assert (await senior.get(path))["verified"]


async def test_no_deleting_self_staff_or_sheet(env):
    senior = await env.actor("senior")
    for role in ("senior", "second", "admin", "head", "member", "manual", "trainee"):
        user = await env.actor(role)
        assert not (await senior.get(f"/people/{user.uid}"))["canDelete"]
        await senior.manage(user, DELETE, 403)


async def test_temporary_senior_cannot_erase_another_registration(env):
    senior, user, _ = await registration(env)

    def pretend(c):
        c.signed_in(senior.uid)
        c.preview_user = dict(c.me)
        assert not people.detail(c, user.uid)["canDelete"]
        with pytest.raises(Problem) as denied:
            people.manage(c, user.uid, {**DELETE, "version": c.user(user.uid)["version"]})
        assert denied.value.status == 403

    await env.app[STORE].call(pretend)
    assert (await user.get())["rights"]["member"]


async def connected_form(lab, tid):
    senior, user = await login(lab, SENIOR), await login(lab, tid)
    act = await accept_rules(user)
    form = await act(
        "submit", scenario="manual", data={"last": "Тестовая", "first": "Лада", "org": ["СО"]}
    )
    uid = (await user("bootstrap"))["me"]["id"]
    return senior, user, f"applications/{form['number']}", f"people/{uid}", uid


async def approve(senior, path):
    card = await senior(path)
    await senior(
        path + "/actions",
        {
            "action": "approve",
            "level": EXTERNAL,
            "version": card["version"],
            "reason": "Проверено",
            "reviewToken": card["matches"]["reviewToken"],
        },
    )


async def protected(senior, folder):
    card = await senior(folder)
    assert not card["canDelete"]
    with pytest.raises(Problem) as denied:
        await senior(folder + "/actions", DELETE | {"version": card["version"]})
    assert denied.value.status == 403


async def test_connected_receipt_keeps_number_without_replaying_old_decision(lab):
    tid = uuid4().int % (2**47) + 2**47
    senior, user, path, folder, uid = await connected_form(lab, tid)
    await approve(senior, path)
    await protected(senior, folder)
    lab.run(bot_queue.notices)
    await protected(senior, folder)
    await lab.all()
    receipt = lab.run(lambda c: dict(c.one("SELECT * FROM bot_delivery WHERE owner=?", uid)))
    assert receipt["status"] == "sent" and receipt["kind"] == "notice"
    card = await senior(folder)
    assert card["canDelete"]
    key = uuid4().hex
    for _ in range(2):
        assert (await senior(folder + "/actions", DELETE | {"version": card["version"]}, key=key))[
            "deleted"
        ]
    assert lab.run(lambda c: dict(c.one("SELECT * FROM bot_delivery WHERE id=?", receipt["id"]))) == (
        receipt | {"owner": None, "chat": 0}
    )
    assert (
        lab.scalar("SELECT count(*) FROM outbox WHERE event_key=?", json.loads(receipt["body"])["key"])
        == 0
    )
    assert lab.scalar("SELECT count(*) FROM audit WHERE event=?", DELETED) == 1
    with pytest.raises(Problem) as expired:
        await user("bootstrap")
    assert expired.value.status == 401
    lab.run(bot_queue.notices)
    await lab.all()
    first = [text for to, text, _ in lab.bot.messages if to == tid]
    assert len(first) == 1
    senior, again, new_path, _, new_uid = await connected_form(lab, tid)
    assert uid != new_uid and path != new_path
    assert not (await again("bootstrap"))["inbox"]
    # Reusing the deleted outbox id would swallow the senior's next notification.
    lab.run(bot_queue.notices)
    await lab.all()
    assert lab.scalar(
        "SELECT delivered FROM outbox WHERE route=?", new_path.replace("applications", "review")
    )
    await approve(senior, new_path)
    lab.run(bot_queue.notices)
    await lab.all()
    delivered = [text for to, text, _ in lab.bot.messages if to == tid]
    assert len(delivered) == 2 and delivered[0] != delivered[1]
    assert [row["message"] for row in (await again("bootstrap"))["inbox"]] == [delivered[1]]
    assert not lab.scalar("SELECT count(*) FROM pragma_foreign_key_check")


@pytest.mark.parametrize(
    "stage", ["check", "failed", "sending", "foreign", "mismatch", "unpaired", "staff_reply"]
)
async def test_connected_unresolved_or_unrelated_receipts_block_removal(lab, stage):
    senior, _, path, folder, uid = await connected_form(lab, uuid4().int % (2**47) + 2**47)
    await approve(senior, path)
    lab.run(bot_queue.notices)
    await lab.all()
    if stage == "unpaired":
        lab.sql("DELETE FROM outbox WHERE recipient=?", uid)
    elif stage == "staff_reply":
        lab.sql(
            "UPDATE bot_delivery SET status='check',sent=NULL WHERE owner=? AND kind='notice'",
            lab.ids[SENIOR],
        )
    elif stage == "foreign":
        lab.sql("UPDATE bot_delivery SET kind='talk' WHERE owner=?", uid)
    elif stage == "mismatch":
        lab.sql("UPDATE bot_delivery SET body=json_set(body,'$.key','other') WHERE owner=?", uid)
    else:
        lab.sql(
            "UPDATE bot_delivery SET sent=NULL,status=?,claimed=? WHERE owner=?",
            stage,
            lab.now if stage == "sending" else None,
            uid,
        )
    await protected(senior, folder)


@pytest.mark.parametrize("check", ["application", "failed", "profile"])
async def test_connected_rechecks_keep_staff_receipts_and_individual_history(lab, check):
    senior, _, path, folder, uid = await connected_form(lab, uuid4().int % (2**47) + 2**47)
    if check == "profile":
        await approve(senior, path)
        lab.run(bot_queue.notices)
        await lab.all()
        target = await senior(
            folder + "/actions", {"action": "sync", "version": (await senior(folder))["version"]}
        )
    else:
        target = await senior("sync/" + path, {"version": (await senior(path))["version"]})
    await protected(senior, folder)
    job = lab.run(bot_exchange.claim)
    await protected(senior, folder)
    lab.run(
        bot_exchange.finish, job, fixture("organization"), "Нет таблицы" if check == "failed" else None
    )
    status = "sync/jobs/" + str(target["job"])
    before = await senior(status)
    assert before["status"] == "finished" and bool(before["error"]) == (check == "failed")
    card = await senior(folder)
    assert card["canDelete"]
    if check == "profile":
        history = (await senior("sync"))["runs"]
        assert history[0]["scope"] == uid
    assert (await senior(folder + "/actions", DELETE | {"version": card["version"]}))["deleted"]
    assert await senior(status) == before
    assert not lab.scalar("SELECT count(*) FROM bot_exchange WHERE scope=?", uid)
    if check == "profile":
        assert (await senior("sync"))["runs"] == history
    assert not lab.scalar("SELECT count(*) FROM pragma_foreign_key_check")


@pytest.mark.parametrize("history", ["booking", "wrong_job", "changes", "staff", "invitation"])
async def test_connected_settled_receipts_do_not_override_history_or_invitation_guard(lab, history):
    senior, _, path, folder, uid = await connected_form(lab, uuid4().int % (2**47) + 2**47)
    await senior("sync/" + path, {"version": (await senior(path))["version"]})
    job = lab.run(bot_exchange.claim)
    lab.run(bot_exchange.finish, job, fixture("organization"), None)
    await approve(senior, path)
    lab.run(bot_queue.notices)
    await lab.all()
    assert (await senior(folder))["canDelete"]
    if history == "booking":
        lab.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,created,updated,title,org,status,closed_at)
                   VALUES(?,'626',1,2,1,1,'Тест','ССФ','cancelled',2)""",
            uid,
        )
    elif history == "wrong_job":
        lab.sql("UPDATE bot_exchange SET kind='scoresync' WHERE id=?", job["id"])
    elif history == "changes":
        lab.sql("UPDATE bot_exchange SET result=json_set(result,'$.changed',1) WHERE id=?", job["id"])
    elif history == "staff":
        lab.sql("UPDATE bot_exchange SET owner=? WHERE id=?", uid, job["id"])
    else:
        lab.sql("DELETE FROM connected_instance")
        lab.store.links = None
    await protected(senior, folder)
