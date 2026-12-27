"""Review the consequences of changing access and carry out the chosen changes atomically."""

import json
from collections import defaultdict

from . import access, rental_actions, talk_actions, talk_core, talk_delivery, tasks
from .booking_core import assigned, booking_label, commit, name
from .common import bad, conflict, digest, iso, packed
from .rental_views import LABELS
from .schedule import DAY, midnight

SLOTS = ("opener", "receiver")


def visits(c, uid):
    return c.all(
        """SELECT * FROM bookings WHERE closed_at IS NULL
        AND (opener=? OR receiver=? OR curator=?) ORDER BY starts,id""",
        uid,
        uid,
        uid,
    )


def counters(c, uid):
    today = midnight(c.now)
    count = active = 0
    for row in visits(c, uid):
        times = [
            row["starts" if slot == "opener" else "ends"]
            for slot in SLOTS
            if (slot == "receiver" or not row["issue_at"]) and assigned(row, slot) == uid
        ]
        count += sum(today <= stamp < today + DAY for stamp in times)
        active += int(bool(times))
    return {"visitsToday": count, "activeJobs": active}


def personal(c, uid):
    rows = c.all(
        """SELECT b.*, count(w.id) AS problems FROM bookings b
           LEFT JOIN work_cases w ON w.booking_id=b.id AND w.resolved IS NULL
           WHERE b.user_id=? GROUP BY b.id HAVING b.closed_at IS NULL OR count(w.id)>0
           ORDER BY b.starts,b.id""",
        uid,
    )
    held_by = defaultdict(list)
    for piece in c.all(
        """SELECT h.booking_id,m.name,m.numbered,coalesce(json_extract(h.data,'$.number'),u.number) AS number
           FROM bookings b JOIN holdings h ON h.booking_id=b.id
           JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id
           WHERE b.user_id=? AND h.received IS NULL ORDER BY h.id""",
        uid,
    ):
        held_by[piece["booking_id"]].append(
            piece["name"] + (f" №{piece['number']}" if piece["numbered"] else "")
        )
    result = []
    for row in rows:
        number = row["id"]
        held = held_by[number]
        result.append(
            {
                "number": number,
                "displayNo": row["ref_no"],
                "version": row["version"],
                "kind": row["kind"],
                "title": row["title"],
                "start": iso(row["starts"]),
                "end": iso(row["ends"]),
                "status": LABELS.get(row["status"], row["status"]),
                "held": held,
                "problems": row["problems"],
                "canCancel": bool(
                    not row["closed_at"]
                    and not row["issue_at"]
                    and not held
                    and row["starts"] > c.now
                    and row["status"] in ("pending", "approved", "correction")
                ),
            }
        )
    return result


def assignments(c, uid):
    if c.user(uid)["staff"] == "none":
        return []
    result = []
    for row in visits(c, uid):
        for slot in SLOTS:
            if assigned(row, slot) != uid or (slot == "opener" and row["issue_at"]):
                continue
            label = (
                ("Выдача" if row["kind"] == "equipment" else "Открытие")
                if slot == "opener"
                else "Приём"
            )
            result.append(
                {
                    "key": f"{slot}:{row['id']}",
                    "title": f"{label} · {booking_label(row)} · {row['title']}",
                    "displayNo": row["ref_no"],
                    "kind": row["kind"],
                    "at": iso(row["starts" if slot == "opener" else "ends"]),
                    "version": row["version"],
                    "private": False,
                    "route": f"booking/{row['id']}",
                    "except": [],
                }
            )
    # Never include author identities, complaint subjects or message contents in a transfer preview.
    for t in c.all(
        """SELECT t.*,b.kind,b.ref_no,b.starts,b.receiver,b.curator,b.opener,b.issue_at,
                  b.status,b.closed_at,b.updated,b.user_id
        FROM talk_threads t LEFT JOIN bookings b ON t.booking_id=b.id
        WHERE t.closed IS NULL AND (t.assigned=? OR (t.assigned IS NULL AND b.id IS NOT NULL AND
        (b.opener=? OR b.receiver=? OR b.curator=?))) ORDER BY t.id""",
        uid,
        uid,
        uid,
        uid,
    ):
        row = t if t["booking_id"] else None
        if talk_core.closed_at(t, row) or (t["assigned"] or talk_core.assigned(c, t, row)) != uid:
            continue
        if not talk_core.staff_access(c, t, c.uid):
            continue
        title = (
            "Чат · " + booking_label(row)
            if row
            else ("Жалоба" if t["subject"] else "Обращение") + " №" + str(t["id"])
        )
        result.append(
            {
                "key": f"talk:{t['id']}",
                "title": title,
                **({"displayNo": row["ref_no"], "kind": row["kind"]} if row else {}),
                "at": iso(t["waiting"] or t["created"]),
                "version": t["version"],
                "private": bool(t["subject"]),
                "route": talk_core.route(t),
                "except": [] if t["anonymous"] else [t["owner"]],
            }
        )
    return result


def preview(c, uid):
    jobs = assignments(c, uid)
    own = personal(c, uid)
    return {
        "version": digest(packed([uid, own, jobs])),
        "own": own,
        "jobs": jobs,
        "team": [
            {"id": r["id"], "name": r["name"], "senior": r["role"] == "senior"}
            for r in talk_core.staff(c, exclude=uid)
        ]
        if jobs
        else [],
        "check": c.one(
            "SELECT max(id) FROM staff_channel_checks WHERE user_id=? AND done IS NULL", uid
        )[0],
    }


def reassign(c, uid, jobs, targets):
    visits_by_number = defaultdict(dict)
    for job in jobs:
        dest = targets.get(job["key"])
        kind, number = job["key"].split(":")
        number = int(number)
        if kind != "talk":
            visits_by_number[number][kind] = dest
            continue
        t = c.one("SELECT * FROM talk_threads WHERE id=?", number)
        c.sql(
            """UPDATE talk_threads SET assigned=?,version=version+1,attention=CASE
              WHEN ? IS NULL AND attention='working' THEN 'waiting' ELSE attention END WHERE id=?""",
            dest,
            dest,
            number,
        )
        eid = talk_actions.event(c, t, "Передача диалога", {"to": dest})
        if dest:
            talk_delivery.queue(c, t, "Тебе передали переписку", key=f"transfer:{eid}", to=dest)
    for number, slots in visits_by_number.items():
        row = c.one("SELECT * FROM bookings WHERE id=?", number)
        # Keep the actual issuer in the immutable transfer history, never give them future work.
        if row["closed_at"]:
            continue
        changes = {}
        working = dict(row)
        for slot, dest in slots.items():
            step = rental_actions.scope_changes(c, working, slot, dest)
            changes.update(step)
            working.update({**step, "data": packed({**json.loads(working["data"]), **step["data"]})})
        saved = commit(
            c,
            row,
            "Изменено назначение сотрудника",
            changes=changes,
            detail={"previous": uid, "slots": slots},
            message="Изменился ответственный. Проверь контакты в карточке.",
        )
        for dest in set(slots.values()) - {None}:
            c.notify(
                f"staff-transfer:{number}:{saved['version']}",
                dest,
                f"{booking_label(row)}. Тебе передали задачу. Проверь время встречи.",
                f"booking/{number}",
                staff="admin",
            )


def apply(c, u, b, *, full=False, partial=False, allow_cancel=False):
    """Call before changing grants. A missing plan is always a safe release, never cancellation."""
    uid = u["id"]
    requested = b.get("cancel", [])
    if (
        not isinstance(requested, list)
        or any(type(n) is not int for n in requested)
        or len(requested) != len(set(requested))
    ):
        bad()
    if requested and not allow_cancel:
        bad()
    if not full and not partial and not requested and "plan" not in b:
        return
    plan = b.get("plan", {})
    if not isinstance(plan, dict) or set(plan) - {"version", "targets", "urgent"}:
        bad()
    urgent = plan.get("urgent", False)
    targets = plan.get("targets", {})
    if type(urgent) is not bool or not isinstance(targets, dict) or (urgent and targets):
        bad()
    view = preview(c, uid)
    if (targets or requested or ("version" in plan and not urgent)) and plan.get("version") != view[
        "version"
    ]:
        conflict("Список дел изменился. Открой карточку заново.")
    jobs = [j for j in view["jobs"] if full or (partial and j["private"])]
    if not targets.keys() <= {j["key"] for j in jobs}:
        bad()
    for j in jobs:
        target = targets.get(j["key"])
        if target is not None and (
            type(target) is not int
            or target == uid
            or target in j["except"]
            or not talk_core.active_staff(c, target, j["private"])
        ):
            conflict("Сотрудник не может принять эту задачу. Проверь выбор.")
    if not set(requested) <= {x["number"] for x in view["own"] if x["canCancel"]}:
        conflict("Отменить можно только выбранные будущие брони этого участника.")
    for n in requested:
        row = c.one("SELECT * FROM bookings WHERE id=?", n)
        rental_actions.close(c, row, "cancelled", "Решение старшего об ограничении доступа.")
    if not full and not partial:
        return
    reassign(c, uid, jobs, targets)
    # A confidential conversation not visible to the acting senior may only return to its queue.
    c.sql(
        """UPDATE talk_threads SET assigned=NULL, version=version+1,
        attention=CASE WHEN attention='working' THEN 'waiting' ELSE attention END
        WHERE assigned=? AND closed IS NULL AND (? OR subject IS NOT NULL)
        AND (booking_id IS NULL OR booking_id IN (SELECT id FROM bookings WHERE closed_at IS NULL))""",
        uid,
        full,
    )
    if full:
        c.sql(
            "UPDATE transfers SET ended=? WHERE (sender=? OR recipient=?) AND ended IS NULL",
            c.now,
            uid,
            uid,
        )
        c.sql(
            "UPDATE outbox SET discarded=? WHERE recipient=? AND staff_only!=0 AND delivered IS NULL AND discarded IS NULL",
            c.now,
            uid,
        )
        c.sql(
            "INSERT OR IGNORE INTO staff_channel_checks(user_id,created,actor,generation) VALUES(?,?,?,?)",
            uid,
            c.now,
            c.uid,
            u["version"] + 1,
        )
        check = c.one("SELECT id FROM staff_channel_checks WHERE user_id=? AND done IS NULL", uid)[0]
        c.seniors(
            f"channel-check:{check}",
            f"Проверь доступ к служебным каналам · {name(c, uid)}.",
            f"people/{uid}",
        )
    c.audit(uid, "Рабочие задачи перераспределены", {"count": len(jobs), "urgent": urgent})


def confirm(c, uid, check):
    if type(check) is not int:
        bad()
    if not c.sql(
        "UPDATE staff_channel_checks SET done=?,reviewer=? WHERE id=? AND user_id=? AND done IS NULL",
        c.now,
        c.uid,
        check,
        uid,
    ).rowcount:
        conflict("Проверка уже выполнена или изменилась.")
    c.audit(uid, "Проверен доступ к служебным каналам")
    return {"done": True}


def reactivated(c, uid):
    if c.user(uid)["staff"] == "none" or any(
        r["scope"] == "account" for r in access.restrictions(c, uid)
    ):
        return
    row = c.one("SELECT id FROM staff_channel_checks WHERE user_id=? AND done IS NULL", uid)
    if row:
        c.sql("UPDATE staff_channel_checks SET done=?,superseded=1 WHERE id=?", c.now, row["id"])
        c.sql(
            "UPDATE outbox SET discarded=? WHERE event_key=? AND discarded IS NULL",
            c.now,
            f"channel-check:{row['id']}",
        )
        c.audit(uid, "Задача проверки каналов закрыта при восстановлении полномочий")


def refresh(c, uid):
    tasks.revoke(c, uid)
    reactivated(c, uid)
    if not access.rights(c, c.user(uid))["admin"]:
        c.sql(
            "UPDATE outbox SET discarded=? WHERE recipient=? AND staff_only!=0 AND delivered IS NULL AND discarded IS NULL",
            c.now,
            uid,
        )
