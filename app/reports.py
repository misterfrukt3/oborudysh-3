"""Отчёты и начисления. Сетевые запросы выполняются за пределами транзакции."""

from . import (
    access,
    channel_routes,
    reports_alerts,
    reports_channel,
    reports_config,
    reports_export,
    reports_notifications,
    reports_scores,
    reports_stats,
    schedule,
    stock_engine,
)
from . import reports_delivery as delivery
from . import reports_digest as dg
from .booking_core import booking, commit, key
from .common import bad, conflict, digest, hidden, iso, only, packed, require_version, timestamp
from .reports_config import number, options, render
from .reports_scores import award as award

SAMPLES = {
    "new": "Новая заявка",
    "approve": "Согласование",
    "repeat": "Повторное согласование",
    "issue": "Выдача",
    "return": "Возврат",
    "overdue": "Просрочка",
    "studio": "Студия",
    "support": "Обращение",
    "morning": "Утренняя сводка",
    "evening": "Вечерняя сводка",
    "personal": "Личная сводка",
}


def tick(c):
    if access.maintenance(c):
        return
    reports_channel.cards(c)
    reports_notifications.tick(c)
    if not c.links:
        reports_scores.sync(c)


def gate(parts, b):
    if parts and parts[0] in ("inbox", "arrival", "demand"):
        return "member"
    if parts and parts[0] in ("personal", "summary", "digest", "test", "channel", "card"):
        return "admin"
    return "senior"


def preview(c, period):
    body = dg.common(c, dg.snapshot(c), period)
    return {
        **body,
        "token": digest(packed([c.uid, body, c.work_channel, channel_routes.cutover(c)[0]])),
    }


def read(c, parts):
    access.allow(c, gate(parts, {}))
    match parts:
        case ["work-route"]:
            return channel_routes.state(c)
        case ["inbox"]:
            return delivery.inbox(c)
        case ["arrival", n]:
            r = booking(c, n)
            if r["user_id"] != c.uid:
                hidden()

            return {
                "number": r["id"],
                "displayNo": r["ref_no"],
                "label": dg.ref(r),
                "version": r["version"],
                "starts": iso(r["starts"]),
                "ends": iso(r["ends"]),
                "arrival": iso(reports_channel.forecast(r)),
                "available": can_report_arrival(c, r),
            }
        case ["personal"]:
            opt = options(c, "personal", c.uid)
            s = dg.snapshot(c)
            return {**opt, "next": dg.preview_schedule(c, s, c.uid, opt["data"]), "examples": SAMPLES}
        case ["personal", period]:
            return delivery.clean_body(c, dg.personal(c, dg.snapshot(c), c.uid, period))
        case ["digest"] | ["summary"]:
            return preview(c, "today")
        case ["digest", period] | ["summary", period]:
            return preview(c, period)
        case ["channel"]:
            return {**reports_channel.channel(c), **delivery.inbox(c, True)}
        case ["card", n]:
            booking(c, n)
            if not c.one(
                "SELECT 1 FROM channel_sim WHERE event_key=? AND sent IS NOT NULL", f"work:{n}"
            ):
                hidden()
            return delivery.channel_card(c, key(n))
        case ["reminders"]:
            opt = options(c, "channel")
            return {
                **opt,
                "alerts": reports_alerts.read(c),
                "example": render(opt["data"], "Анна", "Техника №42", "14:00 мск", "Мария"),
            }
        case ["scores"]:
            return reports_scores.journal(c)
        case ["scores", "export", term, first, last, kind, state]:
            from .reports_config import date_id

            q = reports_stats.decode(term, 100).strip().lower()
            records = reports_scores.journal(c)["rows"]
            return reports_export.points(
                [
                    row
                    for row in records
                    if (state == "-" or state == row["state"])
                    and (kind == "-" or kind == row["kind"])
                    and (first == "-" or first <= date_id(timestamp(row["at"])))
                    and (last == "-" or last >= date_id(timestamp(row["at"])))
                    and q
                    in (
                        row["label"]
                        + " "
                        + row["id"]
                        + (" " + row["bookingLabel"] if row["booking"] else "")
                    ).lower()
                ]
            )
        case ["scores", "export"]:
            return reports_export.points(reports_scores.journal(c)["rows"])
        case ["scorestatus"]:
            return {"exchange": reports_scores.status(c)}
        case ["deliveries"] | ["checks"]:
            return {**delivery.diagnostics(c), "exchange": reports_scores.status(c)}
        case ["stats"]:
            return reports_stats.config(c)
        case ["stats", *params]:
            return reports_stats.report(c, params)
        case ["excel", *params]:
            return reports_export.analytics(reports_stats.report(c, params))
    hidden()


def demand(c, b):
    only(b, "model", "quantity", "starts", "ends", "booking")
    mid = key(b.get("model"))
    quantity = number(b.get("quantity"), 1, 999999)
    n = key(b["booking"]) if b.get("booking") is not None else None
    if n:
        row = booking(c, n)
        if row["kind"] != "equipment" or row["closed_at"]:
            hidden()
    starts = timestamp(b.get("starts"))
    ends = timestamp(b.get("ends"))
    stock_engine.period(starts, ends)
    candidate = next(
        (m for m in stock_engine.catalog(c, starts, ends, exclude=n) if m["id"] == mid), None
    )
    if not candidate or not candidate["allowed"]:
        return {}
    missing = quantity - candidate["available"]
    old = c.one(
        """SELECT starts,ends,wanted FROM report_demand WHERE uid=? AND model=? AND booking IS ?
                ORDER BY id DESC LIMIT 1""",
        c.uid,
        mid,
        n,
    )
    if missing > 0 and (not old or tuple(old) != (starts, ends, quantity)):
        c.sql(
            "INSERT INTO report_demand(uid,booking,model,starts,ends,wanted,missing,at) VALUES(?,?,?,?,?,?,?,?)",
            c.uid,
            n,
            mid,
            starts,
            ends,
            quantity,
            missing,
            c.now,
        )
        c.changed()
    return {}


def can_report_arrival(c, row):
    return (
        row["status"] == "approved"
        and c.now < row["ends"]
        and not schedule.closed_studio_bookings(c, [row])
    )


def arrival(c, b):
    only(b, "number", "version", "arrival")
    row = booking(c, b.get("number"))
    if row["user_id"] != c.uid:
        hidden()
    require_version(b, row["version"])
    if not can_report_arrival(c, row):
        conflict("Для этой брони прогноз уже недоступен.")
    when = timestamp(b.get("arrival"))
    if not when or when % 60 or when <= c.now or when <= row["starts"] or when >= row["ends"]:
        bad("Ожидаемое время должно быть позже начала и раньше конца брони.")
    return commit(
        c,
        row,
        "Прогноз прибытия",
        changes={"data": {"arrival": when, "arrivalFor": [row["kind"], row["starts"], row["ends"]]}},
        detail={"arrival": when},
    )


def sample(c, b):
    only(b, "sample")
    selected = b.get("sample")
    if not isinstance(selected, str) or selected not in SAMPLES:
        bad()
    body = dg.doc("Учебный пример · " + SAMPLES[selected], c.now, "", "")
    example = {
        "new": "Техника №42 · Интервью в 14:00 · требуется решение.",
        "approve": "Техника №42 согласована. Выдача в 14:00, куратор Мария.",
        "repeat": "Техника №42 · нужно повторное согласование. Камеры · 1 → 2. Выдача в 14:00.",
        "issue": "Техника №42 · Выдали камеру №3. Верни к 17:00.",
        "return": "Техника №42 · Принята камера №3. Заявка закрыта.",
        "overdue": "Не вернули камеру №3 к 17:00. Уточни время прибытия.",
        "studio": "Студия 628 №15 · Подкаст с 15:00 до 16:00. Откроет Мария, примет Алексей.",
        "support": "Обращение №15 · Есть новый ответ.",
        "morning": "Выдачи · 14:00 Техника №42 · Мария. Возвраты · 17:00 Техника №42 · Алексей.",
        "evening": "Итоги дня и план на завтра. Свободных задач · 2. Студия 626 · 14:00–15:00.",
        "personal": "14:00 · Техника №42 — выдать. 17:00 · Студия 628 №15 — принять студию.",
    }
    body["items"] = [dg.entry("sample", "Пример без отправки участникам", example[selected])]
    if selected == "personal" and access.rights(c)["senior"]:
        body["items"].append(
            dg.entry("senior", "Общая очередь старших", "Анкеты на проверке · 3", senior=True)
        )
    return body


def test_message(c, b):
    return delivery.deliver(c, "test", c.uid, sample(c, b))


def command(c, method, parts, b):
    access.allow(c, gate(parts, b))
    match method, parts:
        case "POST", ["arrival"]:
            return arrival(c, b)
        case "POST", ["demand"]:
            return demand(c, b)
        case "PUT", ["personal"]:
            return reports_config.save(c, "personal", b)
        case "PUT", ["work-route"]:
            return channel_routes.change(c, b)
        case "PUT", ["reminders"]:
            return reports_config.save(c, "channel", b)
        case "PUT", ["alerts"]:
            return reports_alerts.save(c, b)
        case "PUT", ["rates"]:
            return reports_config.save(c, "rates", b)
        case "POST", ["personal"]:
            only(b, "period")
            body = dg.personal(c, dg.snapshot(c), c.uid, b.get("period"))
            return delivery.deliver(c, "manual", c.uid, body)
        case "POST", ["summary" | "digest"]:
            only(b, "period")
            return delivery.deliver(c, "manual", c.uid, dg.common(c, dg.snapshot(c), b.get("period")))
        case "POST", ["publish"]:
            only(b, "period", "token", "confirm")
            if c.links and not c.links.work:
                conflict("Рабочий канал не подключён.")
            body = preview(c, b.get("period"))
            if b.get("confirm") is not True:
                bad("Подтверди публикацию в канал.")
            if b.get("token") != body.pop("token"):
                conflict("Сводка изменилась. Посмотри её ещё раз.")
            return delivery.deliver(c, "publish", None, body)
        case "POST", ["test"]:
            return test_message(c, b)
        case "POST", ["template"]:
            only(b, "data")
            data = b.get("data")
            reports_config.validate(data, reports_config.CHANNEL, "channel")
            body = dg.doc("Проверка шаблона", c.now, "", "")
            body["items"] = [
                dg.entry("example", "Пример", render(data, "Анна", "Техника №42", "14:00 мск", "Мария"))
            ]
            return delivery.deliver(c, "test", c.uid, body, audience="senior")
        case "POST", ["correction"]:
            return reports_scores.correct(c, b)
        case "POST", ["scoresync"]:
            only(b)
            if c.links:
                from .bot_exchange import request

                return request(c, "scoresync")
            return reports_scores.sync(c, True)
        case "POST", ["deliveries", n]:
            only(b, "delivered")
            if type(b.get("delivered")) is not bool:
                bad()
            return delivery.verify(c, key(n), b["delivered"])
        case "POST", ["transport", n]:
            from .bot_review import resolve

            return resolve(c, key(n), b)
        case "POST", ["remove-card", n]:
            only(b, "generation")
            return reports_channel.remove(c, key(n), number(b.get("generation"), 1, 1000000000))
        case "POST", ["brief", *params]:
            only(b)
            return delivery.deliver(
                c,
                "manual",
                c.uid,
                reports_stats.brief(reports_stats.report(c, params)),
                audience="senior",
            )
    hidden()
