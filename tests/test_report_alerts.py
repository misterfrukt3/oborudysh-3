"""One addressable work card across threshold changes and an optional private alert."""

import json

import pytest
from test_connected import ADMIN, HISTORY, NOW, SENIOR, USER, WORK, buttons, msg
from test_connected import lab as lab
from test_reports import at
from test_reports import db as db

from app import reports, reports_alerts, reports_channel, reports_notifications
from app.common import MB, Problem


def put(db, who="senior", status=None, **values):
    a = db.request("senior", "reminders")["alerts"]
    return db.request(
        who,
        "alerts",
        {"version": a["version"], "data": {**a["data"], **values}},
        method="PUT",
        status=status,
    )


def warnings(db, n):
    return json.loads(db.sql("SELECT body FROM report_cards WHERE booking=?", n)[0][0])["warnings"]


def test_decision_wait_and_escalation_change_one_work_card_without_changing_booking(db):
    n = db.booking(status="pending")
    db.tick(at(8))
    assert not any("Срочно" in w for w in warnings(db, n))
    db.tick(at(8) + 1)
    assert reports_alerts.TEXT["decision"] in warnings(db, n)
    for _ in range(3):
        db.tick()
    assert db.sql("SELECT attempts FROM channel_sim WHERE target='work'") == [(2,)]
    assert db.sql("SELECT version FROM bookings WHERE id=?", n) == [(1,)]
    db.change(n, status="correction")
    db.tick()
    assert not any("Срочно" in w for w in warnings(db, n))
    db.change(n, status="approved")
    db.tick(at(10))
    assert reports_alerts.TEXT["curator"] in warnings(db, n)
    db.tick(at(12))
    assert db.sql("SELECT count(*) FROM report_runs WHERE mode='vacancy'") == [(0,)]
    db.change(n, opener=db.ids["admin"])
    db.tick()
    assert not any("Срочно" in w for w in warnings(db, n))
    assert db.sql("SELECT generation FROM report_cards") == [(1,)]


def test_selected_current_seniors_get_one_per_issue_time_and_survive_restart(db):
    n = db.booking()
    put(db, recipients=[db.ids["senior"], db.ids["second"]])
    db.sql("UPDATE grants SET staff='admin' WHERE user_id=?", db.ids["second"])
    db.tick(at(11, 59))
    assert not db.inbox("senior", "Нужен куратор выдачи")
    db.tick(at(12))
    db.change(n, data={"note": "Другой свет"})
    db.restart()
    db.tick(at(12, 30))
    assert len(db.inbox("senior", "Нужен куратор выдачи")) == 1
    assert not db.inbox("second", "Нужен куратор выдачи")
    db.change(n, starts=at(16), ends=at(19))
    db.tick(at(14))
    assert len(db.inbox("senior", "Нужен куратор выдачи")) == 2
    assert db.sql("SELECT count(*) FROM report_seen WHERE event LIKE 'vacancy:%'") == [(2,)]


def test_disabling_and_shortening_curator_window_on_same_card(db):
    n = db.booking()
    put(db, channelHours=3, seniorHours=2, recipients=[db.ids["senior"]])
    db.tick(at(10))
    assert reports_alerts.TEXT["curator"] not in warnings(db, n)
    db.tick(at(11) + 1)
    assert reports_alerts.TEXT["curator"] in warnings(db, n)
    put(db, enabled=False)
    db.tick(at(12, 30))
    assert reports_alerts.TEXT["curator"] not in warnings(db, n)
    assert not db.inbox("senior", "Нужен куратор выдачи")
    assert db.sql("SELECT generation FROM report_cards") == [(1,)]


def test_alert_settings_validate_roles_thresholds_and_stale_tabs(db):
    put(db, "member", 403)
    put(db, "admin", 403)
    put(db, status=409, recipients=[db.ids["admin"]])
    for invalid in [
        {"recipients": [True]},
        {"recipients": [1, 1]},
        {"enabled": 1},
        {"seniorHours": 0},
        {"seniorHours": 7},
        {"channelHours": 721},
    ]:
        put(db, status=422, **invalid)
    opt = db.request("senior", "reminders")["alerts"]
    put(db, enabled=False)
    db.request(
        "senior", "alerts", {"version": opt["version"], "data": opt["data"]}, method="PUT", status=409
    )


def equip(lab, *, hours=7, status="approved"):
    def add(c):
        return c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,title,org,status,created,updated)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
            lab.ids[USER],
            "equipment",
            NOW + hours * 3600,
            NOW + (hours + 3) * 3600,
            "Свет",
            MB,
            status,
            NOW,
            NOW,
        ).lastrowid

    return lab.run(add)


async def test_connected_alert_updates_not_reposts_unchanged_version(lab):
    n = equip(lab)
    lab.run(reports_channel.cards)
    await lab.all()
    first = msg(lab, WORK, n)
    lab.now = NOW + 3601
    for _ in range(4):
        lab.run(reports_channel.cards)
        await lab.all()
    assert msg(lab, WORK, n) == first
    changes = [(text, m) for t, text, m in lab.bot.messages if t == WORK]
    assert len(changes) == 2 and changes[1][1]["edit"] == first
    assert reports_alerts.TEXT["curator"] in changes[1][0]
    assert sum(t == HISTORY for t, _, _ in lab.bot.messages) == 1
    lab.now = NOW + 7 * 3600
    lab.run(reports_channel.cards)
    await lab.all()
    assert reports_alerts.TEXT["curator"] not in lab.bot.messages[-1][1]
    assert lab.bot.messages[-1][2]["edit"] == first


@pytest.mark.parametrize("change", ["assign", "role", "retime", "disable", "expired", "unchanged"])
async def test_private_escalation_rechecks_booking_authority_and_selection_at_send(lab, change):
    lab.now += 80 * 60
    n = equip(lab, hours=3)
    config = {**reports_alerts.DEFAULT, "recipients": [lab.ids[SENIOR]]}
    lab.as_user(SENIOR, reports_alerts.save, {"version": 0, "data": config})
    lab.run(reports_notifications.tick)
    assert lab.scalar("SELECT count(*) FROM report_runs WHERE mode='vacancy' AND state='waiting'") == 1
    if change == "assign":
        lab.sql("UPDATE bookings SET opener=?,version=version+1 WHERE id=?", lab.ids[ADMIN], n)
    elif change == "role":
        lab.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[SENIOR])
    elif change == "retime":
        lab.sql("UPDATE bookings SET starts=starts+3600,version=version+1 WHERE id=?", n)
    elif change == "disable":
        lab.as_user(SENIOR, reports_alerts.save, {"version": 1, "data": {**config, "enabled": False}})
    elif change == "expired":
        lab.now += 2 * 3600
    await lab.all()
    lab.run(reports_notifications.tick)
    await lab.all()
    dest = [chat for chat, text, _ in lab.bot.messages if "Нужен куратор выдачи" in text]
    assert dest == ([SENIOR] if change == "unchanged" else [])


async def test_digest_routes_channel_and_direct_fallback_plus_preview_rechecks(lab):
    from dataclasses import replace

    # Use canonical Telegram private channel ids for links, both identifiers are fictional.
    alternate = -10019001001
    lab.links = replace(lab.links, work=alternate)
    lab.store.links = lab.links
    lab.sql("UPDATE connected_instance SET work=?", alternate)
    lab.gateway.links = lab.links
    n = equip(lab)
    lab.run(reports_channel.cards)
    await lab.all()
    lab.bot.messages.clear()
    await lab.accept("/digest today")
    await lab.all()
    kb = buttons(lab.bot.messages[-1])
    assert any(b.url == f"https://t.me/c/19001001/{msg(lab, alternate, n)}" for b in kb.values())
    assert any(b.web_app and b.web_app.url.endswith(f"#booking/{n}") for b in kb.values())
    card = lab.as_user(ADMIN, reports.read, ["card", str(n)])
    assert card["telegram"].startswith("https://t.me/c/19001001/")
    with pytest.raises(Problem):
        lab.as_user(USER, reports.read, ["card", str(n)])
    await lab.accept("/digest today")
    lab.sql("UPDATE bookings SET title='Изменено',version=version+1 WHERE id=?", n)
    await lab.all()
    assert "изменилась" in lab.bot.messages[-1][1] and not buttons(lab.bot.messages[-1])
    await lab.accept("/start go_orders_unclaimed", ADMIN)
    await lab.all()
    assert any(
        b.web_app and b.web_app.url.endswith("#orders/unclaimed")
        for b in buttons(lab.bot.messages[-1]).values()
    )
    total = len(lab.bot.messages)
    for bad in ("go_day_2027-02-31_1", "go_fake", "go_orders_secret"):
        await lab.accept("/start " + bad, ADMIN)
    await lab.all()
    assert len(lab.bot.messages) == total
