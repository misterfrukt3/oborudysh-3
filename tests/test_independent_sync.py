"""Независимые проверки 01.15–01.17 и 09.09–09.11 на временной локальной базе."""

import json
from copy import deepcopy

import pytest

from app import access, directory, jobs, people, service, settings
from app.common import MB, Problem, fixture, iso, packed
from app.store import Store, create_user


class Trial:
    def __init__(self, path):
        self.now = 1_800_000_000
        self.db = Store(path / "sync.db", demo=True, clock=lambda: self.now)
        self.actors = fixture("actors")
        self.ids = self.db.run(
            lambda c: {
                name: row[0]
                for name, actor in self.actors.items()
                if (row := c.one("SELECT id FROM users WHERE telegram_id=?", actor["id"]))
            }
        )
        self.sheet = self.as_user("senior", service.read, "test-table")["data"]

    def as_user(self, name, fn, *args):
        def run(c):
            c.signed_in(self.ids[name])
            return fn(c, *args)

        return self.db.run(run)

    def row(self, name):
        return next(r for r in self.sheet["rows"] if r[1] == self.actors[name]["id"])

    def publish(self):
        token = self.as_user("senior", service.read, "test-table")["token"]
        body = {"data": self.sheet, "token": token}
        self.as_user("senior", service.command, "PUT", ["test-table"], body)

    def configure(self, **values):
        cfg = self.as_user("senior", settings.read)
        sync = {**cfg["data"]["sync"], **values}
        body = {"version": cfg["version"], "data": {"sync": sync}}
        self.as_user("senior", settings.update, body)

    def card(self, name):
        return self.as_user("senior", people.detail, self.ids[name])

    def manage(self, name, action, **values):
        body = {"action": action, "version": self.card(name)["version"], **values}
        if action != "sync":
            body["reason"] = "Тестовая проверка"
        return self.as_user("senior", people.manage, self.ids[name], body)

    def sync(self):
        return self.as_user("senior", directory.sync)

    def report(self):
        return self.as_user("senior", directory.report)

    def mail(self, prefix):
        return self.db.run(
            lambda c: [
                dict(r)
                for r in c.all("SELECT * FROM outbox WHERE event_key LIKE ? ORDER BY id", prefix + ":%")
            ]
        )

    def snapshots(self):
        return self.db.run(
            lambda c: (
                [dict(r) for r in c.all("SELECT * FROM users ORDER BY id")],
                tuple(c.one("SELECT snapshot, last_success FROM sync_state")),
            )
        )


@pytest.fixture
def trial(tmp_path):
    trial = Trial(tmp_path)
    try:
        yield trial
    finally:
        trial.db.close()


def test_manual_then_scheduled_demotion_and_promotion_once(trial):
    t = trial
    t.configure(summaryMinutes=60, recipients=[t.ids["second"]])
    start = t.now
    assert t.report()["next"] == iso(start + 1800)
    uid = t.ids["member"]
    version = t.card("member")["profileVersion"]
    for index, (old, new) in enumerate((("Активист", "Стажёр"), ("Стажёр", "Активист")), 1):
        t.now = start + 1800 * index - 900
        t.row("member")[8] = new
        t.publish()
        assert t.sync()["changed"] == 1
        assert t.card("member")["profile"]["level"] == new
        report = t.report()
        assert report["last"] == iso(t.now)
        assert report["next"] == iso(start + 1800 * index)
        run = report["runs"][0]
        assert run["at"] == iso(t.now)
        assert run["changes"][0]["id"] == uid
        assert run["changes"][0]["diff"] == {"level": [old, new]}
        t.now += 900
        t.db.run(jobs.tick)
        assert t.report()["runs"][0]["changes"] == []
        assert t.card("member")["profileVersion"] == version + index
        assert t.report()["day"] == index
        assert [x["recipient"] for x in t.mail("sync")] == [uid] * index
        assert len(t.mail("summary")) == int(index == 2)
    summary = t.mail("summary")[0]
    assert summary["recipient"] == t.ids["second"]
    assert summary["delivered"] == t.now
    assert "повышений 1" in summary["message"] and "понижений 1" in summary["message"]
    t.now += 3600
    t.db.run(jobs.tick)
    assert len(t.mail("summary")) == 1


def test_single_account_run_keeps_global_snapshot_and_schedule(trial):
    t = trial
    original = t.report()
    t.row("member")[8] = "Стажёр"
    t.row("tech")[8] = "Активист"
    t.publish()
    t.now += 35
    assert t.manage("member", "sync")["changed"] == 1
    run = t.report()["runs"][0]
    assert run["scope"] == t.ids["member"] and run["checked"] == 1
    assert t.card("tech")["profile"]["level"] == "Стажёр"
    assert t.report()["last"] == original["last"]
    assert t.report()["next"] == original["next"]
    assert t.sync()["changed"] == 1
    assert [x["id"] for x in t.report()["runs"][0]["changes"]] == [t.ids["tech"]]


def test_profile_last_sync_reflects_its_successful_check(trial):
    t = trial
    previous = t.card("member")["lastSync"]
    t.now += 90
    assert t.manage("member", "sync")["error"] is None
    assert t.card("member")["lastSync"] == iso(t.now)
    assert t.card("tech")["lastSync"] == previous


def test_reordered_sheet_columns_remain_valid_across_repeated_syncs(trial):
    t = trial
    # Имена столбцов и значения остаются прежними. Меняется только порядок во входном файле.
    for line in [t.sheet["header"], *t.sheet["rows"]]:
        line[0], line[2] = line[2], line[0]
    t.db.run(lambda c: c.sql("UPDATE mock_sheet SET data=?", packed(t.sheet)))
    for _ in range(2):
        result = t.sync()
        assert result["error"] is None
        run = t.report()["runs"][0]
        assert run["added"] == run["removed"] == run["changes"] == []


@pytest.mark.parametrize("role", ["member", "admin"])
def test_only_seniors_get_report_or_force_sync(trial, role):
    t = trial
    for operation in (directory.report, directory.sync):
        with pytest.raises(Problem) as denied:
            t.as_user(role, operation)
        assert denied.value.status == 403
    with pytest.raises(Problem) as denied:
        t.as_user(
            role, people.manage, t.ids["tech"], {"action": "sync", "version": t.card("tech")["version"]}
        )
    assert denied.value.status == 403
    assert t.report()["runs"] == []


@pytest.mark.parametrize(
    "failure", ["absent", "empty", "partial", "short", "duplicate_key", "invalid_id"]
)
def test_no_partial_updates_and_error_not_repeated(trial, failure):
    t = trial
    before = t.snapshots()
    t.now += 360
    t.row("senior")[8] = "Стажёр"
    good = deepcopy(t.sheet)
    rows = t.sheet["rows"]
    if failure == "absent":
        t.sheet["available"] = False
    elif failure == "empty":
        t.sheet["rows"] = []
    elif failure == "partial":
        t.sheet["complete"] = False
    elif failure == "short":
        rows[-1].pop()
    elif failure == "duplicate_key":
        rows[-1][0] = rows[0][0]
    else:
        rows[-1][1] = True
    t.publish()
    for _ in range(2):
        result = t.sync()
        assert result["error"] and result["changed"] == result["issues"] == 0
        assert t.snapshots() == before
    assert sorted(x["recipient"] for x in t.mail("sync-error")) == sorted(
        [t.ids["senior"], t.ids["second"]]
    )
    assert not t.mail("sync")
    t.sheet = good
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.report()["error"] is None
    assert t.card("senior")["profile"]["level"] == "Стажёр"


def test_replaced_rows_count_as_loss_even_if_size_is_stable(trial):
    t = trial
    t.configure(threshold=20)
    old = t.snapshots()
    t.row("member")[8] = "Стажёр"
    good = deepcopy(t.sheet)
    lost = [t.row(name) for name in ("anna", "admin", "tech")]
    assert len(lost) * 100 >= 20 * len(t.sheet["rows"])
    for row in lost:
        row[0] += "_replacement"
    t.publish()
    for _ in range(2):
        assert t.sync()["error"]
        assert t.snapshots() == old
    assert len(t.mail("sync-error")) == 2
    t.sheet = good
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.report()["runs"][0]["removed"] == []


def test_one_missing_row_preserves_access_and_resolves_after_return(trial):
    t = trial
    before = t.card("member")
    row = t.row("member")
    t.sheet["rows"].remove(row)
    t.publish()
    for fresh in (True, False):
        result = t.sync()
        assert result["error"] is None and result["issues"] == 1 and not result["changed"]
        run = t.report()["runs"][0]
        assert run["removed"] == ([row[0]] if fresh else [])
        assert run["issues"][0]["new"] is fresh
        assert [x["id"] for x in t.report()["issues"]] == [before["id"]]
        assert t.card("member")["profile"] == before["profile"]
        assert t.as_user("member", access.rights)["member"]
    row[8] = "Стажёр"
    t.sheet["rows"].append(row)
    t.publish()
    assert t.sync()["changed"] == 1
    assert t.report()["issues"] == []
    assert t.report()["runs"][0]["added"] == [row[0]]
    assert t.card("member")["profile"]["level"] == "Стажёр"


@pytest.mark.parametrize(
    "case", ["same_nick", "same_name", "duplicate_id", "new_key", "disabled_level"]
)
def test_ambiguous_identity_does_not_transfer_rights(trial, case):
    t = trial
    before = t.card("tech")
    row = t.row("tech")
    row[8] = "Активист"
    if case == "same_nick":
        row[1] = 90000000111
        row[3:6] = ["Северная", "Лилия", ""]
    elif case == "same_name":
        row[1:3] = [90000000222, "demo_alternative"]
    elif case == "duplicate_id":
        t.sheet["rows"].append(["dup", *row[1:]])
    elif case == "new_key":
        row[0] = "replacement"
    else:
        row[8] = "Production"
    t.publish()
    for _ in range(2):
        result = t.sync()
        assert result["issues"] == 1 and result["error"] is None and not result["changed"]
        assert [x["id"] for x in t.report()["issues"]] == [before["id"]]
    after = t.card("tech")
    for field in ("profile", "username", "profileVersion", "staff", "mediaTech", "source", "verified"):
        assert after[field] == before[field]
    assert not t.mail("sync")


def test_organization_delta_only_and_no_order_noise(trial):
    t = trial
    row = t.row("member")
    assert set(row[6]) == {MB, "СО"}
    row[6].reverse()
    row[7].reverse()
    t.publish()
    assert t.sync()["changed"] == 0
    before = t.card("member")["profile"]
    row[6] = [MB]
    t.publish()
    assert t.sync()["changed"] == 1
    change = t.report()["runs"][0]["changes"][0]
    assert set(change["diff"]) == {"org"}
    old, new = change["diff"]["org"]
    assert set(old) == {MB, "СО"} and new == [MB]
    assert t.card("member")["profile"] == {**before, "org": [MB]}
    assert t.sync()["changed"] == 0
    assert len(t.mail("sync")) == 1


def test_departments_and_name_change_do_not_overwrite_actual_username(trial):
    t = trial
    original = t.card("member")
    row = t.row("member")
    row[2:6] = ["renamed_demo", "Северная", "София", "Светловна"]
    row[7] = ["Прод"]
    t.publish()
    assert t.sync()["changed"] == 1
    after = t.card("member")
    assert after["profile"]["unit"] == ["Прод"]
    assert after["profile"]["last"] == "Северная"
    assert after["profile"]["middle"] == "Светловна"
    assert after["username"] == original["username"]
    delta = t.report()["runs"][0]["changes"][0]["diff"]
    assert set(delta) == {"last", "middle", "unit", "username"}
    assert delta["username"] == [original["username"], "renamed_demo"]
    assert after["history"][0]["detail"]["diff"] == delta
    assert t.sync()["changed"] == 0


def test_leaving_media_removes_departments_but_keeps_other_membership(trial):
    t = trial
    row = t.row("member")
    row[6] = ["СО"]
    row[7] = []
    t.publish()
    assert t.sync()["changed"] == 1
    card = t.card("member")
    assert card["profile"]["org"] == ["СО"] and "unit" not in card["profile"]
    assert set(t.report()["runs"][0]["changes"][0]["diff"]) == {"org", "unit", "level"}


def test_manual_profile_keeps_verification_until_senior_binds_current_row(trial):
    t = trial
    before = t.card("manual")
    assert before["source"] == "manual" and before["verified"]
    assert t.sync()["issues"] == 0
    t.sheet["rows"].append(
        [
            "new_manual",
            t.actors["manual"]["id"],
            before["username"],
            "Озёрная",
            "Марта",
            "",
            ["ССК"],
            [],
            "Стажёр",
        ]
    )
    t.publish()
    assert t.sync()["issues"] == 1
    assert t.card("manual")["profile"] == before["profile"]
    old_token = t.card("manual")["sync"]["items"][0]["token"]
    t.row("manual")[8] = "Активист"
    t.publish()
    with pytest.raises(Problem) as denied:
        t.manage("manual", "bind", token=old_token)
    assert denied.value.status == 409
    assert t.card("manual")["source"] == "manual"
    token = t.card("manual")["sync"]["items"][0]["token"]
    t.manage("manual", "bind", token=token)
    after = t.card("manual")
    assert after["id"] == before["id"] and after["registeredAt"] == before["registeredAt"]
    assert after["source"] == "sheet" and after["profile"]["level"] == "СО/ССФ"
    assert not t.report()["issues"] and t.report()["manual"] == 0
    assert t.sync()["changed"] == 0
    with pytest.raises(Problem) as denied:
        t.manage("manual", "level", level="Стажёр")
    assert denied.value.status == 403


def test_new_source_row_is_available_for_registration_without_creating_account(trial):
    t = trial
    actor = t.actors["new"]
    t.sheet["rows"].append(
        [
            "new_guest",
            actor["id"],
            actor["username"],
            "Северный",
            "Илья",
            "",
            ["ССО"],
            [],
            "СО/ССФ",
            "",
            "Маяк",
        ]
    )
    count = t.report()["count"]
    t.publish()
    assert t.sync()["changed"] == 0
    assert t.report()["runs"][0]["added"] == ["new_guest"]
    assert t.report()["count"] == count
    assert t.db.run(lambda c: c.one("SELECT 1 FROM users WHERE telegram_id=?", actor["id"])) is None
    t.ids["new"] = t.db.run(lambda c: create_user(c.db, actor, c.now))
    match, reason = t.as_user("new", directory.lookup)
    assert reason == "reliable" and match["key"] == "new_guest"
    assert t.sync()["changed"] == 0
    assert not t.card("new")["verified"] and t.card("new")["profile"] is None
    assert t.report()["count"] == count


def test_blocked_administrator_keeps_restrictions_grants_and_preferences(trial):
    t = trial
    uid = t.ids["tech"]
    t.as_user("tech", people.preferences, {"version": t.card("tech")["version"], "start": "people"})
    t.manage("tech", "restrict", scopes=["equipment", "626"], until=None)
    t.manage("tech", "restrict", scopes=["account"], until=iso(t.now + 1800))
    before = t.card("tech")
    assert not t.as_user("tech", access.rights)["active"]
    t.row("tech")[8] = "Активист"
    t.publish()
    assert t.sync()["changed"] == 1
    after = t.card("tech")
    assert after["profile"]["level"] == "Активист"
    for field in (
        "restrictions",
        "registeredAt",
        "source",
        "staff",
        "head",
        "mediaTech",
        "grantAt",
        "grantReason",
    ):
        assert after[field] == before[field]
    assert not t.as_user("tech", access.rights)["active"]
    assert t.db.run(lambda c: c.user(uid)["start_page"]) == "people"
    t.now += 1800
    t.db.run(jobs.tick)
    t.db.run(jobs.tick)
    assert len(t.mail("expired")) == 1
    assert {r["scope"] for r in t.card("tech")["restrictions"]} == {"equipment", "626"}
    rights = t.as_user("tech", access.rights)
    assert rights["admin"] and not rights["special"] and not rights["senior"]
    assert t.card("tech")["profile"]["level"] == "Активист"


def test_promoting_head_or_member_never_grants_staff(trial):
    t = trial
    t.row("head")[8] = "Активист"
    t.row("member")[8] = "Стажёр"
    t.publish()
    assert t.sync()["changed"] == 2
    assert not t.as_user("head", access.rights)["admin"] and t.card("head")["head"]
    assert t.as_user("head", access.rights)["special"]
    assert not t.as_user("member", access.rights)["admin"]
    assert not t.as_user("member", access.rights)["special"]


def test_distinct_intervals_and_no_unrequested_message_when_nothing_changed(trial):
    t = trial
    t.configure(interval=3, summaryMinutes=5)
    assert t.report()["next"] == iso(t.now + 180)
    t.now += 179
    t.db.run(jobs.tick)
    assert t.report()["runs"] == []
    t.now += 1
    t.db.run(jobs.tick)
    assert len(t.report()["runs"]) == 1
    assert t.report()["next"] == iso(t.now + 180)
    t.now += 120
    t.db.run(jobs.tick)
    assert not t.mail("summary")
    assert t.sync()["changed"] == 0
    assert len(t.report()["runs"]) == 2


def test_no_source_configured_keeps_last_success_empty(tmp_path):
    now = 1_800_000_000
    store = Store(tmp_path / "empty.db", demo=False, clock=lambda: now)
    try:
        now += 1800
        store.run(jobs.tick)
        state = store.run(lambda c: dict(c.one("SELECT * FROM sync_state")))
        result = store.run(lambda c: json.loads(c.one("SELECT result FROM sync_runs")[0]))
        assert state["last_success"] is None and state["snapshot"] is None
        assert state["error"] and result["error"] == state["error"]
        assert state["next_check"] == now + 1800
        assert result["changes"] == result["issues"] == []
        assert store.run(lambda c: c.one("SELECT count(*) FROM users")[0]) == 0
    finally:
        store.close()


def test_source_only_edit_is_reported_once_and_grants_no_access(trial):
    t = trial
    t.configure(summaryMinutes=2)
    original = t.snapshots()[0]
    t.row("anna")[8] = "Активист"
    t.publish()
    assert t.sync()["changed"] == 0
    run = t.report()["runs"][0]
    assert len(run["unlinked"]) == 1
    assert run["unlinked"][0]["diff"] == {"level": ["Стажёр", "Активист"]}
    assert t.snapshots()[0] == original
    t.now += 120
    t.db.run(jobs.tick)
    assert len(t.mail("summary")) == 2
    assert "правок без привязки 1" in t.mail("summary")[0]["message"]
    t.sync()
    assert not t.report()["runs"][0]["unlinked"]
    t.now += 120
    t.db.run(jobs.tick)
    assert len(t.mail("summary")) == 2
