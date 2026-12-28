"""One row per appointment, with completed work and former assignments kept apart."""

import json
from collections import Counter

from . import reports_digest as digest
from . import tasks_board, tasks_desk
from .booking_core import key, name
from .common import bad, iso, only
from .rental_views import status
from .reports_config import date_id, options
from .schedule import DAY, midnight, moscow, parse_day
from .tasks_orders import PAGE

FILTERS = ("all", "mine", "unclaimed", "review", "issues", "issue", "receive")
RESOURCES = ("all", "equipment", "626", "628")


def finished(c, start, end, uid=None):
    """Факт берём из рабочего журнала. Кто назначен сейчас, не влияет на прошлые действия."""
    for e in c.sql(
        """SELECT b.*,w.actor,w.event,w.version AS ev,w.at AS actual,w.detail AS details
        FROM work_events w JOIN bookings b ON b.id=w.booking_id
        WHERE w.event IN ('issue','extra','exchange','receive','open','studio') AND w.at>=? AND w.at<?
          AND (? IS NULL OR w.actor=? OR w.event='studio') ORDER BY w.at,w.version""",
        start,
        end,
        uid,
        uid,
    ):
        op = e["event"]
        gear = e["kind"] == "equipment"
        opener = op in ("issue", "extra", "open")
        action = ("issue" if opener else "return") if gear else ("open" if opener else "receive")
        label = {"extra": "Довыдача", "exchange": "Обмен"}.get(op)
        if not uid or e["actor"] == uid:
            yield historical(
                e,
                e["actor"],
                action,
                "opener" if opener else "receiver",
                e["actual"],
                f"done:{e['id']}:{e['ev']}",
                label=label,
            )
        # При закрытии студии допускается отдельно указать, кто фактически открыл её.
        if op == "studio" and not e["issue_at"]:
            user = json.loads(e["details"]).get("actualOpener")
            if user and (not uid or user == uid):
                yield historical(
                    e,
                    user,
                    "open",
                    "opener",
                    e["actual"],
                    f"done:{e['id']}:open",
                    label="Открытие подтверждено при приёме",
                )


def historical(row, uid, action, slot, when, identity, *, label=None, to=None):
    return {
        "row": dict(row),
        "action": action,
        "slot": slot,
        "at": when,
        "key": identity,
        "uid": uid,
        "urgent": False,
        "done": not to,
        "to": to,
        "label": label,
    }


def transferred(c):
    for e in c.sql(
        """SELECT b.*,x.slot,x.previous,x.successor,x.changed,x.id AS transfer_id,x.scheduled
        FROM task_transferred x JOIN bookings b ON x.booking_id=b.id
        WHERE x.previous=? ORDER BY x.changed DESC""",
        c.uid,
    ):
        gear = e["kind"] == "equipment"
        first = e["slot"] == "opener"
        action = ("issue" if first else "return") if gear else ("open" if first else "receive")
        yield historical(
            e, c.uid, action, e["slot"], e["changed"], f"former:{e['transfer_id']}", to=e["successor"]
        )


def render(c, a, times, desk):
    r = a["row"]
    v = tasks_desk.visit(c, a)
    done = a.get("done", False)
    to = a.get("to")
    past = bool(done or to)
    take = (
        not past
        and not a["uid"]
        and r["user_id"] != c.uid
        and r["status"] in ("approved", "issued", "returned", "problem")
    )
    expected = r["scheduled"] if to else r["starts"] if a["slot"] == "opener" else r["ends"]
    v.update(
        canTake=take,
        done=done,
        successor=name(c, to),
        scheduled=iso(expected),
        label=a.get("label") or v["label"],
        status=r["status"],
        statusLabel=status(r),
        urgent=a["urgent"],
        late=bool(not past and a["at"] < c.now and a["action"] != "check"),
        day=date_id(a["at"]),
        confirm=not past and a["slot"] in r["extra"].get("reconfirm", []),
    )
    if take:
        v.update(tasks_desk.conflicts(c, a, times, desk))
        v["signature"] = tasks_desk.signature(v, c.uid)
    return v


def equipment_visit(a):
    if a.get("done") or a.get("to") or a["row"]["kind"] != "equipment":
        return None
    if a["action"] == "issue":
        return "issue"
    if a["action"] in ("return", "check"):
        return "receive"
    return None


def overview(c):
    # Derive the two visit counters and the linked lists from the same
    # appointments. A booking can have both its visits on this day.
    start = midnight(c.now)
    snapshot = digest.snapshot(c)
    visits = Counter(equipment_visit(a) for a in snapshot["actions"] if start <= a["at"] < start + DAY)
    active = Counter(r["status"] for r in snapshot["rows"] if r["kind"] == "equipment")
    return {
        "date": date_id(start),
        "issue": visits["issue"],
        "receive": visits["receive"],
        **{state: active[state] for state in ("pending", "correction", "approved")},
    }


def plan(c, b):
    only(b, "view", "date", "resource", "quick", "staff", "mode", "page")
    page = b.get("page", 0)
    if type(page) is not int or not 0 <= page <= 1000000:
        bad()
    view = b["view"]
    day = parse_day(b["date"]) if b.get("date") else midnight(c.now)
    quick = b.get("quick", "mine" if view in ("tasks", "digest") else "all")
    resource = b.get("resource", "all")
    staff = key(b["staff"]) if b.get("staff") else None
    mode = b.get("mode", "open")
    if resource not in RESOURCES or quick not in FILTERS or mode not in ("open", "done", "given"):
        bad()
    s = digest.snapshot(c)
    actions = s["actions"]
    times = tasks_desk.overlaps(c, actions)
    desk = tasks_desk.me(c)
    extras = []
    start = day
    span = 1
    if view == "week":
        start -= moscow(day).weekday() * DAY
        span = 7
    end = start + span * DAY
    if view == "digest":
        quick = "mine"
        sections = options(c, "personal", c.uid)["data"]["sections"]
        actions = [
            a
            for a in digest.personal_actions(s, c.uid)
            if a["action"] in sections and (a["urgent"] or day <= a["at"] < end)
        ]
        extras = [x for x in digest.personal(c, s, c.uid, "morning")["items"] if "action" not in x]
    elif view == "tasks":
        if mode == "given":
            actions = transferred(c)
        elif mode == "done":
            actions = finished(c, 0, c.now + 1, c.uid)
        quick = "mine"
    else:
        actions = [a for a in actions if start <= a["at"] < end]
        actions.extend(finished(c, start, end))
    counters = Counter()
    chosen = []
    for a in actions:
        r = a["row"]
        if resource != "all" and r["kind"] != resource or staff and a["uid"] != staff:
            continue
        match = {"all"}
        if visit := equipment_visit(a):
            match.add(visit)
        if a["uid"] == c.uid and (r["user_id"] != c.uid or a.get("done") or a.get("to")):
            match.add("mine")
        if not a["uid"]:
            match.add("unclaimed")
        if not a.get("done") and not a.get("to"):
            if r["review"] or r["status"] == "pending":
                match.add("review")
            if r["id"] in s["counters"]["problems"]:
                match.add("issues")
        counters.update(match)
        if quick in match:
            chosen.append(a)
    chosen.sort(
        key=lambda a: (a["at"], a["row"]["id"], a["key"]), reverse=view == "tasks" and mode != "open"
    )
    total = len(chosen)
    history = view == "tasks" and mode != "open"
    if history:
        chosen = chosen[page * PAGE : (page + 1) * PAGE]
    rows = [render(c, a, times, desk if tasks_board.active(c, desk) else None) for a in chosen]
    days = []
    if view in ("day", "week"):
        for t in range(start, end, DAY):
            date = date_id(t)
            items = [r for r in rows if r["day"] == date]
            days.append(
                {
                    "date": date,
                    "load": len(items),
                    "issue": sum(r["action"] == "issue" for r in items),
                    "receive": sum(
                        r["kind"] == "equipment" and r["action"] in ("return", "check") for r in items
                    ),
                    "studio": len({r["number"] for r in items if r["kind"] != "equipment"}),
                    "free": sum(not r["owner"] for r in items),
                }
            )
    return {
        "rows": rows,
        "more": history and total > (page + 1) * PAGE,
        "total": total,
        "days": days,
        "now": iso(c.now),
        "extra": extras,
        "counts": {k: counters[k] for k in FILTERS},
        "staff": [{"id": uid, "name": name(c, uid)} for uid in s["staff"]],
    }
