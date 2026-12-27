"""Б5.5. Измерение сервиса без HTTP, сети, внешних отправок или доступа к рабочей БД.

Из корня основы: python -m tools.benchmark_pilot --history 1000 --runs 21
Вывод содержит только агрегаты. Каждый повтор заново создаёт одни и те же данные.
"""

import argparse
import hashlib
import json
import math
import platform
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import uuid4

from app import auth, service
from app.common import MB, ROOT, iso, packed, timestamp
from app.store import Store

NOW = timestamp("2027-01-21T14:00:00+03:00")
OWNERS = ("member", "admin", "senior")
STAFF = OWNERS[1:]
KINDS = ("equipment", "626", "628")
DAY = 86400
RARE = "Полюс"
SERIES = "Плёнка"
TARGET_MS = {"first": 2000, "return": 1000, "card": 500, "send": 1000}


class Pilot:
    """Сессии встроенных вымышленных актёров, отдельная транзакция на каждый запрос."""

    def __init__(self, directory, demo):
        self.now = NOW
        self.store = Store(Path(directory) / "pilot.sqlite", demo=demo, clock=lambda: self.now)
        self.sessions = {}

    def sign_in(self, role):
        local = uuid4().hex
        data = auth.issue_fixture(local, {"actor": role}, self.now)
        session, _ = self.store.run(auth.login, {**data, "transport": "memory"}, local)
        self.sessions[role] = session
        return session

    def uid(self, role):
        return self.sessions[role]["account"]

    def request(self, role, path, body=None, *, method=None, key=None, trace=None):
        s = self.sessions[role]
        method = method or ("GET" if body is None else "POST")
        op = key or (uuid4().hex if method != "GET" else "")

        def execute(c):
            if trace:
                c.db.set_trace_callback(trace)
            return service.execute(c, s["token"], "memory", s["csrf"], method, path, body or {}, op)

        return self.store.run(execute)

    def home(self, role, *, fresh=False):
        result = []
        if fresh:
            result.append(self.sign_in(role))
        return result + [self.request(role, p) for p in ("bootstrap", "rental", "talk/counters")]

    def card(self, role, number):
        paths = (f"rental/booking/{number}", "rental/policy", "talk/counters")
        return [self.request(role, p) for p in paths]

    def mine(self, role, **args):
        return self.request(role, "planning", {"view": "mine", "history": True, **args})

    def orders(self, role, view="orders", group="archive", page=0, **filters):
        body = {"view": view, "group": group, "page": page, "filters": filters}
        return self.request(role, "tasks/query", body)


@contextmanager
def isolated(*, demo=True):
    """Путь к базе не принимается ни из аргументов, ни из окружения."""
    parent = ROOT / "tmp"
    if parent.is_symlink() or not parent.is_dir():
        raise RuntimeError("Нужен локальный каталог tmp без символьной ссылки")
    with TemporaryDirectory(dir=parent, prefix="aux-acceptance-") as directory:
        pilot = Pilot(directory, demo)
        try:
            yield pilot
        finally:
            pilot.store.close()


def order(kind="equipment", **changes):
    return {
        "kind": kind,
        "title": "Проверка бронирования",
        "org": MB,
        "start": iso(NOW + DAY),
        "end": iso(NOW + DAY + 7200),
        **({"items": {"1": 1}} if kind == "equipment" else {}),
        **changes,
    }


def seed(c, per_owner, chats=True):
    """Три разных ресурса в день, по одной закрытой брони на каждого из трёх авторов.

    История нужна для проверки чтения. Загрузка через SQL не имитирует весь жизненный цикл.
    Дата, принадлежность, метки поиска и порядок номеров воспроизводимы.
    """
    if not c.demo or c.one("SELECT 1 FROM bookings"):
        raise ValueError("Нужна новая пустая учебная база")
    people = {
        role: c.one("SELECT id FROM users WHERE telegram_id=?", auth.ACTORS[role]["id"])[0]
        for role in (*OWNERS, "tech")
    }
    unit = c.one("SELECT id FROM units WHERE model_id=3 AND number=1")[0]
    tech, member = people["tech"], people["member"]
    for i in range(per_owner):
        at = NOW - (per_owner - i) * DAY
        for index, role in enumerate(OWNERS):
            kind = KINDS[(i + index) % 3]
            marker = RARE if i == index == 0 else SERIES if i % 10 == 0 else "Кадр"
            n = c.sql(
                """INSERT INTO bookings(user_id,kind,starts,ends,title,org,items,status,created,
                   updated,opener,receiver,approved_by,approved_at,issue_at,closed_at)
                   VALUES(?,?,?,?,?,?,?,'closed',?,?,?,?,?,?,?,?)""",
                people[role],
                kind,
                at,
                at + 3600,
                f"Архив {marker} {i}",
                MB,
                '{"3":1}' if kind == "equipment" else "{}",
                at - DAY,
                at + 3600,
                tech,
                tech,
                tech,
                at - 600,
                at,
                at + 3600,
            ).lastrowid
            if kind == "equipment":
                c.sql(
                    """INSERT INTO holdings(booking_id,unit_id,issued,issuer,received,receiver,data)
                       VALUES(?,?,?,?,?,?,'{"number":1}')""",
                    n,
                    unit,
                    at,
                    tech,
                    at + 3600,
                    tech,
                )
    c.sql("""INSERT INTO booking_events(booking_id,version,actor,at,event,detail)
          SELECT id,version,receiver,closed_at,'Закрытие','{"service":"Внутренний маркер"}'
          FROM bookings WHERE closed_at IS NOT NULL""")
    if chats:
        c.sql("""INSERT INTO talk_threads(owner,booking_id,topic,title,anonymous,origin,created,closed)
              SELECT user_id,id,kind,title,0,'app',created,closed_at FROM bookings""")
        c.sql("""INSERT INTO talk_messages(public_id,thread,sender,name,role,at,body,private,source)
              SELECT id,id,owner,'Автор','user',created,'Синтетическое сообщение',0,'app'
              FROM talk_threads""")
    active = {}
    for group, kind in (("ready", "equipment"), ("held", "equipment"), ("626", "626"), ("628", "628")):
        held = group == "held"
        start = NOW - 1800 if held else NOW + 1800
        n = c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,title,org,items,status,created,updated,
               opener,receiver,approved_by,approved_at,issue_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            member,
            kind,
            start,
            NOW + 14400,
            f"Пилот {group}",
            MB,
            '{"3":1}' if kind == "equipment" else "{}",
            "issued" if held else "approved",
            NOW - DAY,
            NOW,
            tech,
            tech,
            tech,
            start - 3600,
            start if held else None,
        ).lastrowid
        if held:
            c.sql(
                "INSERT INTO holdings(booking_id,unit_id,issued,issuer) VALUES(?,?,?,?)",
                n,
                unit,
                start,
                tech,
            )
        active[group] = n
    if c.one("PRAGMA foreign_key_check"):
        raise ValueError("Нарушены связи временной БД")
    return active


def count_sql(pilot, role, path, body=None):
    """Трассировка в отдельном проходе, текст запросов не собирается и не выводится."""
    counter = 0

    def count(_):
        nonlocal counter
        counter += 1

    pilot.request(role, path, body, trace=count)
    return counter


def run_once(pilot, history, chats, samples, checks):
    active = pilot.store.run(seed, history, chats)

    # Each day contains one booking of each resource. Equal visible numbers
    # keep their insertion order even when a page ends in the middle of a day.
    def check_archive(rows, start, size):
        expected = []
        for pos in range(start, min(history * 3, start + size)):
            day, owner = divmod(pos, 3)
            i = history - 1 - day
            expected.append((KINDS[(i + owner) % 3], i + 1, i * 3 + owner + 1))
        assert [(r["kind"], r["displayNo"], r["number"]) for r in rows] == expected

    def measure(case, func, *args, **kwargs):
        start = perf_counter_ns()
        result = func(*args, **kwargs)
        size = len(packed(result).encode())
        ms = (perf_counter_ns() - start) / 1e6
        samples[f"{role}.{case}"].append((ms, size))
        return result

    for role in OWNERS:
        _, boot, home, counters = measure("first", pilot.home, role, fresh=True)
        assert boot["rights"]["admin"] == (role in STAFF)
        assert boot["rights"]["senior"] == (role == "senior")
        assert home["total"] == (4 if role == "member" else 0)
        assert len(home["items"]) == min(3, home["total"])
        assert all(not x["closed"] and x["number"] in active.values() for x in home["items"])
        assert "Архив " not in packed([boot, home, counters])
        measure("return", pilot.home, role, fresh=True)
        measure("refresh", pilot.home, role)
        card, _, _ = measure("card", pilot.card, role, active["ready"])
        assert card["number"] == active["ready"] and ("staff" in card) == (role in STAFF)
        a = measure("mine.1", pilot.mine, role)
        b = measure("mine.2", pilot.mine, role, cursor=a["next"])
        ids = [r["number"] for r in a["items"] + b["items"]]
        expected = range((history - 1) * 3 + OWNERS.index(role) + 1, 0, -3)
        assert ids == list(expected[: len(ids)]) and a["next"] and b["items"]
        checks[role] = {
            "home_rows": len(home["items"]),
            "counter_archive_ids": sum(int(k) <= history * 3 for k in counters["bookings"]),
            "mine_page": len(a["items"]),
        }
        if role == "member":
            rare = measure("mine.rare", pilot.mine, role, q=RARE.lower())
            assert [r["number"] for r in rare["items"]] == [1]
            continue
        plan = measure("day", pilot.request, role, "tasks/query", {"view": "day"})
        assert {r["number"] for r in plan["rows"]} == set(active.values())
        for view in ("orders", "search"):
            filters = {"sort": "desc"}
            if view == "search":
                filters["query"] = "архив"
            first = measure(view + ".1", pilot.orders, role, view, **filters)
            size = len(first["rows"])
            assert size and first["more"] and first["counts"]["archive"] == history * 3
            check_archive(first["rows"], 0, size)
            last_page = (history * 3 - 1) // size
            for label, page in (("2", 1), ("last", last_page)):
                data = measure(view + "." + label, pilot.orders, role, view, page=page, **filters)
                check_archive(data["rows"], page * size, size)
                assert data["more"] == (page < last_page)
            checks[role][view + "_page"] = size
        rare = measure("search.rare", pilot.orders, role, "search", query=RARE.upper())
        assert [r["number"] for r in rare["rows"]] == [1]
        assert rare["counts"]["archive"] == 1
        empty = measure("search.miss", pilot.orders, role, "search", query="Тестбезсовпадений")
        assert not any(empty["counts"].values()) and not empty["rows"]
    role = "member"
    start = perf_counter_ns()
    receipt = measure("send", pilot.request, role, "rental/bookings", order())
    assert receipt["ok"] and receipt["number"] == history * 3 + 5
    result = pilot.card(role, receipt["number"])
    size = len(packed(receipt).encode()) + len(packed(result).encode())
    samples["member.send_card"].append(((perf_counter_ns() - start) / 1e6, size))
    assert result[0]["status"] == "pending"


def source_id():
    """Идентификатор файлов, определяющих запросы и проекции. Для сверки прогонов без Git."""
    paths = [
        "store",
        "common",
        "booking_core",
        "schedule",
        "service",
        "auth",
        "access",
        "registration",
        "rental",
        "rental_views",
        "rental_actions",
        "rental_cart",
        "tasks",
        "tasks_board",
        "tasks_desk",
        "tasks_plan",
        "tasks_orders",
        "talk_views",
        "stock_engine",
        "reports_digest",
    ]
    version = hashlib.sha256()
    for name in paths:
        version.update((ROOT / "app" / f"{name}.py").read_bytes())
    version.update(Path(__file__).read_bytes())
    return version.hexdigest()[:16]


def benchmark(history, runs, chats):
    if not __debug__:
        raise RuntimeError("Замер требует включённых проверок Python")
    before = source_id()
    samples = defaultdict(list)
    checks = {}
    for i in range(runs + 1):
        with isolated() as pilot:
            run_once(pilot, history, chats, samples if i else defaultdict(list), checks)
            if i == runs:
                for role in OWNERS:
                    checks[role]["counter_sql"] = count_sql(pilot, role, "talk/counters")
                checks["member"]["rare_sql"] = count_sql(
                    pilot, "member", "planning", {"view": "mine", "history": True, "q": RARE}
                )
                schema = pilot.store.run(lambda c: c.one("PRAGMA user_version")[0])
    rows = {}
    for name, points in samples.items():
        times = sorted(x[0] for x in points)
        rows[name] = {
            "median_ms": round(median(times), 2),
            "p95_ms": round(times[math.ceil(0.95 * len(times)) - 1], 2),
            "max_ms": round(max(times), 2),
            "max_bytes": max(x[1] for x in points),
        }
    return {
        "scope": "Store.run + service.execute + JSON, no HTTP/network/UI",
        "system": [platform.system(), platform.machine(), platform.mac_ver()[0]],
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "schema": schema,
        "source": before,
        "unchanged": source_id() == before,
        "history_per_owner": history,
        "total_closed": history * len(OWNERS),
        "threads": history * len(OWNERS) if chats else 0,
        "runs": runs,
        "warmup": 1,
        "ui_targets_ms": {**TARGET_MS, "loaded_transition_not_measured": 100},
        "checks": checks,
        "results": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=int, default=1000, help="Закрытых броней на каждого автора")
    parser.add_argument("--runs", type=int, default=21, help="Число замеров после прогрева")
    parser.add_argument("--without-chats", action="store_true", help="Та же история без переписок")
    args = parser.parse_args()
    if not 60 <= args.history <= 8000 or not 1 <= args.runs <= 100:
        parser.error("Допустимый диапазон --history 60…8000, --runs 1…100")
    print(json.dumps(benchmark(args.history, args.runs, not args.without_chats), indent=2))


if __name__ == "__main__":
    main()
