"""Curated views; contacts are scoped to a booking. Keep internal history off user screens."""

import json

from . import access
from . import rental_actions as actions
from . import schedule as sc
from . import stock_engine as stock
from .booking_core import (
    assigned,
    booking,
    camera_accessories,
    can_return,
    completed_kits,
    display_items,
    key,
    name,
    opening_pending,
    profile_name,
    review_accessories,
    team,
)
from .common import bad, iso, limited
from .stock_units import ICONS

LABELS = {
    "pending": "Ожидает согласования",
    "approved": "Согласована",
    "issued": "На руках",
    "returned": "Ожидает приёма",
    "correction": "На доработке",
    "declined": "Отказ",
    "cancelled": "Отменена",
    "expired": "Срок доработки истёк",
    "closed": "Завершена",
    "problem": "Проверка расхождений",
}


def contact(c, uid, cache=None):
    if not uid:
        return None
    if cache is not None and uid in cache:
        return cache[uid]
    u = c.user(uid)
    current = None
    if u and access.rights(c, u)["admin"]:
        current = {"name": name(c, uid), "username": u["username"]}
    if cache is not None:
        cache[uid] = current
    return current


def _label(kind, state, data):
    if kind != "equipment" and state == "issued":
        return "Студия открыта"
    if state == "pending" and json.loads(data).get("repeat"):
        return "На повторном согласовании"
    return LABELS.get(state, "На проверке")


def status(row):
    return _label(row["kind"], row["status"], row["data"])


def _mine_match(q, number, title, org, kind, state, data):
    label = _label(kind, state, data)
    return q in f"{number} {title} {org} {kind} {label}".casefold()


def _mine_model(q, name, full, brand, tags, visible):
    """Names remain on receipts. Only visible catalog entries supply search aliases."""
    if q in name.casefold():
        return True
    return bool(visible) and any(
        q in value.casefold() for value in (full, brand, *json.loads(tags)) if value
    )


def guidance(c, row, suggestion=None, *, visits, studio_closed=False):
    from .help_hints import hint

    state = row["status"]
    data = json.loads(row["data"])
    if row["closed_at"]:
        return data.get("reason") or hint(c, "closed" if state == "closed" else "released")
    if state in ("problem", "returned"):
        return hint(c, state)
    if legacy := actions.legacy_correction_hint(c, row, studio_closed=studio_closed):
        return legacy
    author = c.uid == row["user_id"]
    equipment = row["kind"] == "equipment"
    if studio_closed:
        message = "На выбранное время студия закрыта. "
        if row["starts"] <= c.now:
            return message + hint(c, "studioStarted")
        if state == "correction":
            return message + hint(c, "correction", срок=sc.fmt(row["due"]))
        return message + hint(c, "studioAuthor" if author else "studioStaff")
    if suggestion:
        if author and not equipment and row["starts"] <= c.now:
            return hint(c, "studioStarted")
        return hint(c, "offerAuthor" if author else "offerStaff")
    if state == "correction":
        return hint(c, "correction", срок=sc.fmt(row["due"]))
    if state == "pending":
        label = (
            "старшего администратора"
            if sc.settings(c)[row["kind"]].get("approval") == "senior"
            else "администратора"
        )
        return hint(c, "pending", кто=label)
    if any(visits.get(slot) for slot in data.get("reconfirm", [])):
        return hint(c, "reconfirm")
    if state == "issued" or (state == "approved" and not equipment and row["starts"] <= c.now):
        if not equipment:
            return hint(c, "studioPhotos")
        return hint(c, "return" if visits["receiver"] else "awaitReceiver")
    if not visits["opener"]:
        return hint(c, "awaitIssuer" if equipment else "awaitOpener")
    return hint(c, "collect" if equipment else "enter", время=sc.fmt(row["starts"]))


def performed_visits(c, rows):
    """Personal history follows actual handovers, including partial returns and exchanges."""
    completed = [
        r for r in rows if r["user_id"] == c.uid and r["closed_at"] and r["status"] == "closed"
    ]
    visits = {r["id"]: {"opener": {}, "receiver": {}} for r in completed}
    equipment = []
    for r in completed:
        if r["kind"] == "equipment":
            equipment.append(r["id"])
        else:
            data = json.loads(r["data"])
            for slot, field in (("opener", "actualOpener"), ("receiver", "actualReceiver")):
                if data.get(field):
                    visits[r["id"]][slot][data[field]] = None
    if equipment:
        for item in c.all(
            """SELECT booking_id, issuer, receiver, received FROM holdings
               WHERE booking_id IN (SELECT value FROM json_each(?)) ORDER BY id""",
            json.dumps(equipment),
        ):
            visit = visits[item["booking_id"]]
            if item["issuer"]:
                visit["opener"][item["issuer"]] = None
            if item["received"] and item["receiver"]:
                visit["receiver"][item["receiver"]] = None
    return visits


def briefs(c, records, *, contacts=None, completed=None):
    """One staff lookup, one offer lookup and one linked-number lookup for the whole page."""
    rows = list(records)
    if not rows:
        return []
    performed = performed_visits(c, rows)
    if completed is None:
        completed = completed_kits(c, rows)
    ids = {assigned(row, slot) for row in rows for slot in ("opener", "receiver")} - {None}
    ids.update(uid for pair in performed.values() for slot in pair.values() for uid in slot)
    staff = access.staff_profiles(c, ids)
    names = {uid: profile_name(u) for uid, (u, _) in staff.items()}
    if contacts is None:
        contacts = {}
    for uid in ids:
        u, active = staff.get(uid, (None, False))
        contacts[uid] = {"name": names[uid], "username": u["username"]} if active else None
    active_ids = [row["id"] for row in rows if actions.offer_active(c, row)]
    proposals = (
        {
            x[0]
            for x in c.all(
                "SELECT booking_id FROM schedule_offers WHERE booking_id IN (SELECT value FROM json_each(?))",
                json.dumps(active_ids),
            )
        }
        if active_ids
        else set()
    )
    closed_studios = sc.closed_studio_bookings(c, rows)
    links = {row["linked"] for row in rows if row["linked"]}
    linked = (
        {
            r["id"]: (r["ref_no"], r["kind"])
            for r in c.all(
                "SELECT id,ref_no,kind FROM bookings WHERE id IN (SELECT value FROM json_each(?))",
                json.dumps(sorted(links)),
            )
        }
        if links
        else {}
    )
    return [
        _brief(
            c,
            row,
            contacts,
            names,
            row["id"] in proposals,
            linked.get(row["linked"], (None, None)),
            performed.get(row["id"], {}),
            completed,
            studio_closed=row["id"] in closed_studios,
        )
        for row in rows
    ]


def brief(c, r, *, contacts=None):
    return briefs(c, [r], contacts=contacts)[0]


def _brief(c, r, contacts, names, hint, link, performed, completed, *, studio_closed):
    data = json.loads(r["data"])
    visits = {}
    for slot in ("opener", "receiver"):
        uid = assigned(r, slot)
        if r["user_id"] != c.uid:
            visits[slot] = names.get(uid)
        elif r["closed_at"]:
            visits[slot] = (
                ", ".join(names[actor] for actor in performed.get(slot, ()) if names.get(actor)) or None
            )
        else:
            visits[slot] = (contacts.get(uid) or {}).get("name")
    limited_correction = actions.limited_correction(r)
    upcoming = (r["starts"] if limited_correction else r["due"]) or (
        r["ends"]
        if r["issue_at"] or (r["kind"] != "equipment" and r["starts"] <= c.now)
        else r["starts"]
    )
    linked_no, linked_kind = link
    return {
        "number": r["id"],
        "displayNo": r["ref_no"],
        "linkedDisplayNo": linked_no,
        "linkedKind": linked_kind,
        "kind": r["kind"],
        "version": r["version"],
        "title": r["title"],
        "org": r["org"],
        "start": iso(r["starts"]),
        "end": iso(r["ends"]),
        "due": iso(r["due"]),
        "status": r["status"],
        "label": status(r),
        "closed": iso(r["closed_at"]),
        "created": iso(r["created"]),
        "originalStudioClosed": studio_closed,
        "next": guidance(c, r, hint, visits=visits, studio_closed=studio_closed),
        "when": iso(upcoming),
        "amount": sum(display_items(c, r, completed=completed).values()),
        "urgent": (upcoming < c.now or (limited_correction and upcoming == c.now))
        and not r["closed_at"]
        and r["status"] in ("issued", "correction", "approved"),
        "action": bool(hint or r["due"]),
        "linked": r["linked"],
        "mine": r["user_id"] == c.uid,
        **visits,
        "reconfirm": []
        if r["closed_at"]
        else [
            slot
            for slot in data.get("reconfirm", [])
            if visits.get(slot) and (slot == "receiver" or opening_pending(r))
        ],
    }


def mine(c, *, history=False, cursor=None, q="", kind="", state="", after=None, before=None, limit=20):
    access.allow(c, "member")
    q = limited(q, 100, "search").casefold()
    clauses = ["user_id=?", "closed_at IS NOT NULL" if history else "closed_at IS NULL"]
    args = [c.uid]
    models = ""
    if cursor:
        clauses.append("id<?")
        args.append(key(cursor))
    for k, value in (("kind=?", kind), ("status=?", state), ("ends>=?", after), ("starts<?", before)):
        if value:
            if not isinstance(value, (int, str)):
                bad()
            clauses.append(k)
            args.append(value)
    if q.startswith(("№", "#")) and q[1:].strip().isascii() and q[1:].strip().isdigit():
        clauses.append("ref_no=?")
        args.append(q[1:].strip())
    elif q:
        # Match the catalog once. A return reduces items, but every exchanged or
        # returned camera is still listed in the author's own handover history.
        c.db.create_function("mine_match", 7, _mine_match, deterministic=True)
        c.db.create_function("mine_model", 6, _mine_model, deterministic=True)
        c.db.create_function(
            "receipt_name",
            2,
            lambda needle, name: needle in (name or "").casefold(),
            deterministic=True,
        )
        models = """WITH found_models(id) AS MATERIALIZED (
            SELECT m.id FROM models m LEFT JOIN stock_categories a ON a.id=m.category_id
             WHERE mine_model(?, m.name, m.full, m.brand, m.tags,
                              m.published AND m.archived IS NULL AND m.removed IS NULL AND a.visible)
        ) """
        args.insert(0, q)
        clauses.append("""(mine_match(?, ref_no, title, org, kind, status,
                                      CASE WHEN status='pending' THEN data END)
            OR (kind='equipment' AND (
                EXISTS (SELECT 1 FROM json_each(bookings.items) item
                        WHERE CAST(item.key AS INTEGER) IN found_models)
                OR EXISTS (SELECT 1 FROM holdings h JOIN units u ON u.id=h.unit_id
                           WHERE h.booking_id=bookings.id AND (
                               u.model_id IN found_models
                               OR receipt_name(?, json_extract(h.data,'$.name'))))
                OR (status='closed' AND items='{}'
                    AND NOT EXISTS (SELECT 1 FROM holdings h WHERE h.booking_id=bookings.id)
                    AND EXISTS (SELECT 1 FROM json_each(COALESCE(
                        json_extract(bookings.data,'$.agreedItems'),
                        json_extract(bookings.data,'$.initialItems'))) item
                        WHERE CAST(item.key AS INTEGER) IN found_models))
            )))""")
        args.extend((q, q))
    query = models + "SELECT * FROM bookings WHERE " + " AND ".join(clauses) + " ORDER BY id DESC"
    if history:
        query += " LIMIT ?"
        args.append(limit + 1)
    records = c.all(query, *args)
    rows = briefs(c, records[:limit] if history else records)
    if not history:
        rows.sort(
            key=lambda r: (
                0 if r["urgent"] else 1 if r["action"] else 3 if r["status"] == "pending" else 2,
                r["when"],
            )
        )
    return {
        "items": rows,
        "next": rows[-1]["number"] if history and len(records) > limit else None,
    }


def returns(c):
    if access.maintenance(c):
        return {"items": []}
    return {
        "items": [
            {"number": r["id"], "displayNo": r["ref_no"], "kind": r["kind"], "title": r["title"]}
            for r in c.all("SELECT * FROM bookings WHERE user_id=? AND closed_at IS NULL", c.uid)
            if can_return(r, c.now)
        ]
    }


def history_detail(c, event, *, gear):
    """Project the original event for the staff timeline, including earlier formats."""
    detail = json.loads(event["detail"])
    if "slot" in detail and type(detail.get("target")) is int and not detail.get("targetName"):
        detail["targetName"] = name(c, detail["target"])
    changes = detail.get("changes", {})
    if not gear and "data" in changes:
        before, after = (json.loads(value) for value in changes["data"])
        needs = [before.get("needs", []), after.get("needs", [])]
        if set(needs[0]) != set(needs[1]):
            changes["needs"] = needs
        assistance = [before.get("assistance", ""), after.get("assistance", "")]
        if assistance[0] != assistance[1]:
            changes["assistance"] = assistance
    return detail


def details(c, n):
    access.allow(c, "member")
    row = booking(c, n)
    n = row["id"]
    perm = access.rights(c)
    staff = perm["admin"]
    gear = row["kind"] == "equipment"
    editable = actions.editable(c, row)
    author = c.uid == row["user_id"]
    owner = c.me if author else c.user(row["user_id"])
    # 09.04. A profile change leaves the reservation and its version untouched.
    # Evaluate the applicant's current access, never the inspecting employee's.
    denied = stock.policy(c, owner, bool(row["responsible"])) if gear and editable else {}
    access_conflicts = {}
    data = json.loads(row["data"])
    completed = completed_kits(c, [row])
    current = display_items(c, row, completed=completed)
    # Keep the original display names in the history. Like catalog summaries,
    # use only small public category pictures, never private unit photographs.
    displayed = dict.fromkeys(current, "Модель из архива")
    model_info = {}
    if current:
        for model in c.all(
            """SELECT m.id,m.name,m.archived,m.removed,m.published,a.visible,a.icon,a.name AS category,
                      m.level,a.level AS category_level
               FROM models m LEFT JOIN stock_categories a ON a.id=m.category_id
               WHERE m.id IN (SELECT CAST(key AS INTEGER) FROM json_each(?))""",
            json.dumps(current),
        ):
            key_id = str(model["id"])
            displayed[key_id] = model["name"]
            if (
                model["published"]
                and not model["archived"]
                and not model["removed"]
                and model["visible"]
            ):
                icon = model["icon"] if model["icon"] in ICONS else "other"
                model_info[key_id] = {
                    "photo": f"/art/equipment-{icon}.svg",
                    "category": model["category"],
                }
                if denied and (reason := stock.restricted(model, denied)):
                    access_conflicts[key_id] = reason
    offer = actions.offer(c, row)
    contacts = {}
    related = c.all(
        "SELECT * FROM bookings WHERE (id=? OR linked=?) AND user_id=?",
        row["linked"],
        n,
        row["user_id"],
    )
    completed.update(completed_kits(c, related))
    main, *linked = briefs(c, [row, *related], contacts=contacts, completed=completed)
    for r, summary in zip(related, linked, strict=True):
        summary["canCancel"] = (
            actions.editable(c, r) if author else actions.staff_can_cancel(c, r, perm)
        )
    result = {
        **main,
        "items": current,
        "models": displayed,
        "modelInfo": model_info,
        "note": row["note"],
        "purpose": row["purpose"],
        "responsible": bool(row["responsible"]),
        "needs": data.get("needs", []),
        "assistance": data.get("assistance", ""),
        "own": camera_accessories(c, current, data.get("own", [])),
        "ownReview": review_accessories(c, current, data),
        "reason": data.get("reason", ""),
        "approved": iso(row["approved_at"]),
        "issued": iso(row["issue_at"]),
        "submitted": iso(row["submitted_at"]),
        "offer": {"reason": offer["reason"], "options": json.loads(offer["options"])}
        if offer
        else None,
        "canEdit": editable and (author or row["status"] != "correction"),
        "canCancel": author and editable,
        "canReturn": can_return(row, c.now),
        "opening": None if row["closed_at"] else contact(c, assigned(row, "opener"), contacts),
        "receiving": None if row["closed_at"] else contact(c, assigned(row, "receiver"), contacts),
        "links": linked,
        "movements": [
            {
                "model": h["name"],
                "number": h["number"] if h["numbered"] else None,
                "exchanged": bool(h["exchanged"]),
                "issued": iso(h["issued"]),
                "issuer": name(c, h["issuer"]),
                "received": iso(h["received"]),
                "receiver": name(c, h["receiver"]),
            }
            for h in c.all(
                """SELECT h.*,COALESCE(json_extract(h.data,'$.name'),m.name) AS name,
                   m.numbered,COALESCE(json_extract(h.data,'$.number'),u.number) AS number,
                   json_extract(h.data,'$.exchange') IS NOT NULL AS exchanged
            FROM holdings h JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id WHERE h.booking_id=? ORDER BY h.id""",
                n,
            )
        ],
    }
    if access_conflicts:
        result["accessConflicts"] = access_conflicts
        # A correction has its own deadline. Keep that instruction even while access is limited.
        if row["status"] != "correction":
            if len(denied) == len(stock.LEVEL_OPTIONS):
                result["next"] = "Бронь сохранена. До восстановления доступа выдать технику нельзя."
            elif row["status"] == "approved":
                result["next"] = "Бронь сохранена. До выдачи замени или убери недоступные позиции."
            else:
                result["next"] = "Перед согласованием замени или убери недоступные позиции."
    if not gear:
        result.update(
            actualOpener=name(c, data.get("actualOpener")),
            actualReceiver=name(c, data.get("actualReceiver")),
            actualReceived=iso(data.get("receivedAt")),
        )
    if staff:
        from .tasks_desk import assignment

        admins = {assigned(row, "opener"), assigned(row, "receiver")} - {None}
        decision = gear or perm[sc.settings(c)[row["kind"]]["approval"]]
        result["staff"] = {
            "owner": access.summary(c, owner),
            "team": team(c),
            "assignment": assignment(c, row),
            "opener": assigned(row, "opener"),
            "receiver": assigned(row, "receiver"),
            "curator": row["curator"],
            "canDecide": decision and editable,
            "canPropose": editable and (gear or c.uid in admins or perm["senior"]),
            "canKeepTime": not main["originalStudioClosed"]
            and actions.can_keep_time(c, row, offer, perm),
            "canDecline": decision
            and editable
            and (not gear or not admins or c.uid in admins or perm["senior"]),
            "canCancel": actions.staff_can_cancel(c, row, perm),
            "invitations": [
                {
                    "id": r["id"],
                    "sender": name(c, r["sender"]),
                    "recipient": r["recipient"],
                    "slot": r["slot"] if opening_pending(row) else "receiver",
                }
                for r in c.all("SELECT * FROM transfers WHERE booking_id=? AND ended IS NULL", n)
                if opening_pending(row) or r["slot"] != "opener"
            ],
            "shortNotice": row["starts"] - row["created"] < 48 * 3600,
            "saturday": any(sc.moscow(t).weekday() == 5 for t in (row["starts"], row["ends"])),
            "history": [
                {
                    "at": iso(r["at"]),
                    "version": r["version"],
                    "actor": name(c, r["actor"]),
                    "event": r["event"],
                    "detail": history_detail(c, r, gear=gear),
                }
                for r in c.all(
                    "SELECT * FROM booking_events WHERE booking_id=? ORDER BY version DESC", n
                )
            ],
        }
    return result
