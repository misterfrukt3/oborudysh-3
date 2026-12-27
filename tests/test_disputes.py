from copy import deepcopy

import pytest
from test_independent_sync import trial as trial

from app import access, directory, people
from app.common import Problem, fixture


def duplicate(t):
    line = deepcopy(t.row("member"))
    line[0] = "second-line"
    line[3] = "Другая"
    t.sheet["rows"].append(line)
    t.publish()
    assert t.sync()["issues"] == 1


def test_persistent_senior_selection_allows_updates_but_not_new_candidates(trial):
    t = trial
    duplicate(t)
    record = next(x for x in t.card("member")["sync"]["items"] if x["data"]["last"] == "Ясная")
    t.manage("member", "bind", token=record["token"])
    assert not t.sync()["issues"]
    t.row("member")[8] = "Стажёр"
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.card("member")["profile"]["level"] == "Стажёр"
    line = deepcopy(t.row("member"))
    line[0] = "third-line"
    t.sheet["rows"].append(line)
    t.publish()
    assert t.sync()["issues"] == 1


def test_manual_resolution_is_not_reopened_for_unchanged_source(trial):
    t = trial
    duplicate(t)
    t.manage("member", "manual", token=t.card("member")["sync"]["manualToken"])
    assert not t.sync()["issues"]
    t.row("member")[8] = "Стажёр"
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.card("member")["profile"]["level"] == "Активист"


def test_discrepancy_kept_across_other_profile_changes(trial):
    t = trial
    duplicate(t)

    def approve(c):
        directory.save_profile(
            c,
            c.user(t.ids["member"]),
            {"last": "Мартова", "first": "Света", "level": "Активист", "org": ["СО"]},
        )

    t.as_user("senior", approve)
    assert t.report()["issues"]
    t.sync()
    assert not t.report()["runs"][0]["issues"][0]["new"]


@pytest.mark.parametrize(
    "parent,child,index,catalog",
    [("ССФ", "faculty", 9, "faculties"), ("ССО", "squad", 10, "squads")],
)
def test_manual_reconfirmation_keeps_profile_and_rights_for_incomplete_match(
    trial, parent, child, index, catalog
):
    t = trial
    before = t.card("tech")
    rights = t.as_user("tech", access.rights)
    t.manage("tech", "manual", token=before["sync"]["manualToken"])
    row = t.row("tech")
    row[6], row[7], row[8] = ["Media BMSTU", parent], ["Прод"], "Активист"
    row[index] = ""
    t.publish()
    assert t.manage("tech", "sync")["issues"] == 1
    card = t.card("tech")
    source = card["sync"]["items"][0]
    assert card["issue"] and card["source"] == "manual"
    assert source["exact"] and not source["eligible"]
    assert child not in source["data"] and source["data"]["unit"] == ["Прод"]
    with pytest.raises(Problem) as blocked:
        t.manage("tech", "bind", token=source["token"])
    assert blocked.value.status == 409
    t.manage("tech", "manual", token=card["sync"]["manualToken"])
    for _ in range(2):
        assert not t.sync()["issues"]
        current = t.card("tech")
        assert current["source"] == "manual" and not current["issue"]
        assert current["profile"] == before["profile"]
        assert t.as_user("tech", access.rights) == rights
    row[index] = fixture("settings")[catalog][0]
    t.publish()
    assert t.manage("tech", "sync")["issues"] == 1
    card = t.card("tech")
    assert card["sync"]["items"][0]["eligible"]
    assert card["sync"]["items"][0]["diff"][child] == [None, row[index]]
    t.manage("tech", "manual", token=card["sync"]["manualToken"])
    assert t.card("tech")["profile"] == before["profile"]
    assert not t.sync()["issues"]


def test_manual_decision_rejects_missing_stale_and_foreign_proofs(trial):
    t = trial
    duplicate(t)
    opened = t.card("member")
    old = opened["sync"]["manualToken"]
    foreign = t.card("admin")["sync"]["manualToken"]
    t.row("member")[6].append("ССФ")
    t.row("member")[9] = fixture("settings")["faculties"][0]
    t.publish()
    fresh = t.card("member")
    assert fresh["version"] == opened["version"] and fresh["sync"]["manualToken"] != old
    for params in (
        {},
        {"token": None},
        {"token": old},
        {"token": foreign},
        {"token": fresh["sync"]["items"][0]["token"]},
    ):
        with pytest.raises(Problem) as stale:
            t.manage("member", "manual", **params)
        assert stale.value.status == 409
        assert t.card("member") == fresh
    t.manage("member", "manual", token=fresh["sync"]["manualToken"])
    assert not t.sync()["issues"]
    assert t.card("member")["profile"] == opened["profile"]
    with pytest.raises(Problem) as replay:
        t.manage("member", "manual", token=fresh["sync"]["manualToken"])
    assert replay.value.status == 409


def test_manual_decision_source_recovery_requires_a_new_review(trial):
    t = trial
    original = t.card("member")
    t.sheet["available"] = False
    t.publish()
    offline = t.card("member")["sync"]
    assert offline["error"] and not offline["items"]
    assert offline["manualToken"] != original["sync"]["manualToken"]
    with pytest.raises(Problem) as error:
        t.manage("member", "manual", token=original["sync"]["manualToken"])
    assert error.value.status == 409
    t.sheet["available"] = True
    t.publish()
    with pytest.raises(Problem) as error:
        t.manage("member", "manual", token=offline["manualToken"])
    assert error.value.status == 409 and t.card("member") == original
    t.sheet["available"] = False
    t.publish()
    t.manage("member", "manual", token=t.card("member")["sync"]["manualToken"])
    assert t.card("member")["source"] == "manual"
    t.sheet["available"] = True
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.card("member")["profile"] == original["profile"]


def test_nick_and_name_matches_never_become_exact_or_bindable(trial):
    t = trial
    row = t.row("member")
    other = deepcopy(row)
    other[:3] = ["other-person", None, "other_demo_name"]
    row[1], row[3] = None, "Другая"
    t.sheet["rows"].append(other)
    t.publish()
    matches = t.card("member")["sync"]["items"]
    assert {m["relation"] for m in matches} == {"Только ник", "Только ФИО"}
    for match in matches:
        assert not match["exact"] and not match["eligible"]
        with pytest.raises(Problem) as blocked:
            t.manage("member", "bind", token=match["token"])
        assert blocked.value.status == 409
    detail = t.as_user("admin", people.detail, t.ids["member"])
    assert "sync" not in detail and "issueText" not in detail


def test_summary_recipient_falls_back_when_authority_lost(trial):
    t = trial
    t.configure(recipients=[t.ids["second"]])
    t.manage("second", "rights", staff="none", head=False, mediaTech=False)
    t.sheet["available"] = False
    t.publish()
    t.sync()
    assert [r["recipient"] for r in t.mail("sync-error")] == [t.ids["senior"]]


def test_org_conflict_not_counted_as_match_or_announced_twice(trial):
    t = trial

    def approve(c):
        directory.save_profile(
            c,
            c.user(t.ids["member"]),
            {"last": "Ясная", "first": "София", "org": ["СО"], "level": "Активист"},
        )

    t.as_user("senior", approve)
    t.row("member")[6] = ["Media BMSTU"]
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.sync()["issues"] == 1
    report = t.report()["runs"][0]
    assert not report["issues"][0]["new"]
    assert report["matched"] == 5
