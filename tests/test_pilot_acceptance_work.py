"""Точные границы Б4, 09.13 и 19 на вымышленных заявках и независимых транзакциях."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from test_pilot_acceptance import denied, numbers
from test_pilot_acceptance import pilot as pilot

from app import reports_digest, reports_notifications, stock
from app.common import Problem, iso, packed
from tools.benchmark_pilot import DAY, NOW, STAFF, order

# Единственный чёрный пиксель RGB. Данные не покидают временную базу.
PIXEL = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1Pe"
    "AAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC"
)


def race(p, requests):
    barrier = Barrier(len(requests))

    def submit(role):
        barrier.wait(timeout=10)
        try:
            return p.request(role, *requests[role])
        except Problem as ex:
            assert ex.status == 409
            return None

    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        results = dict(zip(requests, pool.map(submit, requests), strict=True))
    winners = [role for role, result in results.items() if result is not None]
    assert len(winners) == 1
    return winners[0]


def act(p, role, path, action, **data):
    version = p.request(role, path)["version"]
    return p.request(role, path, {"action": action, "version": version, **data})


def photo(p, role, path, purpose):
    body = {"image": PIXEL, "purpose": purpose, "version": p.request(role, path)["version"]}
    return p.request(role, path + "/photos", body)["number"]


def approved(p, kind="equipment", *, quantity=1, approver="admin", tomorrow=False):
    data = {"items": {"3": quantity}} if kind == "equipment" else {}
    end = NOW + (DAY if tomorrow else 0) + 4 * 3600
    body = order(kind, start=iso(NOW + 1800), end=iso(end), **data)
    n = p.request("member", "rental/bookings", body)["number"]
    act(p, approver, f"rental/booking/{n}", "approve_take")
    return n


def pieces(p, amount):
    return p.store.run(
        lambda c: [
            dict(row)
            for row in c.all(
                "SELECT id,number,model_id AS model FROM units WHERE model_id=3 ORDER BY number LIMIT ?",
                amount,
            )
        ]
    )


def issue(p, amount=1, *, tomorrow=False):
    n = approved(p, quantity=amount, tomorrow=tomorrow)
    p.now += 1800
    selected = pieces(p, amount)
    act(p, "admin", f"work/{n}", "issue", units=selected)
    return n, [x["id"] for x in selected]


def ready(p, n):
    def ids(c):
        c.signed_in(p.uid("admin"))
        return {u["id"] for u in stock.available_units(c, n, 3)}

    return p.store.run(ids)


def test_t02_last_camera_retains_only_loser_draft(pilot):
    p = pilot
    p.store.run(lambda c: c.sql("UPDATE units SET state='repair' WHERE model_id=1 AND number=2"))
    items = {"1": 1, "2": 1}
    calls = {}
    for actor in ("member", "head"):
        p.request(actor, "rental/draft", {"version": 0, "data": {"items": items}}, method="PUT")
        calls[actor] = ("rental/bookings", order(items=items, draftVersion=1))
    won = race(p, calls)
    lost = next(r for r in calls if r != won)
    assert p.request(won, "rental/draft")["data"] is None
    assert p.request(lost, "rental/draft")["data"]["items"] == items
    assert p.store.run(lambda c: c.one("SELECT count(*) FROM bookings")[0]) == 1
    plan = p.request(
        lost, "planning", {"kind": "equipment", "start": iso(NOW + DAY), "end": iso(NOW + DAY + 7200)}
    )
    by_model = {x["id"]: x for x in plan["models"]}
    assert by_model[1]["available"] == 0 and by_model[2]["available"] == 2


def test_t04_one_new_decision_on_addition(pilot):
    p = pilot
    n = approved(p, quantity=2)
    path = f"rental/booking/{n}"
    approved_at = p.request("member", path)["approved"]
    act(p, "member", path, "edit", items={"3": 1})
    assert approved_at and p.request("member", path)["approved"] == approved_at
    assert not p.orders("admin", group="repeat")["rows"]
    act(p, "member", path, "edit", items={"3": 1, "2": 1})
    card = p.request("member", path)
    assert not card["approved"] and card["status"] == "pending"
    assert numbers(p.orders("admin", group="repeat")["rows"]) == [n]
    won = race(p, {r: (path, {"action": "approve", "version": card["version"]}) for r in STAFF})
    after = p.request("admin", path)
    assert after["approved"] and after["version"] == card["version"] + 1
    assert after["staff"]["history"][0]["actor"]
    assert p.store.run(lambda c: c.one("SELECT approved_by FROM bookings WHERE id=?", n)[0]) == p.uid(
        won
    )
    assert not p.orders("admin", group="repeat")["rows"]


def test_t05_receipt_after_lost_reply_and_new_session(pilot):
    p = pilot
    n = approved(p)
    p.now += 1800
    path = f"work/{n}"
    body = {"action": "issue", "version": 2, "units": pieces(p, 1)}
    key = uuid4().hex
    p.request("admin", path, body, key=key)  # Клиент не получил ответ.
    p.sign_in("admin")
    result = p.request("admin", "operations/" + key)
    assert result["ok"] and result["number"] == n
    assert p.request("admin", path, body, key=key) == result
    denied(p, "admin", path, {**body, "units": []}, key=key, status=409)
    denied(p, "senior", "operations/" + key)
    assert p.store.run(
        lambda c: tuple(
            c.one(
                """SELECT (SELECT count(*) FROM holdings WHERE received IS NULL),
           (SELECT count(*) FROM work_events WHERE event='issue'),
           (SELECT count(*) FROM booking_events WHERE version=3)"""
            )
        )
    ) == (1, 1, 1)


def test_t06_exactly_three_of_five_and_preparation(pilot):
    p = pilot
    n, ids = issue(p, 5)
    path = f"work/{n}"
    act(p, "admin", path, "receive", units=ids[:3], photos=[photo(p, "admin", path, "receive")])
    card = p.request("member", path)
    assert card["status"] == "issued" and {r["unit"] for r in card["held"]} == set(ids[3:])
    assert not card["issues"]
    assert set(
        p.store.run(
            lambda c: [x[0] for x in c.all("SELECT unit_id FROM holdings WHERE received IS NOT NULL")]
        )
    ) == set(ids[:3])
    p.now += 1799
    assert not ready(p, n)
    p.now += 1
    assert ready(p, n) == set(ids[:3])


def test_t07_drop_1755_accept_1820_ready_1850(pilot):
    p = pilot
    n, ids = issue(p)
    path = f"work/{n}"
    act(
        p,
        "admin",
        path,
        "permit",
        place="Полка",
        instruction="Поставить в чехле",
        until=iso(NOW + 14400),
    )
    p.now = NOW + 235 * 60
    act(p, "member", path, "submit", photos=[photo(p, "member", path, "submit")])
    assert p.request("member", path)["status"] == "returned"
    for minute in (240, 255, 260):
        p.now = NOW + minute * 60
        snapshot = p.store.run(reports_digest.snapshot)
        assert not snapshot["rows"][0]["late"] and snapshot["actions"][0]["action"] == "check"
        p.store.run(reports_notifications.tick)
        for actor in ("member", "admin"):
            inbox = packed(p.request(actor, "reports/inbox"))
            assert "Не вернули к сроку" not in inbox and "Уточни время возврата" not in inbox
        assert not (set(ids) & ready(p, n))
    # Вторая независимая бронь нужна для проверки выдачи после закрытия первой.
    other = p.request("head", "rental/bookings", order(items={"3": 1}))["number"]
    act(p, "admin", path, "receive", units=ids)
    assert p.request("member", path)["status"] == "closed"
    p.now += 1799
    assert not (set(ids) & ready(p, other))
    p.now += 1
    assert set(ids) <= ready(p, other)


@pytest.mark.parametrize("kind", ["626", "628"])
def test_t08_t22_author_photos_then_inspection(pilot, kind):
    p = pilot
    n = approved(p, kind, approver="senior")
    p.now += 1800
    path = f"work/{n}"
    act(p, "senior", path, "open")
    before = p.request("senior", path)["version"]
    denied(
        p,
        "senior",
        path + "/photos",
        {"image": PIXEL, "purpose": "submit", "version": before},
        status=403,
    )
    denied(
        p,
        "senior",
        path + "/photos",
        {"image": PIXEL, "purpose": "studio", "version": before},
        status=409,
    )
    denied(p, "senior", path, {"action": "studio", "outcome": "accept", "version": before}, status=409)
    pic = photo(p, "member", path, "submit")
    act(p, "member", path, "submit", photos=[pic])
    waiting = p.request("member", f"rental/booking/{n}")
    assert waiting["status"] == "returned" and not waiting["closed"] and waiting["next"]
    denied(p, "head", f"{path}/photos/{pic}")
    act(p, "senior", path, "studio", outcome="accept")
    assert p.request("member", path)["status"] == "closed"


def test_t09_t20_visit_contest_preserves_tomorrow_and_digests(pilot):
    p = pilot
    n = approved(p, approver="tech", tomorrow=True)
    path = f"rental/booking/{n}"
    claims = {}
    for actor in STAFF:
        p.request(actor, "tasks/desk", {"action": "presence", "version": 0, "until": "17:00"})
        desk = p.request(actor, "tasks/desk")
        assert numbers(desk["visits"]) == [n]
        v = desk["visits"][0]
        claims[actor] = (
            "tasks/desk",
            {
                "action": "claim",
                "version": desk["version"],
                "visits": [{"key": v["key"], "signature": v["signature"]}],
            },
        )
    before = p.request("tech", path)
    assert before["staff"]["opener"] == before["staff"]["receiver"] == p.uid("tech")
    winner = race(p, claims)
    after = p.request("tech", path)
    assert after["version"] == before["version"] + 1
    assert (after["start"], after["end"]) == (before["start"], before["end"])
    assert after["staff"]["opener"] == p.uid(winner)
    assert after["staff"]["receiver"] == p.uid("tech")
    for actor in (*STAFF, "tech"):
        expected = [n] if actor == winner else []
        plan = p.request(actor, "tasks/query", {"view": "digest"})
        assert numbers(plan["rows"]) == expected
        items = p.request(actor, "reports/personal/morning")["items"]
        assert [x["number"] for x in items if x.get("action") == "issue"] == expected
    tomorrow = p.request("tech", "reports/personal/evening")["items"]
    assert [x["number"] for x in tomorrow if x.get("action") == "return"] == [n]


@pytest.mark.parametrize("urgent", [True, False])
def test_0913_issued_history_and_stale_access(pilot, urgent):
    p = pilot
    n, ids = issue(p, tomorrow=True)
    person = f"people/{p.uid('admin')}"
    card = p.request("senior", person)
    jobs = card["impact"]["jobs"]
    assert [j["key"] for j in jobs] == [f"receiver:{n}"]
    plan = (
        {"urgent": True}
        if urgent
        else {"version": card["impact"]["version"], "targets": {jobs[0]["key"]: p.uid("tech")}}
    )
    data = {
        "action": "rights",
        "version": card["version"],
        "reason": "Тест передачи",
        "staff": "none",
        "mediaTech": False,
        "head": False,
        "plan": plan,
    }
    p.request("senior", person + "/actions", data)
    denied(p, "admin", f"work/{n}", {"action": "receive", "units": ids, "version": 3}, status=403)
    denied(p, "admin", f"rental/booking/{n}")
    assert p.request("senior", person)["impact"]["check"]
    assert p.store.run(
        lambda c: c.one("SELECT issuer FROM holdings WHERE unit_id=?", ids[0])[0]
    ) == p.uid("admin")
    after = p.request("senior", f"rental/booking/{n}")
    assert after["staff"]["receiver"] == (None if urgent else p.uid("tech"))
    assert numbers(p.orders("tech", group="unclaimed")["rows"]) == ([n] if urgent else [])


@pytest.mark.parametrize("cancel_gear", [True, False])
@pytest.mark.parametrize("kind", ["626", "628"])
def test_t14_cancel_one_keeps_linked_interval(pilot, cancel_gear, kind):
    p = pilot
    room = p.request("member", "rental/bookings", order(kind))["number"]
    gear = p.request("member", "rental/bookings", order(linked=room))["number"]
    drop, keep = (gear, room) if cancel_gear else (room, gear)

    def state():
        r = p.request("member", f"rental/booking/{keep}")
        return r["start"], r["end"], r["status"], r["version"]

    original = state()
    act(p, "member", f"rental/booking/{drop}", "cancel")
    assert state() == original and original[2] == "pending"


def test_1903_1905_assembly_read_only_and_guide(pilot):
    p = pilot
    n = approved(p, quantity=5)
    path = f"work/{n}"
    p.store.run(
        lambda c: c.sql("""UPDATE units SET place=CASE WHEN number<=2 THEN 'Зона А'
         WHEN number<=4 THEN 'Зона Б' ELSE '' END WHERE model_id=3""")
    )
    for actor in STAFF:
        view = p.request(actor, path)
        assert not view["held"] and view["version"] == 2 and view["status"] == "approved"
        assert {g["place"]: sum(x["quantity"] for x in g["lines"]) for g in view["assembly"]} == {
            "Зона А": 2,
            "Зона Б": 2,
            "Место не указано": 1,
        }
    author = p.request("member", path)
    assert "assembly" not in author and "Зона А" not in packed(author)
    act(p, "member", f"rental/booking/{n}", "edit", items={"3": 1})
    assert sum(x["quantity"] for g in p.request("admin", path)["assembly"] for x in g["lines"]) == 1
    assert not p.store.run(lambda c: c.one("SELECT 1 FROM holdings"))
    p.now += 1800
    act(p, "admin", path, "issue", units=pieces(p, 1))
    p.store.run(lambda c: c.sql("UPDATE models SET guide='Инструкция',published=0 WHERE id=3"))
    assert p.request("member", path)["held"][0]["guide"] == "Инструкция"


@pytest.mark.parametrize("submit", [False, True])
def test_1908_deleted_kit_copy_is_independent(pilot, submit):
    p = pilot
    items = {"1": 1}
    kid = p.request("member", "rental/kits", {"name": "Комплект", "items": items})["number"]
    for role in STAFF:
        assert kid not in {k["id"] for k in p.request(role, "rental/kits")["items"]}
    draft = {"items": items, "kit": kid}
    p.request("member", "rental/draft", {"version": 0, "data": draft}, method="PUT")
    p.request("member", "rental/kits", {"version": 1, "id": kid, "remove": True})
    assert p.request("member", "rental/draft")["data"]["items"] == items
    assert not p.store.run(lambda c: c.one("SELECT 1 FROM bookings"))
    if submit:
        result = p.request("member", "rental/bookings", order(draftVersion=1, **draft))
    else:
        result = p.request(
            "member",
            "rental/draft",
            {"version": 1, "data": {**draft, "note": "Изменено"}},
            method="PUT",
        )
    assert result["ok"]
    if submit:
        assert p.request("member", f"rental/booking/{result['number']}")["items"] == items
    else:
        saved = p.request("member", "rental/draft")["data"]
        assert saved["items"] == items and saved["note"] == "Изменено"


def test_1903_link_without_text_in_open_model_and_actual_issue(pilot):
    p = pilot
    link = "https://example.invalid/guide"
    p.store.run(lambda c: c.sql("UPDATE models SET guide='',guide_url=? WHERE id=3", link))
    initial = p.request("member", "planning", {"kind": "equipment"})
    assert link not in packed(initial)
    opened = p.request("member", "planning", {"kind": "equipment", "model": 3})
    card = next(x for x in opened["models"] if x["id"] == 3)
    assert not card["guide"] and card["guideUrl"] == link
    n, _ = issue(p)
    p.store.run(lambda c: c.sql("UPDATE models SET published=0 WHERE id=3"))
    held = p.request("member", f"work/{n}")["held"][0]
    assert not held["guide"] and held["guideUrl"] == link


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
def test_t22_receiver_only_reaches_both_author_views(pilot, kind):
    p = pilot
    n = p.request("member", "rental/bookings", order(kind))["number"]
    path = f"rental/booking/{n}"
    if kind != "equipment":
        denied(p, "admin", path, {"action": "approve", "version": 1}, status=403)
    act(p, "senior", path, "approve")
    act(p, "admin", path, "take", slot="receiver")
    (summary,) = p.request("member", "rental")["items"]
    detail = p.request("member", path)
    assert detail["approved"] and detail["receiving"] and not detail["opening"]
    assert summary["number"] == n and summary["status"] == "approved"
    assert not summary["opener"] and summary["receiver"] == detail["receiver"]
    assert summary["receiver"] and summary["next"] and "staff" not in summary
