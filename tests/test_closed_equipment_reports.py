"""ТЗ 05.07, 05.11, 12.02, 13.02–13.04. Обмен, полный приём и отчёты."""

import base64
import io
import json
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from test_reports import PERIOD, TestBed, at
from test_work import image

from app import bot_queue, bot_transport, reports_channel
from app.common import iso


@pytest.fixture
def issued(tmp_path):
    db = TestBed(tmp_path / "exchange.sqlite")
    try:
        units = {
            (name, number): {"id": uid, "model": model, "number": number}
            for uid, model, number, name in db.sql(
                """SELECT u.id,u.model_id,u.number,m.name FROM units u JOIN models m ON m.id=u.model_id
                   WHERE m.name IN ('Sony α7 IV','Sony α7S III')"""
            )
        }
        old, kept, new = units["Sony α7 IV", 1], units["Sony α7 IV", 2], units["Sony α7S III", 1]
        order = db.request(
            "member",
            "/rental/bookings",
            {
                "kind": "equipment",
                "org": db.request("member", "/bootstrap")["me"]["profile"]["org"][0],
                "title": "Съёмка интервью",
                "start": iso(at(14)),
                "end": iso(at(17)),
                "items": {str(old["model"]): 2},
                "responsible": True,
            },
        )
        n = order["number"]
        path = f"/work/{n}"
        db.request(
            "senior", f"/rental/booking/{n}", {"action": "approve_take", "version": order["version"]}
        )

        def act(action, *, who="senior", **fields):
            version = db.request(who, path)["version"]
            return db.request(who, path, {"action": action, "version": version, **fields})

        def photo(purpose, color, *, who="senior", **fields):
            data = {
                "purpose": purpose,
                "image": image(color),
                "version": db.request(who, path)["version"],
            }
            return db.request(who, path + "/photos", {**data, **fields})["number"]

        db.now = at(14)
        act("issue", units=[old, kept])
        db.tick()
        yield db, n, act, photo, old, kept, new
    finally:
        db.store.close()


@pytest.fixture
def returned(issued):
    db, n, act, photo, old, kept, new = issued
    path = f"/work/{n}"
    db.now = at(15)
    pic = photo("exchange", 10, old=old["id"])
    act("exchange", old=old["id"], units=[new], photos=[pic])
    review = db.request("senior", path)["reviews"][0]
    db.tick()
    db.now = at(16)
    act("receive", units=[kept["id"], new["id"]], photos=[photo("receive", 20)])
    db.tick()
    assert not db.request("senior", path)["held"]
    return db, n, review["id"]


@pytest.fixture
def exchanged(returned):
    db, n, event = returned
    path = f"/work/{n}"
    version = db.request("senior", path)["version"]
    db.request("senior", path, {"action": "review", "version": version, "event": event, "accept": True})
    db.tick()
    assert db.sql("SELECT status,items FROM bookings WHERE id=?", n) == [("closed", "{}")]
    return db, n


def test_history_identifies_each_receipt_method_and_photo_author(issued):
    db, n, act, photo, old, kept, _ = issued
    db.now = at(15)
    act("receive", units=[old["id"]], photos=[photo("receive", 20)], note="Контакт @private_test")
    db.now = at(15, 20)
    act("permit", place="Рубка", instruction="Оставь на полке", until=iso(at(16, 30)))
    db.now = at(15, 30)
    pic = photo("submit", 30, who="member")
    act("submit", who="member", photos=[pic])
    db.now = at(16)
    act("receive", units=[kept["id"]], note="Служебное уточнение")
    assert db.sql(
        """SELECT json_extract(detail,'$.note') FROM booking_events
           WHERE booking_id=? AND event IN ('Частичный возврат','Приём') ORDER BY version""",
        n,
    ) == [("Контакт @private_test",), ("Служебное уточнение",)]

    def render(c):
        c.links = bot_queue.Links(742001, -1001, -1002)
        reports_channel.history(c)
        out = []
        for event in c.all(
            """SELECT event_key FROM channel_sim WHERE event_key LIKE 'history:%'
               AND json_extract(body,'$.event') IN ('Частичный возврат','Приём') ORDER BY created"""
        ):
            data = {"key": event["event_key"]}
            assert bot_transport.render_history(c, {"chat": c.links.work}, data) is None
            msg = bot_transport.render_history(c, {"chat": c.links.history}, data)
            assert msg["route"] == f"booking/{n}"
            out.append(msg["text"].splitlines())
        pictures = [
            bot_transport.render_history(c, {"chat": c.links.history}, {"key": key})
            for (key,) in c.all(
                "SELECT event_key FROM channel_sim WHERE event_key LIKE 'photo:%' ORDER BY created"
            )
        ]
        assert [p["text"].splitlines()[-1] for p in pictures] == [
            "Фото · Ирина Ветрова",
            "Фото · София Ясная",
        ]
        assert pictures[0]["photo"] != pictures[1]["photo"]
        return out

    personal, independent = db.store.run(render)
    number = db.sql("SELECT ref_no FROM bookings WHERE id=?", n)[0][0]
    assert personal == [
        f"#Оборудование #Оборудование_{number} #ЧастичныйВозврат",
        "Частичный возврат · 18.01.2027 в 15:00 мск",
        "Сотрудник · Ирина Ветрова",
        "Способ возврата · Личная передача",
        "Автор фото · Ирина Ветрова",
        "Принято — Sony α7 IV №1. Осталось — Sony α7 IV №2.",
    ]
    assert independent == [
        f"#Оборудование #Оборудование_{number} #Возврат",
        "Приём · 18.01.2027 в 16:00 мск",
        "Сотрудник · Ирина Ветрова",
        "Способ возврата · Самостоятельная сдача",
        "Автор фото · София Ясная",
        "Принято — Sony α7 IV №2. Осталось — нет.",
    ]


def test_full_receipt_before_exchange_review_is_not_final(returned):
    db, n, _ = returned
    assert db.sql("SELECT status,items FROM bookings WHERE id=?", n) == [("problem", "{}")]

    def render(c):
        row = c.one("SELECT * FROM bookings WHERE id=?", n)
        return [reports_channel.card(c, row, for_history=history) for history in (False, True)]

    for card in db.store.run(render):
        text = "\n".join(card["lines"])
        assert "На руках ничего не осталось. Ждём решения." in text
        assert "0 шт." not in text and "Итоговый состав" not in text
        assert "Нужно повторно согласовать" in card["warnings"]


def test_closed_cards_show_the_last_kit_not_all_movements_or_an_empty_balance(exchanged):
    db, n = exchanged

    def render(c):
        # Render both destinations in memory without activating a bot or sending messages.
        c.links = bot_queue.Links(742001, -1001, -1002)
        version = c.one("SELECT version FROM bookings WHERE id=?", n)[0]
        data = {"number": n, "version": version}
        return [
            bot_transport.render_card(c, {"chat": dest}, data)["text"]
            for dest in (c.links.work, c.links.history)
        ]

    for text in db.store.run(render):
        assert "Итоговый состав · 2 шт." in text
        assert text.count("Sony α7 IV × 1") == text.count("Sony α7S III × 1") == 1
        assert "На руках" not in text and "0 шт." not in text
    cards = db.request("senior", "channel")["cards"]
    assert len(cards) == 1
    assert any("Итоговый состав · 2 шт." in line for line in cards[0]["body"]["lines"])


def test_history_and_statistics_keep_the_exchanged_unit(exchanged):
    db, n = exchanged
    events = [
        json.loads(body)
        for (body,) in db.sql(
            "SELECT body FROM channel_sim WHERE event_key LIKE 'history:%' ORDER BY rowid"
        )
    ]
    assert [ev["event"] for ev in events].count("Обмен") == 1
    details = {ev["event"]: ev["detail"] for ev in events}
    assert "Sony α7 IV №1 → Sony α7S III №1" in details["Обмен"]["summary"]
    assert "Sony α7 IV №2, Sony α7S III №1" in details["Приём"]["summary"]
    assert details["Приём"]["remaining"] == []
    assert len(db.request("member", f"/rental/booking/{n}")["movements"]) == 3
    report = db.request("senior", "stats/gear/" + PERIOD)
    loans = {r[0]: r[1] for r in report["tables"][0]["rows"]}
    assert (loans["Sony α7 IV"], loans["Sony α7S III"]) == (2, 1)
    book = db.request("senior", "excel/gear/" + PERIOD)
    with ZipFile(io.BytesIO(base64.b64decode(book["file"]))) as xlsx:
        rows = ElementTree.fromstring(xlsx.read("xl/worksheets/sheet2.xml")).findall(".//{*}row")
        counts = {row[0].findtext(".//{*}t"): "".join(row[1].itertext()) for row in rows}
        assert (counts["Sony α7 IV"], counts["Sony α7S III"]) == ("2", "1")
