"""Раздельные выпуски, квитанции частей и метки подтверждённых действий."""

import json
from uuid import uuid4

from . import access, bot_queue
from .common import conflict, hidden, iso, packed, units
from .reports_config import date_id, fault
from .reports_digest import doc, entry
from .reports_scores import daily
from .schedule import midnight

PART_SIZE = 8
# Reserve room for the common navigation and decision buttons. A long reminder
# must split before its rows are acknowledged, never while building a keyboard.
ROUTES_PER_PART = 24
LINK_FIELDS = ("route", "schedule", "detail", "chat", "arrival", "delay", "submit", "rules", "dispute")
NAMES = {
    "personal": "Личная сводка",
    "channel": "Общая сводка",
    "monthly": "Отчёт за месяц",
    "visit": "О визите",
    "owner": "Заявителю",
    "event": "Изменения",
    "manual": "Ручная сводка",
    "publish": "Публикация",
    "test": "Пример",
    "attention": "Повторное согласование",
    "vacancy": "Нужен куратор выдачи",
}


def seen(c, key):
    return c.one("SELECT 1 FROM report_seen WHERE event=?", key) is not None


def reserved(c, key):
    # A pending reminder must still see itself during final revalidation.
    scope = getattr(c, "report_probe", {}).get("run", "")
    return (
        seen(c, key)
        or c.one(
            """SELECT 1 FROM report_parts p, json_each(p.keys_json) i, json_each(i.value,'$.events') e
        WHERE p.state IN ('waiting','check') AND e.value=? AND p.run!=? LIMIT 1""",
            key,
            scope,
        )
        is not None
    )


def splits(items):
    chunk = []
    chars = links = 0
    for item in items:
        extra = sum(bool(item.get(k)) for k in LINK_FIELDS)
        n = units(item["group"]) + units(item["text"]) + 60
        if chunk and (len(chunk) >= PART_SIZE or n + chars > 3600 or links + extra > ROUTES_PER_PART):
            yield chunk
            chunk = []
            chars = links = 0
        chars += n
        links += extra
        chunk.append(item)
    if chunk:
        yield chunk


def part_keys(items):
    return [{"id": x["key"], "events": x.get("events", [])} for x in items]


def close(c, run):
    states = {r[0] for r in c.all("SELECT state FROM report_parts WHERE run=?", run)}
    state = (
        "check"
        if "check" in states
        else "waiting"
        if "waiting" in states
        else "sent"
        if "sent" in states
        else "skipped"
    )
    c.sql("UPDATE report_runs SET state=? WHERE key=?", state, run)
    return state


def confirm(c, p, body):
    for item in body["items"]:
        for key in item.get("events", []):
            c.sql("INSERT OR IGNORE INTO report_seen VALUES(?,?)", key, p["id"])
    c.sql(
        "UPDATE report_parts SET state='sent',sent=?,body=?,error=NULL WHERE id=?",
        c.now,
        packed(body),
        p["id"],
    )
    c.changed()


def confirm_direct(c, row, reminder):
    """The direct approval carried the start reminder. Share its durable receipt."""
    if seen(c, reminder["key"]):
        return
    run = f"direct-start:{row['id']}"
    day = row["claimed"] or c.now
    body = doc("Напоминание", day, "", "")
    body["items"] = [reminder]
    c.sql(
        """INSERT INTO report_runs(key,mode,uid,day,due,expires,created)
        VALUES(?,'owner',?,?,?,?,?)""",
        run,
        row["owner"],
        date_id(day),
        day,
        day + 3600,
        day,
    )
    n = c.sql(
        """INSERT INTO report_parts(run,part,keys_json,audience,attempts)
        VALUES(?,1,?,'member',?)""",
        run,
        packed(part_keys(body["items"])),
        row["attempts"],
    ).lastrowid
    confirm(c, {"id": n}, body)
    finalize(c, run)


def finalize(c, run):
    state = close(c, run)
    if state == "sent" and run.startswith("channel:evening:"):
        winner = c.one(
            """SELECT r.due,json_extract(j.value,'$.awards') winners FROM report_runs r
          JOIN report_parts p ON p.run=r.key JOIN json_each(p.body,'$.items') j
          WHERE r.key=? AND p.state='sent' AND json_extract(j.value,'$.key')='leaders'""",
            run,
        )
        if winner:
            daily(c, winner["due"], json.loads(winner["winners"]))
    return state


def deliver(c, mode, uid, body, *, run=None, due=None, expires=None, audience="admin"):
    """Состав сверяется с живыми данными и первоначальным набором ещё не доставленных строк."""
    if body.get("skip"):
        return {"status": "skipped"}
    if hasattr(c, "report_probe"):
        if run == c.report_probe["run"] and (due is None or c.report_probe["due"] == due):
            c.report_probe["body"] = body
        return {"status": "waiting"}
    run = run or "manual:" + uuid4().hex
    due = c.now if due is None else due
    expires = expires or due + 3600
    current = c.one("SELECT * FROM report_runs WHERE key=?", run)
    if current and current["state"] not in ("waiting", "check"):
        return {"status": current["state"]}
    items = body["items"] or [entry("empty", "", body.get("message", "Задач нет."))]
    if not current:
        c.sql(
            """INSERT INTO report_runs(key,mode,uid,day,plan,due,expires,created)
                       VALUES(?,?,?,?,?,?,?,?)""",
            run,
            mode,
            uid,
            date_id(due),
            body.get("day"),
            due,
            expires,
            c.now,
        )
        for i, chunk in enumerate(splits(items), 1):
            c.sql(
                "INSERT INTO report_parts(run,part,keys_json,audience) VALUES(?,?,?,?)",
                run,
                i,
                packed(part_keys(chunk)),
                audience,
            )
    if hasattr(c, "report_live"):
        c.report_live.add(run)
    by_key = {x["key"]: x for x in items}
    for p in c.all(
        "SELECT * FROM report_parts WHERE run=? AND state='waiting' AND retry<=? ORDER BY part",
        run,
        c.now,
    ):
        if c.links and c.one(
            "SELECT 1 FROM bot_delivery WHERE code=? AND status='sending'", f"report:{p['id']}"
        ):
            continue
        desired = json.loads(p["keys_json"])
        part = []
        for slot in desired:
            item = by_key.get(slot["id"])
            if not item:
                continue
            keys = item.get("events", [])
            if keys and all(seen(c, k) for k in keys):
                continue
            part.append(item)
        if not part:
            c.sql("UPDATE report_parts SET state='skipped',error=NULL WHERE id=?", p["id"])
            continue
        chunk = {**body, "items": part}
        if c.links:
            bot_queue.report(c, p, chunk, mode, uid, actor=c.uid if mode == "publish" else None)
            continue
        failure = fault(c, mode, p["part"])
        c.sql(
            "UPDATE report_parts SET keys_json=?,attempts=attempts+1 WHERE id=?",
            packed(part_keys(part)),
            p["id"],
        )
        if failure:
            check = failure == "lost"
            c.sql(
                "UPDATE report_parts SET state=?,retry=?,body=?,error=? WHERE id=?",
                "check" if check else "waiting",
                c.now + 60,
                packed(chunk) if check else None,
                "Нужна проверка" if check else "Временный отказ",
                p["id"],
            )
            c.changed()
        else:
            confirm(c, p, chunk)
    return {"status": finalize(c, run)}


def verify(c, n, delivered):
    p = c.one("SELECT * FROM report_parts WHERE id=? AND state='check'", n)
    if not p:
        conflict("Результат уже проверен.")
    if c.links:
        job = c.one("SELECT * FROM bot_delivery WHERE code=? AND status='check'", f"report:{n}")
        if not job:
            conflict("Доставка уже проверена.")
        bot_queue.close(c, job, "sent" if delivered else "skipped")
    if delivered:
        confirm(c, p, json.loads(p["body"]))
    else:
        c.sql("UPDATE report_parts SET state='skipped',body=NULL,error='Не подтверждено' WHERE id=?", n)
    c.audit(None, "Проверен результат доставки", {"part": n, "delivered": delivered})
    return {"status": finalize(c, p["run"])}


def expire(c):
    for r in c.all("""SELECT * FROM report_runs WHERE state IN ('waiting','check')"""):
        if (
            r["key"] in c.report_live or (c.links and r["mode"] in ("manual", "publish", "test"))
        ) and r["expires"] > c.now:
            continue
        if c.sql(
            """UPDATE report_parts SET state='skipped',error='Срок или доступ изменён'
               WHERE run=? AND state='waiting' AND NOT EXISTS
                 (SELECT 1 FROM bot_delivery d WHERE d.code='report:'||report_parts.id AND d.status='sending')""",
            r["key"],
        ).rowcount:
            close(c, r["key"])
            c.changed()


def clean_body(c, body):
    rights = access.rights(c)
    out = []
    for item in body["items"]:
        if item.get("senior") and not rights["senior"]:
            continue
        if item["key"].startswith("talk:"):
            from .talk_core import staff_access

            thread = c.one("SELECT * FROM talk_threads WHERE id=?", int(item["key"].split(":")[1]))
            if not thread or not staff_access(c, thread, c.uid):
                continue
        out.append({k: v for k, v in item.items() if k not in ("events", "awards")})
    result = {**body, "items": out}
    if not rights["senior"]:
        result.pop("decisionRoute", None)
    return result


def inbox(c, channel=False):
    access.allow(c, "admin" if channel else "member")
    p = access.rights(c)
    messages = []
    for r in c.all(
        """SELECT p.*,r.uid,r.mode,r.day,r.plan FROM report_parts p JOIN report_runs r ON r.key=p.run
         WHERE p.state='sent' AND r.uid IS ? ORDER BY p.sent DESC,p.id DESC LIMIT 200""",
        None if channel else c.uid,
    ):
        if not p[r["audience"]]:
            continue
        body = clean_body(c, json.loads(r["body"]))
        if not body["items"] and not body.get("empty"):
            continue
        messages.append(
            {
                "id": r["id"],
                "type": NAMES[r["mode"]],
                "at": iso(r["sent"]),
                "part": r["part"],
                "body": body,
            }
        )
    return {"messages": messages}


def diagnostics(c):
    from . import bot_review

    access.allow(c, "senior")
    sync = c.one("SELECT last_success,error FROM sync_state")
    health = c.one("SELECT * FROM report_health")
    problems = []
    for p in c.all("""SELECT p.*,r.mode,r.day,r.expires FROM report_parts p JOIN report_runs r ON r.key=p.run
           WHERE p.state IN ('waiting','check') ORDER BY r.created"""):
        problems.append(
            {
                "id": p["id"],
                "state": p["state"],
                "mode": NAMES[p["mode"]],
                "part": p["part"],
                "day": p["day"],
                "attempts": p["attempts"],
                "error": p["error"],
                "until": iso(p["expires"]),
            }
        )
    targets = []
    for target, label in [("work", "Рабочий канал"), ("history", "Канал истории")]:
        if c.links:
            dest = c.work_channel if target == "work" else c.links.history
            if not dest:
                targets.append({"name": label + " · отключён", "last": None, "waiting": 0})
                continue
            r = c.one(
                """SELECT max(sent),count(*) FILTER(WHERE status IN ('waiting','sending'))
                  FROM bot_delivery WHERE chat=? AND kind IN ('history','card')""",
                dest,
            )
            targets.append({"name": label, "last": iso(r[0]), "waiting": r[1]})
            continue
        r = c.one(
            "SELECT max(sent),count(*) FILTER(WHERE sent IS NULL) FROM channel_sim WHERE target=?",
            target,
        )
        targets.append({"name": label, "last": iso(r[0]), "waiting": r[1]})
    checks = bot_review.issues(c)
    return {
        "app": True,
        "db": c.one("SELECT 1")[0] == 1,
        "table": iso(sync[0]),
        "error": sync[1],
        "last": iso(health["tick"]),
        "problems": problems,
        "targets": targets,
        "transport": checks,
        "waiting": len(problems) + sum(x["waiting"] for x in targets) + len(checks),
        "sent": c.one(
            "SELECT count(*) FROM report_parts WHERE state='sent' AND sent>=?", midnight(c.now)
        )[0],
    }


def channel_card(c, n):
    from .bot_links import channel_url

    raw = c.one("SELECT * FROM report_cards WHERE booking=?", n)
    if not raw:
        hidden()
    row = c.one("SELECT version,ref_no FROM bookings WHERE id=?", n)
    body = json.loads(raw["body"])
    link = channel_url(c, n)
    return {
        **({"telegram": link} if link else {}),
        "number": n,
        "displayNo": body.get("displayNo", row["ref_no"]),
        "version": raw["version"],
        "current": row["version"] == raw["version"],
        "body": body,
        "updated": iso(raw["updated"]),
        "generation": raw["generation"],
    }
