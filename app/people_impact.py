"""09.04. Compare two equipment policies in one consistent snapshot, without writing grants."""

import json

from . import stock_engine as stock
from .common import LEVELS, conflict, deny, digest, field_errors, iso, packed, participant_level


def _changes(models, blocks, policies, now):
    changes = {"gained": [], "lost": []}
    for model in models:
        reasons = stock.active_blocks(blocks, model)
        if not stock.exposure(model, reasons, now) or reasons:
            continue
        before, after = (not stock.restricted(model, denied) for denied in policies)
        if before != after:
            changes["gained" if after else "lost"].append({"id": model["id"], "name": model["name"]})
    return changes


def preview(c, u, level):
    if not u["verified"] or u["archived"] or u["source"] != "manual":
        deny()
    if level not in LEVELS or level not in c.cfg["levels"]:
        field_errors({"level": "Выбери действующий уровень"})
    profile = json.loads(u["profile"])
    if participant_level(profile["org"], level) != level:
        field_errors({"level": "Для сторонних организаций доступен только уровень ССФ."})
    if profile["level"] == level:
        conflict("Уровень не изменился.")

    after = dict(u, profile=packed({**profile, "level": level}))
    policies = {flag: [stock.policy(c, user, flag) for user in (u, after)] for flag in (False, True)}
    models = {m["id"]: m for m in stock.models(c, summary=True)}
    changes = _changes(models.values(), stock.blocks(c, c.now, c.now + 1), policies[False], c.now)
    bookings = []
    versions = []
    for row in c.sql(
        """SELECT id,ref_no,starts,ends,items,responsible,status,version FROM bookings
           WHERE user_id=? AND kind='equipment' AND closed_at IS NULL AND issue_at IS NULL
           ORDER BY starts,id""",
        u["id"],
    ):
        items = json.loads(row["items"])
        # A category block can be scheduled for just this booking. Compare access, not free stock.
        delta = _changes(
            (models[int(k)] for k in items if int(k) in models),
            stock.blocks(c, row["starts"], row["ends"]),
            policies[bool(row["responsible"])],
            c.now,
        )
        if not any(delta.values()):
            continue
        for group in delta.values():
            for item in group:
                item["count"] = items[str(item["id"])]
        versions.append((row["id"], row["version"]))
        bookings.append(
            {
                "number": row["ref_no"],
                "status": row["status"],
                "start": iso(row["starts"]),
                "end": iso(row["ends"]),
                **delta,
            }
        )
    held = []
    for row in c.sql(
        """SELECT h.id,b.ref_no,b.ends,b.status,m.name,m.numbered,u.number
           FROM holdings h JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id
           JOIN bookings b ON b.id=h.booking_id WHERE b.user_id=? AND h.received IS NULL
           ORDER BY b.ends,b.id,h.id""",
        u["id"],
    ):
        versions.append(("holding", row["id"]))
        held.append(
            {
                "number": row["ref_no"],
                "name": row["name"],
                "unit": row["number"] if row["numbered"] else None,
                "end": iso(row["ends"]),
                "returned": row["status"] == "returned",
            }
        )
    result = {"before": profile["level"], "after": level, **changes, "bookings": bookings, "held": held}
    token = digest(packed([c.uid, u["id"], u["version"], versions, result]))
    return {**result, "token": token}
