"""Общие проверки передачи. Вызываются внутри транзакции service.execute."""

import json
import re
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from . import access, schedule
from . import booking_core as core
from .common import bad, conflict, deny, hidden, iso, names, only, packed

MOSCOW = ZoneInfo("Europe/Moscow")
EVENTS = {
    "issue": "Выдача",
    "extra": "Довыдача",
    "exchange": "Обмен",
    "receive": "Приём",
    "open": "Открытие студии",
    "permit": "Разрешение на сдачу",
    "revoke": "Разрешение отозвано",
    "submit": "Самостоятельная сдача",
    "studio": "Приём студии",
    "review": "Решение по составу",
    "offer": "Предложена замена",
    "withdraw": "Замена отозвана",
    "accept": "Замена согласована",
    "refuse": "Отказ от замены",
    "resolve": "Решение по проблеме",
    "reopen": "Проблема открыта повторно",
    "part": "Возврат принадлежности",
    "relocate": "Уточнён держатель",
    "foreign": "Различие номеров",
    "eta": "Ожидаемое время возврата",
    "handover": "Подтверждение номера",
}
ISSUES = {
    "damage": "Механическое повреждение",
    "fault": "Неисправность",
    "missing": "Отсутствует",
    "incomplete": "Неполная комплектация",
    "mismatch": "Различие номеров",
    "dirt": "Загрязнение",
    "other": "Другое",
    "studio": "Проблема студии",
    "foreign": "Различие номеров",
}
VERDICTS = {
    "clear": "Проблема не подтвердилась",
    "minor": "Не мешает работе",
    "repair": "Требуется ремонт",
    "lost": "Потеряно",
    "wait": "Ждём недостающую часть",
    "inspect": "Дополнительная проверка",
    "reopen": "Проверить повторно",
    "handover": "Изменён держатель",
    "found": "Вещь найдена",
}


def nth(x):
    if type(x) is not int or not 0 < x < 2**53:
        bad("Проверь номер.")
    return x


def positive(s):
    if not re.fullmatch(r"[1-9]\d{0,14}", s, flags=re.ASCII):
        hidden()
    return int(s)


def text(value, limit=500, required=False):
    if (
        not isinstance(value, str)
        or len(value.encode("utf-16-le")) // 2 > limit
        or any(ord(x) < 32 and x not in "\n\r\t" for x in value)
    ):
        bad(f"Нужен текст длиной до {limit} символов.")
    val = value.strip()
    if required and not val:
        bad("Заполни обязательное поле.")
    return val


def ids(x, *, allow_empty=False, maximum=1000):
    if (
        not isinstance(x, list)
        or (not x and not allow_empty)
        or len(x) > maximum
        or len({nth(n) for n in x}) != len(x)
    ):
        bad("Проверь выбранные позиции. Номер можно отметить только один раз.")
    return x


def expect(b, *keys):
    only(b, "version", "action", *keys)


def when(t):
    return datetime.fromtimestamp(t, MOSCOW).strftime("%d.%m.%Y в %H:%M мск")


def person(c, uid):
    return person_name(c.user(uid)) if uid else ""


def person_name(u):
    return names(json.loads(u["profile"] or "{}")) or u["first_name"] or "Участник"


def data(row):
    return json.loads(row["data"])


def holds(c, number):
    return [
        dict(h)
        for h in c.all(
            """SELECT h.*,u.model_id,u.number,m.name,m.numbered,m.guide,m.guide_url
        FROM holdings h JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id
        WHERE h.booking_id=? AND h.received IS NULL ORDER BY u.model_id,u.number""",
            number,
        )
    ]


def items_of(rows):
    return dict(Counter(str(h["model_id"]) for h in rows))


def display(h):
    return h["name"] + (f" №{h['number']}" if h["numbered"] else "")


def public_piece(h, *, staff=False):
    cfg = data(h)
    # При переносе подтверждается номер. Материалы прежнего получателя остаются в его заявке.
    foreign = bool(cfg.get("originalBooking"))
    return {
        "unit": h["unit_id"],
        "model": h["model_id"],
        "name": cfg.get("name", h["name"]),
        "number": cfg.get("number", h["number"]) if h["numbered"] else None,
        "issued": iso(h["issued"]),
        "guide": h["guide"],
        "guideUrl": h["guide_url"],
        "contents": cfg.get("contents", ""),
        "pinned": cfg.get("pinned", ""),
        "pinnedPhoto": cfg.get("pinnedPhoto", ""),
        "left": cfg.get("left", "") if staff or not foreign else "",
        "condition": cfg.get("condition", "") if staff or not foreign else "",
        "photos": [] if foreign else cfg.get("photos", []),
    }


def describe(rows):
    counts = Counter(display(h) for h in rows)
    return ", ".join(s + (f" × {n}" if n > 1 else "") for s, n in counts.items()) or "нет"


def valid_permit(c, row):
    p = data(row).get("permit")
    return p if p and p["until"] > c.now and row["status"] == "issued" else None


def assigned(c, row, slot):
    return access.rights(c)["admin"] and (
        core.assigned(row, slot) == c.uid or access.rights(c)["senior"]
    )


def allowed(c, row, action):
    """A status check shared by button visibility, upload and final confirmation."""
    d = data(row)
    equip = row["kind"] == "equipment"
    if action in ("submit", "accept", "refuse", "eta", "handover"):
        if row["user_id"] != c.uid:
            deny()
    elif action in ("resolve", "reopen"):
        access.allow(c, "senior")
        return
    elif action in ("permit", "revoke"):
        access.allow(c, "admin")
        # При разделении визитов общего куратора нет. Разрешение относится к приёму.
        curator = core.assigned(row, "receiver")
        if c.uid != curator and not access.rights(c)["senior"]:
            deny()
        if action == "permit" and "receiver" in d.get("reconfirm", []):
            conflict("Сначала подтверди назначение на новое время.")
    elif action == "review":
        access.allow(c, "admin")
        curator = core.assigned(row, "receiver")
        if c.uid == row["user_id"] or (curator and c.uid != curator and not access.rights(c)["senior"]):
            deny()
    else:
        access.allow(c, "admin")
        # После выдачи opener хранит прошлый визит. Для всех дальнейших действий
        # отвечает текущий куратор приёма, включая передачу коллегам после отзыва.
        slot = "opener" if action in ("open", "issue", "offer", "withdraw") else "receiver"
        if not assigned(c, row, slot):
            deny()
        if slot in d.get("reconfirm", []):
            conflict("Сначала подтверди назначение на новое время.")
    if row["closed_at"] is not None:
        conflict("Бронь уже завершена.")
    if action == "handover":
        if not equip or row["status"] not in ("issued", "problem"):
            conflict()
        return
    if action == "review":
        if not equip or row["status"] not in ("issued", "returned", "problem"):
            conflict()
        return
    if action in ("issue", "offer", "accept", "refuse", "withdraw", "open"):
        if (
            equip == (action == "open")
            or row["status"] != "approved"
            or not row["approved_by"]
            or not row["approved_at"]
            or row["issue_at"] is not None
        ):
            conflict("Требуется действующее согласование.")
        if action in ("accept", "refuse", "withdraw") and not d.get("replacement"):
            conflict("Предложение уже не действует.")
        if action in ("withdraw", "refuse"):
            return
        if c.one("SELECT 1 FROM schedule_offers WHERE booking_id=?", row["id"]):
            if action == "open":
                conflict("Сначала обсуди с автором перенос в карточке брони.")
            conflict("В карточке заявки согласуйте перенос или договоритесь оставить исходное время.")
        if d.get("reconfirm"):
            conflict("Сначала подтвердите назначения на новое время.")
        if row["ends"] <= c.now:
            conflict("Срок этой брони истёк. Проверь время.")
        if action == "open":
            if c.now < row["starts"]:
                conflict("Время студии ещё не наступило.")
            from .work_cases import blocked_needs

            schedule.check_studio_opening(c, row)
            if set(d.get("needs", [])) & blocked_needs(c, row["kind"]):
                conflict("Часть подготовки недоступна. Свяжись с автором.")
            return
    if action in ("issue", "offer", "accept", "extra", "exchange"):
        curator = core.assigned(row, "receiver" if action in ("extra", "exchange") else "opener")
        if not equip or not curator or not access.rights(c, c.user(curator))["admin"]:
            conflict("Для выдачи нужен действующий куратор.")
        if not access.rights(c, c.user(row["user_id"]))["member"] or any(
            r["scope"] in {"all", "equipment"} for r in access.restrictions(c, row["user_id"])
        ):
            conflict("У получателя нет доступа к технике. Проверь профиль.")
        if action in ("extra", "exchange") and (row["status"] != "issued" or c.now >= row["ends"]):
            conflict("Выдать ещё можно только до срока возврата. Проверь статус.")
        if action in ("issue", "extra", "exchange"):
            schedule.actual(c, "issue")
        if action == "exchange":
            schedule.actual(c, "receive")
        return
    if action == "studio":
        if equip or row["status"] != "returned" or not row["submitted_at"]:
            conflict("Ожидаем фото от автора брони.")
        return
    if action == "submit":
        if equip:
            if not valid_permit(c, row):
                conflict("Сначала получи действующее разрешение на самостоятельную сдачу.")
            schedule.actual(c, "receive")
        elif (
            row["starts"] > c.now
            or row["status"] not in ("issued", "approved")
            or not row["approved_by"]
        ):
            conflict("Проверь время и статус брони студии.")
        return
    if not equip:
        conflict("Это действие доступно только для техники.")
    if action in ("permit", "revoke", "eta") and row["status"] == "issued":
        if action == "revoke" and not valid_permit(c, row):
            conflict("Разрешение уже не действует.")
        return
    if action == "part" and row["status"] in ("problem", "issued", "returned"):
        schedule.actual(c, "receive")
        return
    if action == "receive" and row["status"] in ("issued", "returned"):
        schedule.actual(c, "receive")
        return
    conflict("Действие сейчас недоступно. Проверь статус заявки.")


def state(c, row, held):
    if held:
        return "issued"
    open_case = c.one("SELECT 1 FROM work_cases WHERE booking_id=? AND resolved IS NULL", row["id"])
    review = c.one("SELECT 1 FROM work_reviews WHERE booking_id=? AND state='pending'", row["id"])
    return "problem" if open_case or review else "closed"


def operation(c, row, action, *, changes=None, details=None, message=None, photos=(), review=False):
    """The local channel derives its primary card from bookings. Events remain immutable."""
    n = row["id"]
    version = row["version"] + 1
    changes = changes or {}
    details = details or {}
    if changes.get("status") == "closed":
        changes["closed_at"] = c.now
    title = EVENTS[action]
    if action == "receive" and changes.get("items"):
        title = "Частичный возврат"
    kind = "Оборудование" if row["kind"] == "equipment" else "Студия" + row["kind"]
    details = {
        **details,
        "tag": f"#{kind}_{row['ref_no']} #{kind} #" + title.title().replace(" ", ""),
        "photos": list(photos),
    }
    c.sql(
        "INSERT INTO work_events VALUES(?,?,?,?,?,?)", n, version, action, c.uid, c.now, packed(details)
    )
    if review:
        c.sql("INSERT INTO work_reviews(booking_id,version) VALUES (?,?)", n, version)
        recipient = core.assigned(row, "receiver")
        if recipient and recipient != row["user_id"] and access.rights(c, c.user(recipient))["admin"]:
            c.notify(
                f"work-review:{n}:{version}",
                recipient,
                f"{core.booking_label(row)}. Нужно повторно согласовать состав. {details['summary']} Срок возврата {when(row['ends'])}.",
                f"work/{n}",
                staff="admin",
            )
        else:
            c.seniors(
                f"work-review:{n}:{version}",
                f"{core.booking_label(row)}. Нужно согласовать состав. {details['summary']}",
                f"work/{n}",
            )
    for photo in photos:
        updated = c.sql(
            """UPDATE work_photos SET attached=? WHERE id=? AND booking_id=? AND owner=? AND attached IS NULL""",
            version,
            photo,
            n,
            c.uid,
        )
        if updated.rowcount != 1:
            conflict("Снимок уже использован. Обнови список.")
    return core.commit(c, row, title, changes=changes, detail=details, message=message)
