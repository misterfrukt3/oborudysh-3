"""12.15, 13.01, 13.10. Один видимый номер и три независимых маршрута."""

import base64
import io
import json
from xml.etree import ElementTree
from zipfile import ZipFile

from test_reports import PERIOD, at
from test_reports import db as db

from app import talk

LABELS = ("Техника №184", "Студия 626 №184", "Студия 628 №184")
TAGS = ("#Оборудование_184", "#Студия626_184", "#Студия628_184")


def same_number(db):
    ids = (
        db.booking(curator="admin", ref_no=184),
        db.booking("626", opener="admin", receiver="admin", ref_no=184),
        db.booking("628", opener="admin", receiver="admin", ref_no=184),
    )
    assert len(set(ids)) == 3 and 184 not in ids
    return dict(zip(ids, LABELS, strict=True))


def xlsx_text(response):
    with ZipFile(io.BytesIO(base64.b64decode(response["file"]))) as book:
        return [
            node.text
            for name in book.namelist()
            if name.startswith("xl/worksheets/")
            for node in ElementTree.fromstring(book.read(name)).iterfind(".//{*}t")
        ]


def test_summary_and_history_keep_separate_targets_across_room_move(db):
    expected = same_number(db)
    for n in expected:
        db.change(n, event="Заявка согласована", approved_at=db.now, detail={"approved": True})
    for path in ("summary/today", "personal/morning"):
        entries = [r for r in db.request("admin", path)["items"] if r.get("number")]
        assert {r["number"] for r in entries} == set(expected)
        for row in entries:
            assert row["displayNo"] == 184 and expected[row["number"]] in row["text"]
            assert row["route"] == "booking/" + str(row["number"])
    db.tick(at(8))
    channel = db.request("admin", "channel")
    for n, tag in zip(expected, TAGS, strict=True):
        card = db.request("admin", f"card/{n}")
        assert card["number"] == n and card["displayNo"] == 184
        assert card["body"]["title"] == expected[n] and tag in card["body"]["tags"]
        assert card["body"]["chat"] == f"chat/{n}"
        event = next(h for h in channel["history"] if h["number"] == n)
        assert event["label"] == expected[n] and tag in event["tags"]
    moved = list(expected)[1]
    db.change(moved, event="До переноса", ends=at(18))
    db.change(moved, kind="628", event="Перенос")
    db.tick()
    assert db.request("admin", f"card/{moved}")["body"]["title"] == "Студия 628 №185"
    events = {h["event"]: h for h in db.request("admin", "channel")["history"] if h["number"] == moved}
    assert "#Студия626_184" in events["До переноса"]["tags"]
    assert "#Студия628_185" in events["Перенос"]["tags"]
    assert db.request("member", f"arrival/{moved}")["label"] == "Студия 628 №185"


def test_final_records_points_stats_and_retry(db):
    expected = same_number(db)
    gear, room, other = expected
    db.hold(gear)
    for n in expected:
        db.change(n, status="closed", closed_at=db.now, data={"actualOpener": db.ids["admin"]})
    db.fault("final", error="lost")
    db.tick()
    status = db.request("senior", "scorestatus")["exchange"]
    error = next(x for x in status if x["kind"] == "final")["errors"][0]
    assert error["displayNo"] == 184 and error["bookingLabel"] == expected[int(error["id"])]

    def archived():
        return {
            key: (sheet, json.loads(body), written)
            for key, sheet, body, written in db.sql(
                "SELECT key,sheet,content,written FROM report_sheet WHERE sheet!='Баллы'"
            )
        }

    before = archived()
    assert len(before) == 3
    for kind, n in zip(("equipment", "626", "628"), expected, strict=True):
        sheet, body, _ = before[f"v3:{kind}:{n}"]
        assert sheet == ("Заявки" if kind == "equipment" else kind)
        assert body["source"] == "Оборудыш 3.0" and body["kind"] == kind
        assert body["number"] == body["displayNo"] == 184 and body["id"] == n
    db.now += 60
    assert db.request("senior", "scoresync", {})["sent"] == 1
    assert db.request("senior", "scoresync", {})["sent"] == 0 and archived() == before
    db.change(room, data={"reason": "Исправление"})
    db.tick()
    after = archived()
    assert set(after) == set(before)
    assert [key for key in after if after[key] != before[key]] == [f"v3:626:{room}"]
    report = db.request("senior", "stats/overview/" + PERIOD)
    assert db.request("senior", "stats/overview/" + PERIOD) == report
    assert report["months"][0]["values"][1] == 3
    rows = next(t for t in report["tables"] if t["title"] == "Исходные заявки")
    assert rows["linkLabels"] == {f"booking/{n}": v for n, v in expected.items()}
    for path in ("excel/overview/" + PERIOD, "scores/export"):
        assert set(LABELS) <= set(xlsx_text(db.request("senior", path)))
    journal = db.request("senior", "scores")["rows"]
    assert {r["booking"]: r["bookingLabel"] for r in journal} == expected
    export = "scores/export/" + LABELS[2].encode().hex() + "/-/-/-/-"
    assert set(LABELS).intersection(xlsx_text(db.request("senior", export))) == {expected[other]}


def test_thread_search_archive_linked_dialogs_and_restricted_broadcast(db):
    expected = same_number(db)
    gear, room, other = expected
    db.sql("UPDATE bookings SET linked=? WHERE id=?", room, gear)
    options = db.request("member", "/talk/ask")["bookings"]
    assert all(v["displayNo"] == 184 for v in options)
    for n in expected:
        path = f"/talk/chat/{n}"
        db.request("member", path, {"action": "send", "version": 0, "text": "Проверка"})
        chat = db.request("admin", path)
        assert chat["booking"] == n and chat["title"] == expected[n]
        assert chat["about"]["displayNo"] == 184 and chat["about"]["number"] == n
    assert db.request("member", f"/talk/chat/{gear}")["about"]["linkedLabel"] == expected[room]
    assert {x["title"] for x in db.request("admin", "/talk/counters")["oldest"]} == set(LABELS)
    db.store.run(talk.tick)
    inbox = db.request("admin", "/talk/bot")["items"]
    assert {m["route"]: m["title"].split(" · ")[0] for m in inbox} == {
        f"chat/{n}": v for n, v in expected.items()
    }
    db.change(gear, status="cancelled", closed_at=db.now)

    def search(value):
        return db.request("admin", "/talk/find/" + value.encode().hex())["items"]

    assert {t["booking"] for t in search("№184")} == set(expected)
    assert [t["route"] for t in search(LABELS[1])] == [f"chat/{room}"]
    assert search(LABELS[0])[0]["closed"]
    assert not search("№18")
    assert [t["booking"] for t in search("626 #184")] == [room]
    assert not search("Студия 626 №" + str(room))
    find = "/talk/broadcasts/find/184"
    selected = f"/talk/broadcasts/selected/{room}-{gear}"
    for path in (find, selected):
        db.request("admin", path, status=403)
    assert {x["id"]: x["label"] for x in db.request("senior", find)["items"]} == expected
    assert {x["label"] for x in db.request("senior", selected)["items"]} == {
        expected[gear],
        expected[room],
    }
    msg = {"text": "Синтетика", "mode": "groups", "filters": {"booking": [room]}}
    batch = db.request("senior", "/talk/broadcasts", msg)["number"]
    path = f"/talk/broadcasts/{batch}"
    preview = db.request("senior", path)
    assert preview["bookingRefs"][0]["label"] == expected[room]
    db.change(room, kind="628")
    db.request("senior", path, {"action": "send", "version": 1, "confirm": True}, status=409)
    assert not db.request("senior", path)["sent"]
    assert db.request("admin", f"/talk/chat/{room}")["title"] == "Студия 628 №185"
    assert db.request("admin", f"/talk/chat/{other}")["title"] == expected[other]
