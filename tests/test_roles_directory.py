"""Role and identity boundaries on disposable databases with synthetic names."""

from copy import deepcopy

import pytest
from test_foundation import FORM, REG
from test_foundation import env as env
from test_independent_sync import trial as trial
from test_rental import order, reserve

from app import access, directory, stock_engine
from app.common import EXTERNAL, MB, Problem
from app.http import STORE


def applicant(sheet):
    row = next(item for item in sheet["rows"] if item[0] == "r02")
    row[1:] = [
        None,
        "DEMO_POLINA",
        "Вишнёва",
        "Анна",
        "Юрьевна",
        [MB, "СО"],
        ["Фото", "Видео", "Прод", "Дизайн", "SMM", "VFX"],
        ["Пенсия", "ССФ"],
        "",
        "",
    ]
    return row


APPLICATION = {
    **FORM,
    "last": "вишнёва",
    "first": " Анна ",
    "middle": "Юрьевна",
    "org": [MB],
    "unit": ["Видео"],
    "level": "Активист",
}


async def test_unique_signed_nick_and_complete_name_bind_once_then_follow_id(env):
    senior, user = await env.actor("senior"), await env.actor("nick")
    data = (await senior.get("/test-table"))["data"]
    row = applicant(data)
    row[8] = ["Стажёр", "Руководитель", "Активист"]
    db = env.app[STORE]
    assert await db.call(directory.import_sheet, data) == len(data["rows"])
    start = await user.enroll()
    assert start["stage"] == "manual" and start["matchReason"] == "nick"
    assert not start["match"] and "Вишнёва" not in str(start)
    body = {
        "action": "submit",
        "scenario": "manual",
        "data": APPLICATION,
        "version": start["me"]["version"],
    }
    reply = await user.cmd(REG, body, key="registration_replay")
    assert reply == await user.cmd(REG, body, key="registration_replay")
    assert reply["status"] == "approved" and "number" not in reply
    result = await user.get()
    me = result["me"]
    assert me["source"] == "sheet" and result["stage"] == "member" and not result["application"]
    assert result["rights"]["special"] and not result["rights"]["admin"]
    assert me["label"] == "Глава" and not me["mediaTech"]
    assert me["profile"]["unit"] == ["Фотоотдел", "Видеоотдел", "Прод", "Дизайн", "SMM", "VFX"]
    assert me["profile"]["org"] == [MB, "СО"] and me["profile"]["last"] == "Вишнёва"
    assert await env.scalar("SELECT count(*) FROM directory_links") == 1
    # Neither a nickname change nor a different account reusing that name transfers the row.
    original = await env.actor("nick", username="renamed_demo")
    other = await env.actor("new", username="demo_polina")
    pending = await other.submit(APPLICATION)
    assert pending["status"] == "pending" and not (await other.get())["me"]["verified"]
    row[8] = "Стажёр"
    row[7] = ["Дизайн"]
    await db.call(directory.import_sheet, data)
    await db.call(lambda c: directory.sync(c, scheduled=True))
    after = await original.get()
    assert after["me"]["username"] == "renamed_demo"
    assert after["me"]["profile"]["unit"] == ["Дизайн"]
    assert after["me"]["label"] == "Стажёр" and not after["rights"]["special"]
    assert not (await other.get())["rights"]["member"]


@pytest.mark.parametrize(
    "reason",
    [
        "wrong_middle",
        "missing_middle",
        "different_last",
        "duplicate_nick",
        "duplicate_name",
        "foreign_id",
        "occupied",
        "unsigned",
        "changed_session",
        "rekeyed",
    ],
)
async def test_weak_or_occupied_name_goes_to_senior_without_disclosure(env, reason):
    senior, user = await env.actor("senior"), await env.actor("nick")
    raw = (await senior.get("/test-table"))["data"]
    row = applicant(raw)
    if reason in {"duplicate_nick", "duplicate_name"}:
        twin = deepcopy(row)
        twin[0] = "twin"
        if reason == "duplicate_name":
            twin[2] = "other_nick"
        else:
            twin[3] = "Клёнова"
        raw["rows"].append(twin)
    if reason == "foreign_id":
        row[1] = 88000000099
    if reason == "occupied":
        # A bound row can temporarily be missing its source ID.
        claimed = next(r for r in raw["rows"] if r[0] == "r10")
        claimed[1:] = row[1:]
        raw["rows"].remove(row)
    db = env.app[STORE]
    await db.call(directory.import_sheet, raw)
    if reason == "rekeyed":
        await db.call(
            lambda c: c.sql(
                """UPDATE users SET profile=json_set(profile,'$.last','Вишнёва','$.first','Анна','$.middle','Юрьевна')
               WHERE id=?""",
                senior.uid,
            )
        )
    if reason == "unsigned":
        await db.call(
            lambda c: c.sql("UPDATE sessions SET signed_username=NULL WHERE user_id=?", user.uid)
        )
    if reason == "changed_session":
        await db.call(
            lambda c: c.sql(
                "UPDATE sessions SET signed_username='previous_nick' WHERE user_id=?", user.uid
            )
        )
    form = APPLICATION.copy()
    if reason == "wrong_middle":
        form["middle"] = "Олеговна"
    if reason == "missing_middle":
        del form["middle"]
    if reason == "different_last":
        form["last"] = "Другая"
    pending = await user.submit(form)
    assert pending["status"] == "pending"
    boot = await user.get()
    assert boot["stage"] == "waiting" and not boot["rights"]["member"] and not boot["match"]
    assert "Вишнёва" not in str(boot) and "matches" not in boot["application"]
    assert await env.scalar("SELECT count(*) FROM directory_links") == 0
    assert (await senior.get(f"/applications/{pending['number']}"))["matches"]["items"]


def test_import_rejects_bad_snapshot_without_poisoning_last_good_copy(trial):
    t = trial
    row = applicant(t.sheet)
    assert t.db.run(directory.import_sheet, t.sheet) == len(t.sheet["rows"])
    saved = t.db.run(lambda c: (c.one("SELECT data FROM mock_sheet")[0], c.revision()))
    index = t.sheet["rows"].index(row)
    for invalid in (
        None,
        {},
        {**t.sheet, "rows": []},
        {**t.sheet, "complete": False},
        {**t.sheet, "available": 1},
        {**t.sheet, "rows": [row]},
        {**t.sheet, "header": t.sheet["header"][:-1]},
        {**t.sheet, "rows": [*t.sheet["rows"], row]},
        {**t.sheet, "rows": [*t.sheet["rows"], row[:-2]]},
        {**t.sheet, "rows": [*t.sheet["rows"], [123]]},
    ):
        with pytest.raises(directory.SheetUnavailable):
            t.db.run(directory.import_sheet, invalid)
    for k, value in [
        (0, " "),
        (1, True),
        (2, "@other"),
        (3, ""),
        (4, "123"),
        (6, ["ССФ"]),
        (7, []),
        (7, ["Media Tech"]),
        (7, [None]),
        (8, "Админ"),
        (8, ["Активист", "Неизвестный"]),
        (9, "Без ССФ"),
    ]:
        broken = deepcopy(t.sheet)
        broken["rows"][index][k] = value

        def try_import(c, data=broken):
            with pytest.raises(directory.SheetUnavailable):
                directory.import_sheet(c, data)
            return c.one("SELECT data FROM mock_sheet")[0], c.revision()

        assert t.db.run(try_import) == saved
    # A complete read with a different physical column order is valid.
    t.sheet["header"].reverse()
    for line in t.sheet["rows"]:
        line.reverse()
    t.db.run(directory.import_sheet, t.sheet)
    assert t.db.run(directory.read_sheet)[0]["r02"]["data"]["level"] == "Активист"


def test_maximum_confirmed_access_and_missing_rows_preserve_grants(trial):
    t = trial
    row = t.row("member")
    row[6] = [MB, "ССФ", "ССО"]
    cfg = t.db.run(lambda c: c.cfg)
    row[9:] = [cfg["faculties"][0], cfg["squads"][0]]
    for value, expected in (
        (["ССФ", "Стажёр"], "Стажёр"),
        (["Стажёр", "Ментор", "ССФ"], "Активист"),
        ("Пенсия", "Активист"),
        (["Активист", "Глава"], "Глава"),
        ("Руководитель", "Глава"),
    ):
        row[8] = value
        t.db.run(directory.import_sheet, t.sheet)
        assert not t.sync()["issues"]
        assert t.card("member")["label"] == expected
        assert t.as_user("member", access.rights)["special"] is (expected == "Глава")
        assert not t.as_user("member", access.rights)["admin"]
        assert t.sync()["changed"] == 0
    t.sheet["rows"].remove(row)
    t.db.run(directory.import_sheet, t.sheet)
    assert t.sync()["issues"] == 1
    assert t.card("member")["label"] == "Глава" and t.as_user("member", access.rights)["special"]
    row[6:11] = [["ССО", "ССФ", "Клуб кино"], [], "Глава", *row[9:]]
    t.sheet["rows"].append(row)
    t.db.run(directory.import_sheet, t.sheet)
    assert t.sync()["changed"] == 1
    profile = t.card("member")["profile"]
    assert profile["level"] == EXTERNAL and profile["org"] == ["ССО", "ССФ", "Клуб кино"]
    assert not t.as_user("member", access.rights)["special"]


def test_admin_equipment_grant_is_derived_and_ends_on_demotion(trial):
    t = trial
    for role in ("admin", "senior"):
        t.manage("member", "rights", staff=role, head=False)
        assert t.card("member")["mediaTech"]
        assert t.as_user("member", stock_engine.policy, None, False) == {}
        assert t.as_user("member", access.rights)["senior"] is (role == "senior")
        assert t.db.run(lambda c: c.user(t.ids["member"])["media_tech"]) == 1
    with pytest.raises(Problem) as denied:
        t.manage("member", "rights", staff="none", head=False, mediaTech=True)
    assert denied.value.status == 422
    t.manage("member", "rights", staff="none", head=False)
    assert not t.card("member")["mediaTech"]
    assert not t.as_user("member", access.rights)["special"]
    assert t.db.run(lambda c: c.user(t.ids["member"])["media_tech"]) == 0
    assert "special" in t.as_user("member", stock_engine.policy, None, True)


@pytest.mark.parametrize(("parent", "field"), [("ССФ", "faculty"), ("ССО", "squad")])
async def test_missing_affiliation_isolated_from_valid_rows(env, parent, field):
    senior, user, member = await env.actor("senior"), await env.actor("nick"), await env.actor("member")
    raw = (await senior.get("/test-table"))["data"]
    raw_member = next(r for r in raw["rows"] if r[0] == "r10")
    missing = applicant(raw)
    for row in (missing, raw_member):
        row[6:11] = [[MB, parent], ["Прод"], "Глава", "", ""]
    next(r for r in raw["rows"] if r[0] == "r07")[7] = ["VFX"]
    db = env.app[STORE]
    old = await member.get()
    await db.call(directory.import_sheet, raw)
    report = await db.call(lambda c: directory.sync(c, scheduled=True))
    assert report["changed"] == 1 and report["issues"] == 1 and not report["error"]
    assert (await (await env.actor("admin")).get())["me"]["profile"]["unit"] == ["VFX"]
    after = await member.get()
    assert after["me"] == old["me"] and after["rights"] == old["rights"]
    card = await senior.get(f"/people/{member.uid}")
    assert "факультет" in card["issueText"] and "отряд" in card["issueText"]
    option = card["sync"]["items"][0]
    assert field not in option["data"] and not option["eligible"]
    await senior.manage(member, {"action": "bind", "token": option["token"]}, 409)
    assert (await user.submit(APPLICATION))["status"] == "pending"
    assert not (await user.get())["rights"]["special"]


async def test_external_communities_remain_separate_and_private_in_profile_edits(env):
    senior, user, other = await env.actor("senior"), await env.actor("nick"), await env.actor("new")
    raw = (await senior.get("/test-table"))["data"]
    row = applicant(raw)
    clubs = ["Клуб кино", "Клуб науки"]
    row[6:9] = [clubs, [], "Глава"]
    await env.app[STORE].call(directory.import_sheet, raw)
    await user.submit(APPLICATION)
    boot = await user.get()
    profile = boot["me"]["profile"]
    assert profile["org"] == clubs and profile["level"] == EXTERNAL and not boot["rights"]["special"]
    assert not set(clubs) - set(boot["config"]["organizations"])
    assert not set(clubs) & set((await other.get())["config"]["organizations"])
    updated = {k: v for k, v in profile.items() if k != "level"}
    updated["first"] = "Мария"
    body = {"version": boot["me"]["profileVersion"], "data": updated}
    await user.cmd("/me/changes", {**body, "data": {**updated, "org": [*clubs, "Чужой клуб"]}}, 422)
    assert (await user.cmd("/me/changes", body))["status"] == "pending"


async def test_member_uses_personal_level_for_an_external_shoot(env):
    senior, user = await env.actor("senior"), await env.actor("member")
    raw = (await senior.get("/test-table"))["data"]
    row = next(item for item in raw["rows"] if item[0] == "r10")
    row[6] = [MB, "ССФ"]
    row[8] = ["Активист", "ССФ"]
    row[9] = (await user.get())["config"]["faculties"][0]
    db = env.app[STORE]
    await db.call(directory.import_sheet, raw)
    await db.call(lambda c: directory.sync(c, scheduled=True))
    assert (await user.get())["me"]["label"] == "Активист"
    await reserve(user, order(org="ССФ", items={"15": 1}), 403)
    reservation = await reserve(user, order(org="ССФ", items={"4": 1}))
    assert reservation["number"]
