"""Московские сроки и проверяемые схемы параметров. У каждого сотрудника свой набор."""

import json
import re
from string import Formatter

from . import access
from .common import bad, limited, only, packed, require_version
from .schedule import midnight, moscow

VISITS = ("issue", "return", "open", "receive")
SECTIONS = (*VISITS, "check", "other")
EVENTS = ("change", "cancel", "assign", "review", "photo", "delay")
RATES = {
    "equipment": 10,
    "open626": 25,
    "receive626": 25,
    "open628": 25,
    "receive628": 25,
    "bonus": 100,
    "enabled": True,
}
INSTRUCTION = "Наведи порядок, верни вещи на место, выключи оборудование и сделай фотографии."
CHANNEL = {
    "morning": True,
    "morningTime": "08:00",
    "evening": True,
    "eveningTime": "22:00",
    "empty": False,
    "compact": False,
    "monthly": False,
    "monthlyTime": "09:00",
    "monthlyTarget": "senior",
    "pickup": 60,
    "returnDay": 1440,
    "returnHour": 60,
    "overdue": True,
    "delay": 0,
    "studio": 60,
    "finish": 15,
    "end": True,
    "instruction626": INSTRUCTION,
    "instruction628": INSTRUCTION,
    "template": "{имя}, {номер} · {время}. Ответственный — {куратор}.",
}


def date_id(t):
    return moscow(t).date().isoformat()


def clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        bad("Укажи время по Москве от 00:00 до 23:59.")
    return int(value[:2]) * 3600 + int(value[-2:]) * 60


def number(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        bad(f"Укажи целое число от {lower} до {upper}.")
    return value


def reminder_time(at, rule):
    if type(rule) is int:
        return at - 60 * number(rule, 1, 10080)
    if not isinstance(rule, str) or not re.fullmatch(r"[01]@\d\d:\d\d", rule):
        bad("Проверь время напоминания.")
    result = midnight(at) - int(rule[0]) * 86400 + clock(rule[2:])
    return result if result < at else None


def personal_defaults(senior):
    return {
        "morning": True,
        "morningTime": "08:00",
        "evening": False,
        "eveningTime": "22:00",
        "sections": list(SECTIONS) + (["decide"] if senior else []),
        "empty": False,
        "group": True,
        "events": list(EVENTS),
        "visits": {action: [30] for action in VISITS},
    }


def options(c, scope, uid=None):
    if uid:
        senior = access.rights(c, c.user(uid))["senior"]
        default = personal_defaults(senior)
        scope = f"personal:{uid}"
    else:
        default = CHANNEL if scope == "channel" else RATES
    row = c.one("SELECT * FROM report_settings WHERE scope=?", scope)
    data = {**default, **(json.loads(row["body"]) if row else {})}
    if uid and not senior:
        data["sections"] = [x for x in data["sections"] if x != "decide"]
    return {
        "version": row["version"] if row else 0,
        "updated": row["updated"] if row else 0,
        "data": data,
        "defaults": default,
    }


def validate(data, default, scope):
    only(data, *default)
    if data.keys() != default.keys():
        bad("Настройки переданы не полностью.")
    for k, v in data.items():
        if isinstance(default[k], bool):
            if type(v) is not bool:
                bad()
        elif k.endswith("Time"):
            clock(v)
        elif k in ("sections", "events"):
            if not isinstance(v, list) or any(t not in default[k] for t in v) or len(set(v)) != len(v):
                bad()
        elif k == "visits":
            only(v, *VISITS)
            for key in VISITS:
                values = v.get(key)
                if not isinstance(values, list) or len(values) > 24:
                    bad("До 24 напоминаний на одно действие.")
                for rule in values:
                    reminder_time(0, rule)
                if len(set(values)) != len(values):
                    bad("Убери одинаковые напоминания.")
        elif k == "monthlyTarget":
            if v not in ("senior", "channel"):
                bad()
        elif k.startswith("instruction"):
            data[k] = limited(v, 500, k, required=True, multiline=True)
        elif k == "template":
            data[k] = limited(v, 350, k, required=True, multiline=True)
            try:
                for _, field, spec, conversion in Formatter().parse(data[k]):
                    if field is not None and (
                        field not in ("имя", "номер", "время", "куратор") or spec or conversion
                    ):
                        bad("Доступные подстановки — {имя}, {номер}, {время} и {куратор}.")
                render(data, "Анна", "№42", "12:00", "Мария")
            except (ValueError, KeyError, IndexError):
                bad("Проверь фигурные скобки в шаблоне.")
        else:
            number(v, 0, 1000000 if scope == "rates" else 10080)


def render(config, person, number, time, employee):
    return config["template"].format(имя=person, номер=number, время=time, куратор=employee)


def save(c, scope, b):
    only(b, "data", "version")
    uid = c.uid if scope == "personal" else None
    opts = options(c, scope, uid)
    require_version(b, opts["version"])
    data = b.get("data")
    validate(data, opts["defaults"], scope)
    new = opts["version"] + 1
    c.sql(
        "INSERT OR REPLACE INTO report_settings VALUES(?,?,?,?)",
        f"personal:{uid}" if uid else scope,
        new,
        c.now,
        packed(data),
    )
    if uid:
        c.changed()
    else:
        c.audit(
            None,
            "Изменены ставки" if scope == "rates" else "Обновлены общие уведомления",
            {"version": new},
        )
    return {"version": new}


def fault(c, mode, part=1):
    """Только для инъекции сбоев из тестов. Нет маршрута, транспорта или секретов."""
    f = c.one("SELECT * FROM report_faults WHERE mode=? AND part=? AND times>0", mode, part)
    if f:
        c.sql("UPDATE report_faults SET times=times-1 WHERE mode=? AND part=?", mode, part)
        return f["error"]
