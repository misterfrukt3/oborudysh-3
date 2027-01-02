"""One Telegram send/edit per committed claim. Payloads are rebuilt from authorised data."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    LinkPreviewOptions,
    WebAppInfo,
)
from aiogram.types.input_file import BufferedInputFile

from . import access, bot_commands, bot_links, reports_channel, reports_delivery, tasks, work_retention
from . import bot_queue as queue
from .booking_core import current_notice, name
from .common import Problem, packed, units
from .schedule import fmt

LABELS = {
    "booking": "Открыть бронь",
    "chat": "Перейти в чат",
    "talk": "Открыть обращение",
    "work": "Открыть передачу",
    "review": "Открыть анкету",
    "amend": "Изменить",
    "problems": "Разобрать проблему",
    "people": "Открыть профиль",
    "orders": "Очередь",
    "day": "Расписание",
    "tasks": "Задачи",
    "scores": "Баллы",
    "deliveries": "Проверить отправку",
    "sync": "Сверка участников",
    "arrive": "Сообщить время",
}


def excerpt(text, limit):
    if units(text) <= limit:
        return text
    # Prevent silent loss in the message: full fields remain in the authenticated card.
    tail = "…\nПодробности в приложении."
    prefix = text.encode("utf-16-le")[: (limit - units(tail)) * 2].decode("utf-16-le", errors="ignore")
    return prefix.rstrip() + tail


def markup(payload, gateway, *, private):
    rows = [
        [InlineKeyboardButton(text=label, callback_data=callback)]
        for label, callback in payload.get("buttons", [])
    ]
    seen = set()
    for route in [payload.get("route", ""), *payload.get("routes", [])]:
        if (
            not route
            or route in seen
            or not re.fullmatch(r"[a-z][A-Za-z0-9_-]*(?:/[a-zA-Z0-9_-]+){0,4}", route)
        ):
            continue
        kind, _, number = route.partition("/")
        label = bot_links.PAGES.get(route, LABELS.get(kind, "Открыть Оборудыш"))
        if route in payload.get("labels", {}):
            label = payload["labels"][route]
        channel = payload.get("workLinks", {}).get(route)
        app_label = "В приложении" if channel else label
        if private:
            button = InlineKeyboardButton(
                text=app_label, web_app=WebAppInfo(url=gateway.origin + "/#" + route)
            )
        else:
            from .telegram import link_target

            if link_target(kind, number) is not None:
                token = f"{kind}_{number}"
            elif bot_links.page(route):
                token = "go_" + route.replace("/", "_")
            else:
                continue
            button = InlineKeyboardButton(
                text=app_label, url=f"https://t.me/{gateway.bot_name}?start={token}"
            )
        rows.append([InlineKeyboardButton(text=label, url=channel), button] if channel else [button])
        seen.add(route)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def render_report(c, row, data, *, record=True):
    from . import reports_notifications

    p = c.one(
        """SELECT p.*,r.uid,r.mode,r.expires,r.due FROM report_parts p JOIN report_runs r ON r.key=p.run
               WHERE p.id=? AND p.state='waiting' AND r.expires>?""",
        data["part"],
        c.now,
    )
    if not p or not p["body"]:
        return None
    if (p["uid"] is not None and row["owner"] != p["uid"]) or (
        p["uid"] is None and (not c.links or row["chat"] != c.work_channel)
    ):
        return None
    body = reports_notifications.current(c, p)
    if not body:
        return None
    if p["uid"]:
        if p["uid"] != c.uid or not access.rights(c).get(p["audience"]):
            return None
        clean = reports_delivery.clean_body(c, body)
        valid_keys = {item["key"] for item in clean["items"]}
        body["items"] = [i for i in body["items"] if i["key"] in valid_keys]
        if "decisionRoute" not in clean:
            body.pop("decisionRoute", None)
    items = []
    for item in body["items"]:
        if item.get("number") and "version" in item:
            booking = c.one("SELECT version,user_id FROM bookings WHERE id=?", item["number"])
            if not booking or booking["version"] != item["version"]:
                continue
            if p["uid"] and not access.rights(c)["admin"] and booking["user_id"] != c.uid:
                continue
        if item.get("events") and all(reports_delivery.seen(c, key) for key in item["events"]):
            continue
        items.append(item)
    if not items:
        return None
    body["items"] = items
    if record:
        c.sql(
            "UPDATE report_parts SET attempts=attempts+1,body=?,keys_json=? WHERE id=?",
            packed(body),
            packed(reports_delivery.part_keys(items)),
            p["id"],
        )
    return {
        "text": bot_commands.summary(body),
        **bot_links.routes(c, body, not p["uid"] or access.rights(c)["admin"]),
    }


def render_card(c, row, data):
    from . import reports_alerts

    b = c.one("SELECT * FROM bookings WHERE id=?", data["number"])
    if not b or b["version"] != data["version"] or row["chat"] not in (c.work_channel, c.links.history):
        return None
    old = c.one("SELECT * FROM bot_cards WHERE booking=? AND chat=?", b["id"], row["chat"])
    history = row["chat"] == c.links.history
    change = reports_alerts.observe(c, b) if not history else None
    if data.get("alert", 0) != (change["revision"] if change else 0):
        return None
    if (
        old
        and (
            old["version"] > b["version"] or (old["version"] == b["version"] and not data.get("route"))
        )
        and not (change and change["posted"] < change["revision"])
    ):
        return None
    card = reports_channel.card(c, b, for_history=history)
    generation = (old["generation"] if old else 1) + int(data.get("replace", False))
    if not history:
        card["link"] = f"work:{b['id']}:{generation}"
    content = [
        f"{card['title']} · {card['status']}",
        card["next"],
        *card["warnings"],
        "",
        *card["lines"],
    ]
    return {
        "text": card["tags"] + "\n" + "\n".join(content),
        "route": card["route"],
        "routes": [] if history else [card["chat"], card["work"]],
        "edit": old["message"] if old and not data.get("replace") else None,
        "generation": generation,
        "card": card,
    }


def render_history(c, row, data):
    if row["chat"] != c.links.history:
        return None
    event = c.one(
        "SELECT * FROM channel_sim WHERE target='history' AND event_key=? AND sent IS NULL", data["key"]
    )
    if not event:
        return None
    ev = json.loads(event["body"])
    n = ev["number"]
    details = ev.get("detail", {})
    lines = [ev["tags"], f"{ev['event']} · {fmt(event['created'])}"]
    receipt = ev.get("kind") == "equipment" and ev["event"] in ("Приём", "Частичный возврат")
    if ev.get("actor"):
        label = "Сотрудник" if receipt else "Сотрудник или автор"
        lines.append(f"{label} · " + (name(c, ev["actor"]) or "Участник"))
    if receipt and details.get("mode") in ("personal", "self"):
        method = "Самостоятельная сдача" if details["mode"] == "self" else "Личная передача"
        author = details.get("photoAuthor")
        person = name(c, author) if type(author) is int else None
        lines.append("Способ возврата · " + method)
        lines.append("Автор фото · " + (person or "Участник"))
    # Keep private receipt notes and discrepancy details in the booking.
    fields = ("summary",) if receipt else ("summary", "reason", "note")
    for field in fields:
        if isinstance(details.get(field), str) and details[field]:
            lines.append(details[field])
    if details.get("teamUnavailable"):
        lines.append("Команда недоступна")
    output = {"route": f"booking/{n}"}
    if "photo" in ev:
        if work_retention.expired(c, n, ev["photo"]):
            return None
        photo = c.one(
            """SELECT * FROM work_photos WHERE id=? AND booking_id=? AND attached IS NOT NULL""",
            ev["photo"],
            n,
        )
        if not photo or hashlib.sha256(photo["picture"]).hexdigest() != photo["fingerprint"]:
            raise ValueError("Photo unavailable")
        lines.append("Фото · " + (name(c, photo["owner"]) or "Участник"))
        output["photo"] = photo["picture"]
    output["text"] = "\n".join(lines)
    return output


def render_talk(c, row, data):
    from .talk_delivery import permitted

    d = c.one(
        """SELECT d.* FROM talk_delivery d LEFT JOIN talk_messages m ON d.message=m.id
               WHERE d.id=? AND d.event_key=? AND d.recipient=? AND d.delivered IS NULL
               AND (d.message IS NULL OR (m.thread=d.thread AND m.private=0))""",
        data["id"],
        data["key"],
        c.uid,
    )
    if not d:
        return None
    t = c.one("SELECT * FROM talk_threads WHERE id=?", d["thread"])
    if not t or not permitted(c, t, d):
        return None
    route = "chat/" + str(t["booking_id"]) if t["booking_id"] else "talk/" + str(t["id"])
    c.sql("UPDATE talk_delivery SET attempts=attempts+1 WHERE id=?", d["id"])
    return {"text": d["body"], "route": route}


def render_broadcast(c, row, data):
    from .talk_broadcast import booking_refs, matches_recipient

    batch = c.one(
        """SELECT b.* FROM talk_broadcasts b JOIN talk_recipients r ON r.batch=b.id
                   WHERE b.id=? AND b.sent IS NOT NULL AND r.recipient=? AND r.delivered IS NULL""",
        data["batch"],
        c.uid,
    )
    if not batch or not access.rights(c, c.user(batch["actor"]))["senior"]:
        return None
    body = json.loads(batch["data"])
    f = body["filters"]
    if (
        not matches_recipient(c, c.uid, f)
        or c.uid in json.loads(batch["excluded"])
        or ("booking" in f and body.get("bookingRefs") != booking_refs(c, f["booking"]))
    ):
        return None
    from . import broadcast_media

    return broadcast_media.payload(c, batch, body, row, data)


def render(c, row):
    if not queue.valid(c, row):
        return None
    data = json.loads(row["body"])
    kind = row["kind"]
    if kind == "chatid":
        return {"text": f"ID этого чата · {row['chat']}"}
    if kind == "reply":
        if data.get("preview"):
            from .reports import preview

            period, token = data.pop("preview")
            if preview(c, period)["token"] != token:
                return {"text": "Сводка изменилась. Запроси /digest ещё раз."}
        return data
    if not c.links:
        return None
    if kind == "report":
        return render_report(c, row, data)
    if kind == "card":
        return render_card(c, row, data)
    if kind == "history":
        return render_history(c, row, data)
    if kind == "talk":
        return render_talk(c, row, data)
    if kind == "broadcast":
        return render_broadcast(c, row, data)
    if kind == "notice":
        job = c.one(
            """SELECT * FROM outbox WHERE id=? AND recipient=? AND event_key=?
                     AND discarded IS NULL AND delivered IS NULL""",
            data["id"],
            c.uid,
            data["key"],
        )
        if job and current_notice(c, job) and tasks.before_delivery(c, job):
            return bot_links.direct(c, job) or {"text": job["message"], "route": job["route"]}
    return None


def claim(c, bot_id):
    if not queue.linked(c, bot_id):
        return None
    queue.reclaim(c)
    paused = bool(access.maintenance(c))
    channels_blocked = bool(c.one("SELECT 1 FROM staff_channel_checks WHERE done IS NULL LIMIT 1"))
    for row in c.all(
        """SELECT d.* FROM bot_delivery d WHERE d.status='waiting' AND d.not_before<=?
           AND d.kind NOT IN ('question','welcome')
           AND (?=1 OR d.kind!='notice')
           AND (?=0 OR d.kind='chatid' OR (d.kind='reply' AND d.gate='guest'))
           AND (?=0 OR d.chat>0 OR d.kind='chatid')
           AND NOT EXISTS(SELECT 1 FROM telegram_welcome w WHERE w.telegram_id=d.chat
                           AND w.delivered IS NULL AND w.discarded IS NULL)
           AND NOT EXISTS(SELECT 1 FROM bot_delivery h WHERE h.chat=d.chat AND h.id<d.id
                           AND h.status IN ('sending','waiting') AND h.kind NOT IN ('question','welcome'))
           ORDER BY d.id LIMIT 30""",
        c.now,
        bool(c.links),
        paused,
        channels_blocked,
    ):
        try:
            payload = render(c, row)
        except Problem:
            payload = None
        except ValueError:
            queue.failure(c, row, "Приложение не смогло подготовить вложение.")
            continue
        if not payload:
            queue.skip(c, row)
            continue
        c.sql(
            "UPDATE bot_delivery SET status='sending',claimed=?,attempts=attempts+1 WHERE id=?",
            c.now,
            row["id"],
        )
        if row["kind"] == "notice":
            if reminder := payload.get("reminder"):
                c.sql(
                    "UPDATE bot_delivery SET body=json_set(body,'$.reminder',json(?)) WHERE id=?",
                    packed(reminder),
                    row["id"],
                )
            else:
                c.sql(
                    "UPDATE bot_delivery SET body=json_remove(body,'$.reminder') WHERE id=?", row["id"]
                )
        if row["kind"] == "card":
            # Keep the reference only. The actual work card stays in the source ledger.
            c.sql(
                """UPDATE bot_delivery SET body=json_set(body,'$.edit',?,'$.generation',?)
                     WHERE id=?""",
                payload.get("edit"),
                payload["generation"],
                row["id"],
            )
        return dict(row), payload
    return None


def finish(c, job, payload, state, message=None, delay=0):
    row = c.one(
        "SELECT * FROM bot_delivery WHERE id=? AND status='sending' AND attempts=?",
        job["id"],
        job["attempts"] + 1,
    )
    if not row:
        return
    if state == "retry":
        queue.backoff(c, row, delay)
    elif state == "missing":
        # Telegram confirmed that the previous editable message no longer exists.
        # Other errors, including access errors, must never produce a second card.
        c.sql(
            """UPDATE bot_delivery SET body=json_set(body,'$.replace',1),claimed=NULL,
                 status='waiting',not_before=0 WHERE id=?""",
            row["id"],
        )
    elif state == "failed":
        queue.failure(c, row, "Telegram отклонил сообщение. Проверь доступ адресата или канала.")
    elif state == "sent":
        if row["kind"] == "card":
            from .bot_review import confirm_card

            if not confirm_card(c, row, message, payload["card"]):
                queue.check(c, row, "Номер сообщения уже использован. Проверь карточку в канале.")
                return
        queue.close(c, row, "sent", message=message)
        queue.acknowledge(c, row, True)
    else:
        queue.check(c, row, "Ответ Telegram потерян. Проверь доставку вручную.")


async def deliver_one(store, bot, gateway):
    job = await store.call(claim, bot.id)
    if not job:
        return False
    row, payload = job
    chat = row["chat"]
    edit = payload.get("edit")
    state, receipt, delay = "check", None, 0
    requested = False
    try:
        async with asyncio.timeout(25):
            if chat < 0 and row["kind"] != "chatid":
                info = await bot.get_chat(chat)
                if (
                    info.id != chat
                    or info.type != "channel"
                    or info.username
                    or getattr(info, "active_usernames", None)
                ):
                    await store.call(finish, row, payload, "failed")
                    return True
                # Do not let a role change or closure during getChat disclose stale contents.
                if not await store.call(still_valid, row, payload):
                    await store.call(finish, row, payload, "retry", None, 1)
                    return True
            options = markup(payload, gateway, private=chat > 0)
            requested = True
            if pictures := payload.get("pictures"):
                inputs = [
                    BufferedInputFile(raw, filename=f"photo-{index}.jpg")
                    for index, raw in enumerate(pictures, 1)
                ]
                if len(inputs) == 1:
                    answer = await bot.send_photo(
                        chat,
                        inputs[0],
                        caption=payload["text"] or None,
                        protect_content=True,
                        parse_mode=None,
                    )
                else:
                    results = await bot.send_media_group(
                        chat,
                        media=[
                            InputMediaPhoto(
                                media=file,
                                caption=payload["text"] if index == 0 and payload["text"] else None,
                                parse_mode=None,
                            )
                            for index, file in enumerate(inputs)
                        ],
                        protect_content=True,
                    )
                    valid = (
                        len(results) == len(inputs)
                        and all(
                            getattr(getattr(a, "chat", None), "id", None) == chat
                            and type(getattr(a, "message_id", None)) is int
                            and a.message_id > 0
                            for a in results
                        )
                        and len({a.message_id for a in results}) == len(inputs)
                    )
                    answer = results[0] if valid else None
            elif photo := payload.get("photo"):
                answer = await bot.send_photo(
                    chat,
                    BufferedInputFile(photo, filename="return.png"),
                    caption=excerpt(payload["text"], 1000),
                    reply_markup=options,
                    protect_content=True,
                )
            elif edit:
                answer = await bot.edit_message_text(
                    chat_id=chat,
                    message_id=edit,
                    text=excerpt(payload["text"], 4000),
                    reply_markup=options,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            else:
                answer = await bot.send_message(
                    chat,
                    excerpt(payload["text"], 4000),
                    reply_markup=options,
                    protect_content=chat < 0 or row["kind"] == "broadcast",
                    parse_mode=None,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            receipt = getattr(answer, "message_id", None) or (edit if answer is True else None)
            if (
                type(receipt) is int
                and receipt > 0
                and (not edit or receipt == edit)
                and (
                    edit
                    and answer is True
                    or getattr(getattr(answer, "chat", None), "id", None) == chat
                )
            ):
                state = "sent"
    except TelegramRetryAfter as exc:
        state, delay = "retry", exc.retry_after
    except TelegramForbiddenError:
        state = "failed"
    except TelegramBadRequest as exc:
        reason = (exc.message or "").casefold()
        if edit and "message is not modified" in reason:
            state, receipt = "sent", edit
        elif edit and "message to edit not found" in reason:
            state = "missing"
        else:
            state = "failed"
    except TelegramUnauthorizedError:
        await store.call(finish, row, payload, "retry", None, 60)
        raise
    except Exception:
        if not requested:
            state = "retry"
    await store.call(finish, row, payload, state, receipt, delay)
    return True


def still_valid(c, row, payload):
    # Re-render at the last possible moment after the asynchronous channel check.
    if (
        not c.links
        or not queue.linked(c, c.links.bot_id)
        or access.maintenance(c)
        or not queue.valid(c, row)
        or c.one("SELECT 1 FROM staff_channel_checks WHERE done IS NULL LIMIT 1")
    ):
        return False
    if row["kind"] == "card":
        return render_card(c, row, json.loads(row["body"])) == payload
    if row["kind"] == "report":
        return payload == render_report(c, row, json.loads(row["body"]), record=False)
    return True
