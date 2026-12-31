"""Преобразование целого снимка справочника без входа, назначения прав и сохранения в БД."""

import re
from dataclasses import dataclass

from .affiliations import reserved_unit
from .common import EXTERNAL, MB, NICK_PATTERN, clean, digest, packed, strings, valid_name
from .directory import SOURCE_COLUMNS
from .sheets_grid import read_grid
from .sheets_http import SheetsError

DEFAULT = {
    "name": "ФИО",
    "username": "ТГ",
    "unit": "Отделы Media BMSTU",
    "level": "Роль Media BMSTU",
    "org": "Организации",
}
LEVELS = {
    "ссо",
    "со",
    "ссф",
    "со/ссф",
    "стажер",
    "активист",
    "глава",
    "ментор",
    "пенсия",
    "руководитель",
}
DASH = {"-", "–", "—"}


def _header(value):
    return clean(value).casefold()


@dataclass(frozen=True, repr=False)
class Directory:
    document: str
    sheet: str
    columns: dict
    min_rows: int

    @classmethod
    def parse(cls, document, settings):
        if settings.keys() - {"spreadsheet_id", "sheet", "columns", "min_rows"}:
            raise SheetsError("config")
        sheet = settings.get("sheet", "Люди")
        minimum = settings.get("min_rows", 1)
        custom = settings.get("columns", {})
        if (
            not isinstance(sheet, str)
            or not 1 <= len(sheet) <= 100
            or clean(sheet) != sheet
            or re.search(r"[\x00-\x1f\[\]*?/\\:]", sheet)
            or type(minimum) is not int
            or not 1 <= minimum <= 100_000
            or not isinstance(custom, dict)
            or custom.keys() - {*SOURCE_COLUMNS, "name"}
        ):
            raise SheetsError("config")
        columns = DEFAULT | custom
        if "first" in columns or "last" in columns:
            if "name" in custom or not {"first", "last"} <= columns.keys():
                raise SheetsError("config")
            columns.pop("name")
        elif "middle" in columns:
            raise SheetsError("config")
        if (
            not strings(list(columns.values()))
            or not all(_header(v) for v in columns.values())
            or len({_header(v) for v in columns.values()}) != len(columns)
        ):
            raise SheetsError("config")
        return cls(document, sheet, columns, minimum)


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 4096:
        raise SheetsError("invalid")
    return "" if clean(value) in DASH else value.strip()


def _list(value):
    parts = [clean(x) for x in re.split(r"[,;\n]", _text(value))]
    items = list(dict.fromkeys(x for x in parts if x and x not in DASH))
    if not strings(items):
        raise SheetsError("invalid")
    return items


def _telegram(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = _text(value)
        if not value:
            return None
        if not re.fullmatch(r"[1-9][0-9]{0,15}", value):
            raise SheetsError("invalid")
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is not int or not 0 < value < 2**52:
        raise SheetsError("invalid")
    return value


def _person(row):
    # A formula can fill otherwise unused rows with dash placeholders.
    if all(v is None or isinstance(v, str) and not _text(v) for v in row.values()):
        return None
    name = clean(_text(row.get("name")))
    nick = clean(_text(row.get("username"))).removeprefix("@").lower()
    if name.casefold() == "фио" and nick == "тг" and _header(row["org"]) == "организации":
        # A known input artifact: a repeated heading from a combined sheet.
        return None
    if "name" in row:
        fields = name.split(" ", 2)
        if len(fields) < 2:
            raise SheetsError("invalid")
        last, first, middle = (fields + [""])[:3]
    else:
        last, first, middle = (clean(_text(row.get(k))) for k in ("last", "first", "middle"))
    if not valid_name(last) or not valid_name(first) or (middle and not valid_name(middle)):
        raise SheetsError("invalid")
    tid = _telegram(row.get("telegram"))
    if (not nick and not tid) or (nick and not NICK_PATTERN.fullmatch(nick)):
        raise SheetsError("invalid")
    if "id" in row:
        raw = row["id"]
        key = str(raw) if type(raw) is int else clean(_text(raw))
        if not key or len(key) > 256:
            raise SheetsError("invalid")
    elif tid:
        key = "user-" + digest(str(tid))
    else:
        # Never use the row ordinal or nick alone to disambiguate a roster.
        key = "person-" + digest(packed([last, first, middle, nick]).casefold())
    org, unit, roles = (_list(row[k]) for k in ("org", "unit", "level"))
    aliases = {v.casefold(): v for v in (MB, "ССФ", "ССО")}
    org = list(dict.fromkeys(aliases.get(v.casefold(), v) for v in org))
    if unit and MB not in org:
        org.insert(0, MB)
    if not org or MB in org and (not unit or not roles):
        raise SheetsError("invalid")
    if any(v.casefold().replace("ё", "е") not in LEVELS for v in roles):
        raise SheetsError("invalid")
    if any(reserved_unit(v) for v in unit):
        raise SheetsError("invalid")
    # Actual access, signed identities, contested claims and role precedence belong to directory.
    level = EXTERNAL if MB not in org else roles[0] if len(roles) == 1 else roles
    return {
        "id": key,
        "telegram": tid,
        "username": nick,
        "last": last,
        "first": first,
        "middle": middle,
        "org": org,
        "unit": unit,
        "level": level,
        "faculty": clean(_text(row.get("faculty"))),
        "squad": clean(_text(row.get("squad"))),
    }


def snapshot(google, config, columns):
    if not isinstance(columns, dict):
        raise SheetsError("format")
    output = [columns.get(key) for key in SOURCE_COLUMNS]
    if not strings(output) or len(set(output)) != len(output) or not all(map(clean, output)):
        raise SheetsError("format")
    grid = read_grid(google, config.document, config.sheet, source=True)
    if not grid.rows:
        raise SheetsError("empty")
    names = [_header(v) for v in grid.rows[0]]
    index = {}
    for key, title in config.columns.items():
        name = _header(title)
        if names.count(name) != 1:
            raise SheetsError("format")
        index[key] = names.index(name)
    rows, seen = [], set()
    for values in grid.rows[1:]:
        data = _person({key: values[i] if i < len(values) else None for key, i in index.items()})
        if data is None:
            continue
        if data["id"] in seen:
            raise SheetsError("duplicate")
        seen.add(data["id"])
        rows.append([data[key] for key in SOURCE_COLUMNS])
    if len(rows) < config.min_rows:
        raise SheetsError("empty")
    return {"available": True, "complete": True, "header": output, "rows": rows}
