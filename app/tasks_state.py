"""07.09–10. Physical units, projected readiness and one holder's outstanding work."""

import json
from collections import defaultdict

from . import access, rental_views
from .booking_core import key, profile_name
from .common import hidden, iso
from .stock_engine import PREP, active_blocks, blocks, demand, exposure, models, stock_intervals
from .tasks_orders import person_view

LABELS = {
    "free": "Доступен",
    "issued": "Выдан",
    "late": "Просрочен",
    "check": "Ждёт проверки",
    "prep": "Подготовка",
    "repair": "В ремонте",
    "retired": "Выведен",
    "fault": "Неисправен",
    "blocked": "Недоступен",
    "missing": "Не найден",
}


def unit_status(c, r, blocked):
    ready, eta = None, None
    if r["booking_id"]:
        eta = json.loads(r["data"]).get("eta")
        if type(eta) is not int:
            eta = None
        waiting = r["status"] == "returned"
        arrival = c.now if waiting else max(c.now, eta or r["ends"])
        ready = arrival + PREP
        status = "check" if waiting else "late" if r["ends"] <= c.now else "issued"
    elif r["missing"]:
        status = "missing"
    elif r["state"] != "ready":
        status = r["state"]
    elif r["issue"] or blocked:
        status = "blocked"
    elif r["last_received"] and r["last_received"] > c.now - PREP:
        status = "prep"
        ready = r["last_received"] + PREP
    else:
        status = "free"
    if r["missing"] or r["state"] != "ready" or r["issue"] or blocked:
        ready = None
    return {
        "id": r["id"],
        "number": r["number"],
        "model": r["model_id"],
        "status": status,
        "label": LABELS[status],
        "state": r["state"],
        "missing": bool(r["missing"]),
        "fault": bool(r["issue"]),
        "place": r["place"],
        "inventory": r["inventory"],
        "serial": r["serial"],
        "booking": r["booking_id"],
        "displayNo": r["ref_no"],
        "uid": r["user_id"],
        "holder": profile_name({"profile": r["holder_profile"], "first_name": r["holder_name"]}),
        "issuer": profile_name({"profile": r["issuer_profile"], "first_name": r["issuer_name"]}),
        "due": iso(r["ends"]),
        "eta": iso(eta),
        "ready": iso(ready),
        "late": max(0, c.now - r["ends"]) if status == "late" else 0,
    }


def units(c, restrictions, uid=None):
    rows = c.all(
        """SELECT u.id,u.number,u.state,u.place,u.model_id,u.serial,u.inventory,u.missing,
        h.booking_id,h.issuer,b.user_id,b.ends,b.status,b.data,b.ref_no,
        a.profile AS holder_profile,a.first_name AS holder_name,
        i.profile AS issuer_profile,i.first_name AS issuer_name,
        (SELECT max(received) FROM holdings WHERE unit_id=u.id) AS last_received,
        EXISTS(SELECT 1 FROM stock_faults f WHERE f.unit_id=u.id AND f.closed IS NULL) AS issue
        FROM units u LEFT JOIN holdings h ON u.id=h.unit_id AND h.received IS NULL
        LEFT JOIN bookings b ON h.booking_id=b.id
        LEFT JOIN users a ON a.id=b.user_id LEFT JOIN users i ON i.id=h.issuer
        WHERE u.removed IS NULL AND (? IS NULL OR b.user_id=?)
        ORDER BY u.model_id,u.number,u.id""",
        uid,
        uid,
    )
    return [unit_status(c, r, r["model_id"] in restrictions) for r in rows]


def restricted(c, registry):
    index = blocks(c, c.now, c.now + 1)
    return {m["id"] for m in registry if active_blocks(index, m) or not exposure(m, [], c.now)}


def state(c):
    registry = models(c)
    limited = restricted(c, registry)
    demand_now = demand(c, c.now, c.now + 1)
    groups = defaultdict(list)
    future = defaultdict(list)
    for u in units(c, limited):
        groups[u["model"]].append(u)
    for b in c.all(
        """SELECT b.id,b.ref_no,b.starts,b.ends,b.items,a.profile,a.first_name FROM bookings b JOIN users a ON a.id=b.user_id
             WHERE b.kind='equipment' AND b.closed_at IS NULL AND b.issue_at IS NULL
               AND b.status IN ('pending','approved','correction') AND b.ends>?
               AND (b.status!='correction' OR b.due IS NULL OR b.due>?) ORDER BY b.starts,b.id""",
        c.now,
        c.now,
    ):
        for model, count in json.loads(b["items"]).items():
            future[int(model)].append(
                {
                    "number": b["id"],
                    "displayNo": b["ref_no"],
                    "user": profile_name(b),
                    "count": count,
                    "start": iso(b["starts"]),
                    "end": iso(b["ends"]),
                }
            )
    items = []
    for m in registry:
        mid = m["id"]
        ready = (
            stock_intervals(m, demand_now, c.now, c.now + 1)[0]["available"]
            if mid not in limited
            else 0
        )
        items.append(
            {
                "id": mid,
                "name": m["name"],
                "numbered": bool(m["numbered"]),
                "category": m["category"],
                "photo": m["photo"],
                "units": groups[mid],
                "future": future[mid],
                "available": ready,
                "blocked": mid in limited,
            }
        )
    return {"models": items, "labels": LABELS, "now": iso(c.now)}


def person_card(c, uid):
    uid = key(uid)
    user = c.user(uid)
    if not user or not user["verified"] or user["archived"] and not access.rights(c)["senior"]:
        hidden()
    registry = models(c)
    index = {m["id"]: m for m in registry}
    held = units(c, restricted(c, registry), uid)
    for h in held:
        m = index[h["model"]]
        h.update(name=m["name"], numbered=bool(m["numbered"]))
    active = rental_views.briefs(
        c, c.all("SELECT * FROM bookings WHERE user_id=? AND closed_at IS NULL ORDER BY starts", uid)
    )
    problems = [
        {
            "id": r["id"],
            "number": r["booking_id"],
            "displayNo": r["ref_no"],
            "kind": r["kind"],
            "text": r["description"],
        }
        for r in c.all(
            """SELECT w.id,w.booking_id,w.description,b.ref_no,b.kind FROM work_cases w JOIN bookings b ON w.booking_id=b.id
            WHERE b.user_id=? AND w.resolved IS NULL ORDER BY w.reported""",
            uid,
        )
    ]
    archive = c.one("SELECT count(*) FROM bookings WHERE user_id=? AND closed_at IS NOT NULL", uid)[0]
    return {
        "person": person_view(user),
        "held": held,
        "active": active,
        "archive": archive,
        "issues": problems,
    }
