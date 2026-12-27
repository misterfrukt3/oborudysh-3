from copy import deepcopy

from test_independent_sync import trial as trial

from app import directory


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
    t.row("member")[-1] = "Стажёр"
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
    t.manage("member", "manual")
    assert not t.sync()["issues"]
    t.row("member")[-1] = "Стажёр"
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
