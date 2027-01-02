"""Reservation peaks and actual numbered releases for one shared equipment fund."""

import json
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import defaultdict

from . import access
from .common import LEVELS, Problem, bad, clean, hidden, level_name

PREP = 30 * 60
OPEN_END = 2**60
PAGE_SIZE = 12
SEARCH_FIELDS = ("name", "full", "category", "brand", "description", "contents", "mount", "battery")
LEVEL_OPTIONS = (*LEVELS, "special", "senior")
ELIGIBLE = """u.state='ready' AND u.missing=0 AND u.removed IS NULL AND NOT EXISTS
              (SELECT 1 FROM stock_faults f WHERE f.unit_id=u.id AND f.closed IS NULL)"""


def period(start, end):
    if type(start) is not int or type(end) is not int or not 0 <= start < end < OPEN_END:
        bad("Проверь начало и конец срока аренды.")


def quantity(value):
    return type(value) is int and 1 <= value <= 999999


def fold(value):
    return "".join(ch for ch in clean(value).casefold().replace("ё", "е") if ch.isalnum())


def matches(model, query):
    return all(fold(term) in fold(model["search"]) for term in clean(query).split())


def models(c, model_id=None, *, selected=None, summary=False):
    if model_id is not None:
        selected = {model_id}
    if selected is not None and not selected:
        return []
    # Apply the same restriction to the unit aggregation and the list of models.
    ids = json.dumps(sorted(selected)) if selected is not None else None
    ids_filter = " IN (SELECT value FROM json_each(?))"
    unit_filter = " AND u.model_id" + ids_filter if ids else ""
    model_filter = " AND m.id" + ids_filter if ids else ""
    fields = (
        "m.id,m.name,m.full,m.category_id,m.kind,m.level,m.published,m.archived,"
        "m.lens_included,m.battery_included,m.mount,m.battery,m.rental_limit"
        if summary
        else "m.*"
    )
    return c.all(
        f"""WITH counts AS (
          SELECT u.model_id, count(*) AS accounted,
          sum(CASE WHEN {ELIGIBLE} THEN 1 ELSE 0 END) AS ready,
          count(h.id) AS issued FROM units u
          LEFT JOIN holdings h ON h.unit_id=u.id AND h.received IS NULL
          WHERE u.removed IS NULL {unit_filter} GROUP BY u.model_id)
          SELECT {fields}, mc.parts AS package_parts,
          a.name AS category, a.level AS category_level, a.visible, a.icon,
          coalesce(n.ready,0) AS ready, coalesce(n.accounted,0) AS accounted, coalesce(n.issued,0) AS issued
          FROM models m JOIN stock_categories a ON a.id=m.category_id
          LEFT JOIN counts n ON n.model_id=m.id
          LEFT JOIN model_contents mc ON mc.model_id=m.id
          WHERE m.removed IS NULL {model_filter}
          ORDER BY a.position,a.id,m.id""",
        *((ids, ids) if ids else ()),
    )


def blocks(c, start, end):
    result = defaultdict(list)
    for row in c.all(
        """SELECT * FROM stock_blocks WHERE ended IS NULL AND starts<?
           AND (model_id IS NOT NULL OR until_at IS NULL OR until_at>?) ORDER BY starts,id""",
        end,
        start,
    ):
        key = ("model", row["model_id"]) if row["model_id"] else ("category", row["category_id"])
        result[key].append(row)
    return result


def active_blocks(index, model):
    return index.get(("model", model["id"]), []) + index.get(("category", model["category_id"]), [])


def exposure(model, reasons, now):
    return bool(
        model["published"]
        and model["visible"]
        and model["archived"] is None
        and not any(b["hidden"] and b["starts"] <= now for b in reasons)
    )


def policy(c, user, responsible):
    if type(responsible) is not bool:
        bad("Проверь отметку ответственного за медиа.")
    u = user if user is not None else c.me
    permissions = access.rights(c, u)
    if not permissions["member"]:
        return dict.fromkeys(LEVEL_OPTIONS, "Нет доступа к бронированию. Проверь профиль и правила.")
    if any(r["scope"] in {"equipment", "all", "account"} for r in access.restrictions(c, u["id"])):
        return dict.fromkeys(LEVEL_OPTIONS, "Бронирование техники ограничено. Подробности в профиле.")
    # The legacy "senior" model level limits equipment to the team.
    # Actual senior-only actions continue to use access.allow(c, "senior").
    if permissions["admin"]:
        return {}
    profile = json.loads(u["profile"])
    level = profile.get("level")
    rank = LEVELS.index(level) if level in LEVELS else -1
    if responsible or permissions["special"]:
        rank = LEVELS.index("Активист")
    denied = {k: f"Нужен уровень «{level_name(k)}»." for i, k in enumerate(LEVELS) if i > rank}
    if not permissions["special"]:
        denied["special"] = "Только для глав и администраторов."
    denied["senior"] = "Только для администраторов."
    return denied


def restricted(model, denied):
    return next(
        (denied[level] for level in (model["category_level"], model["level"]) if level in denied), ""
    )


def _search_text(model, tags, specs):
    return " ".join((*(model[f] for f in SEARCH_FIELDS), *tags, *specs.keys(), *specs.values()))


def base_model(model):
    tags, specs = json.loads(model["tags"]), json.loads(model["specs"])
    search = _search_text(model, tags, specs)
    return {
        **{f: model[f] for f in (*SEARCH_FIELDS, "id", "kind", "level", "photo", "guide", "icon")},
        "categoryId": model["category_id"],
        "categoryLevel": model["category_level"],
        "guideUrl": model["guide_url"],
        "packageParts": json.loads(model["package_parts"]) if model["package_parts"] else [],
        "tags": tags,
        "specs": specs,
        "search": search,
        "numbered": bool(model["numbered"]),
        "lensIncluded": bool(model["lens_included"]),
        "batteryIncluded": bool(model["battery_included"]),
        "total": min(model["rental_limit"], model["ready"]),
    }


def demand(
    c, start, end, exclude=None, model_id=None, *, selected=None, withdrawn_unit=None, reserved=None
):
    """Two independent counters. A unit cools down, a rental slot is released on receipt.

    Numbered issues replace the planned composition. Returned numbers never stay reserved
    for the rest of the original period, even when a sibling is under review.
    A repair preview removes a physical unit from supply, so its preparation must
    not use up a second unit. It still counts as a loan until actual receipt.
    """
    if model_id is not None:
        selected = {model_id}
    ids = json.dumps(sorted(selected)) if selected is not None else None
    events = defaultdict(lambda: defaultdict(lambda: [0, 0]))

    def add(mid, first, last, count, physical=True):
        if first >= end or last + PREP <= start or first > last:
            return
        first = max(first, start)
        line = events[mid]
        if physical:
            line[first][0] += count
            line[min(last + PREP, end)][0] -= count
        if last > start:
            line[first][1] += count
            line[min(last, end)][1] -= count

    for row in c.all(
        """SELECT b.id,b.starts,b.ends,b.items FROM bookings b WHERE b.kind='equipment'
        AND b.closed_at IS NULL AND b.status IN ('pending','approved','correction')
        AND (b.status!='correction' OR b.due IS NULL OR b.due>?)
        AND b.issue_at IS NULL AND b.starts<? AND b.ends>?
        AND (? IS NULL OR b.id!=?)
        AND NOT EXISTS (SELECT 1 FROM holdings h WHERE h.booking_id=b.id)""",
        c.now,
        end,
        start - PREP,
        exclude,
        exclude,
    ):
        for key, count in json.loads(row["items"]).items():
            mid = int(key)
            if selected is None or mid in selected:
                add(mid, row["starts"], row["ends"], count)
                if reserved is not None:
                    reserved.add(row["id"])
    for row in c.all(
        f"""SELECT h.unit_id,h.issued,h.received,b.ends,b.id,b.data,u.model_id,({ELIGIBLE}) AS physical
            FROM holdings h JOIN units u ON u.id=h.unit_id JOIN bookings b ON h.booking_id=b.id
            WHERE (h.received IS NULL OR h.received>?) AND h.issued<?
            AND (? IS NULL OR u.model_id IN (SELECT value FROM json_each(?)))
            AND (h.received IS NOT NULL OR ? IS NULL OR b.id!=?)""",
        start - PREP,
        end,
        ids,
        ids,
        exclude,
        exclude,
    ):
        release = row["received"]
        if release is None:
            eta = json.loads(row["data"]).get("eta")
            # A promised return does not release an overdue unit.
            release = (
                OPEN_END if c.now >= row["ends"] else max(row["ends"], eta if type(eta) is int else 0)
            )
        physical = row["physical"] and row["unit_id"] != withdrawn_unit
        add(row["model_id"], row["issued"], release, 1, physical)
    return events


def repair_shortages(c, model, uid, requests):
    """Check all pending handovers against one snapshot of the remaining stock."""
    if not requests:
        return set()
    start = min(a for a, _, _ in requests.values())
    end = max(b for _, b, _ in requests.values()) + PREP
    reserved = set()
    events = demand(c, start, end, model_id=model["id"], withdrawn_unit=uid, reserved=reserved)
    line = events.get(model["id"], {})
    times = sorted({start, *line})
    physical, loans = [], []
    used = rented = 0
    for at in times:
        units, slots = line.get(at, (0, 0))
        used += units
        rented += slots
        physical.append(used)
        loans.append(rented)

    short = set()
    for booking, (a, b, count) in requests.items():
        # A live reservation is already included throughout its own rental
        # and preparation. Only add the requested quantity if absent.
        extra = 0 if booking in reserved else count
        first = bisect_right(times, a) - 1
        if (
            max(physical[first : bisect_left(times, b + PREP)]) + extra > model["ready"]
            or max(loans[first : bisect_left(times, b)]) + extra > model["rental_limit"]
        ):
            short.add(booking)
    return short


def stock_intervals(model, events, start, end, closures=(), *, rental_end=None):
    line = events.get(model["id"], {})
    shutdown = defaultdict(int)
    for block in closures:
        until = OPEN_END if block["model_id"] else block["until_at"] or OPEN_END
        if block["starts"] < end and until > start:
            shutdown[max(start, block["starts"])] += 1
            shutdown[min(end, until)] -= 1
    points = {start, end, *line, *shutdown}
    if rental_end is not None:
        points.add(rental_end)
    edges = sorted(points)
    units = loans = closed = 0
    intervals = []
    for a, b in zip(edges, edges[1:], strict=False):
        phys, cap = line.get(a, (0, 0))
        units += phys
        loans += cap
        closed += shutdown[a]
        count = model["ready"] - units
        if rental_end is None or a < rental_end:
            count = min(count, model["rental_limit"] - loans)
        count = 0 if closed else max(0, count)
        physical = max(0, model["ready"] - units)
        extra = {"physical": physical} if physical != count else {}
        if (
            intervals
            and intervals[-1]["available"] == count
            and intervals[-1].get("physical", count) == physical
        ):
            intervals[-1]["end"] = b
        else:
            intervals.append({"start": a, "end": b, "available": count, **extra})
    return intervals


def fits(segments, start, end, count):
    """Check proposed rental and its trailing preparation with a precomputed timeline."""
    if (
        not segments
        or segments[0]["start"] > start
        or segments[-1]["end"] < end + PREP
        or end <= start
        or not quantity(count)
    ):
        return False
    for segment in segments:
        if segment["end"] <= start or segment["start"] >= end + PREP:
            continue
        if segment["start"] < end and segment["available"] < count:
            return False
        if segment["end"] > end and segment.get("physical", segment["available"]) < count:
            return False
    return True


def _summary(model):
    icon = model["icon"]
    if icon not in ("camera", "lens", "battery", "audio", "stand", "light"):
        icon = "other"
    return {
        **{
            k: model[k] for k in ("id", "name", "full", "category", "kind", "level", "mount", "battery")
        },
        "photo": "/art/equipment-" + icon + ".svg",
        **({"packageParts": json.loads(model["package_parts"])} if model["package_parts"] else {}),
        "total": min(model["rental_limit"], model["ready"]),
        "lensIncluded": bool(model["lens_included"]),
        "batteryIncluded": bool(model["battery_included"]),
    }


def project(model, denied, reasons, start=None, end=None, events=None, *, summary=False):
    out = _summary(model) if summary else base_model(model)
    amount = out["total"]
    reason = restricted(model, denied)
    if reasons:
        amount = 0
        block = reasons[0]
        reason = "Выдача приостановлена. " + block["reason"]
        out["closedUntil"] = block["until_at"]
        out["manualOpen"] = bool(block["model_id"])
    elif start is not None:
        segments = stock_intervals(model, events, start, end + PREP, rental_end=end)
        amount = min(part["available"] for part in segments)
    out["allowed"] = not reason
    out["available"] = amount
    out["reason"] = reason or (
        ""
        if amount
        else "Нет свободных экземпляров на весь срок."
        if out["total"]
        else "Нет исправных экземпляров для выдачи."
    )
    return out


def catalog(
    c,
    start=None,
    end=None,
    *,
    responsible=False,
    exclude=None,
    user=None,
    selected=None,
    summary=False,
    current=False,
):
    if start is not None or end is not None:
        period(start, end)
    if selected is not None and not selected:
        return []
    denied = policy(c, user, responsible)
    index = blocks(c, start, end) if start is not None else blocks(c, c.now, c.now + 1)
    events = demand(c, start, end + PREP, exclude, selected=selected) if start is not None else None
    # A point-in-time count is a hint, not a limit for a future undated cart.
    # No exclusion here, even when the viewer is editing a current reservation.
    current_events = (
        demand(c, c.now, c.now + 1, selected=selected) if current and start is None else None
    )
    result = []
    for model in models(c, selected=selected, summary=summary):
        reasons = active_blocks(index, model)
        if exposure(model, reasons, c.now):
            item = project(model, denied, reasons, start, end, events, summary=summary)
            if current_events is not None and item["allowed"]:
                item["availableNow"] = stock_intervals(model, current_events, c.now, c.now + 1)[0][
                    "available"
                ]
            result.append(item)
    return result


def _page(c, start, end, page, query, category, only_free, items, options):
    """Public search and category first. Only the free filter needs stock before paging."""
    terms = [t for word in unicodedata.normalize("NFKC", query).split() if (t := fold(word))]
    needle = "".join(terms)
    # The unfiltered view needs only the public category and model identifiers.
    fields = (
        ", m.name, m.full, m.brand, m.description, m.contents, m.mount, m.battery, m.tags, m.specs"
        if needle
        else ""
    )
    index = blocks(c, start, end) if start is not None else blocks(c, c.now, c.now + 1)
    categories = {}
    offset = page * PAGE_SIZE
    ids = []
    candidates = set()
    total = 0
    for row in c.sql(f"""SELECT m.id, m.category_id, a.name AS category, m.published, m.archived, a.visible {fields}
          FROM models m JOIN stock_categories a ON a.id=m.category_id
          WHERE m.removed IS NULL AND m.published=1 AND m.archived IS NULL AND a.visible=1
          ORDER BY a.position,a.id,m.id"""):
        if not exposure(row, active_blocks(index, row), c.now):
            continue
        categories[row["category"]] = None
        if category and row["category"] != category:
            continue
        if needle:
            text = _search_text(row, json.loads(row["tags"]), json.loads(row["specs"]))
            haystack = fold(unicodedata.normalize("NFKC", text))
            if needle not in haystack and not all(len(t) > 1 and t in haystack for t in terms):
                continue
        if only_free:
            candidates.add(row["id"])
            continue
        if offset <= total < offset + PAGE_SIZE:
            ids.append(row["id"])
        total += 1
    rows = None
    if only_free:
        # Exactly one interval snapshot, including the cart outside this search. Keep a
        # short or denied line in the basket, never count it as a free search result.
        basket = {int(k) for k in items}
        rows = catalog(c, start, end, **options, selected=candidates | basket, summary=True)
        available = [
            row["id"]
            for row in rows
            if row["id"] in candidates
            and row["allowed"]
            and row["available"] >= items.get(str(row["id"]), 1)
        ]
        total = len(available)
        ids = available[offset : offset + PAGE_SIZE]
        selected = basket | set(ids)
        rows = [row for row in rows if row["id"] in selected]
    return {
        "categories": list(categories),
        "page": page,
        "size": PAGE_SIZE,
        "total": total,
        "ids": ids,
        "category": category,
        "query": query,
        **({"onlyFree": True} if only_free else {}),
    }, rows


def _accessories(c, entries):
    cameras = [m for m in entries if m["kind"] == "camera"]
    if not cameras:
        return set()
    lenses = {m["mount"] for m in cameras if m["mount"] and not m["lensIncluded"]}
    batteries = {m["battery"] for m in cameras if m["battery"] and not m["batteryIncluded"]}
    return {
        r[0]
        for r in c.sql(
            """SELECT id FROM models WHERE removed IS NULL AND (
              (kind='lens' AND mount IN (SELECT value FROM json_each(?))) OR
              (kind='battery' AND battery IN (SELECT value FROM json_each(?))))""",
            json.dumps(sorted(lenses)),
            json.dumps(sorted(batteries)),
        )
    }


def _replacement_pool(c, entries, items):
    """Only expand a short basket, never expose alternatives for a hidden model."""
    short = [
        m["id"] for m in entries if items.get(str(m["id"]), 0) > (m["available"] if m["allowed"] else 0)
    ]
    if not short:
        return set()
    return {
        r[0]
        for r in c.sql(
            """SELECT DISTINCT dst.id
                 FROM models src JOIN models dst
                   ON dst.category_id=src.category_id AND dst.kind=src.kind
                WHERE src.id IN (SELECT value FROM json_each(?))
                  AND dst.removed IS NULL AND dst.published=1 AND dst.archived IS NULL
                  AND (src.kind!='lens' OR (src.mount!='' AND dst.mount=src.mount))
                  AND (src.kind!='battery' OR (src.battery!='' AND dst.battery=src.battery))""",
            json.dumps(short),
        )
    }


def _page_compatibility(entries, items, ids):
    """Hints contain counts only. Avoid conclusions about a partly hidden selection."""
    if not items.keys() <= {str(item["id"]) for item in entries}:
        return {}
    cameras = [item for item in entries if item["kind"] == "camera" and str(item["id"]) in items]
    if not cameras or any(not item["allowed"] for item in cameras):
        return {}
    hints = {}
    for model in entries:
        if model["id"] not in ids or not model["allowed"]:
            continue
        field = {"lens": "mount", "battery": "battery"}.get(model["kind"])
        if field and model[field] and all(cam[field] for cam in cameras):
            hints[str(model["id"])] = {
                "matched": sum(cam[field] == model[field] for cam in cameras),
                "cameras": len(cameras),
            }
    return hints


def public_catalog(
    c, start, end, options, *, view, items, model_id, page, query, category, only_free=False
):
    selected = {int(k) for k in items}
    result = {}
    models = None
    if model_id is not None:
        selected.add(model_id)
    elif view == "catalog":
        result["catalog"], models = _page(
            c, start, end, page, query, category, only_free, items, options
        )
        selected.update(result["catalog"]["ids"])
    if models is None:
        models = catalog(
            c,
            start,
            end,
            **options,
            selected=None if view == "kits" else selected,
            summary=True,
            current=True,
        )
    if "catalog" in result and items:
        hints = _page_compatibility(models, items, result["catalog"]["ids"])
        if hints:
            result["catalog"]["compatibility"] = hints
    if view == "cart":
        accessories = _accessories(c, models)
        replacements = _replacement_pool(c, models, items) if model_id is None else set()
        extra = (accessories | replacements) - selected
        if extra:
            # Use the same user, period, edits and stock policy as the basket itself.
            models.extend(
                m
                for m in catalog(c, start, end, **options, selected=extra, summary=True, current=True)
                if m["id"] in accessories or (m["allowed"] and m["available"] > 0)
            )
    for model in models:
        if model["id"] == model_id:
            detail = c.one(
                """SELECT photo,description,brand,contents,guide,guide_url AS guideUrl,specs
                                FROM models WHERE id=?""",
                model_id,
            )
            model.update(detail)
            model["specs"] = json.loads(detail["specs"])
        elif view == "catalog":
            # A count in the rental pool is not an interval-specific availability check.
            if start is None:
                model.pop("available")
            for key in ("mount", "battery", "lensIncluded", "batteryIncluded"):
                model.pop(key)
    result["models"] = models
    return result


def calendar(c, model_id, start, end, *, responsible=False, exclude=None, user=None):
    period(start, end)
    rows = models(c, model_id, summary=True)
    if not rows:
        hidden()
    model = rows[0]
    reasons = active_blocks(blocks(c, start, end), model)
    if not exposure(model, reasons, c.now):
        hidden()
    if restricted(model, policy(c, user, responsible)):
        return [{"start": start, "end": end, "available": 0}]
    return stock_intervals(model, demand(c, start, end, exclude, model_id), start, end, reasons)


def check(c, items, start, end, *, responsible=False, exclude=None, user=None):
    period(start, end)
    if (
        not isinstance(items, dict)
        or not items
        or not all(
            isinstance(k, str) and re.fullmatch(r"[1-9][0-9]{0,15}", k) and quantity(v)
            for k, v in items.items()
        )
    ):
        bad("Выбери технику и укажи количество от 1 до 999999.")
    by_id = {
        str(m["id"]): m
        for m in catalog(
            c,
            start,
            end,
            responsible=responsible,
            exclude=exclude,
            user=user,
            selected={int(k) for k in items},
            summary=True,
        )
    }
    errors = {}
    denied = False
    for key, count in items.items():
        model = by_id.get(key)
        if not model:
            errors[key] = "Позиция больше не доступна в каталоге."
        elif not model["allowed"]:
            denied = True
            errors[key] = f"{model['name']}. {model['reason']}"
        elif count > model["available"]:
            errors[key] = (
                f"{model['name']}. Нужно {count}, доступно {model['available']}. Измени количество или срок."
            )
    if errors:
        raise Problem(
            403 if denied else 409,
            "STOCK_DENIED" if denied else "STOCK_SHORTAGE",
            next(iter(errors.values())),
            errors,
        )


def issue_inventory(c, booking_id, *, selected=None):
    """Compute one authorized snapshot of quantities and physical labels for handover.

    A quantity is the maximum across the entire rental plus preparation.
    The alternative physical numbers are *not* capped by that quantity.
    """
    access.allow(c, "admin")
    booking = c.one(
        "SELECT * FROM bookings WHERE id=? AND kind='equipment' AND closed_at IS NULL", booking_id
    )
    if not booking:
        hidden()
    entries = catalog(
        c,
        c.now,
        max(c.now + 1, booking["ends"]),
        user=c.user(booking["user_id"]),
        responsible=bool(booking["responsible"]),
        exclude=booking_id,
        selected=selected,
    )
    index = {m["id"]: dict(m, units=[]) for m in entries}
    allowed = [m["id"] for m in entries if m["allowed"] and m["available"]]
    if allowed:
        for unit in c.all(
            f"""SELECT u.id,u.model_id,u.number,u.state,u.place,u.pinned,u.pinned_photo AS pinnedPhoto,
              coalesce(nullif(u.contents,''),m.contents) AS contents,m.numbered
              FROM units u JOIN models m ON m.id=u.model_id
              WHERE u.model_id IN (SELECT value FROM json_each(?)) AND {ELIGIBLE}
                AND NOT EXISTS (SELECT 1 FROM holdings h WHERE h.unit_id=u.id AND (h.received IS NULL OR h.received>?))
              ORDER BY u.model_id, u.number""",
            json.dumps(allowed),
            c.now - PREP,
        ):
            index[unit["model_id"]]["units"].append(dict(unit))
    return index


def available_units(c, booking_id, model_id):
    model = issue_inventory(c, booking_id, selected={model_id}).get(model_id)
    return model["units"] if model else []
