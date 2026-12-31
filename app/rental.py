"""Public resource, cart, reservation and schedule endpoints."""

from . import access, stock, stock_engine, tasks
from . import rental_actions as actions
from . import rental_cart as cart
from . import rental_views as views
from . import schedule as sc
from .booking_core import booking, key, name
from .common import Problem, bad, hidden, iso, limited, only
from .work_cases import blocked_needs


def gate(parts, b):
    if parts in (["config"], ["blocks"]) or (parts == ["kits"] and b.get("shared") is True):
        return "senior"
    if parts[:1] == ["booking"] and isinstance(b.get("action"), str) and b["action"] in actions.STAFF:
        return "admin"
    return "member"


def config(c, manage=False):
    settings = sc.settings(c)
    data = {k: v for k, v in settings.items() if manage or k in sc.KINDS}
    if not manage:
        return {"data": data, "blocked": {k: sorted(blocked_needs(c, k)) for k in sc.ROOMS}}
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
    return {"data": data, "version": c.schedule_version, "blocks": blocks, "active": active}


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
    results = []
    requested_day = sc.midnight(max(start, c.now))
    today = sc.midnight(c.now)
    # A conflict on the last eligible day can still have free earlier dates.
    # Keep nearby suggestions bounded even when the studio permits a year ahead.
    offsets = [0, *(n for distance in range(1, 15) for n in (distance, -distance))]
    for offset in offsets:
        d = requested_day + offset * sc.DAY
        if d < today or (not p["admin"] and d > latest):
            continue
        candidates = []
        for a, b in sc.free(sc.windows(c, kind, d, p), sc.ranges(c, kind, d, exclude=exclude)):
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
                if first == last:
                    continue
                t = first if t == last else last
            candidates.append(t)
        for t in sorted(candidates, key=lambda t: (abs(t - start), t)):
            results.append({"start": iso(t), "end": iso(t + duration)})
            if len(results) == 3:
                return results
    return results


def equipment_calendar(c, b, options, start, end, *, paused=False):
    day = sc.parse_day(b["month"])
    u = options["user"]
    p = access.rights(c, u)
    items = b.get("items", {})
    duration = (end - start) if start else 0
    if duration > 90 * sc.DAY:
        bad("Выбери более короткий срок.")
    if paused:
        # Keep pickup and return hours for drafts, without offering a time to book.
        duration = 0
    hour = start - sc.midnight(start) if start else 0
    moments = {}
    offered = None
    suggestions = []
    rule = sc.settings(c)["equipment"]
    timeline = {}
    model_id = key(b["model"]) if b.get("model") else None
    ids = set(items)
    if model_id:
        ids.add(str(model_id))
    if ids and not paused:
        visible = {
            str(r["id"])
            for r in stock.catalog(c, **options, selected={int(k) for k in ids}, summary=True)
        }
        for m in ids & visible:
            timeline[m] = stock.calendar(c, int(m), day, day + 42 * sc.DAY + duration + 1800, **options)
    for i in range(42):
        d = day + i * sc.DAY
        key_date = sc.moscow(d).date().isoformat()
        issue = sc.windows(c, "equipment", d, p, "issue")
        take = sc.windows(c, "equipment", d, p, "receive")

        def proposed(t, issue=issue):
            s = sc.midnight(t + duration)
            return any(a <= t <= z for a, z in issue) and any(
                a <= t + duration <= z for a, z in sc.windows(c, "equipment", s, p, "receive")
            )

        def enough(t):
            return sum(
                1
                for m, q in items.items()
                if timeline.get(m) and stock.fits(timeline[m], t, t + duration, q)
            )

        if duration and (not proposed(d + hour) or d + hour < c.now):
            state = "closed"
        elif not duration:
            state = "schedule" if issue or take else "closed"
        else:
            amount = enough(d + hour)
            state = "free" if amount == len(items) else "some" if amount else "busy"
        moments[key_date] = {
            "state": state,
            "issue": [[iso(a), iso(z)] for a, z in issue],
            "receive": [[iso(a), iso(z)] for a, z in take],
        }
        if (
            duration
            and len(suggestions) < 3
            and d + sc.DAY > start
            and (p["admin"] or d < c.now + rule["days"] * sc.DAY)
        ):
            candidates = {max(v, (c.now + 59) // 60 * 60, start) for v, _ in issue}
            for start_seg in timeline.values():
                candidates.update(
                    (s["start"] + 59) // 60 * 60 for s in start_seg if d <= s["start"] < d + sc.DAY
                )
            for x in {sc.midnight(d + duration), sc.midnight(d + duration) + sc.DAY}:
                candidates.update(a - duration for a, _ in sc.windows(c, "equipment", x, p, "receive"))
            offered = next(
                (
                    t
                    for t in sorted(candidates)
                    if t >= max(start, c.now)
                    and t < d + sc.DAY
                    and (p["admin"] or t <= c.now + rule["days"] * sc.DAY)
                    and proposed(t)
                    and enough(t) == len(items)
                ),
                None,
            )
            if offered and offered != start:
                suggestions.append({"start": iso(offered), "end": iso(offered + duration)})
    return {
        "days": moments,
        "suggestions": suggestions,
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
    filters = ("view", "q", "category", "page", "onlyFree") if kind == "equipment" else ("week",)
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
            data.update(equipment_calendar(c, b, options, start, end, paused=kind in pauses))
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
