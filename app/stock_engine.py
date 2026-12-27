"""Reservation peaks and actual numbered releases for one shared equipment fund."""

import json
import re
from collections import defaultdict

from . import access
from .common import LEVELS, Problem, bad, clean, hidden

PREP = 30 * 60
OPEN_END = 2**60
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


def models(c, model_id=None):
    return c.all(
        f"""WITH counts AS (
          SELECT u.model_id, count(*) AS accounted,
          sum(CASE WHEN {ELIGIBLE} THEN 1 ELSE 0 END) AS ready,
          count(h.id) AS issued FROM units u
          LEFT JOIN holdings h ON h.unit_id=u.id AND h.received IS NULL
          WHERE u.removed IS NULL GROUP BY u.model_id)
          SELECT m.*, a.name AS category, a.level AS category_level, a.visible, a.icon,
          coalesce(n.ready,0) AS ready, coalesce(n.accounted,0) AS accounted, coalesce(n.issued,0) AS issued
          FROM models m JOIN stock_categories a ON a.id=m.category_id
          LEFT JOIN counts n ON n.model_id=m.id
          WHERE m.removed IS NULL AND (? IS NULL OR m.id=?)
          ORDER BY a.position,a.id,m.id""",
        model_id,
        model_id,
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
    return index["model", model["id"]] + index["category", model["category_id"]]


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
    profile = json.loads(u["profile"])
    level = profile.get("level")
    rank = LEVELS.index(level) if level in LEVELS else -1
    if responsible:
        rank = LEVELS.index("Активист")
    denied = {k: f"Нужен уровень «{k}»." for i, k in enumerate(LEVELS) if i > rank}
    if not permissions["special"]:
        denied["special"] = "Только для глав и администраторов Media Tech."
    if not permissions["senior"]:
        denied["senior"] = "Только для старших администраторов."
    return denied


def restricted(model, denied):
    return next(
        (denied[level] for level in (model["category_level"], model["level"]) if level in denied), ""
    )


def base_model(model):
    tags, specs = json.loads(model["tags"]), json.loads(model["specs"])
    fields = ("name", "full", "category", "brand", "description", "contents", "mount", "battery")
    search = " ".join((*(model[f] for f in fields), *tags, *specs.keys(), *specs.values()))
    return {
        **{f: model[f] for f in (*fields, "id", "kind", "level", "photo", "guide", "icon")},
        "categoryId": model["category_id"],
        "categoryLevel": model["category_level"],
        "guideUrl": model["guide_url"],
        "tags": tags,
        "specs": specs,
        "search": search,
        "numbered": bool(model["numbered"]),
        "lensIncluded": bool(model["lens_included"]),
        "batteryIncluded": bool(model["battery_included"]),
        "total": min(model["rental_limit"], model["ready"]),
    }


def demand(c, start, end, exclude=None, model_id=None):
    """Two independent counters. A unit cools down, a rental slot is released on receipt.

    Numbered issues replace the planned composition. Returned numbers never stay reserved
    for the rest of the original period, even when a sibling is under review.
    """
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
        """SELECT b.starts,b.ends,b.items FROM bookings b WHERE b.kind='equipment'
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
            if model_id is None or mid == model_id:
                add(mid, row["starts"], row["ends"], count)
    for row in c.all(
        f"""SELECT h.unit_id,h.issued,h.received,b.ends,b.id,b.data,u.model_id,({ELIGIBLE}) AS physical
            FROM holdings h JOIN units u ON u.id=h.unit_id JOIN bookings b ON h.booking_id=b.id
            WHERE (h.received IS NULL OR h.received>?) AND h.issued<?
            AND (? IS NULL OR u.model_id=?) AND (h.received IS NOT NULL OR ? IS NULL OR b.id!=?)""",
        start - PREP,
        end,
        model_id,
        model_id,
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
        add(row["model_id"], row["issued"], release, 1, row["physical"])
    return events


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


def project(model, denied, reasons, start=None, end=None, events=None):
    out = base_model(model)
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


def catalog(c, start=None, end=None, *, responsible=False, exclude=None, user=None):
    if start is not None or end is not None:
        period(start, end)
    denied = policy(c, user, responsible)
    index = blocks(c, start, end) if start is not None else blocks(c, c.now, c.now + 1)
    events = demand(c, start, end + PREP, exclude) if start is not None else None
    result = []
    for model in models(c):
        reasons = active_blocks(index, model)
        if exposure(model, reasons, c.now):
            result.append(project(model, denied, reasons, start, end, events))
    return result


def calendar(c, model_id, start, end, *, responsible=False, exclude=None, user=None):
    period(start, end)
    rows = models(c, model_id)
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
        for m in catalog(c, start, end, responsible=responsible, exclude=exclude, user=user)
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


def available_units(c, booking_id, model_id):
    access.allow(c, "admin")
    booking = c.one(
        "SELECT * FROM bookings WHERE id=? AND kind='equipment' AND closed_at IS NULL", booking_id
    )
    if booking is None:
        hidden()
    recipient = c.user(booking["user_id"])
    start = c.now
    end = max(start + 1, booking["ends"])
    rows = models(c, model_id)
    if not rows:
        return []
    model = rows[0]
    closures = active_blocks(blocks(c, start, end), model)
    if not exposure(model, closures, c.now):
        return []
    result = project(
        model,
        policy(c, recipient, bool(booking["responsible"])),
        closures,
        start,
        end,
        demand(c, start, end, booking_id, model_id),
    )
    if not result["allowed"] or not result["available"]:
        return []
    return [
        dict(row)
        for row in c.all(
            f"""SELECT u.id,u.model_id,u.number,u.state,u.place,u.pinned,u.pinned_photo AS pinnedPhoto,
        coalesce(nullif(u.contents,''),m.contents) AS contents,m.numbered
        FROM units u JOIN models m ON m.id=u.model_id WHERE u.model_id=? AND {ELIGIBLE}
        AND NOT EXISTS (SELECT 1 FROM holdings h WHERE h.unit_id=u.id AND (h.received IS NULL OR h.received>?))
        ORDER BY u.number""",
            model_id,
            c.now - PREP,
        )
    ]
