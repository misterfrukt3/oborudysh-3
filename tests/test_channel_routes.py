"""Only an authorised destination, a current preview and a verified private channel."""

import json
from dataclasses import replace
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from test_connected import (
    ADMIN,
    BOTID,
    HISTORY,
    MEDIA,
    NAME,
    ORIGIN,
    SENIOR,
    USER,
    WORK,
    actor,
    booked,
    card_version,
    fixture_booking,
    msg,
)
from test_connected import lab as lab

from app import auth, bot_links, bot_queue, connected, http, reports, reports_channel
from app.common import Problem

OTHER = -100171717
PAIRS = ((WORK, "Основной"), (OTHER, "Команда"))
CFG = {
    "enabled": True,
    "bot_id": BOTID,
    "bot_name": NAME,
    "origin": ORIGIN,
    "work": WORK,
    "history": HISTORY,
    "media": MEDIA,
}
OPTIONS = [{"id": v, "name": n} for v, n in PAIRS]


def setup(lab, who=SENIOR):
    lab.links = lab.store.links = lab.gateway.links = replace(lab.links, work_channels=PAIRS)
    lab.run(connected.check_binding, lab.links)
    data, _ = lab.run(
        auth.login,
        {"initData": auth.sign_fixture(lab.bot.token, actor(who), lab.now), "transport": "memory"},
        lab.bot.token,
        True,
    )
    return data["token"], "memory", data["csrf"]


async def api(lab, session, body=None, key=None):
    params = (*session, "PUT" if body else "GET", "reports/work-route", body or {}, key or uuid4().hex)
    result = await http.dispatch_api(lab.store, params, reviewer=False, gateway=lab.gateway)
    return json.loads(result.text)


async def select(lab, session, target=1):
    view = await api(lab, session)
    return {
        "target": view["options"][target]["key"],
        "confirm": True,
        "token": view["token"],
        "version": view["version"],
    }


def active(lab):
    return lab.run(lambda c: c.work_channel)


@pytest.mark.parametrize(
    "choices",
    [
        None,
        {},
        [None],
        [{"id": WORK}],
        OPTIONS[1:],
        OPTIONS + OPTIONS[:1],
        [OPTIONS[0], {"id": OTHER, "name": "ОСНОВНОЙ"}],
        [OPTIONS[0], {"id": OTHER, "name": "Основной  "}],
        [OPTIONS[0], {"id": OTHER, "name": "Первая\nвторая"}],
        [OPTIONS[0], {"id": MEDIA, "name": "Архив"}],
        [OPTIONS[0], {"id": HISTORY, "name": "История"}],
        [OPTIONS[0], {"id": False, "name": "Неверный номер"}],
        [OPTIONS[0], {"id": 100, "name": "Личный чат"}],
    ],
)
def test_bad_options(choices):
    with pytest.raises(ValueError):
        connected.parse({**CFG, "work_channels": choices})


async def test_preflight_validates_each_private_channel_once(lab):
    cfg = connected.parse({**CFG, "work_channels": OPTIONS})
    assert cfg.links.work_channels == PAIRS
    await connected.preflight(lab.bot, cfg)
    assert sorted(call.args[0] for call in lab.bot.get_chat.await_args_list) == sorted(
        [WORK, OTHER, HISTORY, MEDIA]
    )
    lab.bot.get_chat.side_effect = lambda n: NS(
        id=n, type="channel", username="public" if n == OTHER else None
    )
    with pytest.raises(ValueError):
        await connected.preflight(lab.bot, cfg)
    lab.bot.send_message.assert_not_called()


async def test_change_completed_only_once_route_survives_restart_and_tamper_fails_closed(lab):
    session = setup(lab)
    old = await api(lab, session)
    assert not old["simulated"] and old["active"] == 0 and old["current"] == old["options"][0]["key"]
    assert str(OTHER) not in json.dumps(old) and str(WORK) not in json.dumps(old)
    body = await select(lab, session)
    key = uuid4().hex
    receipt = await api(lab, session, body, key)
    assert receipt["current"] == body["target"] and receipt["version"] == 1
    assert receipt == await api(lab, session, body, key)
    lab.bot.get_chat.assert_awaited_once_with(OTHER)
    lab.bot.get_chat_member.assert_awaited_once_with(chat_id=OTHER, user_id=BOTID)
    assert active(lab) == OTHER and lab.scalar("SELECT work FROM connected_instance") == WORK
    assert lab.scalar("SELECT count(*) FROM audit WHERE event='Смена рабочего канала'") == 1
    with pytest.raises(Problem) as e:
        await api(lab, session, body)
    assert e.value.status == 409
    lab.run(connected.bind, lab.links)
    connected.check_routes(lab.store.path, lab.links)
    assert active(lab) == OTHER
    assert lab.run(bot_queue.linked, BOTID)
    with pytest.raises(ValueError):
        connected.check_routes(lab.store.path, replace(lab.links, work_channels=()))
    with pytest.raises(ValueError):
        connected.check_routes(lab.store.path, replace(lab.links, work=OTHER))
    lab.sql(
        "UPDATE report_settings SET body=json_set(body,'$.work',?) WHERE scope='work-route'", HISTORY
    )
    with pytest.raises(ValueError):
        active(lab)
    lab.bot.send_message.assert_not_called()


async def test_preserve_history_move_open_and_edit_existing_card_when_returning(lab):
    session = setup(lab)
    closed = booked(lab)
    current = booked(lab)
    await lab.all()
    first = msg(lab, WORK, current)
    lab.sql("UPDATE bookings SET closed_at=?,status='closed' WHERE id=?", lab.now, closed)
    old_digest = lab.as_user(SENIOR, reports.preview, "today")
    history = lab.scalar("SELECT count(*) FROM channel_sim WHERE target='history'")
    view = await api(lab, session)
    assert view["active"] == 1
    lab.bot.messages.clear()
    await api(lab, session, await select(lab, session))
    with pytest.raises(Problem) as e:
        lab.as_user(
            SENIOR,
            reports.command,
            "POST",
            ["publish"],
            {"period": "today", "token": old_digest["token"], "confirm": True},
        )
    assert e.value.status == 409
    assert not lab.run(bot_links.channel_url, current)
    assert lab.as_user(ADMIN, reports.read, ["channel"])["cards"] == []
    lab.run(reports_channel.cards)
    lab.run(reports_channel.cards)
    await lab.all()
    assert [v[0] for v in lab.bot.messages] == [OTHER]
    second = msg(lab, OTHER, current)
    assert lab.run(bot_links.channel_url, current) == f"https://t.me/c/171717/{second}"
    assert not lab.scalar("SELECT count(*) FROM bot_cards WHERE booking=? AND chat=?", closed, OTHER)
    assert lab.scalar("SELECT count(*) FROM channel_sim WHERE target='history'") == history
    assert [c["number"] for c in lab.as_user(ADMIN, reports.read, ["channel"])["cards"]] == [current]
    lab.bot.messages.clear()
    await api(lab, session, await select(lab, session, 0))
    lab.run(reports_channel.cards)
    await lab.all()
    lab.run(reports_channel.cards)
    await lab.all()
    assert [(chat, meta["edit"]) for chat, _, meta in lab.bot.messages] == [(WORK, first)]
    assert msg(lab, OTHER, current) == second and msg(lab, WORK, current) == first
    lab.bot.messages.clear()
    lab.as_user(ADMIN, card_version, current)
    lab.sql("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", lab.now, current)
    lab.run(reports_channel.cards)
    await lab.all()
    assert {v[0] for v in lab.bot.messages} == {WORK, HISTORY}
    assert [meta["edit"] for chat, _, meta in lab.bot.messages if chat == WORK] == [first]


@pytest.mark.parametrize("who", [USER, ADMIN])
async def test_only_senior_may_view_or_change(lab, who):
    senior = setup(lab)
    body = await select(lab, senior)
    session = setup(lab, who)
    for payload in [None, body]:
        with pytest.raises(Problem) as e:
            await api(lab, session, payload)
        assert e.value.status == 403
    lab.bot.get_chat.assert_not_called()
    assert active(lab) == WORK


async def test_selection_is_explicit_bound_to_current_appointments_and_no_arbitrary_receiver(lab):
    session = setup(lab)
    body = await select(lab, session)
    for delta in [
        {"target": OTHER},
        {"target": str(OTHER)},
        {"target": "unknown"},
        {"confirm": 1},
        {"confirm": False},
        {"token": "old"},
        {"id": OTHER},
    ]:
        with pytest.raises(Problem):
            await api(lab, session, {**body, **delta})
    lab.run(fixture_booking, lab.ids[USER])
    with pytest.raises(Problem) as e:
        await api(lab, session, body)
    assert e.value.status == 409
    assert active(lab) == WORK
    lab.bot.get_chat.assert_not_called()


@pytest.mark.parametrize("error", ["public", "not_channel", "read_only", "timeout", "wrong", "aliases"])
async def test_changed_telegram_permissions_block_switch(lab, error):
    session = setup(lab)

    def chat(n):
        if error == "timeout":
            raise TimeoutError
        return NS(
            id=WORK if error == "wrong" else n,
            type="group" if error == "not_channel" else "channel",
            username="test" if error == "public" else None,
            active_usernames=["public"] if error == "aliases" else [],
        )

    lab.bot.get_chat.side_effect = chat
    lab.bot.get_chat_member.return_value = NS(can_post_messages=error != "read_only")
    with pytest.raises(Problem) as e:
        await api(lab, session, await select(lab, session))
    assert e.value.status == 503 and active(lab) == WORK
    assert not lab.scalar("SELECT count(*) FROM report_settings WHERE scope='work-route'")
    lab.bot.send_message.assert_not_called()


@pytest.mark.parametrize("event", ["rights", "booking", "cleanup", "session", "stop"])
async def test_recheck_after_await_and_never_hold_writer(lab, event):
    session = setup(lab)

    async def during_check(n):
        if event == "rights":
            await lab.store.call(
                lambda c: (
                    c.sql("UPDATE grants SET staff='none' WHERE user_id=?", lab.ids[SENIOR]).rowcount
                )
            )
        if event == "booking":
            await lab.store.call(fixture_booking, lab.ids[USER])
        if event == "cleanup":
            add_check(lab)
        if event == "session":
            lab.sql("DELETE FROM sessions")
        if event == "stop":
            lab.gateway.live = False
        return NS(id=n, type="channel", username=None)

    lab.bot.get_chat.side_effect = during_check
    with pytest.raises(Problem) as e:
        await api(lab, session, await select(lab, session))
    assert e.value.status in {409, 403, 401}
    assert active(lab) == WORK


def add_check(lab):
    lab.sql(
        "INSERT INTO staff_channel_checks(user_id,created,actor,generation) VALUES(?,?,?,1)",
        lab.ids[ADMIN],
        lab.now,
        lab.ids[SENIOR],
    )


async def test_no_old_jobs_or_checks_cross_the_cutover(lab):
    session = setup(lab)
    booked(lab)
    info = await api(lab, session)
    assert info["pending"] == 1 and not info["reviews"]
    with pytest.raises(Problem):
        await api(lab, session, await select(lab, session))
    lab.sql("UPDATE bot_delivery SET status='check' WHERE chat=?", WORK)
    assert (await api(lab, session))["reviews"] == 1
    with pytest.raises(Problem):
        await api(lab, session, await select(lab, session))
    lab.sql("UPDATE bot_delivery SET status='waiting' WHERE chat=?", WORK)
    await lab.all()
    assert all(call.args[0] != OTHER for call in lab.bot.get_chat.await_args_list)
    lab.bot.get_chat.reset_mock()
    add_check(lab)
    assert (await api(lab, session))["checks"] == 1
    with pytest.raises(Problem):
        await api(lab, session, await select(lab, session))
    lab.bot.get_chat.assert_not_called()
    lab.sql("UPDATE staff_channel_checks SET done=?", lab.now)
    await api(lab, session, await select(lab, session))
    assert active(lab) == OTHER
