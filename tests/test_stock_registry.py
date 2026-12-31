"""Inventory operations are versioned and separate from account rights and the rental ledger."""

import pytest
from test_stock_engine import NOW, accept, available, book, issue, who
from test_stock_engine import exercise as exercise

from app import stock
from app.common import Problem, iso
from app.stock_engine import matches


def get(c, path=""):
    return stock.read(c, path.split("/") if path else [])


def post(c, path, body, method="POST"):
    return stock.command(c, method, path.split("/"), body)


def unit(c, uid, action, **kw):
    d = get(c, f"units/{uid}")
    if action == "state":
        kw.update(token=d["token"], confirmed=True)
    return post(c, f"units/{uid}", {"action": action, "version": d["unit"]["version"], **kw})


def model(c, mid, **kw):
    version = get(c, f"models/{mid}")["model"]["version"]
    return post(c, f"models/{mid}", {"version": version, "data": kw}, "PUT")


def close(c, models=None, categories=None, **kw):
    body = {"models": models or [], "categories": categories or [], "reason": "Плановая проверка", **kw}
    preview = post(c, "blocks/preview", body)
    return post(c, "blocks", {**body, "token": preview["token"]})["number"]


def test_catalog_search_and_private_passports(exercise):
    def scenario(c):
        models = stock.catalog(c)
        for q, mid in (
            (" СОНИ  a7m4 ", 1),
            ("4К", 1),
            ("4k", 4),
            ("sony E", 2),
            ("петлички", 6),
            ("nP Fz100", 3),
        ):
            assert mid in {m["id"] for m in models if matches(m, q)}
        assert "DEMO-01-01" in get(c)["models"][0]["identifiers"]
        assert not any("DEMO-" in m["search"] for m in models)
        model(c, 1, tags=["Новое имя"], guideUrl="https://example.invalid/lesson")
        assert matches(stock.catalog(c)[0], "новое имя")
        with pytest.raises(Problem):
            model(c, 1, guideUrl="javascript:invalid")
        with pytest.raises(Problem):
            model(c, 1, photo="https://example.invalid/portrait.png")
        c.signed_in(who(c, "member"))
        for path in ("", "units/1", "models/1", "export"):
            with pytest.raises(Problem) as ex:
                get(c, path)
            assert ex.value.status in (403, 404)

    exercise(scenario)


def test_categories_and_models_keep_separate_closures(exercise):
    def scenario(c):
        expiry = iso(NOW + 3600)
        block = close(c, models=[1], until=expiry)
        close(c, categories=[1], until=expiry)
        assert not available(c, 1, NOW + 3600, NOW + 4000)
        assert available(c, 5, NOW + 3600, NOW + 4000) == 2
        assert available(c, 5, NOW + 3599, NOW + 4000) == 0
        assert not stock.catalog(c)[0]["allowed"]
        c.now += 3600
        stock.tick(c)
        stock.tick(c)
        assert len(get(c)["blocks"]) == 1
        assert c.one("SELECT count(*) FROM audit WHERE event='Категория открыта по сроку'")[0] == 1
        assert not stock.catalog(c)[0]["allowed"]
        c.sql("UPDATE units SET state='repair' WHERE model_id=1")
        post(c, f"blocks/{block}", {"confirmed": True})
        assert available(c, 1, c.now, c.now + 1200) == 0
        assert c.one("SELECT count(*) FROM units WHERE state='repair'")[0] == 2

    exercise(scenario)


def test_future_closure_preview_and_stale_commit(exercise):
    def scenario(c):
        first = book(c, NOW + 200, NOW + 500, {"1": 1})
        book(c, NOW + 600, NOW + 900, {"1": 1})
        body = {"categories": [1], "starts": iso(NOW + 150), "until": iso(NOW + 600), "reason": "Выезд"}
        preview = post(c, "blocks/preview", body)
        assert [x["id"] for x in preview["bookings"]] == [first]
        book(c, NOW + 300, NOW + 500, {"5": 1})
        with pytest.raises(Problem) as ex:
            post(c, "blocks", {**body, "token": preview["token"]})
        assert ex.value.status == 409 and not get(c)["blocks"]
        post(c, "blocks", {**body, "token": post(c, "blocks/preview", body)["token"]})
        assert stock.catalog(c)[0]["allowed"]
        assert available(c, 1, NOW + 150, NOW + 160) == 0
        assert stock.calendar(c, 1, NOW, NOW + 1000)[0]["end"] == NOW + 150
        assert c.one("SELECT count(*) FROM bookings WHERE status='approved'")[0] == 3

    exercise(scenario)


def test_admin_can_note_move_and_report_but_cannot_open_or_repair(exercise):
    def scenario(c):
        c.signed_in(who(c, "admin"))
        unit(c, 1, "note", note="Потёртость на основании", pin=True)
        unit(c, 1, "move", place="Шкаф 5")
        unit(c, 1, "problem", reason="Заклинил фиксатор")
        u = get(c, "units/1")["unit"]
        assert u["state"] == "fault" and u["place"] == "Шкаф 5" and u["pinned"]
        assert available(c, 1, NOW, NOW + 100) == 1
        for action in ("state", "edit", "remove", "unpin"):
            with pytest.raises(Problem) as ex:
                unit(c, 1, action)
            assert ex.value.status == 403
        with pytest.raises(Problem):
            close(c, models=[1])
        with pytest.raises(Problem):
            model(c, 1, level="special")
        with pytest.raises(Problem):
            get(c, "export")

    exercise(scenario)


def test_repair_forecast_rechecks_and_records_actual_service(exercise):
    def scenario(c):
        book(c, NOW + 3600, NOW + 3900, {"1": 1})
        d = get(c, "units/1")
        assert not d["bookings"][0]["shortage"]
        book(c, NOW + 3700, NOW + 4100, {"1": 1})
        with pytest.raises(Problem):
            post(
                c,
                "units/1",
                {
                    "action": "state",
                    "state": "repair",
                    "version": 1,
                    "confirmed": True,
                    "reason": "Кнопка",
                    "token": d["token"],
                },
            )
        assert all(r["shortage"] for r in get(c, "units/1")["bookings"])
        unit(
            c,
            1,
            "state",
            state="repair",
            reason="Кнопка",
            repair={
                "destination": "Мастерская А",
                "expected": iso(NOW + 600),
                "note": "Проверить контакт",
                "cost": 300,
            },
        )
        c.now += 600
        stock.tick(c)
        assert get(c, "units/1")["unit"]["state"] == "repair"
        with pytest.raises(Problem):
            unit(c, 1, "state", state="ready", reason="Забрали")
        unit(
            c,
            1,
            "state",
            state="ready",
            reason="Кнопка заменена",
            checked=True,
            place="Шкаф 1",
            cost=800,
        )
        u = get(c, "units/1")["unit"]
        assert u["lastService"] == iso(c.now)
        assert u["repairs"][0]["cost"] == 800 and u["repairs"][0]["result"] == "Кнопка заменена"
        assert u["state"] == "ready" and u["place"] == "Шкаф 1"

    exercise(scenario)


def test_old_number_visible_in_issue_after_relabel(exercise):
    def scenario(c):
        unit(c, 1, "note", note="Метка на крышке", pin=True)
        bid = book(c, NOW, NOW + 3600, {"1": 1})
        hold = issue(c, bid, 1, NOW)
        with pytest.raises(Problem):
            unit(c, 1, "edit", data={"number": 99})
        assert get(c, "units/1")["unit"]["booking"] == bid
        c.now += 100
        accept(c, hold, c.now)
        unit(c, 1, "edit", data={"number": 99, "contents": "Обновлённый комплект"})
        unit(c, 1, "unpin")
        u = get(c, "units/1")["unit"]
        delivery = next(e for e in u["events"] if e["event"] == "Выдано")
        assert u["number"] == 99 and u["issues"] == 1 and u["days"] == 1
        assert delivery["number"] == 1 and delivery["booking"] == bid
        assert delivery["detail"]["contents"] != "Обновлённый комплект"
        assert delivery["detail"]["pinned"] == "Метка на крышке"
        r = post(c, "models/1/units", {"version": 1, "numbers": [1], "place": "Шкаф 9"})
        assert r["version"] == 2
        other = next(item for item in get(c, "models/1")["units"] if item["number"] == 1)
        assert get(c, "units/" + str(other["id"]))["unit"]["issues"] == 0

    exercise(scenario)


def test_archive_restore_and_prior_concealment_are_independent(exercise):
    def scenario(c):
        booking = book(c, NOW + 3600, NOW + 7000, {"1": 1})
        body = {"action": "archive", "confirmed": True, "version": 1, "reason": "Убираем на хранение"}
        with pytest.raises(Problem):
            post(c, "models/1", body)
        c.sql("UPDATE bookings SET closed_at=?,status='cancelled' WHERE id=?", c.now, booking)
        block = close(c, models=[1], hidden=True)
        assert 1 not in {m["id"] for m in stock.catalog(c)}
        post(c, "models/1", body)
        assert get(c, "models/1")["model"]["archived"]
        post(c, "models/1", {**body, "action": "restore", "version": 2})
        assert 1 not in {m["id"] for m in stock.catalog(c)}
        assert len(get(c, "models/1")["units"]) == 2
        post(c, f"blocks/{block}", {"confirmed": True})
        assert 1 in {m["id"] for m in stock.catalog(c)}

    exercise(scenario)


def test_draft_category_and_batch_units_check_versions_and_duplicates(exercise):
    def scenario(c):
        category = post(
            c,
            "categories",
            {
                "data": {
                    "name": "Учебные приборы",
                    "fields": ["Мощность"],
                    "position": 111,
                    "level": "special",
                }
            },
        )["number"]
        model_id = post(
            c,
            "models",
            {
                "data": {
                    "name": "Учебный свет",
                    "full": "Учебный прибор XL",
                    "categoryId": category,
                    "brand": "Пример",
                }
            },
        )["number"]
        assert model_id not in {m["id"] for m in stock.catalog(c)}
        for labels in ([1, 1], [0, 2], [True], [1000000]):
            with pytest.raises(Problem):
                post(
                    c, f"models/{model_id}/units", {"version": 1, "numbers": labels, "place": "Полка 1"}
                )
        assert not get(c, f"models/{model_id}")["units"]
        post(c, f"models/{model_id}/units", {"version": 1, "numbers": [9, 10], "place": "Полка 1"})
        with pytest.raises(Problem):
            post(c, f"models/{model_id}/units", {"version": 1, "numbers": [11], "place": "Полка 1"})
        model(
            c,
            model_id,
            published=True,
            limit=1,
            description="Подсветка фона",
            contents="Комплект",
            specs={"Мощность": "20 Вт"},
        )
        entry = next(m for m in stock.catalog(c) if m["id"] == model_id)
        assert entry["allowed"] and entry["total"] == 1 and matches(entry, "20 Вт")
        with pytest.raises(Problem) as denied:
            stock.check(c, {str(model_id): 1}, NOW, NOW + 3600, user=c.user(who(c, "member")))
        assert denied.value.status == 403
        stock.check(c, {str(model_id): 1}, NOW, NOW + 3600, user=c.user(who(c, "head")))
        post(c, f"categories/{category}", {"version": 1, "data": {"visible": False}}, "PUT")
        assert model_id not in {m["id"] for m in stock.catalog(c)}
        with pytest.raises(Problem):
            stock.check(c, {str(model_id): 1}, NOW, NOW + 3600, user=c.user(who(c, "head")))

    exercise(scenario)


def test_integrity_of_serial_inventory_and_utf16(exercise):
    def scenario(c):
        original = get(c, "units/1")["unit"]
        for patch in (
            {"number": True},
            {"serial": "demo-01-02"},
            {"inventory": "уч-01-02"},
            {"cost": -1},
            {"cost": True},
            {"warranty": "2025-02-29"},
        ):
            with pytest.raises(Problem):
                unit(c, 1, "edit", data=patch)
        assert get(c, "units/1")["unit"] == original
        with pytest.raises(Problem):
            unit(c, 1, "note", note="🎥" * 251)
        unit(c, 1, "note", note="🎥" * 250)
        assert get(c, "units/1")["unit"]["events"][0]["note"] == "🎥" * 250
        with pytest.raises(Problem):
            unit(c, 1, "move", place="a" * 121)

    exercise(scenario)


def test_retired_passport_can_never_be_reintroduced_by_a_note_or_new_matching_label(exercise):
    def scenario(c):
        unit(c, 1, "state", state="retired", reason="Решение о списании")
        assert get(c, "units/1")["unit"]["state"] == "retired"
        for action in ("note", "state", "move", "remove"):
            with pytest.raises(Problem):
                unit(c, 1, action)
        post(c, "models/1/units", {"version": 1, "numbers": [1], "place": "Рубка"})
        passports = get(c, "models/1")["units"]
        assert len([item for item in passports if item["number"] == 1]) == 2
        assert available(c, 1, NOW, NOW + 100) == 2

    exercise(scenario)


def test_one_booking_cannot_release_an_unrelated_problem(exercise):
    def scenario(c):
        a, b = [book(c, NOW, NOW + 3600, {"1": 1}) for _ in range(2)]
        stock.problem(c, 1, "Погнут разъём", a)
        stock.problem(c, 1, "Попала вода", b)
        stock.resolve_problem(c, 1, "ready", "Проверено", a)
        assert get(c, "units/1")["unit"]["state"] == "fault"
        with pytest.raises(Problem):
            unit(c, 1, "state", state="ready", reason="Проверено", checked=True)
        stock.resolve_problem(c, 1, "ready", "Высушено", b)
        assert get(c, "units/1")["unit"]["state"] == "ready"

    exercise(scenario)


def test_three_calendar_months_and_one_delivery_per_employee(exercise):
    from app.common import timestamp
    from app.stock_registry import next_maintenance

    def scenario(c):
        jan = timestamp("2027-01-31T23:55:00+03:00")
        assert next_maintenance(jan) == timestamp("2027-04-30T23:55:00+03:00")
        c.sql("UPDATE stock_maintenance SET last_reminder=?", jan)
        c.now = next_maintenance(jan) - 1
        stock.tick(c)
        assert not c.all("SELECT 1 FROM outbox WHERE route='inventory'")
        c.now += 1
        stock.tick(c)
        stock.tick(c)
        assert {r[0] for r in c.all("SELECT recipient FROM outbox WHERE route='inventory'")} == {
            who(c, k) for k in ("admin", "tech", "senior", "second")
        }
        assert available(c, 1, c.now, c.now + 100) == 2

    exercise(scenario)


def test_transfer_and_loss_have_distinct_time_actor_and_never_look_like_a_return(exercise):
    def scenario(c):
        first = book(c, NOW, NOW + 3600, {"1": 1})
        second = book(c, NOW, NOW + 3700, {"1": 1}, owner="tech")
        h = issue(c, first, 1, NOW)
        c.sql(
            "UPDATE holdings SET booking_id=?,data=json_object('transferBy',?,'transferAt',?) WHERE id=?",
            second,
            who(c, "tech"),
            NOW + 200,
            h,
        )
        c.sql(
            "UPDATE holdings SET received=?,data=json_object('lost',1,'lostBy',?) WHERE id=?",
            NOW + 500,
            c.uid,
            h,
        )
        events = get(c, "units/1")["unit"]["events"]
        assert [x["event"] for x in events[:3]] == [
            "Подтверждена утрата",
            "Перенос между заявками",
            "Выдано",
        ]
        assert events[0]["actor"] != events[1]["actor"] and events[1]["at"] == iso(NOW + 200)
        assert events[1]["detail"]["previous"] == first and events[1]["booking"] == second
        assert events[2]["booking"] == first

    exercise(scenario)


def _repair_shortages(c, uid):
    return {r["id"]: r["shortage"] for r in get(c, f"units/{uid}")["bookings"]}


@pytest.mark.parametrize(
    ("removed", "delay", "short"), [(1, 600, False), (2, 600, True), (2, 1799, True), (2, 1800, False)]
)
def test_repair_forecast_counts_only_preparation_of_remaining_units(exercise, removed, delay, short):
    def scenario(c):
        previous = book(c, NOW - 3600, NOW, {"1": 1})
        accept(c, issue(c, previous, 1, NOW - 3600), NOW)
        start = NOW + delay
        end = start + 3600
        target = book(c, start, end, {"1": 1})
        assert _repair_shortages(c, removed) == {target: short}
        assert available(c, 1, start, end, exclude=target) == (1 if delay < 1800 else 2)
        unit(c, removed, "state", state="repair", reason="Проверка крепления")
        assert (available(c, 1, start, end, exclude=target) == 0) is short
        assert _repair_shortages(c, removed) == {target: short}
        assert c.one("SELECT status FROM bookings WHERE id=?", target)["status"] == "approved"

    exercise(scenario)


def test_removing_recent_return_does_not_skip_other_reservations_or_actual_holders(exercise):
    def scenario(c):
        previous = book(c, NOW - 3600, NOW, {"1": 1})
        accept(c, issue(c, previous, 1, NOW - 3600), NOW)
        target = book(c, NOW + 600, NOW + 3600, {"1": 1})
        competing = book(c, NOW + 1200, NOW + 2400, {"1": 1}, owner="tech")
        assert _repair_shortages(c, 1) == {target: True, competing: True}
        c.sql("UPDATE bookings SET closed_at=?,status='cancelled' WHERE id=?", NOW, competing)
        assert _repair_shortages(c, 1) == {target: False}
        issued = book(c, NOW - 600, NOW + 900, {"1": 1}, owner="tech")
        h = issue(c, issued, 2, NOW - 600)
        assert _repair_shortages(c, 1) == {issued: False, target: True}
        accept(c, h, NOW)
        assert _repair_shortages(c, 1) == {target: True}
        assert c.one("SELECT count(*) FROM holdings WHERE received=?", NOW)[0] == 2

    exercise(scenario)


def test_repair_forecast_preserves_preparation_after_the_next_booking(exercise):
    def scenario(c):
        first = book(c, NOW + 600, NOW + 1200, {"1": 1})
        second = book(c, NOW + 3000, NOW + 3900, {"1": 1}, owner="tech")
        assert _repair_shortages(c, 1) == {first: False, second: False}
        c.sql("UPDATE bookings SET starts=starts-1 WHERE id=?", second)
        assert _repair_shortages(c, 1) == {first: True, second: True}

    exercise(scenario)


def test_repair_forecast_releases_the_loan_limit_before_physical_preparation(exercise):
    def scenario(c):
        uid = c.one("SELECT id FROM units WHERE model_id=11 AND number=5")[0]
        first = book(c, NOW + 600, NOW + 1200, {"11": 3})
        second = book(c, NOW + 1200, NOW + 3900, {"11": 3}, owner="tech")
        # Twelve cards, but the rental limit permits only three simultaneous loans.
        assert _repair_shortages(c, uid) == {first: False, second: False}
        c.sql("UPDATE bookings SET starts=starts-1 WHERE id=?", second)
        assert _repair_shortages(c, uid) == {first: True, second: True}

    exercise(scenario)


def test_one_forecast_for_many_bookings_matches_real_availability_after_repair(exercise):
    from app.stock_registry import repair_impact

    def scenario(c):
        def forecast():
            calls = 0

            def trace(statement):
                nonlocal calls
                if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                    calls += 1

            c.db.set_trace_callback(trace)
            try:
                impact = repair_impact(c, uid)
            finally:
                c.db.set_trace_callback(None)
            return {r["id"]: r["shortage"] for r in impact["bookings"]}, calls

        uid, other, held = [
            r[0] for r in c.all("SELECT id FROM units WHERE model_id=3 ORDER BY number LIMIT 3")
        ]
        original = book(c, NOW - 3600, NOW + 2000, {"3": 3}, owner="tech")
        accept(c, issue(c, original, uid, NOW - 3600), NOW)
        accept(c, issue(c, original, other, NOW - 3600), NOW - 600)
        issue(c, original, held, NOW - 3600)
        targets = {}
        for i in range(60):
            a = NOW + 600 + i * 1200
            b = a + 600 + 300 * (i % 4)
            count = 1 + (i % 3)
            state = ("approved", "pending", "correction")[i % 3]
            n = book(c, a, b, {"3": count}, status=state)
            if state == "correction":
                c.sql("UPDATE bookings SET due=? WHERE id=?", NOW + 300, n)
            targets[n] = (a, b, count)
            if i == 0:
                single, baseline = forecast()
                assert single == {original: False, n: False}
        preview, total = forecast()
        assert total == baseline and total <= 6
        assert set(preview) == {original, *targets}
        assert preview[original] is False and set(preview.values()) == {False, True}
        unit(c, uid, "state", state="repair", reason="Устранить люфт")
        for n, (a, b, count) in targets.items():
            assert preview[n] == (available(c, 3, a, b, exclude=n) < count)
        assert _repair_shortages(c, uid) == preview

    exercise(scenario)
