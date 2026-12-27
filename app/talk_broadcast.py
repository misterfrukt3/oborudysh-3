"""08.13. Preview a frozen audience, then record simulated deliveries. Never invoke a bot."""

import json
from datetime import datetime

from . import access
from .booking_core import booking_label
from .common import bad, conflict, hidden, iso, only, packed, require_version
from .talk_core import FINAL, identifier, message_input, number, person
from .talk_delivery import MSK, fault

USER_KEYS = ("org", "unit", "level", "staff")
BOOKING_KEYS = ("kind", "status", "dates", "model", "eventOrg", "booking")
STATUSES = (
    "pending",
    "approved",
    "correction",
    "cancelled",
    "declined",
    "expired",
    "issued",
    "returned",
    "problem",
    "closed",
)


def booking_refs(c, ids):
    if not ids:
        return []
    rows = c.all(
        """SELECT id,kind,ref_no FROM bookings
                    WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id""",
        packed(ids),
    )
    return [reference(r) for r in rows]


def reference(r):
    return {"id": r["id"], "displayNo": r["ref_no"], "kind": r["kind"], "label": booking_label(r)}


def references(c, *, display_no=None, selected=None):
    """Look up one visible number or a batch of already chosen internal IDs."""
    access.allow(c, "senior")
    if selected is not None:
        ids = selected.split("-")
        if len(ids) > 500:
            bad("Выбери не больше 500 заявок.")
        return {"items": booking_refs(c, [number(v) for v in ids])}
    rows = c.all(
        """SELECT id,kind,ref_no FROM bookings WHERE ref_no=?
                    ORDER BY kind='equipment' DESC,kind""",
        display_no,
    )
    return {"items": [reference(r) for r in rows]}


def options(c):
    return {
        "org": c.cfg["organizations"],
        "unit": c.cfg["departments"],
        "level": c.cfg["levels"],
        "staff": ["none", "admin", "senior"],
        "kind": ["equipment", "626", "628"],
        "status": list(STATUSES),
        "eventOrg": [r[0] for r in c.all("SELECT DISTINCT org FROM bookings ORDER BY org")],
        "model": [
            {"id": x[0], "name": x[1]} for x in c.all("SELECT id,name FROM models ORDER BY name,id")
        ],
    }


def criteria(c, mode, b):
    if mode not in ("all", "groups"):
        bad("Выбери аудиторию.")
    only(b, *USER_KEYS, *BOOKING_KEYS, "has")
    if mode == "all" and b:
        bad("Для отправки всем убери условия отбора.")
    opts = options(c)
    out = {}
    for key, vals in b.items():
        if key == "has":
            if vals not in ("any", "active", "none"):
                bad()
            out[key] = vals
            continue
        if not isinstance(vals, list) or not 1 <= len(vals) <= 500:
            bad("Выбери значение для каждого условия.")
        for item in vals:
            if key in ("booking", "model"):
                identifier(item)
                if key == "model" and item not in {x["id"] for x in opts["model"]}:
                    bad("Такой модели нет.")
            elif key == "dates":
                try:
                    if (
                        not isinstance(item, str)
                        or len(item) != 10
                        or datetime.strptime(item, "%Y-%m-%d").strftime("%Y-%m-%d") != item
                    ):
                        bad()
                except ValueError:
                    bad("Проверь дату брони.")
            elif not isinstance(item, str) or item not in opts[key]:
                bad("Условие больше не доступно. Обнови список.")
        out[key] = list(dict.fromkeys(vals))
    if mode == "groups" and not out:
        bad("Добавь хотя бы одно условие группы.")
    if out.get("has") == "none" and any(k in out for k in BOOKING_KEYS):
        bad("Убери условия по броням, чтобы выбрать тех, кто не подавал заявок.")
    return out


def matches_booking(row, f):
    if f.get("has") == "active" and (row["closed_at"] is not None or row["status"] in FINAL):
        return False
    for key, col in (("booking", "id"), ("kind", "kind"), ("status", "status"), ("eventOrg", "org")):
        if key in f and row[col] not in f[key]:
            return False
    if "model" in f:
        items = json.loads(row["items"])
        if not any(items.get(str(k), 0) > 0 for k in f["model"]):
            return False
    if "dates" in f:
        instants = [
            int(datetime.strptime(v, "%Y-%m-%d").replace(tzinfo=MSK).timestamp()) for v in f["dates"]
        ]
        if not any(row["starts"] < d + 86400 and row["ends"] > d for d in instants):
            return False
    return True


def audience(c, f):
    out = []
    for row in c.all(
        "SELECT id FROM users WHERE verified IS NOT NULL AND archived IS NULL ORDER BY id"
    ):
        uid = row["id"]
        u = c.user(uid)
        if not access.rights(c, u)["member"]:
            continue
        data = json.loads(u["profile"])
        if ("staff" in f and u["staff"] not in f["staff"]) or (
            "level" in f and data.get("level") not in f["level"]
        ):
            continue
        if any(k in f and not set(f[k]).intersection(data.get(k) or []) for k in ("org", "unit")):
            continue
        if "has" in f or any(k in f for k in BOOKING_KEYS):
            rows = c.sql("SELECT * FROM bookings WHERE user_id=?", uid)
            match = any(matches_booking(r, f) for r in rows)
            if match == (f.get("has") == "none"):
                continue
        out.append(uid)
    return out


def batch(c, n):
    x = c.one("SELECT * FROM talk_broadcasts WHERE id=? AND actor=?", n, c.uid)
    if not x:
        hidden()
    return x


def view(c, row, *, full=False):
    data = json.loads(row["data"])
    selection = json.loads(row["audience"])
    excluded = json.loads(row["excluded"])
    receipts = {
        x["recipient"]: x for x in c.all("SELECT * FROM talk_recipients WHERE batch=?", row["id"])
    }
    out = {
        "number": row["id"],
        "version": row["version"],
        "at": iso(row["at"]),
        "sent": iso(row["sent"]),
        "count": len(selection) - len(excluded),
        "delivered": sum(1 for x in receipts.values() if x["delivered"]),
        "failed": sum(1 for x in receipts.values() if not x["delivered"]),
        **data,
    }
    if full:
        if "bookingRefs" not in out:
            out["bookingRefs"] = booking_refs(c, out["filters"].get("booking"))
        out["excluded"] = excluded
        out["audience"] = [
            {
                **person(c, uid),
                "delivered": iso(receipts[uid]["delivered"]) if uid in receipts else None,
                "attempts": receipts[uid]["attempts"] if uid in receipts else 0,
            }
            for uid in selection
        ]
    return out


def read(c, n=None):
    access.allow(c, "senior")
    if n:
        return view(c, batch(c, n), full=True)
    return {
        "options": options(c),
        "history": [
            view(c, row)
            for row in c.all(
                """SELECT * FROM talk_broadcasts
                       WHERE actor=? ORDER BY id DESC LIMIT 30""",
                c.uid,
            )
        ],
    }


def preview(c, req):
    access.allow(c, "senior")
    only(req, "text", "photos", "mode", "filters", "excluded")
    text, photos = message_input(req)
    if not text:
        bad("Напиши текст сообщения.")
    filters = criteria(c, req.get("mode"), req.get("filters", {}))
    ids = audience(c, filters)
    excluded = req.get("excluded", [])
    if not isinstance(excluded, list) or any(identifier(x) not in ids for x in excluded):
        bad("Проверь исключённых людей.")
    data = {"text": text, "photos": photos, "mode": req["mode"], "filters": filters}
    if "booking" in filters:
        data["bookingRefs"] = booking_refs(c, filters["booking"])
        if len(data["bookingRefs"]) != len(filters["booking"]):
            bad("Выбранная заявка недоступна. Проверь условия рассылки.")
    n = c.sql(
        """INSERT INTO talk_broadcasts(actor,at,data,audience,excluded) VALUES(?,?,?,?,?)""",
        c.uid,
        c.now,
        packed(data),
        packed(ids),
        packed(sorted(set(excluded))),
    ).lastrowid
    return {"number": n, "version": 1}


def send(c, n, req):
    access.allow(c, "senior")
    row = batch(c, n)
    require_version(req, row["version"])
    only(req, "version", "action", "confirm")
    if req.get("confirm") is not True:
        bad("Сначала проверь сообщение и список адресатов.")
    data = json.loads(row["data"])
    filters = data["filters"]
    # The same frozen message is retried. A stable booking id alone cannot attest
    # that it still refers to the room and number shown in the approved preview.
    if "booking" in filters and data.get("bookingRefs") != booking_refs(c, filters["booking"]):
        conflict("Проверь номера заявок и создай новый предпросмотр рассылки.")
    current = audience(c, filters)
    if req.get("action") == "send" and not row["sent"]:
        if current != json.loads(row["audience"]):
            conflict("Аудитория изменилась. Проверь новый список перед отправкой.")
        selected = set(current) - set(json.loads(row["excluded"]))
        if not selected:
            bad("Список пуст. Никто не получит сообщение.")
        for uid in sorted(selected):
            c.sql("INSERT INTO talk_recipients(batch,recipient) VALUES(?,?)", n, uid)
        c.sql("UPDATE talk_broadcasts SET sent=? WHERE id=?", c.now, n)
    elif req.get("action") != "retry" or not row["sent"]:
        conflict()
    pending = c.all("SELECT * FROM talk_recipients WHERE batch=? AND delivered IS NULL", n)
    if not pending:
        conflict("Нет неотправленных сообщений.")
    for target in pending:
        uid = target["recipient"]
        ok = uid in current and not fault(c, "broadcast", uid)
        c.sql(
            """UPDATE talk_recipients SET attempts=attempts+1,delivered=?
                WHERE batch=? AND recipient=? AND delivered IS NULL""",
            c.now if ok else None,
            n,
            uid,
        )
    c.sql("UPDATE talk_broadcasts SET version=version+1 WHERE id=?", n)
    c.audit(None, "Имитация рассылки", {"number": n, "count": len(pending)})
    return {"number": n, "version": row["version"] + 1}
