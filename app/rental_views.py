"""Curated views; contacts are scoped to a booking. Keep internal history off user screens."""

import json

from . import access
from . import rental_actions as actions
from . import schedule as sc
from .booking_core import assigned, booking, can_return, key, name, team
from .common import bad, iso, limited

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


def guidance(c, row, suggestion=None, *, visits):
    state = row["status"]
    data = json.loads(row["data"])
    if row["closed_at"]:
        return data.get("reason") or (
            "Возврат подтверждён." if state == "closed" else "Резерв освобождён."
        )
    if suggestion:
        return "Ответь на предложение переноса. Исходный резерв сохранён."
    if state == "correction":
        return f"Исправь заявку до {sc.fmt(row['due'])}. Затем резерв освободится."
    if state == "pending":
        label = (
            "старшего администратора"
            if sc.settings(c)[row["kind"]].get("approval") == "senior"
            else "администратора"
        )
        return f"Ждём решения {label}. Точный срок ответа не установлен."
    if any(visits.get(slot) for slot in data.get("reconfirm", [])):
        return "Ждём подтверждения нового времени от назначенных сотрудников."
    if state == "problem":
        return "Команда проверяет расхождения. Свяжись с нами в чате."
    if state == "returned":
        return "Сдача зафиксирована. Дождись проверки сотрудника."
    if state == "issued" or (
        state == "approved" and row["kind"] != "equipment" and row["starts"] <= c.now
    ):
        if row["kind"] != "equipment":
            return "Передай фотографии помещения на проверку."
        if not visits["receiver"]:
            return "Уточни возврат в чате заявки. Ждём назначения на приём."
        return "Согласуй возврат с принимающим сотрудником."
    if not visits["opener"]:
        task = "выдачу техники" if row["kind"] == "equipment" else "открытие студии"
        return f"Заявка согласована. Ждём назначения на {task}."
    return (
        ("Забери комплект" if row["kind"] == "equipment" else "Приходи в студию")
        + " "
        + sc.fmt(row["starts"])
        + "."
    )


def brief(c, r, *, contacts=None):
    data = json.loads(r["data"])
    # Match the author's card to the live contacts, including after a rights
    # change. Do not copy usernames into list results or hide historical names.
    if contacts is None:
        contacts = {}
    visits = {}
    for slot in ("opener", "receiver"):
        uid = assigned(r, slot)
        if r["user_id"] == c.uid and not r["closed_at"]:
            visits[slot] = (contact(c, uid, contacts) or {}).get("name")
        else:
            visits[slot] = name(c, uid)
    hint = actions.offer(c, r)
    upcoming = r["due"] or (
        r["ends"]
        if r["issue_at"] or (r["kind"] != "equipment" and r["starts"] <= c.now)
        else r["starts"]
    )
    return {
        "number": r["id"],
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
        "next": guidance(c, r, hint, visits=visits),
        "when": iso(upcoming),
        "amount": sum(json.loads(r["items"]).values()),
        "urgent": upcoming < c.now
        and not r["closed_at"]
        and r["status"] in ("issued", "correction", "approved"),
        "action": bool(hint or r["due"]),
        "linked": r["linked"],
        "mine": r["user_id"] == c.uid,
        **visits,
        "reconfirm": [slot for slot in data.get("reconfirm", []) if visits.get(slot)],
    }


def mine(c, *, history=False, cursor=None, q="", kind="", state="", after=None, before=None, limit=20):
    access.allow(c, "member")
    q = limited(q, 100, "search").casefold()
    clauses = ["user_id=?", "closed_at IS NOT NULL" if history else "closed_at IS NULL"]
    args = [c.uid]
    if cursor:
        clauses.append("id<?")
        args.append(key(cursor))
    for k, value in (("kind=?", kind), ("status=?", state), ("ends>=?", after), ("starts<?", before)):
        if value:
            if not isinstance(value, (int, str)):
                bad()
            clauses.append(k)
            args.append(value)
    if q:
        # Keep Unicode case folding and the same public fields as the card. Do not fetch
        # model names in a separate query for every non-matching booking.
        c.db.create_function("mine_match", 7, _mine_match, deterministic=True)
        c.db.create_function(
            "mine_contains", 2, lambda needle, text: needle in text.casefold(), deterministic=True
        )
        clauses.append("""(mine_match(?, id, title, org, kind, status,
                                      CASE WHEN status='pending' THEN data END)
            OR (items!='{}' AND EXISTS (
                SELECT 1 FROM json_each(bookings.items) item JOIN models m ON m.id=item.key
                WHERE mine_contains(?, m.name)
            )))""")
        args.extend((q, q))
    query = "SELECT * FROM bookings WHERE " + " AND ".join(clauses) + " ORDER BY id DESC"
    if history:
        query += " LIMIT ?"
        args.append(limit + 1)
    records = c.all(query, *args)
    contacts = {}
    rows = [brief(c, row, contacts=contacts) for row in (records[:limit] if history else records)]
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
            {"number": r["id"], "kind": r["kind"], "title": r["title"]}
            for r in c.all("SELECT * FROM bookings WHERE user_id=? AND closed_at IS NULL", c.uid)
            if can_return(r, c.now)
        ]
    }


def staff_can_cancel_studio(c, row, perm):
    return (
        perm["admin"]
        and row["kind"] != "equipment"
        and row["closed_at"] is None
        and row["status"] in ("pending", "correction", "approved")
        and not row["issue_at"]
        and (
            perm["senior"]
            or (
                actions.editable(c, row)
                and c.uid in {assigned(row, "opener"), assigned(row, "receiver")}
            )
        )
    )


def details(c, n):
    access.allow(c, "member")
    row = booking(c, n)
    n = row["id"]
    perm = access.rights(c)
    staff = perm["admin"]
    gear = row["kind"] == "equipment"
    data = json.loads(row["data"])
    items = json.loads(row["items"])
    current = data.get("initialItems", {}) if not items and gear else items
    displayed = {
        k: r["name"]
        if (r := c.one("SELECT name FROM models WHERE id=?", int(k)))
        else "Модель из архива"
        for k in current
    }
    offer = actions.offer(c, row)
    editable = actions.editable(c, row)
    author = c.uid == row["user_id"]
    contacts = {}
    linked = [
        {
            **brief(c, r, contacts=contacts),
            "canCancel": actions.editable(c, r) if author else staff_can_cancel_studio(c, r, perm),
        }
        for r in c.all(
            "SELECT * FROM bookings WHERE (id=? OR linked=?) AND user_id=?",
            row["linked"],
            n,
            row["user_id"],
        )
    ]
    result = {
        **brief(c, row, contacts=contacts),
        "items": current,
        "models": displayed,
        "note": row["note"],
        "purpose": row["purpose"],
        "responsible": bool(row["responsible"]),
        "needs": data.get("needs", []),
        "assistance": data.get("assistance", ""),
        "own": data.get("own", []),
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
        "opening": contact(c, assigned(row, "opener"), contacts),
        "receiving": contact(c, assigned(row, "receiver"), contacts),
        "links": linked,
        "movements": [
            {
                "model": h["name"],
                "number": h["number"] if h["numbered"] else None,
                "issued": iso(h["issued"]),
                "issuer": name(c, h["issuer"]),
                "received": iso(h["received"]),
                "receiver": name(c, h["receiver"]),
            }
            for h in c.all(
                """SELECT h.*,m.name,m.numbered,COALESCE(json_extract(h.data,'$.number'),u.number) AS number
            FROM holdings h JOIN units u ON u.id=h.unit_id JOIN models m ON m.id=u.model_id WHERE h.booking_id=? ORDER BY h.id""",
                n,
            )
        ],
    }
    if not gear:
        result.update(
            actualOpener=name(c, data.get("actualOpener")),
            actualReceiver=name(c, data.get("actualReceiver")),
        )
    if staff:
        from .tasks_desk import assignment

        owner = c.user(row["user_id"])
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
            "canDecline": decision
            and editable
            and (not gear or not admins or c.uid in admins or perm["senior"]),
            "canCancel": staff_can_cancel_studio(c, row, perm),
            "invitations": [
                {
                    "id": r["id"],
                    "sender": name(c, r["sender"]),
                    "recipient": r["recipient"],
                    "slot": r["slot"],
                }
                for r in c.all("SELECT * FROM transfers WHERE booking_id=? AND ended IS NULL", n)
            ],
            "shortNotice": row["starts"] - row["created"] < 48 * 3600,
            "saturday": any(sc.moscow(t).weekday() == 5 for t in (row["starts"], row["ends"])),
            "history": [
                {
                    "at": iso(r["at"]),
                    "version": r["version"],
                    "actor": name(c, r["actor"]),
                    "event": r["event"],
                    "detail": json.loads(r["detail"]),
                }
                for r in c.all(
                    "SELECT * FROM booking_events WHERE booking_id=? ORDER BY version DESC", n
                )
            ],
        }
    return result
