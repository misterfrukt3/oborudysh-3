"""Telegram update and view adapters only. Fake private accounts and channels."""

import pytest
from test_connected import SENIOR, USER, buttons
from test_connected import lab as lab

from app import bot_links, bot_transport, talk


@pytest.mark.parametrize(
    ("kind", "flags", "labels"),
    [
        (
            "626",
            {"arrival": True, "rules": "626"},
            {"Опаздываю": "arrival", "Правила студии 626": "rules"},
        ),
        ("628", {"submit": True, "detail": "work/74"}, {"Сдать студию": "submit"}),
        ("equipment", {"delay": True, "detail": "work/74"}, {"Задерживаюсь": "delay"}),
        ("equipment", {"dispute": True}, {"Сообщить о расхождении": "dispute"}),
    ],
)
def test_private_reminder_targets_include_the_original_draft_version(lab, kind, flags, labels):
    item = {
        "number": 74,
        "displayNo": 2,
        "version": 3,
        "route": "booking/74",
        "chat": "chat/74",
        "kind": kind,
        **flags,
    }
    body = lab.run(bot_links.routes, {"items": [item]}, False)
    kb = bot_transport.markup(body, lab.gateway, private=True)
    by_label = {button.text: button.web_app.url for row in kb.inline_keyboard for button in row}
    for label, action in labels.items():
        assert by_label[label] == f"{lab.gateway.origin}/#visit/74/{action}/3"
    assert lab.gateway.origin + "/#booking/74" in by_label.values()
    if "delay" in flags:
        assert by_label["Перейти к возврату"].endswith("/#work/74")
    channel = bot_transport.markup(body, lab.gateway, private=False)
    assert not any(b.web_app or "visit" in b.url for row in channel.inline_keyboard for b in row)


def test_two_occurrences_never_share_an_action(lab):
    items = [
        {
            "number": n,
            "kind": str(kind),
            "displayNo": 3,
            "version": 4,
            "route": f"booking/{n}",
            "arrival": True,
        }
        for n, kind in [(32, 626), (54, 628)]
    ]
    routes = lab.run(bot_links.routes, {"items": items}, False)
    assert routes["labels"]["visit/32/arrival/4"] == "Опаздываю · 626 №3"
    assert routes["labels"]["visit/54/arrival/4"] == "Опаздываю · 628 №3"


async def test_scorestatus_names_the_last_failure_and_links_to_details(lab):
    lab.sql("""INSERT INTO report_exports(key,kind,ref,sheet,at,state,error,retry)
               VALUES('1','points','132','sample',1,'error','Источник временно занят',10),
                     ('2','points','135','sample',1,'error','Проверь шапку таблицы',12)""")
    # The longest retry delay can belong to the older failure.
    lab.sql("UPDATE report_exports SET error_at=retry, retry=100-retry")
    await lab.accept("/scorestatus", SENIOR)
    await lab.all()
    message = lab.bot.messages[-1]
    assert "Проверь шапку таблицы" in message[1] and "Источник временно занят" not in message[1]
    assert any(b.web_app and b.web_app.url.endswith("/#scores") for b in buttons(message).values())


async def test_connected_mini_app_reply_is_single_and_opens_same_thread(lab):
    req = {"topic": "registration", "text": "Нужно уточнить подразделение", "confirm": True}
    n = lab.as_user(USER, talk.command, "POST", ["ask"], req)["number"]

    def answer(action, text):
        state = lab.scalar("SELECT version FROM talk_threads WHERE id=?", n)
        lab.as_user(
            SENIOR, talk.command, "POST", [str(n)], {"version": state, "action": action, "text": text}
        )

    answer("note", "Личная заметка")
    answer("send", "Напиши название")
    lab.run(talk.tick)
    await lab.all()
    assert await lab.adapter.question()
    assert not await lab.adapter.question()
    msg = lab.bot.messages[-1]
    assert msg[0] == USER and "Напиши название" in msg[1]
    assert buttons(msg)["Ответить"].callback_data == f"qh:reply:{n}"
    assert buttons(msg)["Открыть Оборудыш"].web_app.url.endswith(f"/#talk/{n}")
    await lab.accept("", USER, key=buttons(msg)["Ответить"].callback_data)
    assert await lab.adapter.question()
    await lab.accept("Отдел видео", USER)
    assert await lab.adapter.question()
    confirm = buttons(lab.bot.messages[-1])["Отправить ответ"].callback_data
    await lab.accept("", USER, key=confirm)
    assert await lab.adapter.question()
    lab.run(talk.tick)
    await lab.all()
    assert lab.scalar("SELECT count(*) FROM talk_threads") == 1
    assert (
        lab.scalar(
            "SELECT count(*) FROM talk_messages WHERE source='bot' AND thread=? AND sender=?",
            n,
            lab.ids[USER],
        )
        == 1
    )
    assert sum("Напиши название" in text for _, text, _ in lab.bot.messages) == 1
    assert all("Личная заметка" not in text for _, text, _ in lab.bot.messages)
