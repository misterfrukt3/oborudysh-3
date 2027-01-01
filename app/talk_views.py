"""One projection for the list, history search, dashboards and direct links."""

from . import access, talk_media
from .booking_core import booking_label
from .common import hidden, iso, packed
from .talk_core import (
    COMPLAINT,
    assigned,
    booking,
    closed_at,
    config,
    number,
    person,
    route,
    staff,
    topics,
    visible,
)
from .talk_delivery import expiration
from .tasks_orders import reference


def booking_info(c, b):
    if not b:
        return None
    other = c.one(
        "SELECT * FROM bookings WHERE id=? OR linked=? ORDER BY id LIMIT 1", b["linked"], b["id"]
    )
    if other and other["user_id"] != c.uid and not access.rights(c)["admin"]:
        other = None
    return {
        "number": b["id"],
        "displayNo": b["ref_no"],
        "title": b["title"],
        "kind": b["kind"],
        "starts": iso(b["starts"]),
        "ends": iso(b["ends"]),
        "status": b["status"],
        "opener": person(c, b["opener"] or (b["curator"] if b["kind"] == "equipment" else None)),
        "receiver": person(c, b["receiver"] or (b["curator"] if b["kind"] == "equipment" else None)),
        "linked": other["id"] if other else None,
        "linkedLabel": booking_label(other) if other else None,
    }


def access_rows(c):
    # Filter unauthorized tickets before running a text search or deriving any aggregate.
    perms = access.rights(c)
    rows = c.all(
        """SELECT * FROM talk_threads WHERE (owner=? AND (booking_id IS NULL OR ?))
              OR (? AND owner<>? AND (subject IS NULL OR (? AND subject<>?)))""",
        c.uid,
        perms["member"],
        perms["admin"],
        c.uid,
        perms["senior"],
        c.uid,
    )
    ids = [t["booking_id"] for t in rows if t["booking_id"]]
    bookings = (
        {
            b["id"]: b
            for b in c.all(
                """SELECT id,kind,ref_no,title,user_id,issue_at,status,receiver,opener,curator,starts,updated,closed_at
                FROM bookings WHERE id IN (SELECT value FROM json_each(?))""",
                packed(ids),
            )
        }
        if ids
        else {}
    )
    for t in rows:
        yield t, bookings.get(t["booking_id"])


def unread(c, t):
    return c.one(
        """SELECT count(*) AS total,min(m.id) AS first FROM talk_messages m
         WHERE thread=? AND sender<>? AND (private=0 OR ?)
         AND NOT EXISTS (SELECT 1 FROM talk_reads r WHERE r.user_id=? AND r.message=m.id)""",
        t["id"],
        c.uid,
        t["owner"] != c.uid,
        c.uid,
    )


def title_of(t, b):
    return booking_label(b) if b else t["title"]


def counters(c):
    access.allow(c, "session")
    result = {"personal": 0, "unread": 0, "waiting": 0, "staffUnread": 0, "oldest": [], "bookings": {}}
    perms = access.rights(c)
    # The home screen needs no per-archive detail. Starting with active bookings lets
    # SQLite use booking_time and the unique thread index even with a long archive.
    active = c.all(
        """
        WITH current AS (
            SELECT t.*,NULL AS resource,NULL AS ref_no FROM talk_threads t WHERE t.booking_id IS NULL
            UNION ALL
            SELECT t.*,b.kind AS resource,b.ref_no FROM bookings b INDEXED BY booking_time
            CROSS JOIN talk_threads t ON t.booking_id=b.id
            WHERE b.closed_at IS NULL AND b.status NOT IN ('closed','expired','declined','cancelled')
        )
        SELECT t.id,t.owner,t.booking_id,t.resource,t.ref_no,t.title,t.closed,t.waiting,
            (SELECT count(*) FROM talk_messages m
             WHERE m.thread=t.id AND m.sender<>? AND (m.private=0 OR t.owner<>?)
             AND NOT EXISTS (SELECT 1 FROM talk_reads r WHERE r.user_id=? AND r.message=m.id)) AS unread
        FROM current t
        WHERE (t.owner=? AND (t.booking_id IS NULL OR ?))
              OR (? AND t.owner<>? AND (t.subject IS NULL OR (? AND t.subject<>?)))
        """,
        c.uid,
        c.uid,
        c.uid,
        c.uid,
        perms["member"],
        perms["admin"],
        c.uid,
        perms["senior"],
        c.uid,
    )
    for t in active:
        count = t["unread"]
        result["unread"] += count
        if t["booking_id"]:
            result["bookings"][str(t["booking_id"])] = count
        if t["owner"] == c.uid:
            result["personal"] += count
            continue
        result["staffUnread"] += count
        if t["waiting"] is not None and not t["closed"]:
            b = {"kind": t["resource"], "ref_no": t["ref_no"]} if t["booking_id"] else None
            result["waiting"] += 1
            result["oldest"].append(
                {
                    "route": route(t),
                    "title": title_of(t, b),
                    "displayNo": t["ref_no"],
                    "waitingAt": iso(t["waiting"]),
                }
            )
    result["oldest"] = sorted(result["oldest"], key=lambda x: x["waitingAt"])[:5]
    return result


def card(c, t, b, options):
    mine = c.uid == t["owner"]
    last = c.one(
        "SELECT * FROM talk_messages WHERE thread=? AND (private=0 OR ?) ORDER BY id DESC LIMIT 1",
        t["id"],
        not mine,
    )
    status = (
        "closed"
        if closed_at(t, b)
        else (
            "received"
            if t["attention"] == "answered"
            else "processing"
            if t["attention"] == "working"
            else "sent"
        )
        if mine
        else t["attention"]
    )
    uid = assigned(c, t, b)
    out = {
        "number": t["id"],
        "route": route(t),
        "title": title_of(t, b),
        "booking": b["id"] if b else None,
        "displayNo": b["ref_no"] if b else None,
        "event": b["title"] if b else None,
        "status": status,
        "topic": b["kind"] if b else t["topic"],
        "source": t["origin"],
        "mine": mine,
        "anonymous": bool(t["anonymous"]),
        "confidential": bool(t["subject"]),
        "author": None if t["anonymous"] else person(c, t["owner"]),
        "created": iso(t["created"]),
        "closed": iso(closed_at(t, b)),
        "unread": unread(c, t)["total"],
        "handler": person(c, uid),
        "preview": (last["body"][:140] or "Фотография") if last else "",
        "last": iso(last["at"] if last else t["created"]),
    }
    if not mine:
        waiting = t["waiting"] if not out["closed"] else None
        seconds = c.now - waiting if waiting is not None else 0
        out.update(
            {
                "waitingAt": iso(waiting),
                "minutes": seconds // 60,
                "priority": 2
                if seconds >= options["urgentMinutes"] * 60
                else 1
                if seconds >= options["warnMinutes"] * 60
                else 0,
                "lastPrivate": bool(last and last["private"]),
            }
        )
    return out


def listing(c, query=""):
    access.allow(c, "session")
    data = []
    opts = config(c)
    requested = reference(query) if query else None
    for t, b in access_rows(c):
        if requested:
            kind, visible_no = requested
            if kind and (not b or kind != b["kind"]):
                continue
            if visible_no != (b["ref_no"] if b else t["id"]):
                continue
        item = card(c, t, b, opts)
        if query and not requested:
            author = item["author"] or {}
            match = " ".join(
                str(x or "")
                for x in [
                    item["title"],
                    None if b else f"Обращение №{t['id']}",
                    item["event"],
                    author.get("name"),
                    author.get("username"),
                ]
            )
            if query not in match.casefold():
                rows = c.sql(
                    """SELECT body FROM talk_messages WHERE thread=? AND (private=0 OR ?)
                          ORDER BY id DESC""",
                    t["id"],
                    not item["mine"],
                )
                hit = next((x[0] for x in rows if query in x[0].casefold()), None)
                if hit is None:
                    continue
                start = max(0, hit.casefold().find(query) - 32)
                item["match"] = hit[start : start + 150]
        data.append(item)
    data.sort(key=lambda i: i["last"], reverse=True)
    return {"items": data, "topics": topics(c), "team": staff(c) if access.rights(c)["admin"] else []}


def message_view(c, t, m, expires):
    def photos():
        if t["anonymous"]:
            return
        for p in c.all(
            """SELECT p.*,a.state FROM talk_photos p LEFT JOIN talk_media a ON a.photo=p.id
                WHERE p.message=? ORDER BY p.slot""",
            m["id"],
        ):
            removed = p["removed"] or (expires and expires <= c.now)
            status = (
                "expired"
                if removed
                else p["state"]
                if p["state"] in ("review", "lost", "sending")
                else "sent"
                if p["delivered"]
                else "retry"
                if p["attempts"]
                else "sending"
            )
            yield {
                "id": p["id"],
                "status": status,
                "slot": p["slot"],
                "available": not removed
                and status != "lost"
                and (bool(p["delivered"]) or c.uid == m["sender"]),
            }

    reply = None
    if m["reply"]:
        ref = c.one(
            "SELECT * FROM talk_messages WHERE id=? AND thread=? AND (private=0 OR ?)",
            m["reply"],
            t["id"],
            t["owner"] != c.uid,
        )
        if ref:
            reply = {
                "id": ref["public_id"],
                "name": ref["name"],
                "text": ref["body"][:140] or "Фотография",
            }
    out = {
        "id": m["public_id"],
        "text": m["body"],
        "at": iso(m["at"]),
        "name": m["name"],
        "role": m["role"],
        "self": m["sender"] == c.uid,
        "private": bool(m["private"]),
        "reply": reply,
        "source": m["source"],
        "unread": m["sender"] != c.uid and not m["seen"],
        "photos": list(photos()),
    }
    if m["sender"] == c.uid and not m["private"]:
        ds = c.all("SELECT delivered,attempts FROM talk_delivery WHERE message=?", m["id"])
        out["delivery"] = (
            "sent"
            if ds and all(d["delivered"] for d in ds)
            else "retry"
            if any(d["attempts"] for d in ds)
            else "sending"
        )
    return out


def history(c, t, b, page):
    mine = t["owner"] == c.uid
    direction = "before"
    pivot = 10**18
    first = unread(c, t)["first"]
    if page == ["unread"] and first:
        direction = "after"
        pivot = first - 1
    elif page and page != ["unread"]:
        if len(page) != 2 or page[0] not in ("before", "after", "at"):
            hidden()
        anchor = c.one(
            "SELECT id FROM talk_messages WHERE public_id=? AND thread=? AND (private=0 OR ?)",
            number(page[1]),
            t["id"],
            not mine,
        )
        if not anchor:
            hidden()
        direction = page[0]
        # A quoted message may predate the current window. Include that visible
        # anchor as the first row, using the same scope as the other cursors.
        pivot = anchor["id"] - 1 if direction == "at" else anchor["id"]
    op, order = ("<", "DESC") if direction == "before" else (">", "ASC")
    rows = c.all(
        f"""SELECT m.*,r.at AS seen FROM talk_messages m LEFT JOIN talk_reads r
                   ON m.id=r.message AND r.user_id=? WHERE m.thread=? AND (m.private=0 OR ?)
                   AND m.id {op} ? ORDER BY m.id {order} LIMIT 30""",
        c.uid,
        t["id"],
        not mine,
        pivot,
    )
    if direction == "before":
        rows.reverse()

    def more(op, edge):
        return bool(
            rows
            and c.one(
                f"""SELECT 1 FROM talk_messages WHERE thread=? AND
                        (private=0 OR ?) AND id {op} ? LIMIT 1""",
                t["id"],
                not mine,
                rows[edge]["id"],
            )
        )

    expires = expiration(c, t, b)
    return {
        "messages": [message_view(c, t, m, expires) for m in rows],
        "earlier": more("<", 0),
        "later": more(">", -1),
    }


def detail(c, t, b, page):
    if t and not visible(c, t):
        hidden()
    if not b and t and t["booking_id"]:
        b = booking(c, t["booking_id"])
    if t:
        data = card(c, t, b, config(c))
        data.update(history(c, t, b, page))
        data.update({"version": t["version"], "subject": person(c, t["subject"])})
    else:
        if page:
            hidden()
        data = {
            "number": None,
            "version": 0,
            "route": f"chat/{b['id']}",
            "title": title_of(None, b),
            "mine": c.uid == b["user_id"],
            "anonymous": False,
            "messages": [],
            "unread": 0,
            "closed": iso(closed_at(None, b)),
            "booking": b["id"],
            "displayNo": b["ref_no"],
            "status": "none",
            "author": person(c, b["user_id"]),
            "handler": person(c, assigned(c, None, b)),
        }
    data["photosEnabled"] = not data["anonymous"] and talk_media.enabled(c)
    data["about"] = booking_info(c, b)
    if t and t["related"] and access.rights(c)["member"]:
        data["related"] = booking_info(c, booking(c, t["related"]))
    if t and not b and t["closed"] and data["mine"]:
        rating = c.one(
            "SELECT solved,comment FROM talk_reviews WHERE thread=? AND cycle=?", t["id"], t["cycle"]
        )
        data["rating"] = dict(rating) if rating else None
    if not data["mine"]:
        data["team"] = staff(
            c, confidential=bool(t and t["subject"]), exclude=t["subject"] if t else None
        )
        data["templates"] = config(c)["templates"]
        data["topics"] = [x for x in topics(c) if x["key"] != COMPLAINT or (t and t["subject"])]
    return data


def stats(c):
    access.allow(c, "senior")
    result = {"yes": 0, "no": 0, "comments": []}
    for row in c.all(
        """SELECT r.*,t.subject,t.owner FROM talk_reviews r JOIN talk_threads t
                        ON t.id=r.thread WHERE t.owner<>? AND (t.subject IS NULL OR t.subject<>?)
                        ORDER BY r.at DESC""",
        c.uid,
        c.uid,
    ):
        result["yes" if row["solved"] else "no"] += 1
        if row["comment"] and len(result["comments"]) < 30:
            result["comments"].append(row["comment"])
    return result
