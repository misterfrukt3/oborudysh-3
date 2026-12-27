"""Независимые транзакции Б5.4. Только одноразовая БД и имитация доставки."""

import base64
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from app import auth, booking_core, reports, service
from app.common import ROOT, Problem, iso, packed, timestamp
from app.schedule import parse_day
from app.store import Store

DATE = "2027-01-18"
START = parse_day(DATE)
PERIOD = "2027-01-01/2027-01-31/all/-/-"


def at(hour, minute=0):
    return START + hour * 3600 + minute * 60


class TestBed:
    __test__ = False
    now = at(7)

    def __init__(self, file):
        self.file = file
        self.store = Store(file, demo=True, clock=lambda: self.now)
        self.sessions = {}
        self.ids = {}
        for user in ("member", "manual", "admin", "tech", "senior", "second"):
            self.login(user)

    def restart(self):
        self.store.close()
        self.store = Store(self.file, demo=True, clock=lambda: self.now)

    def login(self, who):
        secret = uuid4().hex
        token = auth.issue_fixture(secret, {"actor": who}, self.now)
        s, _ = self.store.run(
            auth.login, {"initData": token["initData"], "transport": "memory"}, secret
        )
        self.sessions[who] = s
        self.ids[who] = s["account"]

    def request(self, who, url, body=None, *, method=None, key=None, status=None):
        if self.now >= timestamp(self.sessions[who]["expiresAt"]):
            self.login(who)
        s = self.sessions[who]
        path = url[1:] if url.startswith("/") else "reports/" + url
        args = (
            s["token"],
            "memory",
            s["csrf"],
            method or ("GET" if body is None else "POST"),
            path,
            body or {},
            key or uuid4().hex,
        )
        if status:
            with pytest.raises(Problem) as e:
                self.store.run(service.execute, *args)
            assert e.value.status == status, e.value.message
            return
        return self.store.run(service.execute, *args)

    def sql(self, sql, *params):
        return self.store.run(lambda c: [tuple(x) for x in c.all(sql, *params)])

    def booking(self, kind="equipment", who="member", start=None, end=None, status="approved", **kw):
        fields = {
            "user_id": self.ids[who],
            "kind": kind,
            "starts": start or at(14),
            "ends": end or at(17),
            "status": status,
            "title": "Лекция",
            "org": "Media BMSTU",
            "items": '{"1":1}' if kind == "equipment" else "{}",
            "created": self.now,
            "updated": self.now,
            **kw,
        }
        for slot in ("opener", "receiver", "curator", "approved_by"):
            if isinstance(fields.get(slot), str):
                fields[slot] = self.ids[fields[slot]]
        query = f"INSERT INTO bookings({','.join(fields)}) VALUES({','.join('?' * len(fields))})"
        return self.store.run(lambda c: c.sql(query, *fields.values()).lastrowid)

    def hold(self, n, unit=1, who="admin"):
        self.sql(
            "INSERT INTO holdings(booking_id,unit_id,issued,issuer) VALUES(?,?,?,?)",
            n,
            unit,
            self.now,
            self.ids[who],
        )

    def change(self, n, actor="senior", event="Изменены условия", detail=None, **changes):
        def run(c):
            c.signed_in(self.ids[actor])
            return booking_core.commit(
                c, c.one("SELECT * FROM bookings WHERE id=?", n), event, changes=changes, detail=detail
            )

        return self.store.run(run)

    def tick(self, t=None):
        if t:
            self.now = t
        self.store.run(reports.tick)

    def fault(self, mode, part=1, error="down"):
        self.sql("INSERT OR REPLACE INTO report_faults VALUES(?,?,?,1)", mode, part, error)

    def config(self, who="admin", scope="personal", **data):
        opt = self.request(who, "scores")["rates"] if scope == "rates" else self.request(who, scope)
        return self.request(
            who, scope, {"version": opt["version"], "data": {**opt["data"], **data}}, method="PUT"
        )

    def inbox(self, who="admin", mode=None):
        return [r for r in self.request(who, "inbox")["messages"] if not mode or r["type"] == mode]

    def channel(self):
        return self.request("admin", "channel")["messages"]


@pytest.fixture
def db():
    with TemporaryDirectory(dir=ROOT / "tmp", prefix="reports-") as directory:
        db = TestBed(Path(directory) / "data.sqlite")
        try:
            yield db
        finally:
            db.store.close()


def items(db, who="admin", period="morning"):
    return db.request(who, "personal/" + period)["items"]


def test_t20_changes_visits_and_senior_queue(db):
    n = db.booking(curator="admin")
    room = db.booking("628", opener="admin", receiver="tech")
    check = db.booking(status="returned", curator="admin", submitted_at=at(6))
    db.hold(check)
    late = db.booking(status="issued", start=at(-10), end=at(-2), curator="admin")
    db.hold(late, 2)
    db.booking(who="admin", curator="admin")
    db.booking(status="pending")
    db.booking(status="pending", approved_at=db.now, data='{"repeat":true}')
    db.booking("626")
    before = items(db)
    assert [i["key"] for i in before] == [
        f"{late}:return",
        f"{check}:check",
        f"{n}:issue",
        f"{room}:open",
        f"{n}:return",
    ]
    assert [i["key"] for i in items(db, "tech")] == [f"{room}:receive"]
    assert {i["key"] for i in items(db, "senior")} == {"count:first", "count:repeat"}
    assert "orders/priority" not in packed(before)
    db.sql(
        "INSERT INTO transfers(booking_id,slot,sender,recipient,created) VALUES(?,'opener',?,?,?)",
        n,
        db.ids["admin"],
        db.ids["tech"],
        db.now,
    )
    assert before == items(db)
    db.change(n, opener=db.ids["tech"], ends=at(19, 30))
    db.change(check, status="closed", closed_at=db.now)
    assert [i["key"] for i in items(db)] == [f"{late}:return", f"{room}:open", f"{n}:return"]
    assert items(db)[-1]["time"] == iso(at(19, 30))
    assert {i["key"] for i in items(db, "tech")} == {f"{n}:issue", f"{room}:receive"}
    assert [i["key"] for i in items(db, "admin", "evening")] == [f"{late}:return"]
    db.config(sections=[])
    assert db.request("admin", "personal/morning")["skip"]
    assert db.request("admin", "personal", {"period": "morning"})["status"] == "skipped"
    db.config(empty=True)
    assert db.request("admin", "personal", {"period": "morning"})["status"] == "sent"
    assert "не выбраны" in packed(db.inbox())


def test_t21_personal_settings_auth_no_side_effects_and_idempotency(db):
    db.booking(curator="admin")
    old = db.sessions["admin"]
    db.login("admin")
    db.config(morning=False, evening=True, eveningTime="19:07", sections=["issue"])
    db.sessions["admin"] = old
    saved = db.request("admin", "personal")
    assert saved["data"]["eveningTime"] == "19:07" and saved["version"] == 1
    assert not db.request("tech", "personal")["data"]["evening"]
    assert db.request("senior", "reminders")["version"] == 0
    db.request("admin", "personal", {"data": saved["data"], "version": 0}, method="PUT", status=409)
    db.request(
        "admin",
        "personal",
        {"data": {**saved["data"], "sections": ["decide"]}, "version": 1},
        method="PUT",
        status=422,
    )
    db.request("admin", "personal", {"period": "morning", "uid": db.ids["tech"]}, status=422)
    db.request("admin", "personal", {"period": "morning", "channel": True}, status=422)
    db.request("admin", "personal/morning")
    assert not db.sql("SELECT * FROM report_runs")
    key = uuid4().hex
    for _ in range(2):
        db.request("admin", "personal", {"period": "morning"}, key=key)
    assert len(db.inbox()) == 1 and not db.inbox("tech") and not db.channel()
    assert not db.sql("SELECT * FROM report_scores") and not db.sql("SELECT * FROM outbox")
    db.sql("UPDATE grants SET staff='none' WHERE user_id=?", db.ids["admin"])
    db.request("admin", "personal", {"period": "morning"}, key=key, status=403)
    assert not db.inbox()


def test_t21_split_retries_dedupes_rechecks_assignments_and_schedule(db):
    ids = [db.booking(curator="admin", start=at(8, 30)) for _ in range(21)]
    db.config(sections=["issue"])
    db.fault("personal", 3)
    db.tick(at(8))
    assert len(db.inbox("admin", "Личная сводка")) == 2
    assert not db.inbox("admin", "О визите")
    db.restart()
    db.now += 30
    db.change(ids[-1], opener=db.ids["tech"])
    db.tick(at(8, 1))
    received = db.inbox("admin", "Личная сводка")
    assert len(received) == 3
    assert sorted(i["number"] for x in received for i in x["body"]["items"]) == ids[:-1]
    assert not db.inbox("admin", "О визите")
    assert len(db.sql("SELECT * FROM report_seen WHERE event LIKE 'visit:%'")) == 20
    db.config(morningTime="09:00")
    db.tick(at(9))
    assert len(db.inbox("admin", "Личная сводка")) == 3


@pytest.mark.parametrize("case", ["lost", "revoked", "late", "cancel", "disabled"])
def test_t21_do_not_deliver_stale_or_uncertain(db, case):
    n = db.booking(curator="admin")
    db.fault("personal", error="lost" if case == "lost" else "down")
    db.tick(at(8))
    if case == "revoked":
        db.sql("UPDATE grants SET staff='none' WHERE user_id=?", db.ids["admin"])
    elif case == "cancel":
        db.change(n, status="cancelled", closed_at=db.now)
    elif case == "disabled":
        db.config(morning=False)
    db.tick(at(14) if case == "late" else at(8, 1))
    assert not db.inbox("admin", "Личная сводка")
    if case == "lost":
        p = db.request("senior", "checks")["problems"][0]
        assert p["state"] == "check"
        db.request("admin", "deliveries/" + str(p["id"]), {"delivered": True}, status=403)
        db.request("senior", "deliveries/" + str(p["id"]), {"delivered": True})
        assert len(db.inbox("admin", "Личная сводка")) == 1
    else:
        assert not db.request("senior", "checks")["problems"]


def test_custom_timing_across_transfer(db):
    n = db.booking(opener="admin", receiver="tech")
    db.config(visits={"issue": ["0@09:00", 20], "return": [], "open": [], "receive": []})
    db.config("tech", visits={"issue": [45], "return": [], "open": [], "receive": []})
    assert db.request("admin", "personal")["next"][0]["times"] == [iso(at(9)), iso(at(13, 40))]
    db.tick(at(9))
    db.now = at(12)
    db.change(n, opener=db.ids["tech"])
    db.tick(at(13, 15))
    db.tick(at(13, 40))
    assert [r["at"] for r in db.inbox("tech", "О визите")] == [iso(at(13, 15))]
    assert [r["at"] for r in db.inbox("admin", "О визите")] == [iso(at(9))]
    db.config(visits={"issue": [30], "return": [200], "open": [], "receive": []})
    db.tick(at(13, 41))
    assert len(db.inbox("admin", "О визите")) == 1


def test_morning_two_actions_evening_unclaimed_and_submission(db):
    first = db.booking(curator="admin")
    late = db.booking(start=at(-10), end=at(-3), status="issued")
    submitted = db.booking(start=at(-10), end=at(-3), status="returned", submitted_at=at(-4))
    reassigned = db.booking(end=at(17), start=at(9), status="issued")
    for i, n in enumerate([late, submitted, reassigned]):
        db.hold(n, i + 1)
    db.tick(at(8))
    am = db.channel()[0]["body"]["items"]
    assert len([r for r in am if r.get("number") == first]) == 2
    assert not db.sql("SELECT * FROM report_daily")
    db.now = at(20)
    db.change(reassigned, receiver=db.ids["tech"])
    db.tick()
    assert "Не вернули" in packed(db.inbox("tech"))
    db.tick(at(22))
    pm = db.channel()[0]["body"]["items"]
    assert [r["number"] for r in pm if r["group"] == "Не вернули · без куратора"] == [late]
    assert [r["count"] for r in pm if r["key"] == "count:check"] == [1]


def test_holder_partial_actual_and_eta_once(db):
    n = db.booking(status="issued", issue_at=db.now, curator="admin")
    db.hold(n)
    db.hold(n, 2)
    db.sql("UPDATE holdings SET received=?,receiver=? WHERE unit_id=1", db.now, db.ids["admin"])
    db.tick(at(16))
    msg = db.inbox("member")[0]["body"]["items"][0]["text"]
    assert "№2" in msg and "На руках · Sony α7 IV №1" not in msg
    db.now = at(16, 35)
    db.change(n, actor="member", data={"eta": at(17, 15)})
    db.tick(at(17))
    assert "Уточни время возврата" not in packed(db.inbox("member"))
    db.tick(at(17, 15))
    db.tick(at(18))
    assert packed(db.inbox("member")).count("Уточни время возврата") == 1
    db.change(n, status="returned", submitted_at=at(18))
    db.tick(at(19))
    assert items(db)[0]["action"] == "check"


def test_studio_end_and_early_photos(db):
    n = db.booking("626", opener="admin", receiver="tech")
    db.tick(at(13))
    assert "Скоро начало" in packed(db.inbox("member"))
    db.tick(at(16, 45))
    assert "Пора сдать" in packed(db.inbox("member")) or "Скоро завершение" in packed(
        db.inbox("member")
    )
    db.now = at(16, 55)
    db.change(n, status="returned", submitted_at=db.now)
    db.tick(at(17))
    assert "Пора сдать" not in packed(db.inbox("member"))
    assert items(db, "tech")[0]["action"] == "check"
    assert not items(db, "admin")


def test_channels_and_preview_publish_user_rights(db):
    n = db.booking(status="pending")
    db.change(
        n, event="Заявка согласована", status="approved", approved_at=db.now, detail={"approved": True}
    )
    db.fault("work")
    db.tick()
    db.request("admin", f"card/{n}", status=404)
    db.tick(at(7, 1))
    first = db.request("admin", f"card/{n}")
    assert "#Согласование" in packed(db.request("admin", "channel"))
    db.request("senior", f"remove-card/{n}", {"generation": first["generation"]})
    db.tick()
    assert db.request("admin", f"card/{n}")["generation"] == 2
    assert len(db.sql("SELECT * FROM channel_sim WHERE target='work'")) == 1
    token = db.request("senior", "summary/today")["token"]
    body = {"token": token, "period": "today", "confirm": True}
    db.request("admin", "publish", body, status=403)
    db.change(n, ends=at(18))
    db.request("senior", "publish", body, status=409)
    body["token"] = db.request("senior", "summary/today")["token"]
    db.request("senior", "publish", body)
    db.request("admin", "digest", {"period": "late"})
    assert len(db.channel()) == 1
    assert not db.sql("SELECT * FROM report_daily")


def test_security_tests_diagnostics_and_templates(db):
    for path in ("scores", "reminders", "checks", "stats", "scorestatus", "deliveries"):
        db.request("admin", path, status=403)
    for path in ("personal", "summary/today", "channel", "test"):
        db.request("member", path, status=403)
    for sample in db.request("admin", "personal")["examples"]:
        db.request("admin", "test", {"sample": sample})
    assert len(db.inbox()) == 11 and not db.channel() and not db.inbox("senior")
    assert not db.sql("SELECT * FROM report_scores")
    assert not db.sql("SELECT * FROM bookings")
    cfg = db.request("senior", "reminders")["data"]
    for text in ("{имя.__class__}", "{номер!r}", "{время:50000}", "{", "{неизвестно}"):
        db.request("senior", "template", {"data": {**cfg, "template": text}}, status=422)
    db.request("senior", "template", {"data": cfg})
    assert "Анна" in packed(db.inbox("senior"))


def test_points_actual_staff_unique_partial_exchange_cancellation(db):
    n = db.booking(curator="second", status="issued", issue_at=db.now)
    db.hold(n, 1, "admin")
    db.hold(n, 2, "admin")
    db.sql("UPDATE holdings SET received=?,receiver=? WHERE booking_id=?", at(10), db.ids["tech"], n)
    for version, kind, actor in [
        (1, "extra", "admin"),
        (2, "exchange", "senior"),
        (3, "receive", "tech"),
    ]:
        db.sql(
            "INSERT INTO work_events VALUES(?,?,?,?,?,?)", n, version, kind, db.ids[actor], db.now, "{}"
        )
    assert db.sql("SELECT * FROM report_scores") == []
    db.change(n, status="closed", closed_at=db.now)
    db.store.run(lambda c: reports.award(c, c.one("SELECT * FROM bookings WHERE id=?", n)))
    other = db.booking(
        "626", status="cancelled", closed_at=db.now, data=packed({"actualOpener": db.ids["admin"]})
    )
    db.tick()
    assert sorted(db.sql("SELECT uid,amount FROM report_scores")) == sorted(
        (db.ids[u], 10) for u in ["admin", "tech", "senior"]
    )
    assert not db.sql("SELECT * FROM report_scores WHERE booking=?", other)
    assert db.sql("SELECT count(*) FROM report_sheet WHERE sheet='Заявки'") == [(1,)]
    assert db.sql("SELECT count(*) FROM report_sheet WHERE sheet='626'") == [(1,)]


def test_points_tie_bonus_not_from_manual_or_channel_failure(db):
    for staff in ("tech", "admin"):
        n = db.booking(status="pending")
        db.change(
            n,
            actor=staff,
            event="Заявка согласована",
            detail={"approved": True},
            status="approved",
            approved_at=db.now,
        )
        db.change(n, status="pending", approved_at=None)
        db.change(
            n,
            actor=staff,
            event="Заявка согласована",
            detail={"approved": True},
            status="approved",
            approved_at=db.now,
        )
    db.request("senior", "summary", {"period": "evening"})
    db.request("senior", "test", {"sample": "evening"})
    db.request("senior", "checks")
    assert not db.sql("SELECT * FROM report_scores")
    db.fault("channel")
    db.tick(at(22))
    assert not db.sql("SELECT * FROM report_scores")
    db.restart()
    db.tick(at(22, 1))
    db.tick(at(22, 2))
    assert sorted(db.sql("SELECT uid,amount FROM report_scores")) == sorted(
        (db.ids[s], 100) for s in ("tech", "admin")
    )
    assert len(db.channel()) == 1
    assert all(w["count"] == 2 for w in db.request("senior", "scores")["daily"][0]["winners"])


def test_studio_identity_points_correction_and_sheet_loss(db):
    db.sql(
        "UPDATE users SET profile=? WHERE id IN (?,?)",
        packed({"first": "Никита", "last": "Лебедев"}),
        db.ids["admin"],
        db.ids["tech"],
    )
    for kind, receiver in [("626", "tech"), ("628", "admin")]:
        n = db.booking(kind, opener="second", receiver="second")
        db.change(
            n,
            status="closed",
            closed_at=db.now,
            data={
                "actualOpener": db.ids["admin"],
                "actualReceiver": db.ids[receiver],
                "receivedAt": db.now,
            },
        )
    db.fault("points", error="lost")
    db.fault("final")
    db.tick()
    journal = db.request("senior", "scores")
    assert [r["amount"] for r in journal["rows"]] == [25] * 4
    assert [x["error"] for x in journal["exchange"]] == [1, 1]
    written = db.sql("SELECT key,written FROM report_sheet WHERE sheet='Баллы' ORDER BY key")
    assert len(written) == 4
    db.config("senior", "rates", open626=100)
    db.now += 5
    status = db.request("senior", "scoresync", {})
    assert status["sent"] == 2 and status["failed"] == 0
    assert db.sql("SELECT key,written FROM report_sheet WHERE sheet='Баллы' ORDER BY key") == written
    assert db.request("senior", "scoresync", {})["sent"] == 0
    orig = journal["rows"][0]
    db.request("senior", "correction", {"id": orig["id"], "amount": -1, "reason": ""}, status=422)
    db.request("senior", "correction", {"id": orig["id"], "amount": -1, "reason": "Ошибка отметки"})
    assert db.sql("SELECT original,amount FROM report_scores WHERE kind='correction'") == [
        (orig["id"], -1)
    ]
    n = db.booking("626")
    db.change(
        n,
        status="closed",
        closed_at=db.now,
        data={"actualOpener": db.ids["admin"], "actualReceiver": db.ids["admin"]},
    )
    assert db.sql("SELECT sum(amount) FROM report_scores WHERE booking=?", n) == [(125,)]
    db.tick()
    assert db.sql("SELECT count(*) FROM report_sheet WHERE sheet=?", "626") == [(2,)]


def test_missing_name_preserved_and_sync_after_recovery(db):
    db.sql("UPDATE users SET profile='{}' WHERE id=?", db.ids["admin"])
    n = db.booking("628")
    db.change(
        n,
        status="closed",
        closed_at=db.now,
        data={"actualOpener": db.ids["admin"], "actualReceiver": db.ids["tech"]},
    )
    db.tick()
    assert db.request("senior", "scorestatus")["exchange"][0]["error"] == 1
    db.sql("UPDATE users SET profile=? WHERE id=?", packed({"first": "Маша"}), db.ids["admin"])
    assert db.request("senior", "scoresync", {})["sent"] == 1
    assert len(db.sql("SELECT * FROM report_sheet WHERE sheet='Баллы'")) == 2


def test_monthly_empty_daily_and_restart_after_window(db):
    db.config("senior", "reminders", monthly=True)
    db.tick(at(14))
    assert not db.channel()
    db.tick(at(22))
    assert not db.sql("SELECT * FROM report_scores")
    db.tick(parse_day("2027-02-01") + 9 * 3600)
    assert len(db.inbox("senior", "Отчёт за месяц")) >= 1
    assert not db.inbox("admin", "Отчёт за месяц")
    assert not db.channel()


def test_reports_masks_own_complaints_and_anonymous_breakdowns(db):
    n = db.sql(
        """INSERT INTO talk_threads(owner,topic,title,anonymous,subject,origin,created,waiting)
         VALUES(?,'complaint','Тайное обращение',1,?,'app',?,?) RETURNING id""",
        db.ids["member"],
        db.ids["senior"],
        db.now,
        db.now,
    )[0][0]
    db.sql("INSERT INTO talk_reviews VALUES(?,1,1,'Секретный комментарий',?)", n, db.now)
    current = db.request("senior", "stats/support/" + PERIOD)
    assert current["metrics"][0][1] == 0
    other = db.request("second", "stats/support/" + PERIOD)
    assert (
        other["metrics"][0][1] == 1
        and "Секретный" not in packed(other)
        and "Тайное" not in packed(other)
    )
    db.request("second", "stats/support/" + PERIOD[:-1] + "55", status=422)
    assert not db.sql("SELECT * FROM report_scores")


def test_stats_real_operations_catalog_reasons_demand_export(db):
    n = db.booking(status="pending", data=packed({"units": ["Видео"]}))
    db.change(
        n,
        actor="tech",
        status="declined",
        closed_at=db.now,
        data={"reason": "=Нет"},
        detail={"reason": "=Нет"},
    )
    db.booking("626", status="cancelled", closed_at=db.now)
    db.booking("628")
    loan = db.booking(
        status="issued", issue_at=db.now, start=at(6), end=at(6, 30), data=packed({"units": ["Видео"]})
    )
    db.hold(loan)
    body = {"model": 2, "quantity": 7, "starts": iso(at(10)), "ends": iso(at(11))}
    db.request("member", "demand", body)
    db.request("member", "demand", body)
    assert db.sql("SELECT wanted,missing FROM report_demand") == [(7, 4)]
    db.request("member", "demand", {**body, "quantity": 2})
    assert db.sql("SELECT count(*) FROM report_demand") == [(1,)]
    report = db.request("senior", "stats/overview/" + PERIOD)
    assert report["months"][0]["values"][1:] == [0, 1, 1, 0, 0, 2]
    assert sum(r["models"] for r in report["catalog"]) < sum(r["units"] for r in report["catalog"])
    assert any(label == "Просрочки возврата" and n == 1 for label, n, _ in report["metrics"])
    dept = PERIOD[:-1] + "Видео".encode().hex()
    assert "Просрочки" not in packed(db.request("senior", "stats/overview/" + dept))
    for section in ("gear", "rooms", "people", "staff", "quality", "support"):
        assert db.request("senior", f"stats/{section}/" + PERIOD)["section"] == section
    staff = db.request("senior", "stats/staff/" + PERIOD)
    assert staff["tables"][1]["rows"][0][1:] == [1, 1, 100.0]
    for path in ("excel/staff/" + PERIOD, "excel/overview/" + dept, "scores/export"):
        book = db.request("senior", path)
        with ZipFile(io.BytesIO(base64.b64decode(book["file"]))) as archive:
            for file in archive.namelist():
                raw = archive.read(file)
                ElementTree.fromstring(raw)
                assert b"<f>" not in raw
                if path.endswith(dept):
                    assert "Просрочки".encode() not in raw


def test_studio_arrival_forecast_does_not_change_boundaries(db):
    n = db.booking("628", opener="admin")
    req = {"number": n, "version": 1, "arrival": iso(at(14, 15))}
    db.request("manual", "arrival", req, status=404)
    db.request("member", "arrival", {**req, "arrival": iso(at(14))}, status=422)
    db.request("member", "arrival", req)
    db.request("member", "arrival", req, status=409)
    db.tick()
    assert db.sql("SELECT starts,ends FROM bookings WHERE id=?", n) == [(at(14), at(17))]
    assert "14:15" in packed(db.inbox())
    assert db.request("member", f"arrival/{n}")["arrival"] == iso(at(14, 15))


def test_repeat_after_real_approval_not_a_private_post(db):
    n = db.booking(curator="admin", approved_at=db.now)
    db.change(
        n,
        actor="member",
        starts=at(15),
        status="pending",
        data={"repeat": True},
        detail={"repeat": True},
    )
    db.tick()
    db.restart()
    db.tick()
    assert len(db.inbox("admin", "Изменения")) == 1
    assert "Нужно повторно согласовать" in packed(db.inbox())
    assert "14:00" in packed(db.inbox()) and "15:00" in packed(db.inbox())
    assert not db.inbox("tech")


def test_handover_does_not_award_original_issuer_for_the_next_booking(db):
    first = db.booking(status="issued", issue_at=db.now)
    second = db.booking(status="issued", who="manual", issue_at=db.now)
    db.hold(first, 1, "admin")
    db.sql(
        "INSERT INTO work_events VALUES(?,?,?,?,?,?)", first, 1, "issue", db.ids["admin"], db.now, "{}"
    )
    db.sql(
        "UPDATE holdings SET booking_id=?,data=? WHERE booking_id=?",
        second,
        packed({"originalBooking": first}),
        first,
    )
    db.change(first, event="Уточнён держатель", status="closed", closed_at=db.now)
    db.sql(
        "UPDATE holdings SET receiver=?,received=? WHERE booking_id=?", db.ids["tech"], db.now, second
    )
    db.change(second, status="closed", closed_at=db.now)
    assert db.sql("SELECT booking,uid,amount FROM report_scores ORDER BY booking") == [
        (first, db.ids["admin"], 10),
        (second, db.ids["tech"], 10),
    ]


def test_t22_stale_repeat_flag_before_any_approval_is_always_primary(db):
    n = db.booking(status="pending", curator="admin")
    db.change(n, actor="member", starts=at(15), data={"repeat": True}, detail={"repeat": True})
    db.tick()
    assert [i["key"] for i in items(db, "senior")] == ["count:first"]
    assert "повторно" not in packed(db.request("admin", f"card/{n}")).lower()
    assert "повторно" not in packed(db.inbox()).lower()
    assert not db.sql("SELECT * FROM report_runs WHERE mode='attention'")


def test_live_handoff_then_revocation_removes_staff_notifications_and_destinations(db):
    from app import jobs, talk

    n = db.booking(curator="admin")
    t = db.request(
        "member", "/talk/ask", {"topic": "other", "text": "Учебное обращение", "confirm": True}
    )["number"]
    db.request("admin", f"/talk/{t}", {"action": "work", "version": 1})

    def withdraw(who, recipient):
        target = db.ids[who]
        profile = db.request("senior", f"/people/{target}")
        impact = profile["impact"]
        plan = {
            "version": impact["version"],
            "targets": {x["key"]: db.ids[recipient] for x in impact["jobs"]},
        }
        db.request(
            "senior",
            f"/people/{target}/actions",
            {
                "action": "rights",
                "staff": "none",
                "head": False,
                "mediaTech": False,
                "reason": "Завершение дежурства",
                "version": profile["version"],
                "plan": plan,
            },
        )
        db.store.run(talk.tick)
        db.store.run(jobs.deliver)
        db.tick()

    withdraw("admin", "tech")
    assert db.inbox("tech", "Изменения")
    assert f"booking/{n}" in packed(db.request("tech", "/bootstrap")["inbox"])
    assert f"talk/{t}" in packed(db.request("tech", "/talk/bot"))
    db.request("tech", "personal", {"period": "morning"})
    assert db.inbox("tech", "Ручная сводка")
    withdraw("tech", "second")
    for who in ("admin", "tech"):
        assert f"booking/{n}" not in packed(db.request(who, "/bootstrap")["inbox"])
        assert f"talk/{t}" not in packed(db.request(who, "/talk/bot"))
        assert not db.inbox(who)
        for link in (f"/talk/{t}", f"/rental/booking/{n}", f"/work/{n}"):
            db.request(who, link, status=404)
        for link in (f"card/{n}", "personal", "channel"):
            db.request(who, link, status=403)
    assert db.inbox("second", "Изменения")
    assert f"talk/{t}" in packed(db.request("second", "/talk/bot"))


def test_arrival_expires_after_booking_moves_and_wont_leak_to_another_time(db):
    n = db.booking("628", opener="admin")
    db.request("member", "arrival", {"number": n, "version": 1, "arrival": iso(at(14, 15))})
    db.change(n, starts=at(15), ends=at(16))
    db.tick()
    assert db.request("member", f"arrival/{n}")["arrival"] is None
    assert "14:15" not in packed(db.request("admin", f"card/{n}"))
    db.request("admin", "digest", {"period": []}, status=422)


def test_risk_warning_accounts_for_preparation_and_suppresses_duplicate_overdue(db):
    n = db.booking(
        status="issued",
        start=at(9),
        end=at(15),
        issue_at=at(9),
        curator="admin",
        data=packed({"eta": at(15, 35)}),
    )
    db.hold(n, 1)
    next_id = db.booking(who="manual", start=at(16), end=at(18), opener="tech", items='{"1":2}')
    db.tick(at(15))
    for who in ("admin", "tech", "manual"):
        received = packed(db.inbox(who))
        assert "Возможна задержка" in received and f"№{next_id}" in received
        assert "Не вернули к сроку" not in received
    db.tick(at(15, 5))
    assert packed(db.inbox()).count("Возможна задержка") == 1
    db.sql(
        "UPDATE holdings SET received=?,receiver=? WHERE booking_id=?", at(15, 15), db.ids["tech"], n
    )
    db.change(n, status="closed", closed_at=at(15, 15))
    db.tick(at(15, 35))
    assert "Уточни время возврата" not in packed(db.inbox("member"))
