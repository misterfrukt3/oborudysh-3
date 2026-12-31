"""Отдельный расчёт по запросу старшего. Периоды полуоткрытые, отсчёт по Москве."""

import json
from collections import Counter, defaultdict
from statistics import mean, median

from . import schedule, stock_engine, talk_core
from .booking_core import name
from .common import bad, digest, hidden, iso, organization_names, packed, units
from .reports_channel import STATUS
from .reports_config import date_id
from .reports_digest import doc, entry, ref
from .reports_scores import operations
from .schedule import DAY, midnight, moscow, parse_day

SECTIONS = ("overview", "gear", "rooms", "people", "staff", "support", "quality")
DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
CLOSED = ("closed", "declined", "cancelled", "expired")
LABELS = {
    "assigned": "Кураторства",
    "approval": "Первичные согласования",
    "repeat": "Повторные согласования",
    "issue": "Выдачи",
    "take": "Приёмы",
    "open626": "Открытия 626",
    "receive626": "Приёмы 626",
    "open628": "Открытия 628",
    "receive628": "Приёмы 628",
    "support": "Обращения",
    "solved": "Решённые проблемы",
}

ACTIONS = {
    "assigned": "Кураторство",
    "approval": "Первичное согласование",
    "repeat": "Повторное согласование",
    "issue": "Выдача",
    "take": "Приём",
    "open626": "Открытие 626",
    "receive626": "Приём 626",
    "open628": "Открытие 628",
    "receive628": "Приём 628",
    "support": "Ответ на обращение",
    "solved": "Проблема решена",
    "points": "Баллы",
    "declined": "Отказ",
}


def ratio(top, base):
    return round(top * 100 / base, 1) if base else 0


def avg(values):
    return round(mean(values), 2) if values else 0


def table(title, columns, rows, links=None, **extra):
    return {"title": title, "columns": columns, "rows": list(rows), "links": links or [], **extra}


def decode(s, limit):
    if s == "-":
        return ""
    try:
        if len(s) > 960:
            bad()
        value = bytes.fromhex(s).decode()
    except (ValueError, UnicodeError):
        bad()
    if units(value) > limit:
        bad()
    return value


def scope(parts):
    if len(parts) not in (6, 8):
        hidden()
    section, a, b, kind, org, unit = parts[:6]
    if section not in SECTIONS or kind not in ("all", *schedule.KINDS):
        hidden()
    first = parse_day(a)
    end = parse_day(b) + DAY
    if end <= first:
        bad("Проверь границы периода.")
    if len(parts) == 8:
        before = parse_day(parts[6])
        previous_end = parse_day(parts[7]) + DAY
        if before >= previous_end:
            bad("Проверь период сравнения.")
    else:
        before, previous_end = first - (end - first), first
    return section, first, end, before, previous_end, kind, decode(org, 120), decode(unit, 120)


def config(c):
    earliest = c.one(
        "SELECT min(t) FROM (SELECT min(created) t FROM users UNION SELECT min(created) FROM bookings)"
    )[0]
    return {
        "from": date_id(earliest or c.now),
        "orgs": [r[0] for r in c.all("SELECT DISTINCT org FROM bookings ORDER BY org")],
        "units": sorted(
            {
                u
                for p in c.all("SELECT profile FROM users WHERE profile IS NOT NULL")
                for u in json.loads(p[0]).get("unit", [])
            }
        ),
    }


def select(c, kind, org, unit):
    return {
        r["id"]: {**dict(r), "extra": json.loads(r["data"])}
        for r in c.all(
            """SELECT * FROM bookings
       WHERE (?='all' OR kind=?) AND (?='' OR org=?) AND (?='' OR EXISTS(
           SELECT 1 FROM json_each(bookings.data,'$.units') j WHERE j.value=?)) ORDER BY created""",
            kind,
            kind,
            org,
            org,
            unit,
            unit,
        )
    }


def in_period(t, a, b):
    return t is not None and a <= t < b


def metrics(c, rows, a, b, unit, org):
    created = [r for r in rows.values() if in_period(r["created"], a, b)]
    final = [r for r in rows.values() if in_period(r["closed_at"], a, b)]
    approvals = {
        e[0]
        for e in c.all(
            """SELECT booking_id FROM booking_events
         WHERE at>=? AND at<? AND json_extract(detail,'$.approved')=1""",
            a,
            b,
        )
        if e[0] in rows
    }
    approvals.update(r["id"] for r in rows.values() if in_period(r["approved_at"], a, b))
    loans = [
        r
        for r in c.all("SELECT * FROM holdings WHERE issued>=? AND issued<?", a, b)
        if r["booking_id"] in rows
    ]
    issues = {r["booking_id"] for r in loans}
    issues.update(
        r["id"] for r in rows.values() if r["kind"] == "equipment" and in_period(r["issue_at"], a, b)
    )
    new = [
        json.loads(r[0] or "{}")
        for r in c.all("SELECT profile FROM users WHERE verified>=? AND verified<?", a, b)
    ]
    cancellations = {
        e[0]
        for e in c.all(
            """SELECT e.booking_id FROM booking_events e JOIN bookings b ON b.id=e.booking_id
          WHERE e.at>=? AND e.at<? AND e.actor=b.user_id AND json_extract(e.detail,'$.changes.status[1]')='cancelled'""",
            a,
            b,
        )
        if e[0] in rows
    }
    values = {
        "Подано": len(created),
        "Оборудование": sum(r["kind"] == "equipment" for r in created),
        "Брони 626": sum(r["kind"] == "626" for r in created),
        "Брони 628": sum(r["kind"] == "628" for r in created),
        "Уникальные заявители": len({r["user_id"] for r in created}),
        "Согласовано": len(approvals),
        "Фактически выдано заявок": len(issues),
        "Выдано экземпляров": len(loans),
        "Завершено": sum(r["status"] == "closed" for r in final),
        "Отказы": sum(r["status"] == "declined" for r in final),
        "Отмены": sum(r["status"] == "cancelled" for r in final),
        "Отмены авторами": len(cancellations),
        "Новые участники": sum(
            (not unit or unit in p.get("unit", [])) and (not org or org in organization_names(p))
            for p in new
        ),
        "Проблемы": sum(
            r[0] in rows
            for r in c.all("SELECT booking_id FROM work_cases WHERE reported>=? AND reported<?", a, b)
        ),
    }
    if not unit:
        delayed = set()
        for h in c.all("SELECT * FROM holdings WHERE received IS NULL OR received>=?", a):
            r = rows.get(h["booking_id"])
            if not r or not in_period(r["ends"], a, b) or r["ends"] > c.now:
                continue
            submitted = r["submitted_at"] or json.loads(h["data"]).get("submittedAt")
            if not submitted and h["received"]:
                ev = c.one(
                    """SELECT json_extract(detail,'$.submittedAt') FROM work_events
                             WHERE booking_id=? AND version=?""",
                    r["id"],
                    json.loads(h["data"]).get("receivedEvent"),
                )
                if ev:
                    submitted = ev[0]
            if (submitted or h["received"] or c.now) > r["ends"]:
                delayed.add(r["id"])
        values["Просрочки возврата"] = len(delayed)
    return values


def outcomes(rows, a, b):
    counts = defaultdict(Counter)
    for r in rows.values():
        if not in_period(r["created"], a, b):
            continue
        outcome = r["status"] if r["status"] in CLOSED else "other" if r["closed_at"] else "open"
        counts[date_id(r["created"])[:7]][outcome] += 1
    months = []
    for key in sorted(counts):
        year, month = map(int, key.split("-"))
        following = f"{year + 1:04d}-01" if month == 12 else f"{year:04d}-{month + 1:02d}"
        partial = date_id(a) > key + "-01" or date_id(b) < following + "-01"
        vals = [
            key + (" · часть месяца" if partial else ""),
            *[counts[key][k] for k in (*CLOSED, "other", "open")],
        ]
        months.append({"values": vals})
    return months


def catalog(c):
    groups = defaultdict(lambda: [0, 0, 0])
    block = stock_engine.blocks(c, c.now, c.now + 1)
    for m in stock_engine.models(c):
        row = groups[m["category"], m["category_id"]]
        row[0] += 1
        row[1] += m["accounted"]
        if (
            m["published"]
            and not m["archived"]
            and m["visible"]
            and not stock_engine.active_blocks(block, m)
        ):
            row[2] += min(m["rental_limit"], m["ready"])
    return [
        {"label": cat, "id": i, "models": n[0], "units": n[1], "rental": n[2]}
        for (cat, i), n in groups.items()
    ]


def base_records(rows, a, b):
    created = [x for x in rows.values() if in_period(x["created"], a, b)]
    return table(
        "Исходные заявки",
        ["Бронь", "Создана", "Событие", "Статус"],
        [
            [ref(r), date_id(r["created"]), r["title"], STATUS.get(r["status"], r["status"])]
            for r in created
        ],
        [[f"booking/{r['id']}"] for r in created],
    )


def speeds(c, rows, a, b, allow_support):
    times = defaultdict(list)
    visited = set()
    for e in c.all("SELECT * FROM booking_events WHERE at>=? AND at<? ORDER BY id", a, b):
        n = e["booking_id"]
        if n not in rows:
            continue
        d = json.loads(e["detail"])
        delta = d.get("changes", {})
        for label, valid in [
            (
                "Решение",
                d.get("approved") or delta.get("status", [None, None])[1] in ("declined", "correction"),
            ),
            (
                "Назначение",
                any(delta.get(k, [None, None])[1] for k in ("curator", "opener", "receiver")),
            ),
        ]:
            if valid and (n, label) not in visited:
                times[label].append((e["at"] - rows[n]["created"]) / 60)
                visited.add((n, label))
        if d.get("submittedAt"):
            times["Проверка возврата"].append((e["at"] - d["submittedAt"]) / 60)
    if allow_support:
        for r in c.all(
            """SELECT r.at,a.submitted FROM reviews r JOIN applications a ON a.id=r.application_id
           WHERE r.at>=? AND r.at<? AND r.at>=a.submitted AND a.kind='registration'""",
            a,
            b,
        ):
            times["Верификация"].append((r[0] - r[1]) / 60)
        for t in support_records(c, a, b):
            if t["reply"]:
                times["Первый ответ"].append((t["reply"] - t["created"]) / 60)
    return table(
        "Скорость работы",
        ["Этап", "Среднее, мин", "Медиана, мин", "Случаи"],
        [[k, avg(v), round(median(v), 2), len(v)] for k, v in times.items() if v],
    )


def support_records(c, a, b):
    return [
        t
        for t in c.all(
            """SELECT t.*,(SELECT min(m.at) FROM talk_messages m
         WHERE m.thread=t.id AND m.private=0 AND m.sender!=t.owner) reply
         FROM talk_threads t WHERE booking_id IS NULL AND created>=? AND created<?""",
            a,
            b,
        )
        if talk_core.staff_access(c, t, c.uid)
    ]


def support(c, a, b):
    ts = support_records(c, a, b)
    ids = {t["id"] for t in ts}
    topics = Counter(t["topic"] for t in ts)
    labels = {x["key"]: x["title"] for x in talk_core.topics(c)}
    reviews = Counter(
        r["solved"]
        for r in c.all("SELECT * FROM talk_reviews WHERE at>=? AND at<?", a, b)
        if r["thread"] in ids
    )
    data = {
        "Обращения": len(ts),
        "Без ответа": sum(not t["reply"] and not t["closed"] for t in ts),
        "Закрыто": sum(bool(t["closed"]) for t in ts),
        "Вопрос решён": reviews[1],
        "Не решён": reviews[0],
        "Первый ответ, мин": avg([(t["reply"] - t["created"]) / 60 for t in ts if t["reply"]]),
    }
    return data, [
        table(
            "Категории",
            ["Тема", "Обращения"],
            [[labels.get(k, "Другое"), n] for k, n in topics.most_common()],
        ),
        table(
            "Обращения",
            ["Номер", "Тема", "Состояние"],
            [
                [
                    f"№{t['id']}",
                    labels.get(t["topic"], "Другое"),
                    "Закрыто" if t["closed"] else "Открыто",
                ]
                for t in ts
            ],
            [[f"talk/{t['id']}"] for t in ts],
        ),
    ]


def usage(c, rows, a, b, *, include_drafts=True):
    loans = Counter()
    unit_days = defaultdict(set)
    links = defaultdict(set)
    duration = []
    for h in c.all(
        """SELECT h.*,u.model_id,u.number,m.name FROM holdings h JOIN units u ON h.unit_id=u.id
        JOIN models m ON u.model_id=m.id WHERE h.issued<? AND (h.received IS NULL OR h.received>=?)""",
        b,
        a,
    ):
        if h["booking_id"] not in rows:
            continue
        if h["issued"] >= a:
            loans[h["model_id"]] += 1
            links[h["model_id"]].add(f"booking/{h['booking_id']}")
        start = max(a, h["issued"])
        end = min(b, h["received"] or c.now)
        if end > start:
            unit_days[h["unit_id"]].update(range(midnight(start), midnight(end - 1) + 1, DAY))
    missing = defaultdict(lambda: [0, 0])
    for d in c.all("SELECT * FROM report_demand WHERE at>=? AND at<?", a, b):
        if (not d["booking"] and not include_drafts) or (d["booking"] and d["booking"] not in rows):
            continue
        missing[d["model"]][0] += d["wanted"]
        missing[d["model"]][1] += d["missing"]
    kits = Counter()
    for r in rows.values():
        if r["kind"] != "equipment" or not in_period(r["starts"], a, b):
            continue
        if r["status"] not in ("cancelled", "expired", "declined"):
            duration.append((r["ends"] - r["starts"]) / 3600)
        if r["extra"].get("kit"):
            kits[r["extra"]["kit"]] += 1
    labels = {r["id"]: r["name"] for r in c.all("SELECT id,name FROM models WHERE removed IS NULL")}
    order = sorted(labels, key=lambda mid: (-loans[mid], labels[mid]))
    data = {
        "Средняя бронь, ч": avg(duration),
        "Не выдавались": sum(not loans[mid] for mid in labels),
        "Запрошено при дефиците": sum(v[0] for v in missing.values()),
        "Не хватило": sum(v[1] for v in missing.values()),
    }
    return data, [
        table(
            "Модели по числу выдач",
            ["Модель", "Выдано", "Запрошено при дефиците", "Не хватило"],
            [[labels[mid], loans[mid], *missing[mid]] for mid in order],
            [sorted(links[mid]) for mid in order],
        ),
        table(
            "Дни использования экземпляров",
            ["Модель", "Номер", "Дней"],
            [
                [labels[r["model_id"]], r["number"], len(unit_days[r["id"]])]
                for r in c.all("SELECT * FROM units WHERE removed IS NULL")
                if r["model_id"] in labels
            ],
        ),
        table(
            "Общие наборы",
            ["Название", "Заявки"],
            [[r["name"], kits[r["id"]]] for r in c.all("SELECT * FROM kits WHERE user_id IS NULL")],
        ),
    ]


def heat(times):
    buckets = Counter((moscow(t).weekday(), moscow(t).hour) for t in times)
    return table(
        "Нагрузка по дням и часам",
        ["День", *map(str, range(24))],
        [[DAYS[i], *[buckets[i, h] for h in range(24)]] for i in range(7)],
        heat=True,
    )


def rooms(c, rows, a, b, kind):
    data = {}
    result = []
    times = []
    for room in schedule.ROOMS:
        if kind not in ("all", room):
            continue
        period = [r for r in rows.values() if r["kind"] == room and in_period(r["starts"], a, b)]
        live = [
            r for r in period if r["status"] in ("approved", "issued", "returned", "closed", "problem")
        ]
        minutes = sum((r["ends"] - r["starts"]) / 60 for r in live)
        fact = [
            (r["extra"]["receivedAt"] - r["issue_at"]) / 3600
            for r in live
            if r["issue_at"] and r["extra"].get("receivedAt")
        ]
        available = sum(
            (end - start) / 60
            for day in range(a, b, DAY)
            for start, end in schedule.windows(c, room, day, {"admin": False, "senior": False})
        )
        data.update(
            {
                f"{room} · броней": len(live),
                f"{room} · план, ч": round(minutes / 60, 2),
                f"{room} · факт, ч": round(sum(fact), 2) if fact else None,
                f"{room} · загрузка, %": ratio(minutes, available),
                f"{room} · отменено": sum(r["status"] == "cancelled" for r in period),
                f"{room} · проблемы": sum(
                    r[0] in {v["id"] for v in period}
                    for r in c.all(
                        "SELECT booking_id FROM work_cases WHERE reported>=? AND reported<?", a, b
                    )
                ),
            }
        )
        times.extend(t for r in live for t in range(r["starts"] // 3600 * 3600, r["ends"], 3600))
        result.append(
            table(
                "Студия " + room,
                ["День", "Время", "Цель", "Организация", "Часов"],
                [
                    [
                        date_id(r["starts"]),
                        moscow(r["starts"]).strftime("%H:%M"),
                        r["purpose"] or r["title"],
                        r["org"],
                        round((r["ends"] - r["starts"]) / 3600, 2),
                    ]
                    for r in live
                ],
                [[f"booking/{r['id']}"] for r in live],
            )
        )
    result.append(heat(times))
    return data, result


def staff_events(c, rows, a, b, global_scope):
    """Фактические исполнители за период. Доступ проверяем до попадания записи в отчёт."""
    for act in operations(c, a, b, for_report=True):
        if act["booking"] in rows:
            yield {**act, "link": f"booking/{act['booking']}"}
    # Подтверждение фактического держателя выполняет сам заявитель, даже если
    # он сотрудник. Оно не относится к решениям старших по проблемам.
    for dec in c.all(
        """SELECT d.*,k.booking_id FROM work_cases k JOIN work_decisions d
           ON d.id=(SELECT max(id) FROM work_decisions WHERE case_id=k.id)
           WHERE k.resolved>=? AND k.resolved<? AND d.at=k.resolved AND d.verdict!='handover'""",
        a,
        b,
    ):
        if dec["booking_id"] in rows:
            yield {
                "uid": dec["actor"],
                "at": dec["at"],
                "kind": "solved",
                "booking": dec["booking_id"],
                "link": f"work/{dec['booking_id']}",
                "case": dec["case_id"],
            }
    if global_scope:
        # Из переписки не берём текст, заголовок, адресата жалобы и данные автора.
        # Повторный ответ учитываем в рабочих днях, само обращение считаем один раз.
        allowed = {}
        for t in c.all(
            """SELECT t.id,t.owner,t.subject,m.sender,min(m.at) AS at
               FROM talk_messages m JOIN talk_threads t ON t.id=m.thread
               WHERE m.private=0 AND m.at>=? AND m.at<? AND m.sender!=t.owner AND t.booking_id IS NULL
               GROUP BY t.id,m.sender,(m.at+10800)/86400 ORDER BY at""",
            a,
            b,
        ):
            if t["id"] not in allowed:
                allowed[t["id"]] = talk_core.staff_access(c, t, c.uid)
            if allowed[t["id"]]:
                yield {"uid": t["sender"], "at": t["at"], "kind": "support", "link": f"talk/{t['id']}"}
    for r in c.all("SELECT * FROM report_scores WHERE at>=? AND at<?", a, b):
        if global_scope or r["booking"] in rows:
            yield {
                "uid": r["uid"],
                "at": r["at"],
                "kind": "points",
                "link": "scores",
                "score": r["id"],
                "amount": r["amount"],
                "reason": r["reason"],
                "booking": r["booking"],
                "day": r["day"],
            }


def staff_source(e, actor, rows):
    """В расшифровку попадают только данные действия, без внутреннего журнала и контактов."""
    kind = e["kind"]
    source = {"actor": actor, "at": iso(e["at"]), "link": e["link"], "action": ACTIONS[kind]}
    if e.get("booking"):
        source["label"] = ref(rows[e["booking"]])
    elif kind == "support":
        source["label"] = "Обращение №" + e["link"].split("/")[1]
    if kind == "solved":
        source["label"] += f" · Проблема №{e['case']}"
    if kind in ("issue", "take"):
        source["units"] = e["amount"]
        if e.get("event") == "exchange":
            source["action"] += " при обмене"
        elif e.get("event") == "extra":
            source["action"] = "Довыдача"
    if kind == "points":
        source.update(score=e["score"], points=e["amount"] / 1000)
    for field in ("version", "reason", "day"):
        if e.get(field):
            source[field] = e[field]
    return source


def staff_values(groups, events):
    issues, takes = groups["issue"], groups["take"]
    given = sum(events[i]["amount"] for i in issues)
    received = sum(events[i]["amount"] for i in takes)
    return [
        *[len(groups[k]) for k in LABELS],
        len(groups["days"]),
        given,
        received,
        round(given / len(issues), 2) if issues else 0,
        round(received / len(takes), 2) if takes else 0,
        sum(events[i]["amount"] for i in groups["points"]) / 1000,
    ]


def staff(c, rows, a, b, global_scope, *, summary=False):
    events = list(staff_events(c, rows, a, b, global_scope))
    active = {e["uid"] for e in events if e["kind"] != "points"}
    data = {
        "Работали в периоде": len(active),
        "Баллы команды": sum(e["amount"] for e in events if e["kind"] == "points") / 1000,
    }
    if summary:
        return data, []
    staff_ids = {e["uid"] for e in events} | {
        r[0] for r in c.all("SELECT user_id FROM grants WHERE staff!='none'")
    }
    names = {uid: name(c, uid) or f"Сотрудник {uid}" for uid in staff_ids}
    duplicate = Counter(names.values())
    names = {uid: f"{s} · {uid}" if duplicate[s] > 1 else s for uid, s in names.items()}
    # Общее хранилище действий. Все показатели, включая итоги команды, ссылаются
    # на те же записи по индексу. У одной заявки может быть несколько приёмов.
    events.sort(key=lambda e: (e["at"] or parse_day(e["day"]), e.get("version", 0)), reverse=True)
    records = [staff_source(e, names[e["uid"]], rows) for e in events]
    by_person = defaultdict(list)
    for i, e in enumerate(events):
        by_person[e["uid"]].append(i)
    team = defaultdict(list)
    result, groups, top = [], [], []
    reasons = defaultdict(list)
    breakdown = defaultdict(list)
    for uid in sorted(staff_ids, key=names.get):
        person = defaultdict(list)
        days, handled, unique = set(), set(), set()
        for i in by_person[uid]:
            e = events[i]
            key = e["kind"]
            if key != "points":
                day = date_id(e["at"]) if e["at"] else e["day"]
                if day not in days:
                    days.add(day)
                    person["days"].append(i)
            if key in ("assigned", "support"):
                pair = key, e["link"]
                if pair in unique:
                    continue
                unique.add(pair)
            person["all"].append(i)
            person[key].append(i)
            if key in ("approval", "repeat", "declined") and e["booking"] not in handled:
                handled.add(e["booking"])
                person["reviewed"].append(i)
            if key == "declined":
                reasons[e["reason"]].append(i)
                breakdown["Отказ администратора"].append(i)
        result.append([names[uid], *staff_values(person, events)])
        groups.append(person)
        for k, ids in person.items():
            team[k].extend(ids)
        if person["declined"]:
            top.append((names[uid], person["declined"], person["reviewed"]))
    if result:
        result.append(["Команда", *staff_values(team, events)])
        groups.append(team)
    top.sort(key=lambda t: -len(t[1]))
    for e in c.all(
        """SELECT booking_id,actor,at,version,
                  json_extract(detail,'$.changes.status[1]') AS status,
                  json_type(detail,'$.teamUnavailable')='true' AS unavailable,
                  json_extract(detail,'$.reason') AS reason FROM booking_events
           WHERE at>=? AND at<? AND status IN ('correction','expired','cancelled') ORDER BY at DESC""",
        a,
        b,
    ):
        row = rows.get(e["booking_id"])
        if not row:
            continue
        if e["status"] == "correction":
            label = "На доработку"
        elif e["status"] == "expired":
            label = "Истёк срок доработки"
        elif e["actor"] == row["user_id"]:
            label = "Отменено автором"
        elif e["unavailable"]:
            label = "Команда недоступна"
        else:
            label = "Другие отмены команды"
        breakdown[label].append(len(records))
        records.append(
            {
                "link": f"booking/{row['id']}",
                "label": ref(row),
                "action": label,
                "at": iso(e["at"]),
                "version": e["version"],
                "reason": e["reason"],
            }
        )

    def links(indices):
        return sorted({records[i]["link"] for i in indices})

    def breakdown_table(title, columns, categories):
        order = sorted(categories.items(), key=lambda pair: -len(pair[1]))
        total = sum(len(ids) for _, ids in order)
        return table(
            title,
            columns,
            [[label, len(ids), ratio(len(ids), total)] for label, ids in order],
            [links(ids) for _, ids in order],
            sourceKeys=["all"] * 3,
            sources=[{"all": ids} for _, ids in order],
        )

    return data, [
        table(
            "Работа команды",
            [
                "Сотрудник",
                *LABELS.values(),
                "Рабочих дней",
                "Выдано шт.",
                "Принято шт.",
                "Ср. выдача",
                "Ср. приём",
                "Баллы",
            ],
            result,
            [links(group["all"]) for group in groups],
            sourceKeys=["all", *LABELS, "days", "issue", "take", "issue", "take", "points"],
            sources=groups,
            records=records,
            note="Выбери число, чтобы открыть записи. Рабочие дни команды суммируются по сотрудникам. "
            "В среднем составе учитываются все операции, включая частичные приёмы и обмены.",
        ),
        table(
            "Топ по отказам",
            ["Сотрудник", "Отказов", "Рассмотрено", "Доля, %"],
            [
                [person, len(rejected), len(reviewed), ratio(len(rejected), len(reviewed))]
                for person, rejected, reviewed in top
            ],
            [links(rejected) for _, rejected, _ in top],
            sourceKeys=["declined", "declined", "reviewed", "reviewed"],
            sources=[{"declined": rejected, "reviewed": reviewed} for _, rejected, reviewed in top],
            note="Доля отказов среди заявок, которые сотрудник согласовал или отклонил за период. "
            "Каждую заявку считаем один раз, даже после повторного согласования.",
        ),
        breakdown_table("Причины отказов", ["Причина", "Число", "Доля, %"], reasons),
        breakdown_table("Другие исходы и доработка", ["Тип", "Количество", "Доля, %"], breakdown),
    ]


def calculate(c, rows, a, b, section, kind, org, unit):
    if section == "support":
        return support(c, a, b)
    global_scope = not unit and not org and kind == "all"
    if section == "staff":
        return staff(c, rows, a, b, global_scope)
    data = metrics(c, rows, a, b, unit, org)
    tables = []
    if section == "gear":
        extra, tables = usage(
            c, rows, a, b, include_drafts=not org and not unit and kind in ("equipment", "all")
        )
        data.update(extra)
    elif section == "rooms":
        data, tables = rooms(c, rows, a, b, kind)
    elif section == "quality":
        repair = [
            r
            for r in c.all(
                "SELECT * FROM stock_repairs WHERE sent<? AND (finished IS NULL OR finished>=?)", b, a
            )
            if global_scope or r["booking_id"] in rows
        ]
        faults = [
            r
            for r in c.all("SELECT * FROM stock_faults WHERE opened>=? AND opened<?", a, b)
            if global_scope or r["booking_id"] in rows
        ]
        cases = [
            r
            for r in c.all("SELECT * FROM work_cases WHERE reported>=? AND reported<?", a, b)
            if r["booking_id"] in rows
        ]
        data = {
            "Проблемы": len(cases),
            "Неисправности": len(faults),
            "Ремонты": len(repair),
            "Стоимость ремонта, ₽": sum(x["cost"] or 0 for x in repair),
            "Дней в ремонте": round(
                sum(max(0, min(r["finished"] or c.now, b) - max(r["sent"], a)) / DAY for r in repair), 2
            ),
        }
        tables = [
            table(
                "Ремонты",
                ["Экземпляр", "Дата", "Неисправность", "Результат", "Стоимость"],
                [
                    [r["unit_id"], date_id(r["sent"]), r["fault"], r["result"], r["cost"]]
                    for r in repair
                ],
            ),
            table(
                "Проблемы",
                ["Заявка", "Дата", "Описание", "Состояние"],
                [
                    [
                        ref(rows[r["booking_id"]]),
                        date_id(r["reported"]),
                        r["description"],
                        "Решено" if r["resolved"] else "Открыто",
                    ]
                    for r in cases
                ],
                [[f"work/{r['booking_id']}"] for r in cases],
            ),
        ]
    elif section == "people":
        events = [r for r in rows.values() if in_period(r["created"], a, b)]
        orgs = Counter(r["org"] for r in events)
        users = Counter(r["user_id"] for r in events)
        data = {
            "Уникальные заявители": len(users),
            "Новые участники": data["Новые участники"],
            "Организации": len(orgs),
        }
        tables = [
            table("Организации мероприятий", ["Организация", "Подано"], orgs.most_common()),
            table(
                "Пользователи",
                ["Участник", "Подано"],
                [[name(c, uid), count] for uid, count in users.most_common()],
                [
                    [f"booking/{r['id']}" for r in events if r["user_id"] == uid]
                    for uid, _ in users.most_common()
                ],
            ),
        ]
    else:
        tables = [
            base_records(rows, a, b),
            speeds(c, rows, a, b, global_scope),
            heat(r["starts"] for r in rows.values() if in_period(r["starts"], a, b)),
        ]
    return data, tables


def report(c, parts):
    sec, a, b, p, q, kind, org, unit = scope(parts)
    if sec == "support" and (org or unit or kind != "all"):
        bad("Статистика поддержки доступна только без отбора по участникам.")
    key = digest(packed(["staffRecords1" if sec == "staff" else "displayNo", c.uid, parts]))
    cached = c.one(
        "SELECT body FROM report_snapshots WHERE key=? AND revision=? AND updated>?",
        key,
        c.revision(),
        c.now - 300,
    )
    if cached:
        return json.loads(cached[0])
    rows = select(c, kind, org, unit) if sec != "support" else {}
    current, tables = calculate(c, rows, a, b, sec, kind, org, unit)
    if sec == "staff":
        prev, _ = staff(c, rows, p, q, not unit and not org and kind == "all", summary=True)
    else:
        prev, _ = calculate(c, rows, p, q, sec, kind, org, unit)
    for t in tables:
        t["linkLabels"] = {
            link: ref(rows[int(link.split("/")[1])])
            for group in t["links"]
            for link in group
            if link.startswith(("booking/", "work/"))
        }
    result = {
        "section": sec,
        "updated": iso(c.now),
        "from": date_id(a),
        "to": date_id(b - DAY),
        "previousFrom": date_id(p),
        "previousTo": date_id(q - DAY),
        "metrics": [[label, n, prev.get(label)] for label, n in current.items()],
        "tables": tables,
    }
    if sec == "staff":
        result["records"] = tables[0].pop("records")
    if sec == "overview":
        result["months"] = outcomes(rows, a, b)
        result["catalog"] = catalog(c)
    c.sql(
        "INSERT OR REPLACE INTO report_snapshots VALUES(?,?,?,?)",
        key,
        c.now,
        c.revision(),
        packed(result),
    )
    c.sql(
        "DELETE FROM report_snapshots WHERE key IN (SELECT key FROM report_snapshots ORDER BY updated DESC LIMIT -1 OFFSET 60)"
    )
    return result


def brief(data):
    body = doc("Отчёт за период", parse_day(data["from"]), "reports", "Статистика")
    body["title"] = f"Отчёт · {data['from']} — {data['to']}"
    for i, (label, n, prev) in enumerate(data["metrics"]):
        if n is not None:
            body["items"].append(
                entry(
                    "m" + str(i),
                    "Сравнение с предыдущим периодом",
                    f"{label} · {n} (было {prev if prev is not None else '—'})",
                )
            )
    return body


def monthly(c):
    def month(t):
        return midnight(t) - (moscow(t).day - 1) * DAY

    end = month(c.now)
    a = month(end - DAY)
    p = month(a - DAY)
    rows = select(c, "all", "", "")

    def data(x, y):
        result = metrics(c, rows, x, y, "", "")
        rooms_data, _ = rooms(c, rows, x, y, "all")
        result.update({k: v for k, v in rooms_data.items() if "загрузка" in k})
        return result

    current, prev = data(a, end), data(p, a)
    body = brief(
        {
            "from": date_id(a),
            "to": date_id(end - DAY),
            "metrics": [(k, n, prev[k]) for k, n in current.items()],
        }
    )
    body.update(route="", label="")
    _, tables = usage(c, rows, a, end)
    if tables[0]["rows"]:
        for k, r in [("Больше всего", tables[0]["rows"][0]), ("Меньше всего", tables[0]["rows"][-1])]:
            body["items"].append(entry(k, "Спрос на технику", f"{k} · {r[0]} ({r[1]})"))
    return body
