from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .affiliations import current_units, reserved_unit

ROOT = Path(__file__).resolve().parents[1]
MB = "Media BMSTU"
OTHER = "Другая"
EXTERNAL = "СО/ССФ"
LEVELS = (EXTERNAL, "Стажёр", "Активист")


AFFILIATIONS = {
    "faculty": ("ССФ", "faculties", "Выбери факультет"),
    "squad": ("ССО", "squads", "Выбери отряд"),
}
PERSON = ("last", "first", "middle", "org", "other", "unit", *AFFILIATIONS)
FORM = (*PERSON, "level", "note")
HEADINGS = {
    "last": "Фамилия",
    "first": "Имя",
    "middle": "Отчество",
    "org": "Организации",
    "other": "Название организации",
    "unit": "Отделы Media BMSTU",
    "faculty": "Факультет",
    "squad": "Отряд",
    "level": "Уровень",
    "note": "Комментарий для старшего",
    "username": "Ник",
}
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,96}")
NICK_PATTERN = re.compile(r"[A-Za-z0-9_]{1,32}")


def level_name(level):
    return "ССФ" if level == EXTERNAL else level


def participant_level(orgs, level):
    """External organisations alone always give the basic equipment allowance."""
    return EXTERNAL if orgs and MB not in orgs else level


def fixture(name: str):
    return json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


def packed(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def iso(t: int | None):
    return datetime.fromtimestamp(t, UTC).isoformat() if t is not None else None


def timestamp(value) -> int | None:
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or not 2000 <= dt.year <= 2100:
            raise ValueError
        return int(dt.timestamp())
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise Problem(422, "DATE", "Проверь дату, время и часовой пояс.") from exc


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.fields = status, code, message, fields


def deny():
    raise Problem(403, "FORBIDDEN", "Для этого действия больше нет доступа.")


def hidden():
    raise Problem(404, "NOT_FOUND", "Эта страница недоступна.")


def conflict(message="Данные изменились. Обнови страницу и проверь их ещё раз."):
    raise Problem(409, "VERSION_CONFLICT", message)


def require_version(body, current):
    if type(body.get("version")) is not int or body["version"] != current:
        conflict()


def bad(message="Проверь заполнение полей."):
    raise Problem(422, "INVALID", message)


def field_errors(errors: dict):
    if errors:
        raise Problem(422, "FIELDS", "Проверь выделенные поля.", errors)


def only(data, *names):
    if not isinstance(data, dict) or data.keys() - set(names):
        bad("В запросе есть недопустимые поля.")


def clean(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFC", value).split())


def note(value: Any) -> str:
    return unicodedata.normalize("NFC", value).strip() if isinstance(value, str) else ""


def same(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return set(a) == set(b)
    if isinstance(a, str | type(None)) and isinstance(b, str | type(None)):
        return clean(a).casefold() == clean(b).casefold()
    return a == b


def differences(before: dict, after: dict, keys=FORM):
    return {
        k: [before.get(k), after.get(k)]
        for k in keys
        if not same(before.get(k), after.get(k)) and (before.get(k) or after.get(k))
    }


def names(data):
    return " ".join(data.get(k) or "" for k in ("last", "first", "middle")).strip()


def units(value: str) -> int:
    """HTML maxlength and JS string length count UTF-16 code units."""
    return len(value.encode("utf-16-le")) // 2


def limited(value, limit, field, *, required=False, multiline=False):
    if not isinstance(value, str) or units(value) > limit:
        field_errors({field: f"Не больше {limit} символов"})
    result = note(value) if multiline else clean(value)
    if required and not result:
        field_errors({field: "Заполни поле"})
    return result


def valid_name(value: str):
    # Unicode combining marks are part of many legitimate names.
    return (
        any(c.isalpha() for c in value)
        and all(c.isalpha() or unicodedata.category(c).startswith("M") or c in " -'’ʼ‐‑" for c in value)
        and units(value) <= 80
    )


def strings(value, limit=60):
    return (
        isinstance(value, list)
        and len(value) <= limit
        and all(isinstance(s, str) and 0 < units(s) <= 120 for s in value)
    )


def affiliation_errors(data: dict, cfg: dict, *, required=True):
    errors = {}
    if required and MB in data.get("org", []):
        if not data.get("unit"):
            errors["unit"] = "Выбери хотя бы один отдел Media BMSTU"
        elif set(data["unit"]) - set(cfg["departments"]):
            errors["unit"] = "Проверь выбранные отделы"
    for key, (parent, catalog, prompt) in AFFILIATIONS.items():
        value = data.get(key, "")
        if parent not in data.get("org", []):
            if key in data:
                errors[key] = f"Поле доступно только при выборе {parent}"
        elif (required or value) and value not in cfg[catalog]:
            errors[key] = prompt
    return errors


def validate_draft(data: dict, change=False, *, cfg=None):
    only(data, *FORM, "explanation")
    if change and "level" in data:
        bad("Изменить уровень через профиль нельзя.")
    for key, v in data.items():
        if key in ("unit", "org"):
            if not strings(v):
                bad()
            if key == "unit" and any(reserved_unit(name) for name in v):
                field_errors({"unit": "Выбери действующий отдел Media BMSTU"})
        elif not isinstance(v, str):
            if key in AFFILIATIONS:
                field_errors({key: AFFILIATIONS[key][2]})
            bad()
        else:
            limit = {
                "note": 2000,
                "explanation": 2000,
                "other": 100,
                "level": 120,
                "faculty": 120,
                "squad": 120,
            }.get(key, 80)
            if units(v) > limit:
                field_errors({key: f"Не больше {limit} символов"})
    if cfg is not None:
        field_errors(affiliation_errors(data, cfg, required=False))
    return {k: v for k, v in data.items() if k not in AFFILIATIONS or v}


def organization_names(profile: dict) -> list[str]:
    """Names confirmed for this person, without changing their membership codes or access."""
    return list(
        dict.fromkeys(
            profile["other"] if key == OTHER and profile.get("other") else key
            for key in profile.get("org", [])
        )
    )


def validate(data: dict, cfg: dict, *, change=False, source=False, allow_incomplete=False) -> dict:
    only(data, *FORM)
    data = current_units(data, submitted=True)
    validate_draft(data, change)
    result: dict = {}
    errors = {}
    for key, label in (("last", "фамилии"), ("first", "имени"), ("middle", "отчества")):
        val = clean(data.get(key))
        if not val and key != "middle":
            errors[key] = "Укажи фамилию" if key == "last" else "Укажи имя"
        elif val and not valid_name(val):
            errors[key] = f"Проверь написание {label}"
        if val or key != "middle":
            result[key] = val
    orgs = list(dict.fromkeys(data.get("org", [])))
    result["org"] = orgs
    if not orgs:
        errors["org"] = "Выбери хотя бы одну организацию"
    # A verified directory may include multiple external communities outside the
    # registration picker. Each remains a separate choice when booking.
    elif not source and (set(orgs) - set(cfg["organizations"]) or set(orgs) & set(cfg["disabledOrgs"])):
        errors["org"] = "Проверь выбор организаций. Регистрация для одной из них закрыта."
    errors.update(affiliation_errors(data, cfg, required=not (source and allow_incomplete)))
    for key in AFFILIATIONS:
        if data.get(key):
            result[key] = data[key]
    if OTHER in orgs:
        result["other"] = clean(data.get("other"))
        if not result["other"]:
            errors["other"] = "Укажи название организации"
        elif units(result["other"]) > 100:
            errors["other"] = "Не больше 100 символов"
    if MB in orgs:
        result["unit"] = list(dict.fromkeys(data.get("unit", [])))
        # A legacy table can be missing a department. Only that row goes
        # through manual review. Unrecognised values still block the import.
        if set(result["unit"]) - set(cfg["departments"]):
            errors["unit"] = "Проверь выбранные отделы"
    if not change:
        level = participant_level(orgs, data.get("level"))
        if (
            level not in cfg["levels"]
            or level not in LEVELS
            or ("level" in data and data["level"] not in LEVELS)
        ):
            errors["level"] = "Выбери уровень"
        else:
            result["level"] = level
    if note(data.get("note")):
        result["note"] = note(data["note"])
    elif cfg["requireNote"] and not source:
        errors["note"] = "Оставь комментарий для старшего"
    field_errors(errors)
    return result
