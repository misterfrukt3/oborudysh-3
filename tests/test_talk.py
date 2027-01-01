"""Real service transactions on disposable fixtures. No HTTP, bot API or outside files."""

from datetime import datetime
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest

from app import auth, service, talk
from app.common import ROOT, Problem, packed
from app.store import Store
from app.talk_delivery import MSK


class Local:
    now = 1_820_000_000

    def __init__(self, path):
        self.store = Store(path, demo=True, clock=lambda: self.now)
        self.sessions = {}
        self.ids = {}
        for name in ("member", "manual", "admin", "tech", "senior", "second", "anna", "new"):
            self.sign(name)

    def sign(self, name):
        secret = uuid4().hex
        data = auth.issue_fixture(secret, {"actor": name}, self.now)
        s, _ = self.store.run(auth.login, {"initData": data["initData"], "transport": "memory"}, secret)
        self.sessions[name] = s
        self.ids[name] = s["account"]

    def call(self, name, path="", body=None, *, status=None, key=None, method=None):
        s = self.sessions[name]
        operation = (
            s["token"],
            "memory",
            s["csrf"],
            method or ("GET" if body is None else "POST"),
            "talk" + ("/" + str(path) if path else ""),
            body or {},
            key or uuid4().hex,
        )
        if status:
            with pytest.raises(Problem) as e:
                self.store.run(service.execute, *operation)
            assert e.value.status == status, (e.value.code, e.value.message)
            return
        return self.store.run(service.execute, *operation)

    def query(self, sql, *params):
        return self.store.run(lambda c: [tuple(x) for x in c.all(sql, *params)])

    def tick(self):
        self.store.run(talk.tick)

    def booking(self, who="member", kind="equipment", start=None, **extra):
        start = start or self.now + 600
        data = {
            "user_id": self.ids[who],
            "kind": kind,
            "starts": start,
            "ends": start + 3600,
            "title": "Концерт",
            "org": "Media BMSTU",
            "created": self.now,
            "updated": self.now,
            **extra,
        }
        sql = f"INSERT INTO bookings({','.join(data)}) VALUES({','.join('?' * len(data))})"
        return self.store.run(lambda c: c.sql(sql, *data.values()).lastrowid)

    def ask(self, who="member", **fields):
        return self.call(
            who, "ask", {"topic": "other", "text": "Нужна помощь", "confirm": True, **fields}
        )["number"]

    def action(self, who, n, action, **fields):
        version = self.call(who, n)["version"]
        return self.call(who, n, {"version": version, "action": action, **fields})


@pytest.fixture
def local():
    with TemporaryDirectory(dir=ROOT / "tmp", prefix="talk-") as target:
        from pathlib import Path

        db = Local(Path(target) / "test.sqlite")
        try:
            yield db
        finally:
            db.store.close()


def test_t10_confidential_anonymous_everywhere(local):
    a = local
    complaint = {"topic": "complaint", "text": "Закрытый вопрос", "confirm": True, "anonymous": True}
    bases = a.call("member", "ask")
    assert set(x["id"] for x in bases["targets"]) == {a.ids["admin"], a.ids["tech"]}
    for subject in (None, True, a.ids["senior"], a.ids["second"], a.ids["manual"]):
        a.call("member", "ask", {**complaint, "subject": subject}, status=422)
    body = {**complaint, "subject": a.ids["admin"]}
    for extra in ({"related": a.booking()}, {"photos": [1]}, {"recipients": [a.ids["admin"]]}):
        a.call("member", "ask", {**body, **extra}, status=422)
    key = uuid4().hex
    n = a.call("member", "ask", body, key=key)["number"]
    assert a.call("member", "ask", body, key=key)["number"] == n
    a.tick()
    for who in ("manual", "admin", "tech", "new"):
        assert not a.call(who)["items"]
        assert not a.call(who, "bot")["items"]
        assert not a.call(who, "counters")["waiting"]
        a.call(who, n, status=404)
        a.call(who, n, {"action": "send", "version": 1, "text": "Проверка"}, status=404)
    for who in ("senior", "second"):
        assert a.call(who, n)["anonymous"]
        assert not a.call(who, n)["author"]
        for path in (n, "", "bot", "counters", "find/" + "закрытый".encode().hex()):
            details = packed(a.call(who, path))
            assert all(x not in details for x in ("Ясная", "София", "demo_sonya", "83000000010"))
        for q in ("Ясная", "demo_sonya"):
            assert not a.call(who, "find/" + q.encode().hex())["items"]
    for who in ("senior", "member"):
        a.call(who, n, {"action": "send", "version": 1, "photos": [1]}, status=422)
    a.call("senior", n, {"action": "transfer", "to": a.ids["tech"], "version": 1}, status=422)
    a.action("senior", n, "category", topic="other")
    a.action("senior", n, "transfer", to=a.ids["second"])
    a.action("second", n, "send", text="Мы разобрались")
    a.tick()
    assert any("Мы разобрались" in i["title"] for i in a.call("member", "bot")["items"])
    a.query("UPDATE grants SET staff='senior' WHERE user_id=?", a.ids["admin"])
    a.call("admin", n, status=404)
    assert a.call("admin", "counters")["unread"] == 0
    assert a.call("admin", "stats")["comments"] == []
    assert a.query("SELECT COUNT(*) FROM outbox") == [(0,)]


def test_before_registration_bot_reopen_and_maintenance(local):
    a = local
    assert a.call("new", "bot", {"action": "open", "text": "привет"})["status"] == "choose"
    assert not a.call("senior")["items"]
    a.query("INSERT INTO maintenance VALUES(1,'Пауза',NULL)")
    ask = {"action": "ask", "data": {"text": "Нет входа", "topic": "registration", "anonymous": True}}
    a.call("new", "bot", ask, status=422)
    ask["data"]["confirm"] = True
    n = a.call("new", "bot", ask)["number"]
    a.tick()
    assert f"№{n}" in a.call("new", "bot")["items"][0]["title"]
    assert a.call("new", n)["source"] == "bot"
    a.call("senior", n, status=404)
    a.query("DELETE FROM maintenance")
    a.query(
        "INSERT INTO restrictions(user_id,scope,reason,created,actor) VALUES(?,'account','Проверка',?,?)",
        a.ids["new"],
        a.now,
        a.ids["senior"],
    )
    a.action("admin", n, "send", text="Открой помощь")
    a.call("new", n, {"action": "close", "version": 2}, status=403)
    a.action("admin", n, "close")
    a.action("new", n, "rate", solved=False, comment="Пока не получилось")
    assert a.call("new", n)["closed"]
    assert a.call("senior", "stats")["no"] == 1
    a.call("admin", "stats", status=403)
    req = {"action": "reply", "confirm": True, "number": n, "text": "Не могу", "version": 3}
    a.call("new", "bot", {**req, "photos": [2]}, status=422)
    a.call("new", "bot", req)
    assert a.call("new", n)["status"] == "sent"
    assert a.call("admin", n)["messages"][-1]["source"] == "bot"
    assert len(a.call("admin")["items"]) == 1


def test_notes_unread_search_work_and_skip(local):
    a = local
    n = a.ask()
    first = a.call("admin", n)
    mid = first["messages"][0]["id"]
    a.call("admin", n, {"action": "read", "ids": [mid]})
    assert a.call("admin", n)["unread"] == 0
    assert a.call("tech", n)["unread"] == 1
    a.now += 125
    a.action("admin", n, "work")
    before = a.call("member", n)
    a.action("admin", n, "note", text="Внутренняя запись", photos=[2])
    assert a.call("member", n) == before
    assert "Внутренняя" not in packed(a.call("member"))
    assert not a.call("member", "find/" + "запись".encode().hex())["items"]
    assert a.call("tech", "find/" + "запись".encode().hex())["items"]
    note = a.call("tech", n)["messages"][-1]
    a.call("member", f"{n}/at/{note['id']}", status=404)
    assert a.call("tech", f"{n}/at/{note['id']}")["messages"][0]["id"] == note["id"]
    a.call("member", "photo/" + str(note["photos"][0]["id"]), status=404)
    req = {"action": "send", "reply": note["id"], "version": 2, "text": "Цитата"}
    for person in ("member", "admin"):
        a.call(person, n, req, status=404)
    a.call("member", n, {"action": "read", "ids": [note["id"]]}, status=404)
    assert a.call("admin", n)["minutes"] == 2
    assert a.call("admin", "counters")["waiting"] == 1
    a.action("admin", n, "skip")
    assert not a.call("admin", "counters")["waiting"]
    a.action("member", n, "send", text="Ещё вопрос")
    assert a.call("tech", "counters")["waiting"] == 1
    a.action("admin", n, "send", text="Ответ", reply=mid)
    a.tick()
    assert "Внутренняя" not in packed(a.call("member", "bot"))
    assert a.call("member", n)["messages"][-1]["reply"]["id"] == mid
    assert a.call("member", "counters")["personal"] == 1
    assert a.call("tech", n)["unread"] == 4


def test_chat_appointment_changes_transfer_and_closed(local):
    a = local
    tech = a.ids["tech"]
    admin = a.ids["admin"]
    n = a.booking()
    path = f"chat/{n}"
    assert not a.call("admin")["items"]
    assert a.call("member", path)["handler"] is None
    a.call("manual", path, status=404)
    a.action("member", path, "send", text="Где кабель?", photos=[1, 2])
    a.tick()
    snap = a.call("admin", path)
    mid = snap["messages"][0]["id"]
    photo = "photo/" + str(snap["messages"][0]["photos"][0]["id"])
    assert a.call("admin", photo)["sample"] == 1
    a.call("manual", photo, status=404)
    a.action("admin", path, "send", text="В кофре", reply=mid)
    assert a.call("member", path)["handler"]["id"] == admin
    a.query("UPDATE bookings SET curator=?,receiver=? WHERE id=?", tech, tech, n)
    assert a.call("admin", path)["handler"]["id"] == admin
    a.action("admin", path, "transfer", to=a.ids["second"])
    assert a.query("SELECT curator,receiver FROM bookings WHERE id=?", n) == [(tech, tech)]
    a.query("UPDATE grants SET staff='none' WHERE user_id=?", a.ids["second"])
    assert not a.call("member", path)["handler"]
    a.call("second", path, status=404)
    a.call("second", photo, status=404)
    a.query("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", a.now, n)
    a.call("member", path, {"action": "send", "text": "нет", "version": 3}, status=409)
    assert a.call("member", path)["closed"]
    assert a.call("member", photo)
    a.now += 200 * 86400
    a.tick()
    a.sign("member")
    a.call("member", photo, status=404)
    assert a.call("member", path)["messages"][0]["text"] == "Где кабель?"


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
def test_split_tasks_and_linked_chats(local, kind):
    a = local
    admin, tech = a.ids["admin"], a.ids["tech"]
    other = a.booking()
    n = a.booking(kind=kind, curator=admin, opener=admin, receiver=tech, linked=other)
    path = f"chat/{n}"
    assert a.call("member", path)["handler"]["id"] == admin
    a.action("member", path, "send", text="Уточнение")
    a.query("UPDATE bookings SET issue_at=?,status='issued' WHERE id=?", a.now, n)
    view = a.call("member", path)
    assert view["handler"]["id"] == tech and view["about"]["linked"] == other
    assert not a.call("member", f"chat/{other}")["messages"]
    a.action("member", f"chat/{other}", "send", text="Второй вопрос")
    mid = a.call("member", f"chat/{other}")["messages"][0]["id"]
    a.call("admin", path, {"action": "send", "reply": mid, "version": 1, "text": "нет"}, status=404)


def test_partial_deliveries_internal_photos_and_no_fallback(local):
    a = local
    a.query("INSERT INTO talk_faults VALUES('photo',3)")
    a.query("INSERT INTO talk_faults VALUES('bot',?)", a.ids["senior"])
    n = a.ask(photos=[1, 2, 3, 4, 5], topic="complaint", subject=a.ids["admin"])
    a.tick()
    assert a.call("senior", n)["unread"] == 1
    assert len(a.call("second", "bot")["items"]) == 1
    assert not a.call("senior", "bot")["items"]
    assert not a.call("tech", "bot")["items"]
    photos = a.call("member", n)["messages"][0]["photos"]
    assert [x["status"] for x in photos] == ["sent", "sent", "retry", "sent", "sent"]
    a.call("tech", "photo/" + str(photos[0]["id"]), status=404)
    a.call("senior", "photo/" + str(photos[2]["id"]), status=404)
    a.query("DELETE FROM talk_faults")
    a.now += 16
    a.tick()
    a.tick()
    assert a.query("SELECT attempts FROM talk_photos ORDER BY slot") == [(1,), (1,), (2,), (1,), (1,)]
    for person in ("senior", "second"):
        assert len(a.call(person, "bot")["items"]) == 1
    a.query("UPDATE grants SET staff='admin' WHERE user_id=?", a.ids["senior"])
    a.call("senior", n, status=404)
    assert not a.call("senior", "bot")["items"]


def test_broadcast_same_booking_preview_exclusions_and_retry(local):
    a = local
    friday = int(datetime(2027, 9, 10, tzinfo=MSK).timestamp())
    for _ in range(2):
        a.booking("member", "628", friday)
    a.booking("second", "626", friday)
    a.booking("second", "628", friday + 86400)
    a.booking("tech", "628", friday)
    request = {
        "text": "Изменение графика",
        "photos": [2],
        "mode": "groups",
        "filters": {"org": ["Media BMSTU"], "has": "active", "kind": ["628"], "dates": ["2027-09-10"]},
    }
    a.call("admin", "broadcasts", request, status=403)
    a.call("senior", "broadcasts", {**request, "filters": {}}, status=422)
    a.call("senior", "broadcasts", {**request, "mode": "all"}, status=422)
    n = a.call("senior", "broadcasts", {**request, "excluded": [a.ids["tech"]]})["number"]
    path = f"broadcasts/{n}"
    view = a.call("senior", path)
    assert {v["id"] for v in view["audience"]} == {a.ids["member"], a.ids["tech"]}
    assert view["count"] == 1 and not view["delivered"]
    a.call("second", path, status=404)
    a.call("senior", path, {"action": "send", "version": 1}, status=422)
    a.query("INSERT INTO talk_faults VALUES('broadcast',?)", a.ids["member"])
    req = {"action": "send", "confirm": True, "version": 1}
    a.call("senior", path, req)
    assert a.call("senior", path)["failed"] == 1
    a.query("DELETE FROM talk_faults")
    a.call("senior", path, {**req, "action": "retry", "version": 2})
    assert a.call("senior", path)["delivered"] == 1
    assert len(a.call("member", "bot")["items"]) == 1
    assert not a.call("tech", "bot")["items"]
    a.call("senior", path, {**req, "action": "retry", "version": 3}, status=409)
    assert a.query("SELECT count(*) FROM outbox") == [(0,)]


def test_empty_preview_and_stale_audience(local):
    a = local
    req = {"text": "Тест", "mode": "groups", "filters": {"kind": ["626"]}}
    n = a.call("senior", "broadcasts", req)["number"]
    send = {"action": "send", "version": 1, "confirm": True}
    a.call("senior", f"broadcasts/{n}", send, status=422)
    a.booking(kind="626")
    a.call("senior", f"broadcasts/{n}", send, status=409)
    n = a.call("senior", "broadcasts", {"text": "Тест", "mode": "all"})["number"]
    a.query("UPDATE users SET archived=? WHERE id=?", a.now, a.ids["manual"])
    a.call("senior", f"broadcasts/{n}", send, status=409)


def test_limits_pagination_and_oldest_unread(local):
    a = local
    a.call("member", "ask", {"confirm": True, "topic": "app", "text": "ё" * 1601}, status=422)
    a.call("member", "ask", {"confirm": True, "topic": "app", "photos": [1] * 6}, status=422)
    n = a.ask(text="ё" * 1600)
    for i in range(35):
        a.call("member", n, {"action": "send", "text": f"Сообщение {i}", "version": i + 1})
    view = a.call("admin", n)
    assert len(view["messages"]) == 30 and view["earlier"]
    first = a.call("admin", str(n) + "/unread")
    assert first["later"] and first["messages"][0]["text"] == "ё" * 1600
    before = a.call("admin", f"{n}/before/{view['messages'][0]['id']}")
    assert len(before["messages"]) == 6
    anchor = before["messages"][2]["id"]
    jumped = a.call("admin", f"{n}/at/{anchor}")
    assert jumped["earlier"] and jumped["later"] and len(jumped["messages"]) == 30
    assert jumped["messages"][0]["id"] == anchor
    assert jumped["unread"] == 36
    other = a.ask(text="Другая переписка")
    a.call("admin", f"{other}/at/{anchor}", status=404)
    a.call("manual", f"{n}/at/{anchor}", status=404)
    a.call("admin", n, {"action": "read", "ids": [m["id"] for m in view["messages"]]})
    assert a.call("admin", n)["unread"] == 6


def test_settings_templates_and_confidential_recipient_downgrade(local):
    a = local
    cfg = a.call("senior", "settings")
    cfg.pop("team")
    entry = next(x for x in cfg["categories"] if x["key"] == "complaint")
    entry["recipients"] = [a.ids["tech"]]
    a.call("senior", "settings", cfg, method="PUT", status=422)
    entry["recipients"] = [a.ids["second"]]
    cfg["templates"] = ["Приходи в 626"]
    a.call("admin", "settings", cfg, method="PUT", status=403)
    a.call("senior", "settings", cfg, method="PUT")
    a.call("senior", "settings", cfg, method="PUT", status=409)
    n = a.ask(topic="complaint", subject=a.ids["admin"])
    assert a.call("senior", n)["templates"] == cfg["templates"]
    a.query("UPDATE grants SET staff='admin' WHERE user_id=?", a.ids["second"])
    a.tick()
    assert a.query("SELECT recipient,delivered FROM talk_delivery WHERE audience='staff'") == [
        (a.ids["second"], None)
    ]
    assert not a.call("senior", "bot")["items"]
    assert not a.call("second", "bot")["items"]
    a.call("second", n, status=404)
    a.action("senior", n, "send", text="Приходи в 628")
    assert a.call("senior", n)["templates"] == ["Приходи в 626"]
    assert a.call("member", n)["messages"][-1]["text"] == "Приходи в 628"


def test_anonymous_staff_author_uses_personal_view_and_never_gets_private_notes(local):
    a = local
    n = a.ask(who="admin", anonymous=True)
    view = a.call("tech", n)
    assert not view["author"] and view["messages"][0]["name"] == "Анонимно"
    assert {u["id"] for u in view["team"]} == {a.ids[k] for k in ("admin", "tech", "senior", "second")}
    a.action("tech", n, "transfer", to=a.ids["admin"])
    assert a.call("tech", n)["handler"] is None
    a.action("tech", n, "note", text="Закрытая заметка")
    assert "Закрытая" not in packed(a.call("admin", n))
    assert not a.call("admin", "find/" + "Закрытая".encode().hex())["items"]
    assert not a.call("admin", "counters")["staffUnread"]
    a.call("admin", n, {"action": "close", "version": 2}, status=403)


def test_archive_deadline_before_background_cleanup_and_no_cross_booking_photo(local):
    a = local
    n = a.ask(photos=[1])
    a.tick()
    path = "photo/" + str(a.call("member", n)["messages"][0]["photos"][0]["id"])
    a.action("admin", n, "close")
    a.now += 220 * 86400
    a.sign("member")
    a.action("member", n, "continue", text="Ещё вопрос")
    a.call("member", path, status=404)
    assert a.call("member", n)["messages"][0]["photos"][0]["status"] == "expired"
    b = a.booking(who="manual")
    a.call("member", "ask", {"confirm": True, "topic": "app", "text": "Тест", "related": b}, status=404)


def test_broadcast_active_match_is_intersection_and_unique(local):
    a = local
    for _ in range(2):
        a.booking("member", items='{"1":1}')
    a.booking("tech", items='{"1":1}', status="cancelled", closed_at=a.now)
    a.booking("tech", items='{"2":1}')
    data = {
        "mode": "groups",
        "text": "Сообщение",
        "filters": {"org": ["СО", "Media BMSTU"], "has": "active", "model": [1]},
    }
    n = a.call("senior", "broadcasts", data)["number"]
    view = a.call("senior", f"broadcasts/{n}")
    assert [u["id"] for u in view["audience"]] == [a.ids["member"]]
    key = uuid4().hex
    req = {"action": "send", "confirm": True, "version": 1}
    for _ in range(2):
        a.call("senior", f"broadcasts/{n}", req, key=key)
    assert a.query("SELECT recipient,attempts FROM talk_recipients") == [(a.ids["member"], 1)]
    assert a.query("SELECT count(*) FROM outbox") == [(0,)]


def test_message_double_submit_and_hidden_after_revocation(local):
    a = local
    path = f"chat/{a.booking()}"
    msg = {"action": "send", "version": 0, "text": "Для теста"}
    key = uuid4().hex
    a.call("member", path, {**msg, "text": "я" * 1001}, status=422)
    a.call("member", path, msg, key=key)
    a.call("member", path, msg, key=key)
    assert len(a.call("admin", path)["messages"]) == 1
    a.call("admin", path, {**msg, "version": 1})
    a.call("tech", path, {**msg, "version": 1}, status=409)
    a.query("UPDATE grants SET staff='none' WHERE user_id=?", a.ids["admin"])
    a.call("admin", path, status=404)
    assert not a.call("admin")["items"]


def test_dashboard_only_visits_open_bookings_even_with_one_thousand_archived(local):
    a = local
    n = a.booking()
    a.action("member", f"chat/{n}", "send", text="Актуальный вопрос")

    def archive(c):
        c.sql(
            """WITH RECURSIVE seq(v) AS (SELECT 1 UNION ALL SELECT v+1 FROM seq WHERE v<1000)
          INSERT INTO bookings(user_id,kind,starts,ends,title,org,status,created,updated,closed_at)
           SELECT ?,'equipment',?,?, 'Архив', 'ССК','closed',?,?,? FROM seq""",
            a.ids["member"],
            c.now - 7200,
            c.now - 3600,
            c.now - 9000,
            c.now,
            c.now,
        )
        c.sql(
            """INSERT INTO talk_threads(owner,booking_id,topic,title,anonymous,origin,created,waiting)
            SELECT user_id,id,'equipment','Архив',0,'app',?,? FROM bookings WHERE closed_at IS NOT NULL""",
            c.now,
            c.now,
        )
        c.signed_in(a.ids["admin"])
        calls = []
        c.db.set_trace_callback(calls.append)
        try:
            result = talk.counters(c)
        finally:
            c.db.set_trace_callback(None)
        return result, len(calls)

    result, num = a.store.run(archive)
    assert result["bookings"] == {str(n): 1}
    assert result["waiting"] == result["staffUnread"] == 1
    assert num < 12
