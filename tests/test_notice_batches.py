"""Личные уведомления 12.03–12.12 с настоящими заданиями очереди и поддельным Telegram."""

import pytest
from test_connected import ADMIN, SENIOR, USER, fixture_booking
from test_connected import lab as lab
from test_delivery_review import lose_receipt
from test_work import image

from app import bot_queue, bot_review, jobs, rental_actions, reports, schedule, work
from app.common import iso, packed


def stock(lab, count=1):
    lab.sql("INSERT INTO stock_categories(id,name) VALUES(478,'Учебный свет')")
    lab.sql("INSERT INTO models(id,category_id,name,published) VALUES(478,478,'Лампа',1)")
    for slot in range(1, count + 1):
        lab.sql("INSERT INTO units(id,model_id,number) VALUES(?,478,?)", 478 + slot, slot)


def booking(lab, kind="equipment", *, start=1800, end=7200, held=None, status="approved", count=1):
    before = lab.now - 4 * 3600
    issued = lab.now - 7200 if held else None
    n = lab.run(
        lambda c: (
            c.sql(
                """INSERT INTO bookings(user_id,kind,starts,ends,title,org,status,items,created,updated,
               opener,receiver,approved_by,approved_at,issue_at)
               VALUES(?,?,?,?,'Учебная съёмка','Media BMSTU',?,?,?,?,?,?,?,?,?)""",
                lab.ids[USER],
                kind,
                lab.now + start,
                lab.now + end,
                status,
                packed({"478": count}) if kind == "equipment" else "{}",
                before,
                before,
                lab.ids[ADMIN],
                lab.ids[SENIOR],
                lab.ids[ADMIN],
                before,
                issued,
            ).lastrowid
        )
    )
    if held:
        lab.sql(
            "INSERT INTO holdings(booking_id,unit_id,issued,issuer) VALUES(?,?,?,?)",
            n,
            478 + held,
            issued,
            lab.ids[ADMIN],
        )
    return n


def issue(lab, duration, count=1):
    lab.now += 7200
    stock(lab, count)
    n = booking(lab, start=-60, end=duration, count=count)
    units = [{"id": 478 + i, "model": 478, "number": i} for i in range(1, count + 1)]
    lab.as_user(
        ADMIN,
        work.command,
        "POST",
        [str(n)],
        {"action": "issue", "version": 1, "units": units},
    )
    return n


async def deliver(lab, first="report"):
    # Прямая очередь может опередить планировщик, в том числе успеть получить квитанцию.
    if first != "report":
        lab.run(bot_queue.notices)
        if first == "sent":
            await lab.all()
    for _ in range(2):
        lab.run(jobs.tick)
        await lab.all()
        lab.now += 1
    result = []
    for chat, text, options in lab.bot.messages:
        if chat != USER:
            continue
        buttons = [b for row in options["reply_markup"].inline_keyboard for b in row]
        paths = {b.web_app.url.removeprefix(lab.gateway.origin + "/#"): b.text for b in buttons}
        assert len(paths) == len(buttons), "Повтор одного перехода"
        assert len(set(paths.values())) == len(buttons), "Одинаковые подписи разных переходов"
        result.append((text, paths))
    return result


async def test_eight_simultaneous_returns_keep_every_button_with_its_message(lab):
    lab.now += 7200
    stock(lab, 8)
    ids = [booking(lab, start=-7200, end=3600, held=i, status="issued") for i in range(1, 9)]
    notices = await deliver(lab)
    assert len(notices) == 2
    for slot, n in enumerate(ids, 1):
        [(text, paths)] = [m for m in notices if f"booking/{n}" in m[1]]
        label = f"Техника №{slot}"
        assert text.count(label) == 1
        assert paths[f"visit/{n}/delay/1"] == "Задерживаюсь · " + label
        assert paths[f"work/{n}"] == "Перейти к возврату · " + label
        assert paths[f"chat/{n}"] == "Перейти в чат · " + label
    assert lab.scalar("SELECT count(*) FROM report_seen WHERE event LIKE 'owner:%:return%'") == 8


async def test_same_visible_number_across_rooms_and_equipment_has_distinct_actions(lab):
    lab.now += 7200
    stock(lab)
    ids = {kind: booking(lab, kind) for kind in ("626", "628", "equipment")}
    [(_, paths)] = await deliver(lab)
    for kind, n in ids.items():
        label = ("Техника" if kind == "equipment" else kind) + " №1"
        assert paths[f"booking/{n}"] == label
        assert paths[f"chat/{n}"] == "Перейти в чат · " + label
        assert paths[f"visit/{n}/arrival/1"] == "Опаздываю · " + label
        rules = f"visit/{n}/rules/1"
        if kind == "equipment":
            assert rules not in paths
        else:
            assert kind in paths[rules]


@pytest.mark.parametrize("first", ["report", "queued", "sent"])
@pytest.mark.parametrize("duration", [1800, 3600, 86400])
async def test_real_issue_coincident_reminder_and_direct_notice_are_one(lab, first, duration):
    n = issue(lab, duration)
    [(text, paths)] = await deliver(lab, first)
    assert text.count("Лампа №1") == text.count("Верни до") == 1
    assert "1 шт." in text
    assert paths[f"booking/{n}"] == "Открыть заявку"
    assert paths[f"visit/{n}/dispute/2"] == "Сообщить о расхождении"
    if duration < 3600:
        assert f"visit/{n}/delay/2" not in paths and f"work/{n}" not in paths
    else:
        assert f"@user{SENIOR}" in text  # Выдал один сотрудник, принимает другой.
        assert paths[f"visit/{n}/delay/2"] == "Задерживаюсь"
        assert paths[f"work/{n}"] == "Перейти к возврату"


async def test_partial_and_final_returns_each_have_a_single_receipt(lab):
    n = issue(lab, 7200, count=2)
    [(issued, _)] = await deliver(lab)
    assert "2 шт." in issued
    for slot in (1, 2):
        lab.bot.messages.clear()
        lab.now += 60
        version = slot + 1
        photo = lab.as_user(
            SENIOR,
            work.command,
            "POST",
            [str(n), "photos"],
            {"version": version, "purpose": "receive", "image": image(slot)},
        )
        lab.as_user(
            SENIOR,
            work.command,
            "POST",
            [str(n)],
            {
                "version": version,
                "action": "receive",
                "units": [478 + slot],
                "photos": [photo["number"]],
            },
        )
        [(text, paths)] = await deliver(lab)
        assert f"booking/{n}" in paths
        assert text.count(f"Принято — Лампа №{slot}") == text.count("Осталось") == 1
        if slot == 1:
            assert "Осталось — Лампа №2" in text and "закрыта" not in text
        else:
            assert "Заявка закрыта" in text


async def test_problem_never_offers_forbidden_delay(lab):
    lab.now += 7200
    stock(lab)
    n = booking(lab, start=-7200, end=3600, held=1, status="problem")
    [(_, paths)] = await deliver(lab)
    assert {f"booking/{n}", f"work/{n}", f"chat/{n}"} <= paths.keys()
    assert not any("/delay/" in path for path in paths)


@pytest.mark.parametrize("first", ["report", "queued", "sent", "check"])
async def test_last_hour_approval_keeps_studio_actions_even_when_direct_notice_wins(lab, first):
    policy = schedule.initial()
    policy["626"].update(location="Второй вход", instructions="Позвони в звонок")
    lab.sql("INSERT OR REPLACE INTO rental_config VALUES(1,1,?)", packed(policy))
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.sql(
        "UPDATE bookings SET data=? WHERE id=?",
        packed({"needs": ["Другое"], "assistance": "Нужны прищепки"}),
        n,
    )
    lab.now += 2 * 3600 + 5
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    if first == "check":
        lose_receipt(lab, USER)
    [(text, paths)] = await deliver(lab, first)
    lab.bot.send_message.side_effect = lab.bot.sent
    for value in (
        "согласована",
        "Урок света",
        "11:00",
        "14:00",
        f"@user{SENIOR}",
        "Второй вход",
        "Позвони в звонок",
        "Другое",
        "Нужны прищепки",
    ):
        assert value in text
    assert set(paths) == {f"booking/{n}", f"chat/{n}", f"visit/{n}/arrival/2", f"visit/{n}/rules/2"}

    # Прогноз меняет версию. При этом старое согласование и его напоминание не повторяются.
    lab.bot.messages.clear()
    start = lab.scalar("SELECT starts FROM bookings WHERE id=?", n)
    lab.as_user(USER, reports.arrival, {"number": n, "version": 2, "arrival": iso(start + 300)})
    assert not await deliver(lab)
    assert lab.scalar("SELECT starts FROM bookings WHERE id=?", n) == start
    [forecast] = [t for chat, t, _ in lab.bot.messages if chat == SENIOR]
    assert "11:05" in forecast

    if first == "check":
        # Пока сотрудник сверяет доставку, повторного напоминания быть не должно.
        job = lab.scalar("SELECT id FROM bot_delivery WHERE chat=? AND status='check'", USER)
        lab.as_user(SENIOR, bot_review.resolve, job, {"action": "received", "attempts": 1})
        lab.bot.messages.clear()
        assert not await deliver(lab)
    assert lab.scalar("SELECT count(*) FROM report_seen WHERE event=?", f"owner:{n}:start:{start}") == 1


@pytest.mark.parametrize("first", ["queued", "sent"])
async def test_deferred_approval_crossing_reminder_threshold_keeps_one_start(lab, first):
    n = lab.run(fixture_booking, lab.ids[USER])
    lab.now += 2 * 3600 - 60
    lab.as_user(SENIOR, rental_actions.act, n, {"action": "approve_take", "version": 1})
    lab.run(bot_queue.notices)
    # Одобрение в очереди за 61 минуту, первая попытка отправки за 59 минут.
    lab.now += 120
    if first == "sent":
        await lab.all()
    notices = await deliver(lab)
    assert sum(text.count("Урок света") for text, _ in notices) == 1
    assert sum(f"visit/{n}/arrival/2" in paths for _, paths in notices) == 1
    assert sum(f"visit/{n}/rules/2" in paths for _, paths in notices) == 1


@pytest.mark.parametrize("submitted", [False, True])
async def test_studio_end_follows_submission_and_only_receiver_gets_photos(lab, submitted):
    lab.now += 7200
    end = lab.now + 900
    n = booking(lab, "628", start=-3600, end=900, status="issued")
    [(text, paths)] = await deliver(lab)
    assert "10:15" in text
    assert paths[f"visit/{n}/submit/1"] == "Сдать студию"
    lab.bot.messages.clear()

    if submitted:
        lab.now = end - 300
        photo = lab.as_user(
            USER,
            work.command,
            "POST",
            [str(n), "photos"],
            {"version": 1, "purpose": "submit", "image": image()},
        )
        lab.as_user(
            USER,
            work.command,
            "POST",
            [str(n)],
            {"version": 1, "action": "submit", "photos": [photo["number"]]},
        )
        [(text, paths)] = await deliver(lab)
        assert "Ожидается проверка" in text
        assert not any("/submit/" in path for path in paths)
        assert not any(chat == ADMIN for chat, _, _ in lab.bot.messages)
        [(text, opts)] = [(t, opts) for chat, t, opts in lab.bot.messages if chat == SENIOR]
        assert "Нужен приём" in text
        assert any(
            b.web_app and b.web_app.url.endswith(f"/#work/{n}")
            for row in opts["reply_markup"].inline_keyboard
            for b in row
        )
        lab.bot.messages.clear()

    lab.now = end
    notices = await deliver(lab)
    if submitted:
        assert not notices and not any(chat == SENIOR for chat, _, _ in lab.bot.messages)
    else:
        [(_, paths)] = notices
        assert paths[f"visit/{n}/submit/1"] == "Сдать студию"
