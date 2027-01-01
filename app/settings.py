import json

from . import help_content, help_hints
from .access import allow, documents
from .affiliations import reserved_unit
from .common import (
    AFFILIATIONS,
    LEVELS,
    MB,
    NICK_PATTERN,
    OTHER,
    bad,
    clean,
    field_errors,
    fixture,
    iso,
    note,
    only,
    packed,
    require_version,
    strings,
    timestamp,
    units,
)


def number(v, lo, hi):
    return type(v) is int and lo <= v <= hi


def string_list(v, optional=False):
    return (
        strings(v) and (bool(v) or optional) and len(set(v)) == len(v) and all(s == clean(s) for s in v)
    )


def validate_settings(c, cfg):
    if set(cfg) - {"bookingHints"} != set(fixture("settings")) - {"bookingHints"}:
        bad()
    errors = {}
    for key in (
        "organizations",
        "departments",
        "faculties",
        "squads",
        "levels",
        "disabledOrgs",
        "reasons",
        "restrictionReasons",
    ):
        if not string_list(cfg.get(key), key == "disabledOrgs"):
            errors[key] = "Проверь список. Убери повторы и пустые названия."
    field_errors(errors)
    if any(reserved_unit(name) for name in cfg["departments"]):
        errors["departments"] = "В Media Tech входят все администраторы. Выбери контентный отдел."
    if set(cfg["levels"]) - set(LEVELS):
        errors["levels"] = "Можно включать только действующие уровни."
    if set(cfg["disabledOrgs"]) - set(cfg["organizations"]) or not {MB, OTHER}.issubset(
        cfg["organizations"]
    ):
        errors["organizations"] = "Проверь организации и ограничения регистрации."
    if type(cfg["requireNote"]) is not bool:
        bad()
    if not isinstance(cfg["contacts"], list) or len(cfg["contacts"]) > 15:
        bad()
    seen = set()
    for person in [cfg["fallback"], *cfg["contacts"]]:
        only(person, "name", "username")
        nick = clean(person.get("username"))
        if (
            not clean(person.get("name"))
            or units(person["name"]) > 80
            or not NICK_PATTERN.fullmatch(nick)
            or person["username"] != nick
            or nick.lower() in seen
        ):
            errors["contacts"] = "Нужны имя и уникальный ник без @."
        seen.add(nick.lower())
    if (
        not isinstance(cfg["terms"], list)
        or not cfg["terms"]
        or not all(number(v, 1, 8784) for v in cfg["terms"])
    ):
        errors["terms"] = "Укажи сроки в часах."
    if not number(cfg["reminderMinutes"], 5, 10080) or not 1 <= units(note(cfg["reminderText"])) <= 500:
        errors["reminderText"] = "Укажи текст и интервал от 5 минут до 7 дней."
    sync = cfg["sync"]
    if not isinstance(sync, dict) or set(sync) != set(c.cfg["sync"]):
        bad()
    if (
        not number(sync["interval"], 1, 1440)
        or not number(sync["threshold"], 1, 100)
        or not number(sync["summaryMinutes"], 1, 10080)
        or type(sync["notify"]) is not bool
    ):
        errors["sync"] = "Проверь периодичность и порог остановки сверки."
    if not isinstance(sync["recipients"], list) or not all(
        type(uid) is int and uid > 0 for uid in sync["recipients"]
    ):
        bad()
    cols = sync["columns"]
    from .directory import SOURCE_COLUMNS

    if (
        not isinstance(cols, dict)
        or (c.links and set(cols) != set(SOURCE_COLUMNS))
        or set(cols) - AFFILIATIONS.keys() != set(c.cfg["sync"]["columns"]) - AFFILIATIONS.keys()
        or not string_list(list(cols.values()))
    ):
        errors["columns"] = "Каждому полю нужен отдельный столбец."
    if not isinstance(cfg["modes"], dict) or set(cfg["modes"]) != {"service", "registration"}:
        bad()
    for key, v in cfg["modes"].items():
        only(v, "mode", "reason", "from", "until")
        if set(v) != {"mode", "reason", "from", "until"} or v["mode"] not in ("open", "pause", "admin"):
            bad()
        if key == "registration" and v["mode"] == "admin":
            bad()
        if (
            not isinstance(v["reason"], str)
            or units(v["reason"]) > 500
            or (v["mode"] != "open" and not clean(v["reason"]))
        ):
            errors["modes"] = "Укажи причину и сообщение для участников."
        start, end = timestamp(v["from"]), timestamp(v["until"])
        if start and end and end <= start:
            errors["modes"] = "Открытие должно быть позже начала."
    field_errors(errors)
    help_content.validate_help(cfg["help"], uploads=True)
    help_hints.validate_hints(cfg.get("bookingHints", {}))


def help_photo(c, n):
    return help_content.photo(c, n)


def read(c):
    allow(c, "senior")
    return {
        "version": c.settings_version,
        "data": c.cfg,
        "hintTemplates": help_hints.templates(),
        "documents": documents(c, True),
        "columns": json.loads(c.one("SELECT data FROM mock_sheet")[0]).get("header", []),
        "history": [
            {
                "event": r["event"],
                "actor": r["name"],
                "at": iso(r["at"]),
                "detail": json.loads(r["detail"]),
            }
            for r in c.all("""SELECT a.*,u.first_name AS name FROM audit a JOIN users u ON a.actor=u.id
                WHERE subject IS NULL ORDER BY a.id DESC LIMIT 25""")
        ],
    }


def update(c, b):
    allow(c, "senior")
    only(b, "version", "data")
    require_version(b, c.settings_version)
    data = b.get("data")
    only(data, *c.cfg.keys(), "bookingHints")
    cfg = {**c.cfg, **data}
    validate_settings(c, cfg)
    uploaded = []
    if "help" in data:
        cfg["help"], uploaded = help_content.publish(c, data["help"])
    changed = [k for k in cfg if cfg[k] != c.cfg.get(k)]
    c.sql("UPDATE settings SET version=version+1,data=?", packed(cfg))
    if c.links and cfg["sync"]["columns"] != c.cfg["sync"]["columns"]:
        # A previous import cannot safely be read under a different mapping even
        # if the same set of column names was merely permuted.
        c.sql("UPDATE mock_sheet SET data=json_set(data,'$.available',json('false'))")
        c.sql("UPDATE sync_state SET next_check=?", c.now)
    elif cfg["sync"]["interval"] != c.cfg["sync"]["interval"]:
        c.sql("UPDATE sync_state SET next_check=?", c.now + cfg["sync"]["interval"] * 60)
    if cfg["sync"]["summaryMinutes"] != c.cfg["sync"]["summaryMinutes"]:
        c.sql("UPDATE sync_state SET next_summary=?", c.now + cfg["sync"]["summaryMinutes"] * 60)
    c.audit(
        None,
        "Настройки изменены",
        {"fields": changed, **({"modes": cfg["modes"]} if "modes" in changed else {})},
    )
    return {"version": c.settings_version + 1, **({"helpPhotoIds": uploaded} if uploaded else {})}


def publish(c, doc, b):
    allow(c, "senior")
    only(b, "version", "summary", "body", "required")
    row = c.one("SELECT * FROM documents WHERE id=? ORDER BY version DESC LIMIT 1", doc)
    if not row:
        bad()
    require_version(b, row["version"])
    if type(b.get("required")) is not bool:
        bad()
    title = row["title"]
    summary, body = note(b.get("summary")), note(b.get("body"))
    if not summary or not body or units(b["summary"]) > 260 or units(b["body"]) > 6000:
        field_errors({"body": "Нужны краткое положение и полный текст."})
    c.sql(
        "INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)",
        doc,
        row["version"] + 1,
        title,
        summary,
        body,
        b["required"],
        c.uid,
        c.now,
    )
    c.audit(
        None,
        "Опубликованы правила",
        {"document": title, "version": row["version"] + 1, "required": b["required"]},
    )
    return {"version": row["version"] + 1}
