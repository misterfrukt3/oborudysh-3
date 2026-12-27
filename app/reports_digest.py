"""Живой план по отдельным действиям, без сохранения копий назначений."""

import json
from collections import defaultdict

from . import access, talk_core
from .booking_core import assigned, name
from .common import bad, iso
from .reports_config import VISITS, clock, date_id, options, reminder_time
from .reports_scores import leaders
from .schedule import DAY, midnight, moscow, parse_day

ACTIONS = {
    "issue": "Выдать технику",
    "return": "Принять технику",
    "open": "Открыть студию",
    "receive": "Принять студию",
    "check": "Проверить сдачу",
    "other": "Уточнить назначение",
}
PLAN = {"issue": "Выдачи", "return": "Возвраты", "626": "Студия 626", "628": "Студия 628"}
COUNTERS = {
    "registration": ("Анкеты на проверке", "queue/registration"),
    "change": ("Изменения профиля", "queue/change"),
    "first": ("Первичное согласование", "orders/first"),
    "repeat": ("Повторное согласование", "orders/repeat"),
    "problems": ("Проблемные возвраты", "problems"),
    "conflict": ("Конфликтующие назначения", "orders/priority"),
    "unclaimed": ("Свободные задачи", "orders/unclaimed"),
    "check": ("Ожидают приёма", "orders/check"),
}
PERIODS = ("morning", "evening")


def ref(row):
    return ("Техника" if row["kind"] == "equipment" else row["kind"]) + f" №{row['id']}"


def hm(t, day=None):
    return moscow(t).strftime("%H:%M" if day is not None and midnight(t) == day else "%d.%m · %H:%M")


def doc(title, day, route, label, *, when=None):
    return {
        "title": title,
        "day": date_id(day),
        "route": route,
        "label": label,
        "when": iso(when),
        "items": [],
        "empty": False,
        "skip": False,
    }


def entry(key, group, text, route="", **kw):
    return {"key": key, "group": group, "text": text, "route": route, **kw}


def held(c, booking):
    return [
        dict(h)
        for h in c.all(
            """SELECT h.id,h.unit_id,u.model_id,u.number,m.name,m.numbered
         FROM holdings h JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id
         WHERE h.booking_id=? AND h.received IS NULL ORDER BY m.name,u.number""",
            booking,
        )
    ]


def describe(items):
    return ", ".join(h["name"] + (f" №{h['number']}" if h["numbered"] else "") for h in items)


def line(c, row, key, group, text, uid=None, **kw):
    n = row["id"]
    day = date_id(row["starts"] if kw.get("action") in ("issue", "open") else row["ends"])
    return entry(
        key,
        group,
        text,
        f"booking/{n}",
        number=n,
        kind=row["kind"],
        version=row["version"],
        employee=name(c, uid),
        schedule=f"day/{day}/{uid}" if uid else "",
        **kw,
    )


def team(c):
    return {
        r[0]: p
        for r in c.all("SELECT user_id FROM grants WHERE staff!='none' ORDER BY user_id")
        if (p := access.rights(c, c.user(r[0])))["admin"]
    }


def after_approval(c, row):
    # A pending edit with a stale repeat flag must never masquerade as a second decision.
    return bool(
        row["approved_at"]
        or c.one(
            """SELECT 1 FROM booking_events WHERE booking_id=? AND
           (json_extract(detail,'$.approved')=1 OR json_extract(detail,'$.changes.approved_at[0]') IS NOT NULL
              OR json_extract(detail,'$.changes.approved_at[1]') IS NOT NULL) LIMIT 1""",
            row["id"],
        )
    )


def snapshot(c):
    staff = team(c)
    rows = []
    actions = []
    counters = defaultdict(set)
    reviews = {r[0] for r in c.all("SELECT booking_id FROM work_reviews WHERE state='pending'")}
    problems = {r[0] for r in c.all("SELECT booking_id FROM work_cases WHERE resolved IS NULL")}
    for raw in c.all("SELECT * FROM bookings WHERE closed_at IS NULL ORDER BY starts,id"):
        row = dict(raw)
        rows.append(row)
        n = row["id"]
        status = row["status"]
        data = json.loads(row["data"])
        row["extra"] = data
        gear = row["kind"] == "equipment"
        row["held"] = held(c, n) if gear and status in ("issued", "returned", "problem") else []
        row["late"] = status != "returned" and row["ends"] <= c.now and bool(row["held"])
        row["review"] = (
            n in reviews or status == "pending" and data.get("repeat", False) and after_approval(c, row)
        )
        if row["review"]:
            counters["repeat"].add(n)
        elif status == "pending":
            counters["first"].add(n)
        if n in problems or status == "problem":
            counters["problems"].add(n)
        if status in ("correction", "declined", "cancelled", "closed", "expired"):
            continue
        row["owners"] = {}
        for slot in ("opener", "receiver"):
            uid = assigned(row, slot)
            row["owners"][slot] = uid if uid in staff else None

        def append(action, slot, at, urgent=False, *, row=row, n=n, data=data):
            uid = row["owners"][slot]
            if not uid:
                counters["unclaimed"].add((n, slot))
            if slot in data.get("reconfirm", []):
                counters["conflict"].add((n, slot))
            actions.append(
                {
                    "row": row,
                    "action": action,
                    "at": at,
                    "uid": uid,
                    "key": f"{n}:{action}",
                    "urgent": urgent or at < c.now,
                    "slot": slot,
                }
            )

        if status == "returned":
            counters["check"].add(n)
            append("check", "receiver", row["submitted_at"] or row["updated"], True)
            continue
        if status in ("pending", "approved") and not row["issue_at"]:
            append("issue" if gear else "open", "opener", row["starts"])
        if status in ("pending", "approved") or gear and row["held"] or not gear and status == "issued":
            append("return" if gear else "receive", "receiver", row["ends"], row["late"])
    for row in c.all("SELECT number,kind FROM applications WHERE status='pending'"):
        counters[row["kind"]].add(row["number"])
    actions.sort(key=lambda a: (a["at"], a["row"]["id"], a["action"]))
    return {"rows": rows, "actions": actions, "counters": counters, "staff": staff}


def personal_actions(s, uid):
    return [a for a in s["actions"] if a["uid"] == uid and a["row"]["user_id"] != uid]


def task_line(c, a, day, group):
    r = a["row"]
    label = ACTIONS[a["action"]]
    if a["action"] == "return" and r["late"]:
        label = "Просрочен возврат"
    elif a["action"] == "issue" and a["urgent"]:
        label = "Выдача задерживается"
    if r["status"] == "pending":
        label += " · ждёт согласования"
    if a["slot"] in r["extra"].get("reconfirm", []):
        label += " · подтверди новое время"
    text = f"{hm(a['at'], day)} · {ref(r)} — {label}"
    if a["action"] in ("return", "check") and r["held"]:
        text += " · " + describe(r["held"])
    return line(
        c,
        r,
        a["key"],
        group,
        text,
        action=a["action"],
        time=iso(a["at"]),
        urgent=a["urgent"],
        detail=f"work/{r['id']}",
    )


def counter(s, key, group):
    label, route = COUNTERS[key]
    count = len(s["counters"][key])
    return entry("count:" + key, group, f"{label} · {count}", route, count=count) if count else None


def personal(c, s, uid, period, config=None):
    if period not in PERIODS:
        bad()
    opt = config or options(c, "personal", uid)["data"]
    when = midnight(c.now) + clock(opt[period + "Time"])
    day = midnight(c.now) + (DAY if period == "evening" else 0)
    date = date_id(day)
    title = "Твои задачи на " + ("сегодня" if period == "morning" else "завтра")
    result = doc(title, day, "tasks/" + date, "Открыть мои задачи", when=when)
    result["enabled"] = opt[period]
    sections = opt["sections"]
    urgent = []
    plan = []
    for a in personal_actions(s, uid):
        if a["action"] not in sections:
            continue
        if a["urgent"]:
            urgent.append(task_line(c, a, day, "Требуют внимания"))
        elif midnight(a["at"]) == day:
            plan.append(task_line(c, a, day, "Дальше по плану"))
    if "other" in sections:
        for t in c.all(
            """SELECT * FROM talk_threads WHERE assigned=? AND closed IS NULL AND waiting IS NOT NULL
              AND booking_id IS NULL ORDER BY waiting""",
            uid,
        ):
            if talk_core.staff_access(c, t, uid):
                urgent.append(
                    entry(
                        f"talk:{t['id']}",
                        "Требуют внимания",
                        f"{hm(t['waiting'], day)} · Ответить на обращение №{t['id']}",
                        f"talk/{t['id']}",
                        urgent=True,
                    )
                )
    result["items"] = urgent + plan
    if "decide" in sections and s["staff"].get(uid, {}).get("senior"):
        for k in ("registration", "change", "first", "repeat", "problems", "conflict"):
            item = counter(s, k, "Требуют решения · Общая очередь старших")
            if item:
                item["senior"] = True
                result["items"].append(item)
        if any(x.get("senior") for x in result["items"]):
            result["decisionRoute"] = "orders/priority"
    if not result["items"]:
        result["empty"] = True
        result["skip"] = not opt["empty"]
        result["message"] = (
            "В выбранных разделах задач нет." if sections else "Разделы сводки не выбраны."
        )
    return result


def preview_schedule(c, s, uid, opt):
    result = []
    for kind in VISITS:
        a = next((x for x in personal_actions(s, uid) if x["action"] == kind and x["at"] > c.now), None)
        if a:
            times = {
                t for rule in opt["visits"][kind] if (t := reminder_time(a["at"], rule)) and t >= c.now
            }
            result.append(
                {
                    "kind": kind,
                    "title": ref(a["row"]),
                    "at": iso(a["at"]),
                    "times": [iso(t) for t in sorted(times)],
                }
            )
    return result


def common(c, s, period, *, automatic=False, config=None):
    if not isinstance(period, str):
        bad("Выбери дату или вид сводки.")
    cfg = config or options(c, "channel")["data"]
    day = midnight(c.now)
    evening = period == "evening"
    title = "План на сегодня"
    if evening:
        title = "Итоги дня и план на завтра"
    if evening or period == "tomorrow":
        day += DAY
    if period == "tomorrow":
        title = "План на завтра"
    custom = {
        "unclaimed": "Свободные задачи",
        "late": "Просроченные возвраты",
        "open": "Незавершённые задачи",
    }
    if period in custom:
        title = custom[period]
    elif period not in (*PERIODS, "today", "tomorrow"):
        day = parse_day(period)
        title = "План на день"
    result = doc(
        title,
        day,
        "day/" + date_id(day),
        "Расписание",
        when=midnight(c.now) + clock(cfg[period + "Time"]) if period in PERIODS else None,
    )
    items = result["items"]
    if evening or period == "late":
        for row in sorted(s["rows"], key=lambda r: r["ends"]):
            if not row["late"] or evening and row["owners"]["receiver"]:
                continue
            text = (
                f"{hm(row['ends'])} · {ref(row)} · {name(c, row['user_id'])} · {describe(row['held'])}"
            )
            items.append(
                line(
                    c,
                    row,
                    f"late:{row['id']}",
                    "Не вернули · без куратора" if evening else title,
                    text,
                    row["owners"]["receiver"],
                )
            )
    if period in custom:
        result.update(
            route="orders/unclaimed" if period == "unclaimed" else "tasks", label="Задачи админов"
        )
        if period != "late":
            for a in s["actions"]:
                if a["uid"] and period == "unclaimed":
                    continue
                items.append(task_line(c, a, day, title))
    else:
        if evening:
            for k in ("check", "repeat"):
                if item := counter(s, k, "Требуют внимания"):
                    items.append(item)
            for row in s["rows"]:
                if (
                    row["kind"] != "equipment"
                    and row["ends"] <= c.now
                    and row["status"] in ("approved", "issued", "problem")
                ):
                    items.append(
                        line(
                            c,
                            row,
                            "unfinished:" + str(row["id"]),
                            "Незавершённые студии",
                            f"{hm(row['ends'])} · {ref(row)} · {row['title']}",
                        )
                    )
        by_group = defaultdict(list)
        count = 0
        for a in s["actions"]:
            r = a["row"]
            if a["action"] == "check" or midnight(a["at"]) != day:
                continue
            if not a["uid"]:
                count += 1
            if r["kind"] == "equipment":
                text = f"{hm(a['at'], day)} · {ref(r)}"
                if not a["uid"]:
                    text += " · без куратора"
                by_group[a["action"]].append(
                    line(c, r, a["key"], PLAN[a["action"]], text, a["uid"], action=a["action"])
                )
            elif not any(x["number"] == r["id"] for x in by_group[r["kind"]]):
                text = f"{hm(r['starts'], day)}–{hm(r['ends'], day)} · {ref(r)} · {r['purpose'] or r['title']}"
                by_group[r["kind"]].append(line(c, r, f"room:{r['id']}", PLAN[r["kind"]], text))
        for kind in PLAN:
            block = by_group[kind]
            if evening and cfg["compact"] and block:
                items.append(
                    entry("plan:" + kind, "Завтра", f"{PLAN[kind]} · {len(block)}", result["route"])
                )
            else:
                items.extend(block)
        if evening and count:
            items.append(entry("free", "Завтра", f"Без ответственного · {count}", "orders/unclaimed"))
        if not evening:
            for k in ("unclaimed", "first", "repeat", "check"):
                if item := counter(s, k, "Требуют внимания"):
                    items.append(item)
        if automatic and evening:
            winners = leaders(c, c.now)
            if winners:
                items.append(
                    entry(
                        "leaders",
                        "Администратор дня",
                        ", ".join(w["name"] + " · " + str(w["count"]) for w in winners),
                        awards=winners,
                    )
                )
    if not items:
        result.update(
            empty=True, skip=automatic and not cfg["empty"], message="Задач в этом выпуске нет."
        )
    return result
