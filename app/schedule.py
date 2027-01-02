"""Availability policy. User-entered boundaries have minute precision, Moscow time."""

import json
import re
from datetime import datetime, timedelta, timezone

from . import access
from .booking_core import key, name
from .common import (
    LEVELS,
    Problem,
    bad,
    conflict,
    deny,
    field_errors,
    iso,
    limited,
    only,
    packed,
    require_version,
    strings,
    timestamp,
)

TZ = timezone(timedelta(hours=3))
ROOMS = ("626", "628")
KINDS = ("equipment", *ROOMS)
DAY = 86400
PURPOSES = ("Интервью", "Видео", "Фото", "Подкаст", "Трансляция", "Другое")


def initial():
    regular = "09:00–21:30"

    def base(days):
        return {
            "days": days,
            "quickStep": 30,
            "exceptions": {},
            "mode": "open",
            "reason": "",
            "from": None,
            "until": None,
        }

    def room(hours, needs, info):
        return {
            **base(14),
            "hours": hours,
            "minimum": 30,
            "gap": 15,
            "levels": list(LEVELS),
            "approval": "senior",
            "needs": needs,
            "location": "Учебный корпус · шестой этаж",
            "equipment": info,
            "instructions": "Убери за собой, проверь фон. Сделай снимки помещения и отправь их в своей брони.",
        }

    return {
        "equipment": {**base(7), "duration": 7, "hours": [regular] * 5 + ["09:00–19:00", ""]},
        "626": room(
            ["14:00–21:30"] + [regular] * 4 + ["09:00–19:00", ""],
            ["Хромакей", "Белый фон", "Чёрная ткань", "Помощь Media Tech", "Другое"],
            "Два источника света, фоны и стойки. В учебной версии оснащение условное.",
        ),
        "628": room(
            [regular] * 5 + ["09:00–19:00", "10:00–18:00"],
            ["Белый фон", "Стол", "Помощь Media Tech", "Другое"],
            "Стол, две стойки, белый и синий фон. Условная комплектация для теста.",
        ),
        "priority": {"waiting": 12, "late": 24, "soon": 6},
        "refusals": [
            "Согласуй сроки с командой",
            "В это время невозможно передать оборудование",
            "Нужно уточнить задачу съёмки",
        ],
    }


def prepare_first_opening(c):
    """Only for the first binding of a clean connected installation."""
    if c.one("SELECT 1 FROM rental_config"):
        return
    data = initial()
    for kind in KINDS:
        data[kind].update(mode="pause", reason="Готовим расписание. Приём заявок пока закрыт.")
    for room in ROOMS:
        data[room].update(location="", equipment="", instructions="", needs=[])
    c.sql("INSERT INTO rental_config VALUES(1,1,?)", packed(data))
    c.schedule_config, c.schedule_version = data, 1


def settings(c):
    if not hasattr(c, "schedule_config"):
        row = c.one("SELECT * FROM rental_config")
        c.schedule_config = json.loads(row["data"]) if row else initial()
        for kind in KINDS:
            c.schedule_config[kind].setdefault("quickStep", 30)
        c.schedule_version = row["version"] if row else 0
    return c.schedule_config


def moscow(t):
    return datetime.fromtimestamp(t, TZ)


def fmt(t):
    return moscow(t).strftime("%d.%m.%Y в %H:%M мск")


def midnight(t):
    return (t + 10800) // DAY * DAY - 10800


def parse_day(s):
    if not isinstance(s, str) or not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", s):
        bad("Выбери дату по Москве.")
    return timestamp(s + "T00:00:00+03:00")


def minute(s):
    if not isinstance(s, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", s):
        bad("Введи время от 00:00 до 23:59.")
    return int(s[:2]) * 60 + int(s[3:])


def interval(value):
    pair = re.split(r"\s*[-–—]\s*", value.strip()) if isinstance(value, str) else []
    if len(pair) != 2 or minute(pair[0]) >= minute(pair[1]):
        bad("Проверь часы работы. Укажи, например, 09:00–19:00.")
    return [minute(v) * 60 for v in pair]


def period(b):
    def point(label):
        s = b.get(label)
        t = timestamp(s)
        if not t or t % 60 or moscow_from_string(s).microsecond:
            field_errors({label: "Укажи дату, часы и минуты по Москве."})
        return t

    start, end = point("start"), point("end")
    if end <= start:
        field_errors({"end": "Окончание должно быть позже начала."})
    return start, end


def moscow_from_string(s):
    return datetime.fromisoformat(s).astimezone(TZ)


def check_config(data, previous=None, *, connected=False):
    template = initial()
    only(data, *template)
    if data.keys() != template.keys():
        bad()
    errors = {}
    for k in KINDS:
        s = data[k]
        only(s, *template[k])
        # Older clients omit the suggestion interval. Keep the saved setting.
        s.setdefault("quickStep", (previous or template)[k]["quickStep"])
        if s.keys() != template[k].keys():
            bad()
        for field, lo, hi in (
            ("days", 1, 365),
            ("quickStep", 1, 1440),
            ("duration", 1, 90),
            ("gap", 0, 300),
            ("minimum", 1, 720),
        ):
            if field in s and (type(s[field]) is not int or not lo <= s[field] <= hi):
                errors[k] = f"Проверь числовые настройки раздела. Допустимо от {lo} до {hi}."
        if s["mode"] not in ("open", "pause", "admin"):
            bad()
        limited(s["reason"], 500, "reason", required=s["mode"] != "open")
        a, z = timestamp(s["from"]), timestamp(s["until"])
        if a and z and a >= z:
            errors[k] = "Проверь срок действия режима."
        if not isinstance(s["hours"], list) or len(s["hours"]) != 7:
            bad()
        for h in s["hours"]:
            if h != "":
                interval(h)
        if not isinstance(s["exceptions"], dict) or len(s["exceptions"]) > 400:
            bad()
        for d, exc in s["exceptions"].items():
            parse_day(d)
            only(exc, *(("issue", "receive") if k == "equipment" else ("open",)))
            for value in exc.values():
                if not isinstance(value, str):
                    bad()
                pairs = [interval(v) for v in value.split(",")] if value else []
                if len(pairs) > 12 or any(x[1] >= y[0] for x, y in zip(pairs, pairs[1:], strict=False)):
                    bad("Временные окна должны идти по порядку и не пересекаться.")
        if k in ROOMS:
            if not strings(s["levels"]) or set(s["levels"]) - set(LEVELS) or not s["levels"]:
                bad()
            if s["approval"] not in ("admin", "senior"):
                bad()
            if not strings(s["needs"]) or len(set(s["needs"])) != len(s["needs"]):
                bad()
            # One save covers all three resources. An untouched room must not block
            # opening the others. A timed pause can expire, so it needs full details.
            paused = s["mode"] == "pause" and a is None and z is None
            for f, label in (
                ("location", "Как найти"),
                ("equipment", "Оснащение"),
                ("instructions", "Завершение съёмки"),
            ):
                new_field = connected and previous is not None and not previous[k][f].strip()
                if not limited(s[f], 1200, f, required=not new_field) and not paused:
                    field_errors({f: f"Студия {k}. Заполни поле «{label}»."})
    p = data["priority"]
    if (
        not isinstance(p, dict)
        or p.keys() != template["priority"].keys()
        or any(type(v) is not int or not 1 <= v <= 720 for v in p.values())
        or p["late"] <= p["waiting"]
    ):
        errors["priority"] = "Порог приоритета должен быть позже обычного ожидания."
    if not data["refusals"] or not strings(data["refusals"]):
        errors["refusals"] = "Нужны короткие причины отказа."
    field_errors(errors)


def save(c, b):
    access.allow(c, "senior")
    only(b, "version", "data")
    settings(c)
    require_version(b, c.schedule_version)
    data = b.get("data")
    check_config(data, settings(c), connected=bool(c.links))
    c.sql("INSERT OR REPLACE INTO rental_config VALUES(1,?,?)", c.schedule_version + 1, packed(data))
    c.audit(None, "Изменён график", {"fields": [k for k in data if data[k] != settings(c)[k]]})
    return {"version": c.schedule_version + 1}


def intake_mode(c, kind, *, new=True):
    """Use the same effective mode for a preview and the final booking check."""
    service = access.mode(c, "service")
    if new and service["mode"] == "pause":
        return service
    rule = settings(c)[kind]
    if (timestamp(rule["from"]) or 0) <= c.now < (timestamp(rule["until"]) or 10**12):
        return rule
    return {"mode": "open"}


def permitted(c, kind, user, *, new=True):
    if kind not in KINDS:
        bad()
    rights = access.rights(c, user)
    if not rights["member"]:
        deny()
    if {r["scope"] for r in access.restrictions(c, user["id"])} & {kind, "all"}:
        raise Problem(403, "RESTRICTED", "Оформление ограничено. Причина и срок указаны в профиле.")
    mode = intake_mode(c, kind, new=new)
    if (new and mode["mode"] == "pause") or (mode["mode"] == "admin" and not rights["admin"]):
        conflict(mode["reason"] or "Приём новых заявок приостановлен.")
    rules = settings(c)[kind]
    if (
        kind in ROOMS
        and json.loads(user["profile"])["level"] not in rules["levels"]
        and not rights["admin"]
    ):
        raise Problem(403, "LEVEL", "Эта студия недоступна на твоём уровне.")
    return rights


def windows(c, kind, day, rights, action="open"):
    rule = settings(c)[kind]
    date = moscow(day)
    custom = rule["exceptions"].get(date.date().isoformat(), {})
    fixed = action in custom
    h = custom.get(action, rule["hours"][date.weekday()])
    if not fixed:
        if kind == "equipment" and date.weekday() == 6 and not h and rights["senior"]:
            h = "00:00–23:59"
        if kind == "626" and rights["admin"]:
            if (date.weekday() == 0 and h == "14:00–21:30") or (date.weekday() == 6 and not h):
                h = "09:00–21:30"
    return [(day + a, day + b) for a, b in (interval(v) for v in h.split(","))] if h else []


def studio_open(c, room, start, end, rights):
    return any(a <= start and end <= b for a, b in windows(c, room, midnight(start), rights))


def closed_studio_bookings(c, rows):
    """Current closures, independent of the reservation and its approval.

    Only the booking IDs reach the views. Check the author's hours, even on a
    staff screen, and batch the exceptional 626 access check for a whole list.
    """
    active = [
        row
        for row in rows
        if row["kind"] in ROOMS
        and not row["closed_at"]
        and not row["issue_at"]
        and row["status"] in ("pending", "approved", "correction")
        and row["ends"] > c.now
    ]
    if not active:
        return set()
    closed = {
        r[0]
        for r in c.all(
            """SELECT DISTINCT b.id FROM studio_blocks s JOIN bookings b
                   ON b.kind=s.room AND b.starts<s.ends AND b.ends>s.starts
               WHERE s.removed IS NULL AND s.ends>? AND s.starts<? AND b.closed_at IS NULL
                   AND b.id IN (SELECT value FROM json_each(?))""",
            min(r["starts"] for r in active),
            max(r["ends"] for r in active),
            packed([r["id"] for r in active]),
        )
    }
    exceptions = {}
    for r in active:
        slot = (r["kind"], r["starts"], r["ends"])
        if r["id"] in closed or studio_open(c, *slot, {"admin": False}):
            continue
        if r["kind"] == "626" and studio_open(c, *slot, {"admin": True}):
            exceptions[r["id"]] = r["user_id"]
        else:
            closed.add(r["id"])
    if exceptions:
        staff = access.staff_profiles(c, set(exceptions.values()))
        closed.update(n for n, uid in exceptions.items() if not staff.get(uid, (None, False))[1])
    return closed


def endpoint(c, t, rights, action):
    d = midnight(t)
    slots = windows(c, "equipment", d, rights, action)
    ok = any(a <= t <= b for a, b in slots)
    if ok:
        return None
    date = moscow(t)
    if (
        slots
        and date.weekday() < 5
        and action not in settings(c)["equipment"]["exceptions"].get(date.date().isoformat(), {})
    ):
        return "Передача вне обычных часов. Согласуй встречу с куратором."
    label = "Выдача" if action == "issue" else "Приём"
    raise Problem(
        422,
        "SCHEDULE",
        f"{label} в это время закрыт{'а' if action == 'issue' else ''}. Проверь график по Москве.",
        {"start" if action == "issue" else "end": "Передача в это время закрыта."},
    )


def equipment_duration_allowed(c, duration, existing):
    """Only a senior changing an existing reservation can extend the usual limit."""
    return duration <= settings(c)["equipment"]["duration"] * DAY or bool(
        existing and access.rights(c)["senior"]
    )


def equipment_hours(c, start, end, rights):
    """Check both handovers, even when the first one requires an agreement."""
    hints = []
    for when, action in ((start, "issue"), (end, "receive")):
        hint = endpoint(c, when, rights, action)
        if hint:
            hints.append(hint)
    return hints


def actual(c, action):
    if action not in ("issue", "receive"):
        bad()
    return endpoint(c, c.now // 60 * 60, access.rights(c), action)


class StudioInUse(Problem):
    """Only an authorised opener may follow this link to the previous booking."""

    def __init__(self, previous):
        instruction = {
            "approved": "Уточни, передавали ли студию. Если нет, отменить бронь может старший.",
            "returned": "Автор уже отправил фото. Нужен приём студии.",
        }.get(previous["status"], "Дождись сдачи и приёма студии.")
        super().__init__(409, "VERSION_CONFLICT", f"Предыдущая бронь ещё не завершена. {instruction}")
        self.previous = {"number": previous["id"], "displayNo": previous["ref_no"]}


def check_studio_opening(c, row):
    """Check physical handover now, without changing either reservation."""
    room = row["kind"]
    gap = settings(c)[room]["gap"] * 60
    ready = 0
    # Отметка открытия необязательна. Без решения по предыдущей согласованной
    # брони нельзя считать, что студию не передавали или уже приняли.
    for previous in c.all(
        """SELECT id,ref_no,status,closed_at,data FROM bookings
             WHERE kind=? AND id!=? AND starts<=? AND
                 ((closed_at IS NULL AND status IN ('approved','issued','returned','problem'))
                   OR (status='closed' AND closed_at>?))
             ORDER BY starts DESC,id DESC""",
        room,
        row["id"],
        c.now,
        c.now - gap,
    ):
        received = json.loads(previous["data"]).get("receivedAt") or previous["closed_at"]
        if not received:
            raise StudioInUse(previous)
        # Решение старшего по проблеме может быть позже фактического приёма.
        ready = max(ready, received + gap)
    if c.one(
        "SELECT 1 FROM studio_blocks WHERE room=? AND removed IS NULL AND starts<=? AND ends>?",
        room,
        c.now,
        c.now,
    ):
        conflict("Студия временно закрыта.")
    if ready > c.now:
        until = moscow(ready).strftime("%d.%m.%Y в %H:%M:%S мск") if ready % 60 else fmt(ready)
        conflict(f"Идёт подготовка студии. Передать её можно {until}.")


def ranges(c, room, day, *, exclude=None):
    """Reservations and staff blocks are separate. A returned room only opens after acceptance."""
    gap = settings(c)[room]["gap"] * 60
    spans = []
    for r in c.all(
        """SELECT * FROM bookings WHERE kind=? AND (closed_at IS NULL OR status='closed')
            AND starts<? AND (ends>? OR closed_at>? OR
                (closed_at IS NULL AND (issue_at IS NOT NULL OR status IN ('returned','problem'))))
            AND (? IS NULL OR id!=?) ORDER BY starts""",
        room,
        day + DAY + gap,
        day - gap,
        day - gap,
        exclude,
        exclude,
    ):
        end = json.loads(r["data"]).get("receivedAt")
        if not end:
            end = r["closed_at"] or r["ends"]
            if (r["issue_at"] or r["status"] == "returned") and not r["closed_at"] and end <= c.now:
                end = max(end, c.now)
        end = (end + 59) // 60 * 60
        spans.append((r["starts"], end, gap, r))
    for r in c.all(
        """SELECT * FROM studio_blocks WHERE room=? AND removed IS NULL
                AND starts<? AND ends>?""",
        room,
        day + DAY,
        day,
    ):
        spans.append((r["starts"], r["ends"], 0, r))
    return spans


def free(windows_, spans):
    for start, end in windows_:
        cursor = start
        for a, b, g, _ in sorted(spans, key=lambda r: r[0] - r[2]):
            if a - g > cursor:
                yield cursor, min(end, a - g)
            cursor = max(cursor, b + g)
            if cursor >= end:
                break
        if cursor < end:
            yield cursor, end


def opens_at(c, kind, start):
    return start - settings(c)[kind]["days"] * DAY


def check(
    c,
    kind,
    start,
    end,
    *,
    user=None,
    existing=None,
    items=None,
    responsible=False,
    needs=None,
    decision=False,
):
    user = user if user is not None else c.me
    p = permitted(c, kind, user, new=existing is None)
    rule = settings(c)[kind]
    unchanged = bool(
        existing
        and existing["starts"] == start
        and existing["ends"] == end
        and existing["kind"] == kind
    )
    if start < c.now and not unchanged:
        field_errors({"start": "Начало уже в прошлом. Выбери другое время."})
    warnings = []
    opens = opens_at(c, kind, start)
    if opens > c.now and not p["admin"] and not unchanged:
        msg = f"Подача откроется {fmt(opens)}."
        raise Problem(422, "TOO_EARLY", msg, {"start": msg})
    exclude = existing["id"] if existing else None
    d = midnight(start)
    if kind == "equipment":
        from . import stock

        if not unchanged and not equipment_duration_allowed(c, end - start, existing):
            field_errors(
                {
                    "end": f"Обычный срок — до {rule['duration']} суток. Для продления обратись к старшему."
                }
            )
        warnings.extend(equipment_hours(c, start, end, p))
        if items:
            stock.check(c, items, start, end, responsible=responsible, exclude=exclude, user=user)
    else:
        if d != midnight(end) or end - start < rule["minimum"] * 60:
            field_errors({"end": f"Выбери не меньше {rule['minimum']} минут в пределах одного дня."})
        if not studio_open(c, kind, start, end, p):
            field_errors({"start": "Студия закрыта в эти часы. Выбери открытый интервал."})
        for a, b, gap, _ in ranges(c, kind, d, exclude=exclude):
            if a < end + gap and b + gap > start:
                raise Problem(
                    409,
                    "OCCUPIED",
                    "Это окно уже занято или нужно время на подготовку. Данные сохранены.",
                    {"start": "Выбери другое время."},
                )
        if needs:
            from .work import blocked_needs

            if set(needs) - set(rule["needs"]) or set(needs) & blocked_needs(c, kind):
                field_errors(
                    {"needs": "Часть оснащения недоступна. Уточни пожелания для выбранной студии."}
                )
    if moscow(start).weekday() == 5 or moscow(end).weekday() == 5:
        warnings.append("Суббота. Заранее уточни время у команды.")
    return list(dict.fromkeys(warnings))


def studio_day(c, room, day, *, exclude=None, user=None):
    view = access.rights(c)
    p = access.rights(c, user)
    slots = windows(c, room, day, p)
    spans = ranges(c, room, day, exclude=exclude)
    rule = settings(c)[room]
    minimum = rule["minimum"] * 60
    entries = []
    for a, z, g, r in spans:
        if a >= day + DAY or z <= day:
            continue
        mine = g is not None and "user_id" in r.keys() and r["user_id"] == c.uid
        entry = {
            "start": iso(a),
            "end": iso(z),
            "gap": g // 60,
            "mine": mine,
            "blocked": "user_id" not in r.keys(),
        }
        if (mine or view["admin"]) and not entry["blocked"]:
            entry.update(number=r["id"], displayNo=r["ref_no"], title=r["title"])
        elif view["admin"] and entry["blocked"]:
            entry.update(reason=r["reason"], actor=name(c, r["actor"]))
        entries.append(entry)
    available = []
    paused = exclude is None and intake_mode(c, room)["mode"] == "pause"
    openings = () if paused else free(slots, spans)
    for a, z in openings:
        a = max(a, (c.now + 59) // 60 * 60)
        if a + minimum <= z:
            available.append({"start": iso(a), "end": iso(z)})
    return {"busy": entries, "free": available, "hours": [[iso(a), iso(z)] for a, z in slots]}


def blocks(c, b):
    access.allow(c, "senior")
    if "remove" in b:
        only(b, "remove")
        if (
            c.sql(
                "UPDATE studio_blocks SET removed=? WHERE id=? AND removed IS NULL",
                c.now,
                key(b["remove"]),
            ).rowcount
            != 1
        ):
            conflict()
        c.audit(None, "Снята блокировка студии", {"id": b["remove"]})
        return {}
    only(b, "room", "start", "end", "reason")
    room = b.get("room")
    if room not in ROOMS:
        bad()
    start, end = period(b)
    if end <= c.now:
        bad("Укажи будущее время.")
    reason = limited(b.get("reason"), 400, "reason", required=True)
    if c.one(
        "SELECT id FROM studio_blocks WHERE room=? AND removed IS NULL AND starts<? AND ends>?",
        room,
        end,
        start,
    ):
        conflict("Часть времени уже закрыта для внутренних работ.")
    n = c.sql(
        "INSERT INTO studio_blocks(room,starts,ends,reason,actor) VALUES(?,?,?,?,?)",
        room,
        start,
        end,
        reason,
        c.uid,
    ).lastrowid
    c.audit(None, "Заблокирована студия " + room, {"reason": reason, "id": n})
    return {"number": n}
