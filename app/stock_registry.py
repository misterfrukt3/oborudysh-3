"""Administrative inventory and time-driven catalogue changes."""

import json
import re
from calendar import monthrange
from collections import defaultdict
from datetime import UTC, datetime
from urllib.parse import urlsplit

from . import access
from .booking_core import key, team
from .common import (
    bad,
    clean,
    conflict,
    digest,
    hidden,
    iso,
    names,
    only,
    packed,
    require_version,
    timestamp,
    units,
)
from .stock_engine import (
    LEVEL_OPTIONS,
    OPEN_END,
    PREP,
    active_blocks,
    base_model,
    blocks,
    demand,
    exposure,
    fold,
    models,
    quantity,
    repair_shortages,
    stock_intervals,
)
from .stock_units import ICONS, act, add_units, boolean, get_unit, id_number, passport, photo, text


def next_maintenance(at):
    d = datetime.fromtimestamp(at + 10800, UTC)
    year, m = divmod(d.year * 12 + d.month - 1 + 3, 12)
    return (
        int(d.replace(year=year, month=m + 1, day=min(d.day, monthrange(year, m + 1)[1])).timestamp())
        - 10800
    )


def tick(c):
    if c.sql(
        "UPDATE stock_blocks SET announced=? WHERE announced IS NULL AND ended IS NULL AND starts<=?",
        c.now,
        c.now,
    ).rowcount:
        c.changed()
    for block in c.all(
        "SELECT * FROM stock_blocks WHERE category_id IS NOT NULL AND ended IS NULL AND until_at<=?",
        c.now,
    ):
        c.sql("UPDATE stock_blocks SET ended=until_at WHERE id=?", block["id"])
        c.audit(
            None, "Категория открыта по сроку", {"category": block["category_id"], "block": block["id"]}
        )
    since = c.one("SELECT last_reminder FROM stock_maintenance")[0]
    if c.now < next_maintenance(since):
        return
    c.sql("UPDATE stock_maintenance SET last_reminder=?", c.now)
    for row in c.all("""SELECT u.id FROM users u JOIN grants g ON u.id=g.user_id
             WHERE g.staff IN ('admin','senior') AND u.archived IS NULL AND u.verified IS NOT NULL"""):
        c.notify(
            f"maintenance-stock:{c.now}",
            row["id"],
            "Пора провести общую проверку и чистку техники. Выдачи продолжаются.",
            "inventory",
            staff="admin",
        )
    c.changed()


def get_model(c, mid):
    rows = models(c, mid)
    if not rows:
        hidden()
    return rows[0]


def get_category(c, cid):
    row = c.one("SELECT * FROM stock_categories WHERE id=?", cid)
    if not row:
        hidden()
    return row


LIST_ITEM_LIMIT = 120


def valid_list(values, limit=60):
    if not isinstance(values, list) or len(values) > limit:
        bad("Проверь количество значений в списке.")
    result = []
    for value in values:
        item = clean(text(value, LIST_ITEM_LIMIT, required=True))
        if item.casefold() not in {x.casefold() for x in result}:
            result.append(item)
    return result


def validate_level(v):
    if v not in LEVEL_OPTIONS:
        bad("Проверь уровень доступа.")
    return v


def package_parts(values):
    """Public labels and counts per indivisible unit, never stock identifiers."""
    if not isinstance(values, list) or len(values) > 20:
        bad("В комплекте может быть до 20 разных позиций.")
    result = []
    seen = set()
    for row in values:
        only(row, "name", "quantity")
        name = clean(text(row.get("name"), LIST_ITEM_LIMIT, required=True))
        if not any(ch.isalnum() for ch in name) or not quantity(row.get("quantity")):
            bad("Укажи название и количество от 1 до 999999 для каждой позиции комплекта.")
        if name.casefold() in seen:
            bad("Позиция указана дважды. Объедини количество в одной строке.")
        seen.add(name.casefold())
        result.append({"name": name, "quantity": row["quantity"]})
    return result


def package_text(parts):
    # Existing issue/return checklists and historical snapshots use this text.
    result = ", ".join(f"{part['name']} × {part['quantity']}" for part in parts)
    if units(result) > 500:
        bad("Сократи названия. Комплектация с количеством должна уместиться в 500 символов.")
    return result


def sample_counts(model):
    # 005 also stored the two demo counts as search properties. A copied
    # model must not inherit stale duplicates. Keep any custom properties.
    if not model["packageParts"] or model["contents"] != "Две световые трубки и одна длинная сумка":
        return {}
    return {
        label: count
        for label, count in (("Световых трубок", "2"), ("Длинных сумок", "1"))
        if model["specs"].get(label) == count
    }


def unique_name(c, table, value, exclude):
    if not fold(value):
        bad("В названии нужны буквы или цифры.")
    where = "AND removed IS NULL" if table == "models" else ""
    if any(
        fold(r[0]) == fold(value)
        for r in c.all(f"SELECT name FROM {table} WHERE id!=? {where}", exclude)
    ):
        conflict("Такое название уже есть. Найди запись в реестре.")


def edit_category(c, b, cid=None):
    only(b, "version", "data")
    old = get_category(c, cid) if cid else None
    if old:
        require_version(b, old["version"])
    data = b.get("data")
    only(data, "name", "icon", "position", "visible", "level", "fields")
    base = {"icon": "other", "position": 10, "visible": True, "level": "СО/ССФ", "fields": []}
    if old:
        base.update(dict(old), visible=bool(old["visible"]), fields=json.loads(old["fields"]))
    data = {**base, **data}
    name = clean(text(data.get("name"), 80, required=True))
    unique_name(c, "stock_categories", name, cid or 0)
    if data["icon"] not in ICONS or not quantity(data["position"]):
        bad("Проверь значок и порядковый номер категории.")
    params = (
        name,
        data["icon"],
        data["position"],
        boolean(data["visible"]),
        validate_level(data["level"]),
        packed(valid_list(data["fields"], 20)),
    )
    if old:
        c.sql(
            "UPDATE stock_categories SET name=?,icon=?,position=?,visible=?,level=?,fields=?,version=version+1 WHERE id=?",
            *params,
            cid,
        )
    else:
        cid = c.sql(
            "INSERT INTO stock_categories(name,icon,position,visible,level,fields) VALUES(?,?,?,?,?,?)",
            *params,
        ).lastrowid
    c.audit(
        None, "Категория изменена" if old else "Категория добавлена", {"category": cid, "name": name}
    )
    return {"number": cid, "version": old["version"] + 1 if old else 1}


def template(model=None):
    if not model:
        return {
            "categoryId": None,
            "name": "",
            "full": "",
            "brand": "",
            "kind": "other",
            "level": "СО/ССФ",
            "description": "",
            "photo": "/art/equipment-other.svg",
            "contents": "",
            "packageParts": [],
            "tags": [],
            "specs": {},
            "mount": "",
            "battery": "",
            "lensIncluded": False,
            "batteryIncluded": False,
            "guide": "",
            "guideUrl": "",
            "numbered": True,
            "limit": 1,
            "published": False,
        }
    base = base_model(model)
    base.update(limit=model["rental_limit"], published=bool(model["published"]))
    return {k: base[k] for k in template()}


def model_fields(data):
    only(data, *template())
    if data["kind"] not in ("camera", "lens", "battery", "other") or not quantity(data["limit"]):
        bad("Проверь тип модели и лимит выдачи.")
    specs = data["specs"]
    if not isinstance(specs, dict) or len(specs) > 40:
        bad("Проверь характеристики модели.")
    fields = {}
    for k, v in specs.items():
        name = clean(text(k, LIST_ITEM_LIMIT, required=True))
        if name in fields:
            bad("Характеристика указана дважды.")
        if label := text(v, 180):
            fields[name] = label
    link = text(data["guideUrl"], 500)
    try:
        url = urlsplit(link)
        if link and (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or "\\" in link
            or re.search(r"\s", link)
        ):
            bad("Вставь полную HTTPS-ссылку на памятку или видео.")
    except ValueError:
        bad("Проверь ссылку на инструкцию.")
    result = {
        "category_id": id_number(data["categoryId"]),
        "name": clean(text(data["name"], 100, required=True)),
        "full": clean(text(data["full"], 180, required=True)),
        "brand": clean(text(data["brand"], 80, required=True)),
        "kind": data["kind"],
        "level": validate_level(data["level"]),
        "description": text(data["description"], 800),
        "photo": photo(data["photo"]),
        "contents": text(data["contents"]),
        "tags": packed(valid_list(data["tags"])),
        "specs": packed(fields),
        "mount": clean(text(data["mount"], 80)),
        "battery": clean(text(data["battery"], 80)),
        "lens_included": boolean(data["lensIncluded"]),
        "battery_included": boolean(data["batteryIncluded"]),
        "guide": text(data["guide"], 1000),
        "guide_url": link,
        "numbered": boolean(data["numbered"]),
        "rental_limit": data["limit"],
        "published": boolean(data["published"]),
    }
    if result["published"] and (
        not result["photo"] or not result["description"] or not result["contents"]
    ):
        bad("До публикации укажи фото, краткое описание и комплектацию.")
    return result


def model_log(c, mid, event, reason="", details=None):
    c.sql(
        "INSERT INTO stock_events(model_id,actor,at,event,note,detail) VALUES(?,?,?,?,?,?)",
        mid,
        c.uid,
        c.now,
        event,
        reason,
        packed(details or {}),
    )
    c.audit(None, event, {"model": mid, "reason": reason})


def edit_model(c, b, mid=None):
    only(b, "version", "data")
    old = get_model(c, mid) if mid else None
    if old:
        require_version(b, old["version"])
        if old["archived"] is not None:
            conflict("Сначала восстанови модель из архива.")
    data = b.get("data")
    only(data, *template())
    previous = template(old)
    values = {**previous, **data}
    parts = package_parts(values["packageParts"])
    changed = parts != previous["packageParts"]
    if parts:
        description = package_text(parts)
        if "contents" in data and text(data["contents"]) not in ("", previous["contents"], description):
            bad("Для неделимого комплекта измени позиции или отключи пересчёт состава.")
        # A rename or other unrelated edit preserves the original 005 wording.
        values["contents"] = description if changed else previous["contents"]
    fields = model_fields(values)
    if duplicates := sample_counts(previous):
        specs = json.loads(fields["specs"])
        if changed:
            specs = {k: v for k, v in specs.items() if duplicates.get(k) != v}
        else:
            specs = {**duplicates, **specs}
        fields["specs"] = old["specs"] if specs == previous["specs"] else packed(specs)
    get_category(c, fields["category_id"])
    unique_name(c, "models", fields["name"], mid or 0)
    if old:
        diff = {k: [old[k], v] for k, v in fields.items() if old[k] != v}
        if changed and bool(parts) != bool(previous["packageParts"]):
            diff["packageParts"] = [bool(previous["packageParts"]), bool(parts)]
        elif changed and "contents" not in diff:
            # A label can contain " × 2, " itself. Quote each label in the history
            # so splitting one row into two is visible even if the plain text matches.
            diff["contents"] = [
                ", ".join(f"{packed(p['name'])} × {p['quantity']}" for p in rows)
                for rows in (previous["packageParts"], parts)
            ]
        if not diff:
            conflict("Данные модели не изменились.")
        if "numbered" in diff and c.one(
            "SELECT 1 FROM holdings h JOIN units u ON h.unit_id=u.id WHERE u.model_id=? AND h.received IS NULL",
            mid,
        ):
            conflict("Нельзя менять способ учёта техники на руках.")
        c.sql(
            "UPDATE models SET "
            + ",".join(f"{key}=?" for key in fields)
            + ",version=version+1 WHERE id=?",
            *fields.values(),
            mid,
        )
        if "photo" in diff:
            diff["photo"] = ["Прежнее фото", "Новое фото"]
        model_log(c, mid, "Изменена модель", details={"diff": diff})
    else:
        mid = c.sql(
            "INSERT INTO models("
            + ",".join(fields)
            + ") VALUES("
            + ",".join("?" for _ in fields)
            + ")",
            *fields.values(),
        ).lastrowid
        model_log(c, mid, "Добавлена модель")
    if changed:
        if parts:
            c.sql(
                """INSERT INTO model_contents(model_id,parts) VALUES(?,?)
                ON CONFLICT(model_id) DO UPDATE SET parts=excluded.parts""",
                mid,
                packed(parts),
            )
        else:
            c.sql("DELETE FROM model_contents WHERE model_id=?", mid)
    return {"number": mid, "version": old["version"] + 1 if old else 1}


def affected(c, mids, start=None, end=None):
    return [entry for entry, _ in _affected(c, mids, start, end)]


def _affected(c, mids, start=None, end=None):
    if not mids:
        return
    start = c.now if start is None else start
    end = OPEN_END if end is None else end
    for row in c.all(
        """SELECT b.*,u.profile,
         CASE WHEN b.issue_at IS NOT NULL THEN (SELECT json_group_array(i.model_id)
                FROM holdings h JOIN units i ON i.id=h.unit_id
                WHERE h.booking_id=b.id AND h.received IS NULL) ELSE b.items END AS model_ids
         FROM bookings b JOIN users u ON u.id=b.user_id
         WHERE b.kind='equipment' AND b.closed_at IS NULL AND b.starts<?
         AND (b.ends>? OR EXISTS(SELECT 1 FROM holdings h WHERE h.booking_id=b.id AND h.received IS NULL))
         AND b.status NOT IN ('cancelled','declined','closed','expired')
         ORDER BY b.starts,b.id""",
        end,
        start,
    ):
        keyset = {int(k) for k in json.loads(row["model_ids"])}
        match = sorted(keyset.intersection(mids))
        if match:
            yield (
                {
                    "id": row["id"],
                    "displayNo": row["ref_no"],
                    "author": row["user_id"],
                    "name": names(json.loads(row["profile"] or "{}")),
                    "title": row["title"],
                    "version": row["version"],
                    "starts": iso(row["starts"]),
                    "ends": iso(row["ends"]),
                    "models": match,
                    "status": row["status"],
                },
                row,
            )


def model_action(c, mid, b):
    only(b, "action", "version", "reason", "confirmed")
    old = get_model(c, mid)
    require_version(b, old["version"])
    reason = text(b.get("reason"), required=True)
    if b.get("confirmed") is not True:
        bad("Подтверди действие с моделью.")
    action = b.get("action")
    if action == "restore":
        if old["archived"] is None:
            conflict("Модель уже в реестре.")
        c.sql("UPDATE models SET archived=NULL,version=version+1 WHERE id=?", mid)
        label = "Модель восстановлена"
    elif action in ("archive", "remove"):
        if c.one(
            """SELECT 1 FROM bookings b JOIN json_each(b.items) part
                    WHERE b.kind='equipment' AND b.closed_at IS NULL AND part.key=?""",
            str(mid),
        ) or c.one(
            """SELECT 1 FROM holdings h JOIN units u ON u.id=h.unit_id WHERE u.model_id=? AND h.received IS NULL""",
            mid,
        ):
            conflict("Сначала разбери действующие брони и выдачи.")
        if action == "archive":
            if old["archived"] is not None:
                conflict("Модель уже в архиве.")
            c.sql("UPDATE models SET archived=?,version=version+1 WHERE id=?", c.now, mid)
            label = "Модель перенесена в архив"
        else:
            if (
                old["accounted"]
                or c.one(
                    "SELECT 1 FROM stock_events WHERE model_id=? AND event!='Добавлена модель'", mid
                )
                or c.one(
                    """SELECT 1 FROM bookings b JOIN json_each(b.items) part WHERE part.key=?""",
                    str(mid),
                )
                or c.one(
                    "SELECT 1 FROM kits k JOIN json_each(k.items) part WHERE part.key=? AND k.removed IS NULL",
                    str(mid),
                )
            ):
                conflict("Есть паспорта, история или наборы. Используй архив.")
            c.sql("UPDATE models SET removed=?,version=version+1 WHERE id=?", c.now, mid)
            label = "Удалена ошибочная модель"
    else:
        hidden()
    model_log(c, mid, label, reason)
    return {"number": mid, "version": old["version"] + 1}


def block_targets(c, body):
    ids = body.get("models", [])
    categories = body.get("categories", [])
    if not isinstance(ids, list) or not isinstance(categories, list) or not (ids or categories):
        bad("Выбери модели или категории.")
    mids = {id_number(v) for v in ids}
    groups = {id_number(v) for v in categories}
    for cid in groups:
        get_category(c, cid)
    affected_models = [
        {"id": r["id"], "name": r["name"], "version": r["version"]}
        for r in models(c)
        if (r["id"] in mids or r["category_id"] in groups) and r["archived"] is None
    ]
    if not mids.issubset({m["id"] for m in affected_models}):
        conflict("Проверь выбранные модели. Некоторые уже в архиве.")
    return sorted(mids), sorted(groups), affected_models


def block_action(c, b, *, preview):
    only(b, "models", "categories", "starts", "until", "reason", "hidden", "token")
    mids, groups, targets = block_targets(c, b)
    starts = timestamp(b.get("starts")) or c.now
    until = timestamp(b.get("until"))
    if until is not None and until <= max(c.now, starts):
        bad("Укажи окончание после начала и текущего времени.")
    reason = text(b.get("reason"), required=True)
    hide = boolean(b.get("hidden", False))
    if hide and groups:
        bad("Полностью скрыть из каталога можно отдельные модели.")
    rows = affected(c, {x["id"] for x in targets}, starts, None if mids else until)
    if mids and groups and until:
        rows = [
            r for r in rows if set(r["models"]).intersection(mids) or timestamp(r["starts"]) < until
        ]
    sig = digest(packed([targets, rows, {k: v for k, v in b.items() if k != "token"}]))
    if preview:
        return {"models": targets, "bookings": rows, "token": sig}
    if sig != b.get("token"):
        conflict("Список затронутых броней изменился. Проверь его снова.")
    targets = [(mid, None) for mid in mids] + [(None, cid) for cid in groups]
    for mid, cid in targets:
        n = c.sql(
            """INSERT INTO stock_blocks(model_id,category_id,starts,until_at,reason,hidden,actor,created,announced)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            mid,
            cid,
            starts,
            until,
            reason,
            hide,
            c.uid,
            c.now,
            c.now if starts <= c.now else None,
        ).lastrowid
        if mid:
            model_log(c, mid, "Выдача приостановлена", reason, {"block": n, "until": iso(until)})
        else:
            c.audit(
                None,
                "Закрыта категория",
                {"block": n, "category": cid, "reason": reason, "until": iso(until)},
            )
    return {"number": n, "changed": len(targets)}


def open_block(c, bid, b):
    only(b, "confirmed")
    block = c.one("SELECT * FROM stock_blocks WHERE id=? AND ended IS NULL", bid)
    if not block:
        conflict("Закрытие уже снято.")
    if b.get("confirmed") is not True:
        bad("Подтверди снятие закрытия.")
    c.sql("UPDATE stock_blocks SET ended=?,opened_by=? WHERE id=?", c.now, c.uid, bid)
    if block["model_id"]:
        model_log(c, block["model_id"], "Снято закрытие модели", block["reason"], {"block": bid})
    else:
        c.audit(None, "Открыта категория", {"category": block["category_id"], "block": bid})
    return {"number": bid}


def closures(c):
    return [
        {
            "id": x["id"],
            "model": x["model_id"],
            "category": x["category_id"],
            "name": x["name"],
            "reason": x["reason"],
            "hidden": bool(x["hidden"]),
            "starts": iso(x["starts"]),
            "until": iso(x["until_at"]),
        }
        for x in c.all(
            """SELECT b.*,coalesce(m.name,g.name) AS name FROM stock_blocks b
                      LEFT JOIN models m ON m.id=b.model_id LEFT JOIN stock_categories g ON g.id=b.category_id
                      WHERE b.ended IS NULL AND (b.model_id IS NOT NULL OR b.until_at IS NULL OR b.until_at>?)
                      ORDER BY b.starts,b.id""",
            c.now,
        )
    ]


def categories(c):
    return [
        {**dict(row), "visible": bool(row["visible"]), "fields": json.loads(row["fields"])}
        for row in c.all("SELECT * FROM stock_categories ORDER BY position,id")
    ]


def inventory(c, mid=None):
    rows = models(c, mid)
    if mid is not None and not rows:
        hidden()
    current = blocks(c, c.now, c.now + 1)
    events = demand(c, c.now, c.now + 1, model_id=mid)
    all_units = defaultdict(list)
    for u in c.all(
        """SELECT u.id,u.number,u.state,u.place,u.model_id,u.serial,u.inventory,u.missing,
             h.booking_id AS booking, b.ref_no, b.ends, h.issued, h2.received
             FROM units u LEFT JOIN holdings h ON u.id=h.unit_id AND h.received IS NULL
             LEFT JOIN bookings b ON h.booking_id=b.id
             LEFT JOIN (SELECT unit_id,max(received) AS received FROM holdings WHERE received>? GROUP BY unit_id) h2 ON h2.unit_id=u.id
             WHERE u.removed IS NULL AND (? IS NULL OR u.model_id=?) ORDER BY u.number,u.id""",
        c.now - PREP,
        mid,
        mid,
    ):
        all_units[u["model_id"]].append(
            {k: u[k] for k in ("id", "number", "state", "place", "inventory", "serial", "booking")}
            | {
                "displayNo": u["ref_no"],
                "due": iso(u["ends"]),
                "missing": bool(u["missing"]),
                "readyAt": iso(u["received"] + PREP) if u["received"] else None,
            }
        )
    items = []
    for row in rows:
        item = base_model(row)
        for label in sample_counts(item):
            del item["specs"][label]
        active = active_blocks(current, row)
        available = stock_intervals(row, events, c.now, c.now + 1, active)[0]["available"]
        units = all_units[row["id"]]
        search = " ".join(f"{u['number']} {u['inventory']} {u['serial']}" for u in units)
        item.update(
            version=row["version"],
            accounted=row["accounted"],
            ready=row["ready"],
            issued=row["issued"],
            limit=row["rental_limit"],
            available=available if exposure(row, active, c.now) else 0,
            published=bool(row["published"]),
            archived=bool(row["archived"]),
            visible=bool(row["visible"]),
            closed=bool(active),
            hidden=any(b["hidden"] for b in active),
            identifiers=search,
            attention=sum(u["state"] in ("repair", "fault") or u["missing"] for u in units),
        )
        items.append(item)
    result = {"categories": categories(c), "blocks": closures(c)}
    if mid is None:
        result.update(
            models=items,
            maintenance=iso(next_maintenance(c.one("SELECT last_reminder FROM stock_maintenance")[0])),
        )
    else:
        result.update(
            model=items[0],
            units=all_units[mid],
            bookings=affected(c, {mid}),
            history=[
                {
                    "at": iso(x["at"]),
                    "event": x["event"],
                    "actor": names(json.loads(x["profile"] or "{}")) or "Система",
                    "note": x["note"],
                    "detail": json.loads(x["detail"]),
                }
                for x in c.all(
                    """SELECT s.*,u.profile FROM stock_events s LEFT JOIN users u ON s.actor=u.id
                WHERE s.model_id=? AND s.unit_id IS NULL ORDER BY s.id DESC""",
                    mid,
                )
            ],
        )
    return result


def repair_impact(c, uid):
    unit = get_unit(c, uid)
    mid = unit["model_id"]
    row = get_model(c, mid)
    candidates = []
    requests = {}
    for entry, booking in _affected(c, {mid}):
        candidates.append(entry)
        if booking["issue_at"] is None and booking["ends"] > c.now:
            requests[booking["id"]] = (
                booking["starts"],
                booking["ends"],
                json.loads(booking["items"])[str(mid)],
            )
    left = row["ready"]
    if unit["state"] == "ready" and not unit["missing"]:
        left = max(0, left - 1)
    short = repair_shortages(c, {**dict(row), "ready": left}, uid, requests)
    for entry in candidates:
        entry["shortage"] = entry["id"] in short
    return {
        "bookings": candidates,
        "token": digest(packed([uid, unit["version"], row["version"], left, candidates])),
    }


def read(c, parts):
    access.allow(c, "admin", conceal=True)
    match parts:
        case []:
            return inventory(c)
        case ["models", number]:
            return inventory(c, key(number))
        case ["units", number]:
            uid = key(number)
            return {"unit": passport(c, uid), "team": team(c), **repair_impact(c, uid)}
        case ["export"]:
            access.allow(c, "senior")
            from .stock_excel import export

            return export(c)
    hidden()


def gate(parts, b):
    return (
        "admin"
        if parts and parts[0] == "units" and b.get("action") in ("note", "move", "problem")
        else "senior"
    )


def command(c, method, parts, b):

    access.allow(c, gate(parts, b))
    match method, parts:
        case "POST", ["models"]:
            return edit_model(c, b)
        case "PUT", ["models", number]:
            return edit_model(c, b, key(number))
        case "POST", ["models", number]:
            return model_action(c, key(number), b)
        case "POST", ["models", number, "units"]:
            return add_units(c, get_model(c, key(number)), b)
        case "POST", ["units", number]:
            uid = key(number)
            if b.get("action") == "state":
                if b.get("token") != repair_impact(c, uid)["token"]:
                    conflict("Данные обновились. Проверь влияние на брони.")
                b = {k: v for k, v in b.items() if k != "token"}
            return act(c, uid, b)
        case "POST", ["categories"]:
            return edit_category(c, b)
        case "PUT", ["categories", number]:
            return edit_category(c, b, key(number))
        case "POST", ["blocks", "preview"]:
            return block_action(c, b, preview=True)
        case "POST", ["blocks"]:
            return block_action(c, b, preview=False)
        case "POST", ["blocks", number]:
            return open_block(c, key(number), b)
        case "POST", ["import", "preview"] | ["import", "apply"]:
            from .stock_excel import ingest

            return ingest(c, b, preview=parts[-1] == "preview")
    hidden()
