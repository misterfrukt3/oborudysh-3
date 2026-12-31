"""Совместимость источников до и после добавления факультета и отряда."""

from copy import deepcopy

import pytest
from test_independent_sync import trial as trial

from app import access, directory
from app.common import MB, Problem, fixture, packed


def historical_sheet(t):
    # Девять исходных столбцов, включая старое имя отдела и снимок прежней версии.
    t.sheet["header"] = t.sheet["header"][:9]
    t.sheet["rows"] = [line[:9] for line in t.sheet["rows"]]
    t.db.run(lambda c: c.sql("UPDATE mock_sheet SET data=?", packed(t.sheet)))
    t.db.run(lambda c: c.sql("UPDATE sync_state SET snapshot=?", packed(t.sheet["rows"])))


def choice(t):
    return t.db.run(
        lambda c: tuple(c.one("SELECT * FROM dispute_resolutions WHERE user_id=?", t.ids["member"]))
    )


def test_old_header_and_snapshot_preserve_profiles_and_display_current_name(trial):
    t = trial
    historical_sheet(t)
    old = t.snapshots()[0]
    for _ in range(2):
        result = t.sync()
        assert result["error"] is None and result["changed"] == result["issues"] == 0
        assert t.snapshots()[0] == old
        assert not t.report()["runs"][0]["unlinked"]
    card = t.card("senior")
    assert card["profile"]["unit"] == card["sync"]["items"][0]["data"]["unit"] == ["Прод"]
    assert not card["sync"]["items"][0]["diff"]
    t.row("member")[7] = ["Дизайн"]
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.card("member")["profile"]["unit"] == ["Дизайн"]
    assert t.sync()["changed"] == 0


@pytest.mark.parametrize("parent,child,index", [("ССФ", "faculty", 9), ("ССО", "squad", 10)])
def test_missing_detail_freezes_existing_rights_until_complete(trial, parent, child, index):
    t = trial
    old = t.card("tech")
    original = t.as_user("tech", access.rights)
    row = t.row("tech")
    row[6] = [parent]
    row[7] = []
    row[8] = "СО/ССФ"
    del row[9:]
    t.publish()
    for fresh in (True, False):
        result = t.sync()
        assert result["error"] is None and not result["changed"] and result["issues"] == 1
        assert t.report()["runs"][0]["issues"][0]["new"] is fresh
        card = t.card("tech")
        for field in ("profile", "profileVersion", "source", "staff", "mediaTech", "verified"):
            assert card[field] == old[field]
        assert t.as_user("tech", access.rights) == original
        option = card["sync"]["items"][0]
        assert not option["eligible"] and child not in option["data"]
        with pytest.raises(Problem) as failure:
            t.manage("tech", "bind", token=option["token"])
        assert failure.value.status == 409
    assert not t.mail("sync")
    row.extend(["", ""])
    values = fixture("settings")[directory.AFFILIATIONS[child][1]]
    row[index] = values[0]
    t.publish()
    with pytest.raises(Problem):
        t.manage("tech", "bind", token=option["token"])
    assert t.sync()["changed"] == 1
    assert not t.card("tech")["issueText"] and t.card("tech")["profile"][child] == values[0]
    row[index] = values[1]
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.report()["runs"][0]["changes"][0]["diff"] == {child: values[:2]}
    row[6], row[index] = ["СО"], ""
    t.publish()
    assert t.sync()["changed"] == 1
    assert child not in t.card("tech")["profile"]
    assert t.report()["runs"][0]["changes"][0]["diff"][child] == [values[1], None]


def test_two_parents_keep_distinct_values_when_source_is_reordered(trial):
    t = trial
    row = t.row("member")
    row[6] += ["ССФ", "ССО"]
    cfg = fixture("settings")
    row[9:] = [cfg["faculties"][0], cfg["squads"][0]]
    for line in [t.sheet["header"], *t.sheet["rows"]]:
        line[8], line[9], line[10] = line[10], line[8], line[9]
    t.db.run(lambda c: c.sql("UPDATE mock_sheet SET data=?", packed(t.sheet)))
    assert t.sync()["changed"] == 1
    profile = t.card("member")["profile"]
    assert profile["faculty"] == cfg["faculties"][0] and profile["squad"] == cfg["squads"][0]
    assert profile["level"] == "Активист"
    assert t.sync()["changed"] == 0


@pytest.mark.parametrize("name,value", [("member", "Маяк"), ("auto", "Вне справочника")])
def test_hidden_or_unknown_child_stops_partial_updates(trial, name, value):
    t = trial
    old = t.snapshots()
    t.row("member")[8] = "Стажёр"
    t.row(name)[10 if name == "member" else 9] = value
    t.publish()
    assert t.sync()["error"]
    assert t.snapshots() == old
    assert not t.mail("sync")


def test_manual_resolution_distinguishes_design_from_production(trial):
    t = trial
    historical_sheet(t)
    t.row("member")[7] = ["Дизайн"]
    t.publish()
    assert t.sync()["changed"] == 1
    t.manage("member", "manual", token=t.card("member")["sync"]["manualToken"])
    rows, _ = t.as_user("senior", directory.read_sheet)
    legacy = rows[t.row("member")[0]]
    legacy["data"]["unit"] = ["Дизайн"]
    signature = directory.selection_signature([legacy], None)
    t.db.run(
        lambda c: c.sql(
            "UPDATE dispute_resolutions SET signature=? WHERE user_id=?", signature, t.ids["member"]
        )
    )
    original = choice(t)
    assert not t.sync()["issues"]
    assert choice(t) == original
    assert t.card("member")["source"] == "manual"
    t.row("member")[7] = ["Прод"]
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.card("member")["profile"]["level"] == "Активист"


def test_binding_and_preexisting_discrepancy_kept_across_rename(trial):
    t = trial
    historical_sheet(t)
    t.row("member")[7] = ["Дизайн"]
    extra = deepcopy(t.row("member"))
    extra[0] = "duplicate"
    extra[3] = "Другая"
    t.sheet["rows"].append(extra)
    t.publish()
    assert t.sync()["issues"] == 1
    old = t.card("member")
    assert old["issueText"]
    t.row("member")[7] = ["Прод"]
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.card("member")["issueText"] == old["issueText"]
    assert not t.report()["runs"][0]["issues"][0]["new"]
    record = next(item for item in old["sync"]["items"] if item["key"] == t.row("member")[0])
    with pytest.raises(Problem) as stale:
        t.manage("member", "bind", token=record["token"])
    assert stale.value.status == 409
    updated = t.card("member")["sync"]["items"]
    current = next(r for r in updated if r["key"] == record["key"])
    t.manage("member", "bind", token=current["token"])
    original = choice(t)
    t.row("member")[7] = ["Дизайн"]
    t.row("member")[6] = [MB]
    t.publish()
    assert t.sync()["changed"] == 1
    assert not t.card("member")["issueText"] and choice(t) == original
    assert t.card("member")["profile"]["unit"] == ["Дизайн"]


def test_disabled_source_level_is_not_replaced_in_staff_comparison(trial):
    t = trial
    who = "member"
    original = t.card(who)["profile"]
    row = t.row(who)
    row[8] = "Production"
    row[4] = "Тамара"
    t.publish()
    assert t.sync()["issues"] == 1
    card = t.card(who)
    assert card["profile"] == original
    (item,) = card["sync"]["items"]
    assert item["disabled"] and item["exact"] and not item["eligible"]
    assert "level" not in item["data"] and "level" not in item["diff"]
    assert item["data"]["first"] == "Тамара"
    assert item["diff"]["first"] == [original["first"], "Тамара"]
    with pytest.raises(Problem) as failure:
        t.manage(who, "bind", token=item["token"])
    assert failure.value.status == 409
    assert t.card(who)["profile"] == original


def test_only_the_obsolete_unit_needs_review_and_rights_stay_with_the_admin(trial):
    t = trial
    before = t.card("tech")
    t.row("tech")[7] = ["Media Tech"]
    t.row("member")[7] = ["Media Tech", "Видеоотдел", "Фотоотдел"]
    t.publish()
    result = t.sync()
    assert not result["error"] and result["changed"] == 1 and result["issues"] == 1
    admin = t.card("tech")
    assert admin["profile"] == before["profile"]
    assert admin["mediaTech"] and t.as_user("tech", access.rights)["special"]
    assert "отдел" in admin["issueText"]
    option = admin["sync"]["items"][0]
    assert not option["eligible"] and option["data"]["unit"] == []
    with pytest.raises(Problem) as failure:
        t.manage("tech", "bind", token=option["token"])
    assert failure.value.status == 409
    member = t.card("member")
    assert member["profile"]["unit"] == ["Видеоотдел", "Фотоотдел"]
    assert not member["mediaTech"] and not t.as_user("member", access.rights)["special"]
    t.row("tech")[7] = ["Фотоотдел"]
    t.publish()
    synced = t.sync()
    assert not synced["issues"] and synced["changed"] == 1
    assert t.card("tech")["mediaTech"] and not t.card("tech")["issueText"]
