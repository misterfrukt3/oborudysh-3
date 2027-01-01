"""Б5.3. HTTP-операции /work и представления на момент запроса."""

import json

from . import access, schedule, stock
from . import booking_core as core
from . import work_cases as cases
from . import work_equipment as equipment
from . import work_media as media
from .common import Problem, bad, conflict, hidden, iso, require_version
from .work_cases import blocked_needs as blocked_needs
from .work_common import (
    EVENTS,
    allowed,
    data,
    expect,
    holds,
    nth,
    operation,
    person,
    person_name,
    positive,
    public_piece,
    text,
    valid_permit,
    when,
)


def tick(c):
    media.tick(c)
    equipment.expire_offers(c)


def submit(c, row, b):
    expect(b, "photos", "note")
    note = text(b.get("note", ""), 400)
    photos = media.selected(c, row, b, "submit")
    permit = valid_permit(c, row)
    if row["kind"] == "equipment" and not holds(c, row["id"]):
        conflict("Все вещи уже приняты.")
    changes = {
        "status": "returned",
        "submitted_at": c.now,
        "data": {"submittedVersion": row["version"] + 1, "permit": None, "submissionNote": note},
    }
    if row["kind"] != "equipment":
        # A missing opening mark must not revive the offer or turn opening into
        # another future visit. Do not invent an opener or confirm the receiver.
        c.sql("DELETE FROM schedule_offers WHERE booking_id=?", row["id"])
        c.sql(
            "UPDATE transfers SET ended=? WHERE booking_id=? AND slot='opener' AND ended IS NULL",
            c.now,
            row["id"],
        )
        pending = data(row).get("reconfirm", [])
        if "opener" in pending:
            changes["data"]["reconfirm"] = [s for s in pending if s != "opener"]
    receiver = core.assigned(row, "receiver")
    message = f"{core.booking_label(row)}. Автор отправил фото. Нужен приём."
    key = f"work-submit:{row['id']}:{row['version']}"
    if receiver and access.rights(c, c.user(receiver))["admin"]:
        c.notify(key, receiver, message, f"work/{row['id']}", staff="admin")
    else:
        c.seniors(key, message, f"work/{row['id']}")
    return operation(
        c,
        row,
        "submit",
        changes=changes,
        details={"note": note, "photoAuthor": c.uid, "permit": permit},
        photos=photos,
    )


def studio(c, row, b):
    action = b["action"]
    if action == "open":
        expect(b)
        room = row["kind"]
        return operation(
            c,
            row,
            action,
            changes={"issue_at": c.now, "status": "issued", "data": {"actualOpener": c.uid}},
            message=f"Студию {room} открыл сотрудник {person(c, c.uid)}. Для завершения отправь фото.",
        )
    expect(b, "note", "outcome", "effect", "feature", "photos", "opener")
    submitted = media.evidence(c, row)
    outcome = b.get("outcome")
    if outcome not in ("accept", "note", "problem"):
        bad("Отметь результат осмотра.")
    note = text(b.get("note", ""), required=outcome != "accept")
    opener = nth(b.get("opener", data(row).get("actualOpener") or row["opener"]))
    if opener != data(row).get("actualOpener") and opener not in {i["id"] for i in core.team(c)}:
        bad("Укажи, кто открыл студию.")
    pics = media.selected(c, row, b, "studio", 0)
    details = {
        "submittedPhotos": submitted,
        "submittedAt": row["submitted_at"],
        "photoAuthor": row["user_id"],
        "outcome": outcome,
        "note": note,
        "actualOpener": opener,
        "actualReceiver": c.uid,
        "early": c.now < row["ends"],
    }
    if outcome == "problem":
        effect = b.get("effect")
        feature = b.get("feature")
        if effect not in ("none", "feature", "room"):
            bad("Укажи, как проблема повлияет на следующие съёмки.")
        if effect == "feature":
            if feature not in schedule.settings(c)[row["kind"]]["needs"]:
                bad("Выбери временно недоступную услугу.")
        elif feature is not None:
            bad()
        details["case"] = cases.create(c, row, "studio", note, effect=effect, feature=feature)
    elif pics or "effect" in b or "feature" in b:
        bad("Дополнительные материалы нужны только для проблемы.")
    changes = {
        "status": "problem" if outcome == "problem" else "closed",
        "data": {"actualOpener": opener, "actualReceiver": c.uid, "receivedAt": c.now},
    }
    msg = f"Студию {row['kind']} принял сотрудник {person(c, c.uid)} {when(c.now)}. "
    msg += "Случай передан старшему." if outcome == "problem" else "Бронь завершена."
    return operation(c, row, "studio", changes=changes, details=details, photos=pics, message=msg)


HANDLERS = {
    "permit": equipment.permit,
    "revoke": equipment.permit,
    "submit": submit,
    "receive": equipment.receive,
    "issue": equipment.issue,
    "extra": equipment.issue,
    "exchange": equipment.issue,
    "eta": equipment.eta,
    "offer": equipment.offer,
    "accept": equipment.offer,
    "withdraw": equipment.offer,
    "refuse": equipment.offer,
    "review": equipment.review,
    "open": studio,
    "studio": studio,
    "part": cases.part,
    "handover": cases.handover,
    "resolve": cases.resolve,
    "reopen": cases.resolve,
}


def gate(parts, b):
    if parts == ["settings"] or b.get("action") in ("resolve", "reopen"):
        return "senior"
    if b.get("action") == "submit" or (parts[1:] == ["photos"] and b.get("purpose") == "submit"):
        return "session"
    if b.get("action") in ("accept", "refuse", "eta", "handover"):
        return "member"
    return "admin"


def command(c, method, parts, b):
    if method == "PUT" and parts == ["settings"]:
        return media.configure(c, b)
    if method != "POST" or not parts or parts[1:] not in ([], ["photos"]):
        hidden()
    row = core.booking(c, positive(parts[0]))
    require_version(b, row["version"])
    if parts[1:]:
        return media.stage(c, row, b)
    action = b.get("action")
    if not isinstance(action, str) or action not in HANDLERS:
        bad()
    allowed(c, row, action)
    return HANDLERS[action](c, row, b)


def blockers(c, row):
    result = []
    for h in c.all(
        """SELECT h.*,b.ref_no,b.submitted_at,b.ends,b.data AS bdata,m.name,u.number,u.model_id,
                  owner.profile,owner.first_name
            FROM holdings h JOIN bookings b ON h.booking_id=b.id JOIN units u ON u.id=h.unit_id
            JOIN users owner ON owner.id=b.user_id
            JOIN models m ON u.model_id=m.id WHERE h.booking_id!=? AND (h.received IS NULL OR h.received>?)
            ORDER BY u.model_id,u.number""",
        row["id"],
        c.now - 1800,
    ):
        eta = json.loads(h["bdata"]).get("eta")
        arrival = max(c.now, eta or h["ends"])
        result.append(
            {
                "booking": h["booking_id"],
                "displayNo": h["ref_no"],
                "model": h["model_id"],
                "name": h["name"],
                "number": h["number"],
                "owner": person_name(h),
                "end": iso(h["ends"]),
                "eta": iso(eta),
                "submitted": iso(h["submitted_at"]),
                "ready": iso((h["received"] or arrival) + 1800),
                "estimated": h["received"] is None,
            }
        )
    return result


def catalog(c, row):
    entries = stock.issue_inventory(c, row["id"])
    requested = json.loads(row["items"])
    models = []
    for m in entries.values():
        if not m["allowed"] and str(m["id"]) not in requested:
            continue
        units = m["units"]
        models.append(
            {
                **{
                    k: m[k]
                    for k in (
                        "id",
                        "name",
                        "photo",
                        "category",
                        "numbered",
                        "kind",
                        "mount",
                        "battery",
                        "lensIncluded",
                        "batteryIncluded",
                        "reason",
                        "allowed",
                        "available",
                    )
                },
                "units": units,
            }
        )
    return models


def assembly(c, row, models):
    """Снимок для сборки. Не записывает выбор номера или отметку сверки."""
    lookup = {str(m["id"]): m for m in models}
    groups = {}
    for mid, qty in json.loads(row["items"]).items():
        model = lookup.get(mid)
        if model is not None:
            name = model["name"]
            units = model["units"][: min(qty, model["available"])] if model["allowed"] else []
        else:
            m = c.one("SELECT name FROM models WHERE id=?", int(mid))
            name, units = m["name"] if m else "Модель " + mid, []
        for i in range(qty):
            place = (units[i]["place"] or "").strip() if i < len(units) else ""
            line = groups.setdefault(place, {}).setdefault(
                mid, {"model": int(mid), "name": name, "quantity": 0, "missing": 0}
            )
            line["quantity"] += 1
            if i >= len(units):
                line["missing"] += 1
    return [
        {
            "place": k or ("Место не указано" if len(groups) > 1 else ""),
            "lines": list(groups[k].values()),
        }
        for k in sorted(groups, key=lambda key: (not key, key.casefold()))
    ]


def offer_card(c, proposal):
    def details(items):
        result = []
        for mid, qty in items.items():
            m = c.one(
                """SELECT id,name,photo,kind,mount,battery,lens_included AS lensIncluded,
                    battery_included AS batteryIncluded FROM models WHERE id=?""",
                int(mid),
            )
            if m:
                result.append(
                    {
                        **dict(m),
                        "lensIncluded": bool(m["lensIncluded"]),
                        "batteryIncluded": bool(m["batteryIncluded"]),
                        "quantity": qty,
                    }
                )
        return result

    return {k: details(proposal[k]) for k in ("before", "after")}


def detail(c, row):
    user = access.rights(c)
    d = data(row)
    num = row["id"]
    available = []
    hints = {}
    previous_studio = None
    for action in HANDLERS:
        if action in ("resolve", "reopen"):
            continue
        try:
            allowed(c, row, action)
        except Problem as e:
            if e.status in (409, 422):
                hints[action] = e.message
            if isinstance(e, schedule.StudioInUse):
                previous_studio = e.previous
        else:
            available.append(action)
    staged = {a: media.metadata(c, row, a) for a in available if a in media.PURPOSES}
    if "exchange" in available:
        staged.update(media.staged_exchanges(c, row))
    permit = valid_permit(c, row)
    cfg = media.config(c)
    equipment_booking = row["kind"] == "equipment"
    result = {
        "number": num,
        "displayNo": row["ref_no"],
        "version": row["version"],
        "kind": row["kind"],
        "status": row["status"],
        "title": row["title"],
        "originalStudioClosed": bool(schedule.closed_studio_bookings(c, [row])),
        "owner": c.uid == row["user_id"],
        "holder": person(c, row["user_id"]),
        "admin": user["admin"],
        "senior": user["senior"],
        "start": iso(row["starts"]),
        "end": iso(row["ends"]),
        "now": iso(c.now),
        "actions": available,
        "hints": hints,
        "held": [public_piece(h, staff=user["admin"]) for h in holds(c, num)],
        "limit": cfg["maximum"],
        "staged": staged,
        "permit": {**permit, "until": iso(permit["until"]), "at": iso(permit["at"])}
        if permit
        else None,
        "submitted": iso(row["submitted_at"]),
        "received": iso(d.get("receivedAt")),
        "needs": d.get("needs", []),
        "own": core.camera_accessories(c, json.loads(row["items"]), d["own"]) if d.get("own") else [],
        "ownReview": core.review_accessories(c, json.loads(row["items"]), d),
        "responsible": person(c, core.assigned(row, "receiver")),
        "openerName": person(c, d.get("actualOpener") or row["opener"]),
        "reviewPending": bool(
            c.one("SELECT 1 FROM work_reviews WHERE booking_id=? AND state='pending'", num)
        ),
        "issues": [],
        "reviews": [],
        "log": [],
        "handovers": [],
    }
    if row["status"] == "returned":
        result.update(
            submittedPhotos=media.evidence(c, row), submissionNote=d.get("submissionNote", "")
        )
    if row["status"] == "approved" and d.get("replacement"):
        result["proposal"] = offer_card(c, d["replacement"])
    if "handover" in available:
        result["handovers"] = [
            {"id": p["id"], "name": p["name"], "number": p["number"]}
            for p in c.all(
                """SELECT p.id,m.name,u.number FROM work_cases p JOIN units u ON u.id=p.unit_id
            JOIN models m ON m.id=u.model_id JOIN holdings h ON h.id=p.holding_id
            WHERE p.target=? AND p.kind='mismatch' AND p.resolved IS NULL AND h.received IS NULL""",
                num,
            )
        ]
    result["mismatches"] = [
        {"name": p["name"], "expected": p["number"], "presented": p["other"]}
        for p in c.all(
            """SELECT m.name,e.number,u.number AS other FROM work_cases x
         JOIN units e ON e.id=x.unit_id JOIN units u ON u.id=x.presented JOIN models m ON m.id=e.model_id
         WHERE x.booking_id=? AND x.kind='mismatch' AND x.resolved IS NULL""",
            num,
        )
    ]
    result["toReturn"] = []
    if equipment_booking:
        active = holds(c, num)
        for review in c.all(
            """SELECT r.reason,e.detail FROM work_reviews r JOIN work_events e USING(booking_id,version)
                         WHERE r.state='declined' AND r.booking_id=?""",
            num,
        ):
            extra = set(json.loads(review["detail"])["added"])
            rejected = [h for h in active if h["id"] in extra]
            if rejected:
                from .work_common import describe

                result["toReturn"].append({"reason": review["reason"], "items": describe(rejected)})
    if not user["admin"]:
        return result
    if previous_studio:
        result["previousStudio"] = previous_studio
    if "permit" in available:
        result["places"] = cfg["places"]
    if equipment_booking and any(
        action in available for action in ("issue", "extra", "exchange", "offer")
    ):
        result.update(models=catalog(c, row), items=json.loads(row["items"]), blockers=blockers(c, row))
    if equipment_booking and row["status"] == "approved" and row["ends"] > c.now:
        models = result["models"] if "models" in result else catalog(c, row)
        result["assembly"] = assembly(c, row, models)
    if not equipment_booking and "studio" in available:
        result.update(
            team=core.team(c),
            opener=d.get("actualOpener") or row["opener"],
            features=schedule.settings(c)[row["kind"]]["needs"],
        )
    for r in c.all(cases.CASES + " WHERE p.booking_id=? ORDER BY p.id DESC", num):
        line = cases.caseline(r)
        if r["kind"] == "incomplete":
            line["complete"] = bool(r["completed"])
        result["issues"].append(line)
    attached = {
        p["id"]
        for p in c.all("SELECT id FROM work_photos WHERE booking_id=? AND attached IS NOT NULL", num)
    }
    for event in c.all(
        """SELECT e.*,r.state,u.profile,u.first_name FROM work_events e
                         LEFT JOIN work_reviews r USING(booking_id,version)
                         JOIN users u ON u.id=e.actor
                         WHERE e.booking_id=? ORDER BY e.version DESC""",
        num,
    ):
        details = json.loads(event["detail"])
        line = {
            "id": event["version"],
            "event": "Частичный возврат"
            if event["event"] == "receive" and details.get("remaining")
            else EVENTS[event["event"]],
            "at": iso(event["at"]),
            "actor": person_name(event),
            "photos": [pic for pic in details.get("photos", []) if pic in attached],
            "photosExpired": bool(set(details.get("photos", [])) - attached),
            "tag": details["tag"],
            "note": details.get("note") or details.get("reason"),
            "summary": details.get("summary", ""),
        }
        result["log"].append(line)
        if event["state"] == "pending":
            result["reviews"].append(line)
    return result


def read(c, parts):
    if parts == ["settings"]:
        access.allow(c, "senior")
        return media.config(c)
    if parts and parts[0] == "problems" and len(parts) <= 2:
        return cases.queue(c, positive(parts[1]) if len(parts) == 2 else None)
    if parts:
        row = core.booking(c, positive(parts[0]))
        if len(parts) == 1:
            return detail(c, row)
        if len(parts) == 3 and parts[1] == "photos":
            return media.photo(c, row, positive(parts[2]))
    hidden()
