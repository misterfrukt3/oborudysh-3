"""13.02–13.03. Все решения и номера в тестах вымышленные."""

import base64
import io
from xml.etree import ElementTree
from zipfile import ZipFile

from test_reports import DATE, PERIOD, START
from test_reports import db as db

from app import reports_scores
from app.common import packed
from app.schedule import DAY

OLGA = "Ольга Туманова"
MARK = "Марк Мирный"


def action(db, booking, version, kind, actor="admin", **detail):
    db.sql(
        "INSERT INTO work_events VALUES(?,?,?,?,?,?)",
        booking,
        version,
        kind,
        db.ids[actor],
        db.now,
        packed(detail),
    )


def populate(db):
    n = db.booking(status="pending", ref_no=184, data=packed({"units": ["Видеоотдел"]}))
    db.change(
        n,
        actor="admin",
        detail={"approved": True},
        status="approved",
        approved_by=db.ids["admin"],
        approved_at=db.now,
        curator=db.ids["admin"],
        opener=db.ids["admin"],
        receiver=db.ids["admin"],
    )
    db.change(n, actor="member", status="pending", approved_at=None)
    db.change(n, actor="admin", detail={"approved": True}, status="approved", approved_at=db.now)
    db.change(n, actor="senior", curator=db.ids["tech"], receiver=db.ids["tech"])
    room = db.booking("626", status="pending", ref_no=184)
    db.change(
        room, actor="admin", status="declined", closed_at=db.now, detail={"reason": "Нет времени"}
    )
    second = db.booking("628", status="pending", ref_no=184)
    db.change(
        second, actor="tech", status="declined", closed_at=db.now, detail={"reason": "Нет времени"}
    )
    extra = db.booking(status="pending", ref_no=185)
    db.change(extra, actor="tech", status="declined", closed_at=db.now, detail={"reason": "Занято"})
    issued = db.booking(status="issued", issue_at=db.now, ref_no=186)
    action(db, issued, 2, "issue", added=[3, 4, 5])
    action(db, n, 6, "issue", "tech", added=[1, 2, 6])
    action(db, n, 7, "receive", accepted=[1, 2])
    action(db, n, 8, "receive", accepted=[6])
    return n, room, second, issued


def report(db, period=PERIOD, who="senior"):
    return db.request(who, "stats/staff/" + period)


def metric(r, actor, label, table=0):
    t = r["tables"][table]
    idx = next(i for i, row in enumerate(t["rows"]) if row[0] == actor)
    col = t["columns"].index(label)
    sources = t["sources"][idx][t["sourceKeys"][col]]
    return t["rows"][idx][col], [r["records"][i] for i in sources]


def test_top_uses_unique_bookings_but_versions_keep_individual_credit(db):
    n, room, _, _ = populate(db)
    action(db, n, 9, "review", accepted=True)
    action(db, n, 10, "review", accepted=False)
    r = report(db)
    assert r == report(db)
    assert r["tables"][1]["rows"] == [[MARK, 2, 2, 100.0], [OLGA, 1, 2, 50.0]]
    assert r["tables"][2]["rows"] == [["Нет времени", 2, 66.7], ["Занято", 1, 33.3]]
    assert metric(r, OLGA, "Первичные согласования")[0] == 1
    again, sources = metric(r, OLGA, "Повторные согласования")
    assert again == 2 and {s["version"] for s in sources} == {4, 9}
    _, considered = metric(r, OLGA, "Рассмотрено", 1)
    assert {s["link"] for s in considered} == {f"booking/{n}", f"booking/{room}"}
    assert {s["label"] for s in considered} == {"Техника №184", "Студия 626 №184"}
    number, refusals = metric(r, OLGA, "Отказов", 1)
    assert number == 1 and [s["link"] for s in refusals] == [f"booking/{room}"]
    assert {s["label"] for s in metric(r, "Нет времени", "Число", 2)[1]} == {
        "Студия 626 №184",
        "Студия 628 №184",
    }
    # Числа в Excel должны совпадать с таблицей, в том числе при попадании в кэш.
    body = db.request("senior", "excel/staff/" + PERIOD)["file"]
    with ZipFile(io.BytesIO(base64.b64decode(body))) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet3.xml"))
        assert [float(x.text) for x in sheet.findall(".//{*}row[@r='3']/{*}c/{*}v")] == [1, 2, 50]


def test_per_operation_drilldowns_keep_partial_receipts_after_handoff_and_team_totals(db):
    n, _, _, issued = populate(db)
    action(db, n, 9, "receive", accepted=[], issues=[{"kind": "missing"}])
    action(db, issued, 3, "exchange", "tech", old=5, added=[6])
    action(db, issued, 4, "extra", "admin", added=[7])
    r = report(db)
    assert metric(r, OLGA, "Кураторства")[0] == metric(r, MARK, "Кураторства")[0] == 1
    take, receipts = metric(r, OLGA, "Приёмы")
    assert take == 2 and {s["link"] for s in receipts} == {f"booking/{n}"}
    assert [s["units"] for s in receipts] == [1, 2]
    assert metric(r, OLGA, "Принято шт.") == (3, receipts)
    assert metric(r, OLGA, "Ср. приём") == (1.5, receipts)
    given, issues = metric(r, OLGA, "Выдано шт.")
    assert given == 4 and {s["link"] for s in issues} == {f"booking/{issued}"}
    assert metric(r, OLGA, "Ср. выдача") == (2, issues)
    assert metric(r, MARK, "Приёмы")[0] == 1
    assert metric(r, "Команда", "Приёмы")[0] == 3
    assert metric(r, "Команда", "Ср. приём")[0] == 1.33
    assert metric(r, "Команда", "Ср. выдача")[0] == 2
    assert {s["actor"] for s in metric(r, "Команда", "Выдано шт.")[1]} == {MARK, OLGA}
    assert metric(r, "Команда", "Рабочих дней")[0] == 2
    filtered = report(db, PERIOD[:-1] + "Видеоотдел".encode().hex())
    assert metric(filtered, OLGA, "Приёмы") == (take, receipts)
    assert metric(filtered, OLGA, "Выдачи") == (0, [])
    assert filtered["tables"][1]["rows"] == []
    assert all(s["link"] == f"booking/{n}" for s in filtered["records"])


def test_one_exchange_does_not_duplicate_daily_award(db):
    n = db.booking(status="issued", issue_at=db.now)
    action(db, n, 2, "exchange", old=4, added=[7])
    assert metric(report(db), OLGA, "Приёмы")[0] == 1
    leaders = db.store.run(reports_scores.leaders, db.now)
    assert len(leaders) == 1 and leaders[0]["count"] == 1


def test_separate_corrections_expiration_team_cancellation_and_authors(db):
    for status, actor in (("cancelled", "member"), ("cancelled", "admin"), ("expired", "admin")):
        n = db.booking(status="pending")
        db.change(n, actor="senior", status="correction")
        db.change(
            n, actor=actor, status=status, closed_at=db.now, detail={"reason": "Команда недоступна"}
        )
    marked = db.booking(status="approved")
    db.request(
        "senior",
        f"/rental/booking/{marked}",
        {
            "action": "cancel_staff",
            "version": 1,
            "reason": "Некому открыть",
            "teamUnavailable": True,
        },
    )
    r = report(db)
    assert not r["tables"][1]["rows"] and not r["tables"][2]["rows"]
    assert {k: n for k, n, _ in r["tables"][3]["rows"]} == {
        "Отменено автором": 1,
        "Другие отмены команды": 1,
        "Команда недоступна": 1,
        "На доработку": 3,
        "Истёк срок доработки": 1,
    }
    assert metric(r, "На доработку", "Доля, %", 3)[0] == 42.9
    assert metric(r, "Команда недоступна", "Количество", 3)[1][0]["link"] == f"booking/{marked}"


def test_hidden_complaints_private_notes_and_identity_never_enter_sources(db):
    for who in ("member", "admin"):
        db.request(who, "stats/staff/" + PERIOD, status=403)
        db.request(who, "excel/staff/" + PERIOD, status=403)

    def thread(subject):
        return db.sql(
            """INSERT INTO talk_threads(owner,topic,title,anonymous,subject,origin,created,waiting)
            VALUES(?,'complaint','Скрытый текст',1,?,'app',?,?) RETURNING id""",
            db.ids["member"],
            db.ids[subject],
            db.now,
            db.now,
        )[0][0]

    hidden = thread("senior")
    allowed = thread("admin")
    only_private = thread("tech")
    for idx, (target, author, private, later) in enumerate(
        (
            (hidden, "second", 0, 0),
            (only_private, "second", 1, 0),
            (allowed, "member", 0, 0),
            (allowed, "second", 0, 0),
            (allowed, "second", 0, DAY),
            (allowed, "second", 0, DAY + 1),
        ),
        1,
    ):
        db.sql(
            """INSERT INTO talk_messages(public_id,thread,sender,name,role,at,body,private,source)
            VALUES(?,?,?,'Скрытое имя','admin',?,'Скрытый ответ',?,'app')""",
            idx,
            target,
            db.ids[author],
            db.now + later,
            private,
        )
    r = report(db)
    assert "Скрыт" not in packed(r)
    count, answers = metric(r, "Максим Яров", "Обращения")
    assert count == len(answers) == 1
    assert {s["link"] for s in r["records"]} == {f"talk/{allowed}"}
    assert metric(r, "Максим Яров", "Рабочих дней")[0] == 2
    assert not report(db, PERIOD.replace("all", "626"))["records"]
    assert f"talk/{hidden}" in packed(report(db, who="second"))
    db.sql("UPDATE grants SET staff='admin' WHERE user_id=?", db.ids["senior"])
    db.request("senior", "stats/staff/" + PERIOD, status=403)


def test_room_opening_follows_booking_day_without_made_up_time_and_points_have_sources(db):
    room = db.booking("626", opener="tech", receiver="admin")
    db.now = START + DAY + 120
    db.change(
        room,
        status="closed",
        closed_at=db.now,
        data={"actualOpener": db.ids["admin"], "actualReceiver": db.ids["tech"], "receivedAt": db.now},
    )
    first = report(db, f"{DATE}/{DATE}/all/-/-")
    assert metric(first, OLGA, "Открытия 626")[0] == 1
    opening = metric(first, OLGA, "Открытия 626")[1][0]
    assert opening["at"] is None and opening["day"] == DATE
    assert metric(first, MARK, "Приёмы 626")[0] == 0
    assert metric(first, "Команда", "Баллы")[0] == 0
    r = report(db)
    assert metric(r, MARK, "Приёмы 626")[0] == 1
    total, points = metric(r, "Команда", "Баллы")
    assert total == 0.05 and [s["points"] for s in points] == [0.025, 0.025]
    assert all(s["score"] and s["link"] == "scores" for s in points)
    assert metric(r, OLGA, "Баллы")[0] == 0.025


def test_problem_resolution_only_credits_last_decision_in_same_second(db):
    n = db.booking("628")
    k = db.sql(
        """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description,status,resolved)
            VALUES(?,1,?,?,'studio','Осмотр','clear',?) RETURNING id""",
        n,
        db.now,
        db.ids["admin"],
        db.now,
    )[0][0]
    for actor, verdict in (("second", "inspect"), ("senior", "clear")):
        db.sql(
            "INSERT INTO work_decisions(case_id,actor,at,verdict,reason) VALUES(?,?,?,?,?)",
            k,
            db.ids[actor],
            db.now,
            verdict,
            "Проверено",
        )
    r = report(db)
    assert metric(r, "Максим Яров", "Решённые проблемы") == (0, [])
    count, records = metric(r, "Ирина Ветрова", "Решённые проблемы")
    assert count == 1 and records[0]["link"] == f"work/{n}"
    assert str(k) in records[0]["label"]


def test_empty_receipt_is_not_an_operation_or_an_award(db):
    n = db.booking(status="issued", issue_at=db.now)
    db.hold(n, 1, "tech")
    action(db, n, 2, "issue", "tech", added=[1])
    action(db, n, 3, "receive", "admin", accepted=[], issues=[{"kind": "missing"}])
    db.sql("UPDATE holdings SET received=?,receiver=? WHERE booking_id=?", db.now, db.ids["second"], n)
    action(db, n, 4, "receive", "second", accepted=[1])
    db.change(n, status="closed", closed_at=db.now)
    leaders = db.store.run(reports_scores.leaders, db.now)
    assert {r["uid"] for r in leaders} == {db.ids["tech"], db.ids["second"]}
    r = report(db)
    assert metric(r, OLGA, "Приёмы") == (0, [])
    assert metric(r, OLGA, "Баллы") == (0, [])
    assert metric(r, "Команда", "Баллы")[0] == 0.02


def test_reapproval_from_previous_period_and_refusal_of_same_booking(db):
    n = db.booking(status="pending")
    db.change(n, actor="admin", status="approved", detail={"approved": True})
    db.now = START + DAY + 1
    db.change(n, actor="member", status="pending")
    db.change(n, actor="admin", status="approved", detail={"approved": True})
    db.change(n, actor="admin", status="declined", closed_at=db.now, detail={"reason": "Занято"})
    r = report(db, "2027-01-19/2027-01-19/all/-/-")
    assert metric(r, OLGA, "Первичные согласования")[0] == 0
    assert metric(r, OLGA, "Повторные согласования")[0] == 1
    assert r["tables"][1]["rows"] == [[OLGA, 1, 1, 100.0]]
    assert metric(r, OLGA, "Рассмотрено", 1)[1][0]["action"] == "Отказ"


def test_holder_confirmation_does_not_make_an_applicant_an_employee(db):
    n = db.booking(status="issued")
    case = db.sql(
        """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description,status,resolved)
            VALUES(?,1,?,?,'mismatch','Проверка','handover',?) RETURNING id""",
        n,
        db.now,
        db.ids["admin"],
        db.now,
    )[0][0]
    db.sql(
        """INSERT INTO work_decisions(case_id,actor,at,verdict,reason)
            VALUES(?,?,?,'handover','Заявитель подтвердил свой номер')""",
        case,
        db.ids["member"],
        db.now,
    )
    r = report(db)
    assert r["metrics"][0][1] == 0
    assert metric(r, "Команда", "Решённые проблемы") == (0, [])
    assert not r["records"]
