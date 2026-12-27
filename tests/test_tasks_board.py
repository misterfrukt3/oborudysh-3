"""Доска для участников. Согласие, повтор запроса и переход с версии 017."""

from contextlib import closing
from uuid import uuid4

import pytest
from test_tasks import BASE, alerts, book, change, here, sign, watch, who
from test_tasks import run as run

from app import access, auth, jobs, rental, service, store, tasks
from app.common import LEVELS, Problem, digest, packed


@pytest.mark.parametrize("level", LEVELS)
def test_board_is_identical_at_each_level_and_exposes_no_tasks(run, level):
    def scenario(c):
        sign(c, "second")
        here(c, free=True)
        sign(c, "admin")
        book(c, staff="admin", title="Закрытая встреча")
        here(c, True, True, busy=[{"start": "16:00", "end": "16:30"}])
        staff = tasks.read(c, ["desk"])
        assert len(staff["people"]) == 2 and staff["visits"]
        uid = who(c, "manual")
        c.sql("UPDATE users SET profile=json_set(profile,'$.level',?) WHERE id=?", level, uid)
        sign(c, "manual")
        assert access.rights(c)["member"] and not access.rights(c)["admin"]
        board = tasks.read(c, ["board"])
        assert set(board) == {"people", "count", "watching", "now"}
        assert board["count"] == rental.read(c, [])["board"] == 1
        assert len(board["people"]) == 1
        person = board["people"][0]
        assert set(person) == {"name", "free", "until"}
        assert person["free"] and person["name"] == "Ольга"
        assert any(p["name"].startswith("Ольга ") for p in staff["people"])
        for view in ("desk", "tasks", "assignment", "search", "orders"):
            with pytest.raises(Problem) as err:
                tasks.query(c, {"view": view})
            assert err.value.status == 404
        with pytest.raises(Problem) as err:
            change(c, action="presence", version=0, until="18:00")
        assert err.value.status == 403
        assert not c.one("SELECT 1 FROM desk_presence WHERE user_id=?", uid)

    run(scenario)


@pytest.mark.parametrize("reason", ["new", "blocked", "rules"])
def test_registration_and_current_member_rights_are_required(run, reason):
    def scenario(c):
        sign(c, "admin")
        here(c, True, True)
        uid = who(c, "manual")
        if reason == "new":
            uid = store.create_user(c.db, auth.ACTORS["new"], c.now)
        elif reason == "blocked":
            c.sql(
                """INSERT INTO restrictions(user_id,scope,reason,actor,created)
                   VALUES(?,'account','Проверка',?,?)""",
                uid,
                who(c, "senior"),
                c.now,
            )
        else:
            c.sql("DELETE FROM consents WHERE user_id=?", uid)
        c.signed_in(uid)
        assert not access.rights(c)["member"]
        assert not tasks.can_board(c) and tasks.board_count(c) == 0
        with pytest.raises(Problem):
            tasks.read(c, ["board"])
        with pytest.raises(Problem):
            watch(c)
        assert not c.one("SELECT 1 FROM desk_watch")

    run(scenario)


def test_profile_edits_and_level_changes_preserve_one_watch_but_hiding_delays_delivery(run):
    def scenario(c):
        sign(c, "manual")
        uid = c.uid
        watch(c)
        first = c.one("SELECT id FROM desk_watch")[0]
        sign(c, "admin")
        here(c, True, True)
        assert c.one("SELECT 1 FROM outbox WHERE route='board'")
        here(c)
        jobs.deliver(c)
        assert not alerts(c)
        for level in ("Активист", "Стажёр", "СО/ССФ"):
            c.sql("UPDATE users SET profile=json_set(profile,'$.level',?) WHERE id=?", level, uid)
            c.signed_in(uid)
            tasks.revoke(c, uid)
            assert tasks.read(c, ["board"])["watching"]
            watch(c)
            assert c.one("SELECT id FROM desk_watch")[0] == first
        sign(c, "admin")
        here(c, True, True)
        jobs.deliver(c)
        tasks.tick(c)
        jobs.deliver(c)
        assert len(alerts(c)) == 1 and alerts(c)[0]["recipient"] == uid
        assert not c.one("SELECT 1 FROM desk_watch")

    run(scenario)


@pytest.mark.parametrize("blocked", ["recipient", "publisher"])
def test_pending_notification_rechecks_both_accounts_at_delivery(run, blocked):
    def scenario(c):
        sign(c, "manual")
        recipient = c.uid
        watch(c)
        sign(c, "admin")
        publisher = c.uid
        here(c, True, True)
        assert c.one("SELECT 1 FROM outbox WHERE route='board'")
        c.sql(
            """INSERT INTO restrictions(user_id,scope,reason,actor,created)
               VALUES(?,'account','Проверка',?,?)""",
            recipient if blocked == "recipient" else publisher,
            who(c, "senior"),
            c.now,
        )
        jobs.deliver(c)
        assert not alerts(c)
        assert bool(c.one("SELECT 1 FROM desk_watch")) == (blocked == "publisher")
        sign(c, "manual")
        assert tasks.board_count(c) == 0
        if blocked == "publisher":
            assert tasks.read(c, ["board"])["people"] == []
            sign(c, "second")
            here(c, True, True)
            jobs.deliver(c)
            assert len(alerts(c)) == 1 and alerts(c)[0]["recipient"] == recipient
            assert not c.one("SELECT 1 FROM desk_watch")

    run(scenario)


@pytest.mark.parametrize("audience", [None, "activists", True, "all", ["members"]])
def test_audience_cannot_be_inferred_even_on_first_publication(run, audience):
    def scenario(c):
        sign(c, "admin")
        form = {"action": "presence", "version": 0, "until": "17:00", "visible": True, "free": True}
        if audience is not None:
            form["audience"] = audience
        with pytest.raises(Problem) as err:
            change(c, **form)
        assert err.value.status == 422
        with pytest.raises(Problem):
            change(c, **{**form, "visible": False, "audience": "members"})
        assert not c.one("SELECT 1 FROM desk_presence")
        change(c, action="presence", version=0, until="17:00")
        assert not tasks.read(c, ["desk"])["show"]
        assert tasks.read(c, ["board"])["people"] == []

    run(scenario)


@pytest.mark.parametrize("reason", ["role", "account"])
@pytest.mark.parametrize("marked", [False, True])
def test_regrant_invalidates_an_open_form_even_before_first_mark(run, reason, marked):
    def scenario(c):
        def session(role):
            secret = uuid4().hex
            raw = auth.sign_fixture(secret, auth.ACTORS[role], c.wall)
            info, token = auth.login(c, {"initData": raw, "transport": "memory"}, secret)

            def send(path, body=None, key=None):
                return service.execute(
                    c,
                    token,
                    "memory",
                    info["csrf"],
                    "POST" if body else "GET",
                    path,
                    body or {},
                    key or uuid4().hex,
                )

            return send

        admin = session("admin")
        senior = session("senior")
        uid = who(c, "admin")
        profile = f"people/{uid}"
        path = "tasks/desk"

        def manage(action, **params):
            return senior(
                f"{profile}/actions",
                {
                    "version": senior(profile)["version"],
                    "action": action,
                    "reason": "Проверка",
                    **params,
                },
            )

        start = admin(path)["version"]
        consent = {
            "action": "presence",
            "version": start,
            "visible": True,
            "audience": "members",
            "free": True,
            "until": "17:00",
        }
        first_key = uuid4().hex
        if marked:
            accepted = admin(path, consent, first_key)
            assert admin("tasks/board")["count"] == 1
        opened = admin(path)
        stale = {**consent, "version": opened["version"]}
        if reason == "role":
            manage("rights", staff="none", mediaTech=False, head=False)
        else:
            manage("restrict", scopes=["account"], until=None)
        assert not c.one("SELECT 1 FROM desk_presence WHERE user_id=?", uid)
        assert senior("tasks/board")["people"] == []
        with pytest.raises(Problem) as err:
            admin(path, consent, first_key)
        assert err.value.status == 403
        if reason == "role":
            manage("rights", staff="admin", mediaTech=False, head=False)
        else:
            restriction = c.one("SELECT id FROM restrictions WHERE user_id=? AND ended IS NULL", uid)
            manage("lift", restriction=restriction["id"])
        restored = admin(path)
        assert not restored["active"] and not restored["show"]
        assert restored["version"] > opened["version"]
        if marked:
            assert admin(path, consent, first_key) == accepted
        for body in (consent, stale):
            with pytest.raises(Problem) as err:
                admin(path, body)
            assert err.value.status == 409
        assert senior("tasks/board")["people"] == []
        admin(path, {**consent, "version": restored["version"]})
        assert senior("tasks/board")["count"] == 1

    run(scenario)


@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("run_tick", [False, True])
def test_expired_editor_cannot_publish_new_shift_and_tick_keeps_open_version(run, published, run_tick):
    def scenario(c):
        sign(c, "admin")
        here(c, published, published, until="14:01")
        opened = tasks.read(c, ["desk"])
        stale = {
            "action": "presence",
            "version": opened["version"],
            "until": "16:00",
            "visible": True,
            "free": True,
            "audience": "members",
        }
        c.now = BASE + 60  # Exactly 14:01:00 in Moscow is still included.
        tasks.tick(c)
        at_end = tasks.read(c, ["desk"])
        assert at_end["active"] and at_end["version"] == opened["version"]
        assert bool(tasks.board_count(c)) == published
        c.now += 1
        sign(c, "manual")
        watch(c)
        sign(c, "admin")
        expired = tasks.read(c, ["desk"])
        assert not expired["active"] and not expired["show"] and not expired["free"]
        fresh = expired["version"]
        assert fresh > opened["version"]
        assert c.one("SELECT ended FROM desk_presence WHERE user_id=?", c.uid)[0] is None
        if run_tick:
            tasks.tick(c)
        assert tasks.read(c, ["desk"])["version"] == fresh
        for body in (stale, {"action": "leave", "version": opened["version"]}):
            with pytest.raises(Problem) as failure:
                change(c, **body)
            assert failure.value.status == 409
        assert not tasks.read(c, ["board"])["people"]
        # Starting over does not inherit the previous shift's public status.
        change(c, action="presence", version=fresh, until="16:00")
        current = tasks.read(c, ["desk"])
        assert current["active"] and not current["show"] and not current["free"]
        assert current["version"] > fresh
        jobs.deliver(c)
        assert not alerts(c)
        assert not tasks.read(c, ["board"])["people"]
        change(c, **{**stale, "version": current["version"]})
        jobs.deliver(c)
        assert tasks.board_count(c) == 1 and len(alerts(c)) == 1

    run(scenario)


def test_hide_at_departure_instant_does_not_allow_a_zero_length_shift(run):
    def scenario(c):
        sign(c, "admin")
        here(c, True, True, until="14:01")
        c.now = BASE + 60
        here(c, until="14:01")
        active = tasks.read(c, ["desk"])
        assert active["active"] and not active["show"]
        assert not tasks.read(c, ["board"])["people"]
        sign(c, "second")
        with pytest.raises(Problem) as failure:
            here(c, True, True, until="14:01")
        assert failure.value.status == 422
        c.now += 1
        sign(c, "admin")
        assert not tasks.read(c, ["desk"])["active"]

    run(scenario)


def test_revoking_before_expiry_worker_invalidates_already_open_new_form(run):
    def scenario(c):
        sign(c, "admin")
        here(c, True, True, until="14:01")
        c.now = BASE + 61
        version = tasks.read(c, ["desk"])["version"]
        c.sql("UPDATE grants SET staff='none' WHERE user_id=?", c.uid)
        c.sql("UPDATE grants SET staff='admin' WHERE user_id=?", c.uid)
        sign(c, "admin")
        restored = tasks.read(c, ["desk"])
        assert restored["version"] > version and not restored["active"]
        with pytest.raises(Problem) as failure:
            change(
                c,
                action="presence",
                version=version,
                visible=True,
                free=True,
                audience="members",
                until="15:00",
            )
        assert failure.value.status == 409 and not tasks.read(c, ["board"])["people"]
        here(c, until="15:00")
        assert not tasks.read(c, ["desk"])["show"]

    run(scenario)


def test_old_leave_does_not_close_a_new_or_edited_shift(run):
    def scenario(c):
        sign(c, "admin")
        here(c, True, True)
        leave = {"action": "leave", "version": tasks.read(c, ["desk"])["version"]}
        here(c, until="16:30")
        with pytest.raises(Problem) as failure:
            change(c, **leave)
        assert failure.value.status == 409
        hidden = tasks.read(c, ["desk"])
        assert hidden["active"] and not hidden["show"]
        leave["version"] = hidden["version"]
        change(c, **leave)
        here(c, True, True, until="18:00")
        with pytest.raises(Problem) as failure:
            change(c, **leave)
        assert failure.value.status == 409
        assert tasks.read(c, ["desk"])["until"] == "18:00"
        assert tasks.board_count(c) == 1

    run(scenario)


def test_upgrade_from_017_keeps_presence_and_history_but_requires_new_consent(tmp_path):
    path = tmp_path / "board.sqlite"
    previous = {
        "action": "presence",
        "version": 3,
        "visible": True,
        "free": True,
        "until": "17:00",
        "busy": [{"start": "15:00", "end": "15:30"}],
    }
    key = uuid4().hex
    receipt = {"ok": True, "version": 4}
    with closing(store.connect(path)) as db:
        scripts = sorted((store.ROOT / "app" / "migrations").glob("[0-9]*.sql"))
        for idx, script in enumerate(scripts[:17], 1):
            db.executescript("BEGIN IMMEDIATE;\n" + script.read_text(encoding="utf-8"))
            if idx == 1:
                db.execute(f"PRAGMA application_id={store.APP_ID}")
                store.seed(db, BASE, demo=True)
            db.execute(f"PRAGMA user_version={idx}")
            db.commit()
        c = store.Context(db, BASE, True)
        sign(c, "member")
        watch(c)
        sign(c, "admin")
        uid = c.uid
        for actor, visible in (("admin", 1), ("second", 0)):
            c.sql(
                "INSERT INTO desk_presence VALUES(?,4,?,?,NULL,?,1,?,0)",
                who(c, actor),
                BASE - 120,
                BASE + 10800,
                visible,
                packed([[BASE + 3600, BASE + 5400]]),
            )
        book(c, staff="admin")
        c.audit(uid, "Обновлена отметка присутствия", {"until": BASE + 10800})
        tasks.tick(c)
        assert c.one("SELECT 1 FROM outbox WHERE route='board'")
        c.sql(
            "INSERT INTO operation_results VALUES(?,?,?,?,?,?)",
            uid,
            key,
            digest(packed(["POST", "tasks/desk", previous])),
            "admin",
            packed(receipt),
            BASE,
        )
        old_rows = {
            table: [dict(x) for x in c.all(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in (
                "bookings",
                "audit",
                "desk_watch",
                "outbox",
                "operation_results",
                "desk_presence",
            )
        }

    def verify(c):
        assert c.one("PRAGMA user_version")[0] >= 18
        assert not c.one("SELECT 1 FROM desk_form_versions")
        for table, expected in old_rows.items():
            if table == "desk_presence":
                expected = [
                    {**x, "visible": 0, "version": x["version"] + x["visible"]} for x in expected
                ]
            assert [dict(x) for x in c.all(f"SELECT * FROM {table} ORDER BY rowid")] == expected
        sign(c, "admin")
        d = tasks.read(c, ["desk"])
        assert d["active"] and not d["show"] and len(d["people"]) == 2
        assert d["until"] == "17:00" and d["busy"] == previous["busy"] and d["remaining"]
        assert not tasks.read(c, ["board"])["people"]
        jobs.deliver(c)
        assert not alerts(c) and c.one("SELECT 1 FROM desk_watch")
        secret = uuid4().hex
        raw = auth.sign_fixture(secret, auth.ACTORS["admin"], c.wall)
        session, token = auth.login(c, {"initData": raw, "transport": "memory"}, secret)

        def send(body, request_key):
            return service.execute(
                c, token, "memory", session["csrf"], "POST", "tasks/desk", body, request_key
            )

        # Replaying a successful command returns only its receipt, never a new publication.
        assert send(previous, key) == receipt
        for version, status in ((4, 409), (5, 422)):
            with pytest.raises(Problem) as err:
                send({**previous, "version": version}, uuid4().hex)
            assert err.value.status == status
        assert not tasks.read(c, ["board"])["people"] and tasks.read(c, ["desk"])["version"] == 5
        consent = {**previous, "version": 5, "audience": "members"}
        with pytest.raises(Problem) as err:
            send(consent, key)
        assert err.value.status == 409 and not tasks.read(c, ["board"])["people"]
        fresh = uuid4().hex
        published = send(consent, fresh)
        assert published["version"] == 6 and tasks.board_count(c) == 1
        tasks.tick(c)
        jobs.deliver(c)
        assert len(alerts(c)) == 1 and not c.one("SELECT 1 FROM desk_watch")
        send({"action": "presence", "version": 6, "until": "17:00"}, uuid4().hex)
        assert send(consent, fresh) == published
        assert not tasks.read(c, ["board"])["people"] and tasks.read(c, ["desk"])["active"]
        with pytest.raises(Problem) as err:
            send(consent, uuid4().hex)
        assert err.value.status == 409

    with closing(store.Store(path, demo=True, clock=lambda: BASE)) as upgraded:
        upgraded.run(verify)
