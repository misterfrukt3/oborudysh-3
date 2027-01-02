"""Public resource, cart, reservation and schedule endpoints."""

import json

from . import access, stock, stock_engine, studio_photos, tasks
from . import rental_actions as actions
from . import rental_cart as cart
from . import rental_views as views
from . import schedule as sc
from .booking_core import booking, key, name
from .common import Problem, bad, hidden, iso, limited, only
from .work_cases import blocked_needs


def gate(parts, b):
    if parts[:1] == ["studios"]:
        return "senior"
    if parts in (["config"], ["blocks"]) or (parts == ["kits"] and b.get("shared") is True):
        return "senior"
    if parts[:1] == ["booking"] and isinstance(b.get("action"), str) and b["action"] in actions.STAFF:
        return "admin"
    return "member"


def config(c, manage=False):
    settings = sc.settings(c)
    data = {k: v for k, v in settings.items() if manage or k in sc.KINDS}
    if not manage:
        return {
            "data": data,
            "blocked": {k: sorted(blocked_needs(c, k)) for k in sc.ROOMS},
            "photos": studio_photos.overview(c),
        }
    access.allow(c, "senior")
    blocks = [
        {
            "id": r["id"],
            "room": r["room"],
            "start": iso(r["starts"]),
            "end": iso(r["ends"]),
            "reason": r["reason"],
            "actor": name(c, r["actor"]),
        }
        for r in c.all(
            "SELECT * FROM studio_blocks WHERE removed IS NULL AND ends>? ORDER BY starts", c.now
        )
    ]
    active = [
        {
            "number": r["id"],
            "displayNo": r["ref_no"],
            "kind": r["kind"],
            "start": iso(r["starts"]),
            "end": iso(r["ends"]),
            "title": r["title"],
        }
        for r in c.all(
            "SELECT * FROM bookings WHERE closed_at IS NULL AND ends>=? ORDER BY starts", c.now
        )
    ]
    return {
        "data": data,
        "version": c.schedule_version,
        "blocks": blocks,
        "active": active,
        "photos": studio_photos.overview(c),
    }


def home(c):
    active = views.mine(c)["items"]
    d = cart.draft(c)
    return {
        "items": active[:3],
        "total": len(active),
        "draft": d,
        **({"board": tasks.board_count(c)} if tasks.can_board(c) else {}),
    }


def read(c, parts):
    if parts == ["returns"]:
        return views.returns(c)
    access.allow(c, "member")
    match parts:
        case []:
            return home(c)
        case ["draft"]:
            return cart.draft(c)
        case ["kits"]:
            return cart.kits(c)
        case ["config"]:
            return config(c, True)
        case ["refusals"]:
            access.allow(c, "admin")
            return {"data": {"refusals": sc.settings(c)["refusals"]}}
        case ["policy"]:
            return config(c)
        case ["studios", room, "photo", version]:
            return studio_photos.read(c, room, key(version))
        case ["mine"]:
            return views.mine(c)
        case ["booking", n]:
            return views.details(c, n)
        case ["day", date]:
            day = sc.parse_day(date)
            return {k: sc.studio_day(c, k, day) for k in sc.ROOMS}
    hidden()


def command(c, method, parts, b):
    match method, parts:
        case "PUT", ["draft"]:
            return cart.save(c, b)
        case "POST", ["kits"]:
            return cart.manage(c, b)
        case "POST", ["bookings"]:
            return actions.create(c, b)
        case "POST", ["booking", n]:
            return actions.act(c, n, b)
        case "PUT", ["config"]:
            return sc.save(c, b)
        case "PUT", ["studios", room, "photo"]:
            return studio_photos.publish(c, room, b)
        case "POST", ["blocks"]:
            return sc.blocks(c, b)
    hidden()


def studio_suggestions(c, kind, start, duration, p, existing, needs):
    rule = sc.settings(c)[kind]
    if duration < rule["minimum"] * 60 or duration >= sc.DAY:
        return []
    if needs and (set(needs) - set(rule["needs"]) or set(needs) & blocked_needs(c, kind)):
        return []
    exclude = existing["id"] if existing else None
    earliest = (c.now + 59) // 60 * 60
    latest = c.now + rule["days"] * sc.DAY
    latest -= latest % 60
    requested_day = sc.midnight(max(start, c.now))
    today = sc.midnight(c.now)
    # Visit days in order of their best possible start, before querying bookings.
    # An evening yesterday can be much closer than a morning tomorrow.
    days = []
    for offset in range(-14, 15):
        d = requested_day + offset * sc.DAY
        if d < today or (not p["admin"] and d > latest):
            continue
        days.append((max(0, d - start, start - (d + sc.DAY - duration)), d))

    def distance(t):
        return abs(t - start), t

    results = []
    for lower_bound, d in sorted(days):
        if len(results) == 3 and lower_bound > abs(results[-1] - start):
            break
        windows = sc.windows(c, kind, d, p)
        if not any(b - a >= duration for a, b in windows):
            continue
        for a, b in sc.free(windows, sc.ranges(c, kind, d, exclude=exclude)):
            first = max(a, earliest)
            last = b - duration if p["admin"] else min(b - duration, latest)
            if first > last:
                continue
            t = min(max(first, start), last)
            if existing and (kind, t, t + duration) == (
                existing["kind"],
                existing["starts"],
                existing["ends"],
            ):
                # The author's own reservation is excluded from conflicts. Do
                # not suggest it as a new choice when the other slot is taken.
                nearby = [x for x in (t - 60, t + 60) if first <= x <= last]
                if not nearby:
                    continue
                t = min(nearby, key=distance)
            results.append(t)
        # One nearest start per free window, across both sides of the requested date.
        results = sorted(results, key=distance)[:3]
    return [{"start": iso(t), "end": iso(t + duration)} for t in results]


def equipment_calendar(c, b, options, start, end, *, paused=False, existing=None, nearby=False):
    day = (
        max(sc.midnight(start) - 14 * sc.DAY, sc.midnight(c.now))
        if nearby
        else sc.parse_day(b["month"])
    )
    u = options["user"]
    model_id = key(b["model"]) if b.get("model") else None
    items = b.get("items") or ({str(model_id): 1} if model_id else {})
    duration = (end - start) if start else 0
    if duration > 90 * sc.DAY:
        bad("Выбери более короткий срок.")
    if duration and not paused:
        try:
            p = sc.permitted(c, "equipment", u, new=existing is None)
        except Problem as ex:
            if ex.status not in (403, 409):
                raise
            # The submission check explains the restriction independently of stock.
            paused = True
    if not duration or paused:
        p = access.rights(c, u)
    if paused:
        # Keep pickup and return hours for drafts, without offering a time to book.
        duration = 0
    movable = bool(duration) and sc.equipment_duration_allowed(c, duration, existing)
    # A previously extended reservation can still be edited without changing its hours.
    original = (
        existing["starts"] if existing and existing["ends"] - existing["starts"] == duration else None
    )
    hour = start - sc.midnight(start) if start else 0
    moments = {}
    suggestions = []
    rule = sc.settings(c)["equipment"]
    latest = None if p["admin"] else c.now + rule["days"] * sc.DAY
    earliest = (c.now + 59) // 60 * 60
    if not nearby:
        earliest = max(start or 0, earliest)
    timeline = {}
    ids = set(items)
    if model_id:
        ids.add(str(model_id))
    if ids and not paused:
        since = max(day, c.now) if nearby else day
        through = day + 42 * sc.DAY + duration + stock_engine.PREP
        rows = stock.catalog(c, **options, selected={int(k) for k in ids}, summary=True)
        for row in rows:
            # A temporary block can expire inside the displayed period. A missing
            # permission is separate from availability and cannot expire this way.
            if row["allowed"] or "closedUntil" in row:
                timeline[str(row["id"])] = stock.calendar(c, row["id"], since, through, **options)

    def agreement(t):
        try:
            return bool(sc.equipment_hours(c, t, t + duration, p))
        except Problem as ex:
            if ex.code != "SCHEDULE":
                raise
            return None

    def enough(t):
        return sum(
            1 for m, q in items.items() if m in timeline and stock.fits(timeline[m], t, t + duration, q)
        )

    check_stock = bool(timeline.keys() & items.keys())
    suggest = movable and items.keys() <= timeline.keys()
    for i in range(42):
        d = day + i * sc.DAY
        # In a conflict preview only nearby suggestions are returned. Avoid
        # computing the calendar grid and stop once no later day could be closer.
        if nearby and (
            not suggest
            or (latest is not None and d > latest)
            or (len(suggestions) == 3 and d - start > abs(suggestions[-1] - start))
        ):
            break
        issue = sc.windows(c, "equipment", d, p, "issue")
        if not nearby:
            key_date = sc.moscow(d).date().isoformat()
            take = sc.windows(c, "equipment", d, p, "receive")
            when = d + hour
            state = "schedule" if issue or take else "closed"
            by_agreement = False
            # A future draft can show availability before the submission window opens.
            if movable or when == original:
                hint = agreement(when) if when >= c.now or when == original else None
                if hint is None:
                    state = "closed"
                else:
                    by_agreement = hint
                    if check_stock:
                        amount = enough(when)
                        state = "free" if amount == len(items) else "some" if amount else "busy"
            moments[key_date] = {
                "state": state,
                "byAgreement": by_agreement,
                "issue": [[iso(a), iso(z)] for a, z in issue],
                "receive": [[iso(a), iso(z)] for a, z in take],
            }
        first = max(d, earliest)
        if (
            suggest
            and (nearby or len(suggestions) < 3)
            and first < d + sc.DAY
            and (latest is None or first <= latest)
        ):
            # Suggest ordinary opening hours only. An off-hours request is an
            # explicit choice, never the default alternative to a closed slot.
            candidates = {max(v, first) for v, _ in issue}
            if original is not None and first <= original < d + sc.DAY:
                candidates.add(original + 60)
                if nearby:
                    candidates.add(original - 60)
            if nearby:
                # The last eligible day can have no later alternatives. To find the
                # closest earlier start, consider the right edges of free windows too.
                candidates.update(z for _, z in issue)
                if latest is not None:
                    candidates.add(latest - latest % 60)
            for start_seg in timeline.values():
                candidates.update(
                    (s["start"] + 59) // 60 * 60 for s in start_seg if d <= s["start"] < d + sc.DAY
                )
                if nearby:
                    # The loan limit ends at return. Physical stock must remain
                    # sufficient for another 30 minutes, also before the next loan.
                    candidates.update(
                        (s["start"] - lead) // 60 * 60
                        for s in start_seg
                        for lead in (duration, duration + stock_engine.PREP)
                        if d <= s["start"] - lead < d + sc.DAY
                    )
            for x in {sc.midnight(d + duration), sc.midnight(d + duration) + sc.DAY}:
                for a, z in sc.windows(c, "equipment", x, p, "receive"):
                    candidates.add(a - duration)
                    if nearby:
                        candidates.add(z - duration)
            eligible = sorted(
                t
                for t in candidates
                if first <= t < d + sc.DAY and t != original and (latest is None or t <= latest)
            )
            directions = (
                ([t for t in eligible if t > start], [t for t in reversed(eligible) if t < start])
                if nearby
                else (eligible,)
            )
            for times in directions:
                offered = next(
                    (t for t in times if agreement(t) is False and enough(t) == len(items)),
                    None,
                )
                if offered and offered != start:
                    suggestions.append(offered)
            if nearby:
                suggestions = sorted(suggestions, key=lambda t: (abs(t - start), t))[:3]
    return {
        "days": moments,
        "suggestions": [{"start": iso(t), "end": iso(t + duration)} for t in suggestions],
        "timeline": [
            {"start": iso(e["start"]), "end": iso(e["end"]), "available": e["available"]}
            for e in timeline.get(str(model_id), [])
        ],
    }


def preview(c, b):
    access.allow(c, "member")
    if b.get("view") == "mine":
        only(b, "view", "history", "cursor", "q", "kind", "state", "after", "before")
        return views.mine(
            c,
            history=b.get("history") is True,
            cursor=b.get("cursor"),
            q=b.get("q", ""),
            kind=b.get("kind"),
            state=b.get("state"),
            after=sc.parse_day(b["after"]) if b.get("after") else None,
            before=(sc.parse_day(b["before"]) + sc.DAY if b.get("before") else None),
        )
    kind = b.get("kind")
    filters = ("view", "q", "category", "page", "onlyFree", "kit") if kind == "equipment" else ("week",)
    if "week" in b and type(b["week"]) is not bool:
        bad()
    only(
        b,
        "kind",
        "start",
        "end",
        "month",
        "day",
        "items",
        "model",
        "responsible",
        "exclude",
        "needs",
        *filters,
    )
    if kind not in sc.KINDS:
        bad()
    old = booking(c, b["exclude"]) if b.get("exclude") is not None else None
    if old and (old["kind"] == "equipment") != (kind == "equipment"):
        bad()
    user = c.user(old["user_id"]) if old else c.me
    exclude = old["id"] if old else None
    resp = bool(old["responsible"]) if old else b.get("responsible", False)
    if type(resp) is not bool:
        bad()
    start, end = sc.period(b) if b.get("start") and b.get("end") else (None, None)
    items = cart.items(b.get("items", {}), optional=True)
    data = {"now": iso(c.now), "warnings": [], "error": "", "fields": {}}
    pauses = {}
    if not old:
        for resource in (kind,) if kind == "equipment" else sc.ROOMS:
            mode = sc.intake_mode(c, resource)
            if mode["mode"] == "pause":
                pauses[resource] = {"reason": mode["reason"], "until": mode["until"]}
    if pauses:
        data["pauses"] = pauses
    if start:
        try:
            if kind != "equipment" and b.get("needs") is not None:
                if not sc.strings(b["needs"]):
                    bad()
            data["warnings"] = sc.check(
                c,
                kind,
                start,
                end,
                user=user,
                existing=old,
                items=items,
                responsible=resp,
                needs=b.get("needs"),
            )
        except Problem as ex:
            data.update(error=ex.message, fields=ex.fields or {}, code=ex.code)
            if ex.code == "TOO_EARLY":
                data["opensAt"] = iso(sc.opens_at(c, kind, start))
    if kind == "equipment":
        options = {"responsible": resp, "exclude": exclude, "user": user}
        model_id = key(b["model"]) if b.get("model") is not None else None
        view = b.get("view", "catalog")
        page = b.get("page", 0)
        only_free = b.get("onlyFree", False)
        if type(only_free) is not bool or (only_free and start is None):
            bad("Для фильтра свободной техники укажи выдачу и возврат.")
        if view not in ("catalog", "cart", "kits") or type(page) is not int or not 0 <= page <= 1000000:
            bad()
        if "kit" in b:
            if view != "kits" or model_id is not None:
                bad()
            # The cart needs the visible kit version and its actual stock in one snapshot.
            data["kitVersion"] = cart.get_kit(c, b["kit"])["version"]
        if (view != "catalog" or model_id is not None) and any(
            k in b for k in ("q", "category", "page", "onlyFree")
        ):
            bad()
        data.update(
            stock_engine.public_catalog(
                c,
                start,
                end,
                options,
                view=view,
                items=items,
                model_id=model_id,
                page=page,
                only_free=only_free,
                query=limited(b.get("q", ""), 100, "search"),
                category=limited(b.get("category", ""), 100, "category"),
            )
        )
        if b.get("month"):
            data.update(
                equipment_calendar(c, b, options, start, end, paused=kind in pauses, existing=old)
            )
        elif (
            old
            and view == "cart"
            and start
            and data.get("code") in ("STOCK_SHORTAGE", "STOCK_DENIED", "SCHEDULE", "FIELDS")
            and items == json.loads(old["items"])
            and actions.editable(c, old)
            and actions.offer(c, old)
        ):
            # Reuse the calendar's stock snapshot and both handover schedules.
            # The offer card only needs times, not 42 days of calendar data.
            data["suggestions"] = equipment_calendar(
                c, b, options, start, end, existing=old, nearby=True
            )["suggestions"]
    else:
        d = sc.parse_day(b["day"]) if b.get("day") else sc.midnight(start or c.now)
        data["rooms"] = {k: sc.studio_day(c, k, d, exclude=exclude, user=user) for k in sc.ROOMS}
        if b.get("week"):
            # A single snapshot for the strip. Only the selected day may include
            # entitled details. Never expose a title or a staff reason on the strip.
            monday = d - sc.moscow(d).weekday() * sc.DAY
            week = {}
            for offset in range(7):
                day = monday + offset * sc.DAY
                rooms = {}
                for room in sc.ROOMS:
                    daily = (
                        data["rooms"][room]
                        if d == day
                        else sc.studio_day(c, room, day, exclude=exclude, user=user)
                    )
                    rooms[room] = {
                        "hours": daily["hours"],
                        "free": daily["free"],
                        "busy": [
                            {key: block[key] for key in ("start", "end", "gap", "blocked", "mine")}
                            for block in daily["busy"]
                        ],
                    }
                week[sc.moscow(day).date().isoformat()] = rooms
            data["week"] = week
        if start and kind not in pauses and data.get("code") in ("OCCUPIED", "FIELDS"):
            data["suggestions"] = studio_suggestions(
                c, kind, start, end - start, access.rights(c, user), old, b.get("needs")
            )
    return data


def tick(c):
    actions.tick(c)
