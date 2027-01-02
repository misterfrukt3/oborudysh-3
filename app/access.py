"""One source of truth for access, including reads and retries."""

import json
import re

from .common import Problem, deny, hidden, iso, timestamp
from .store import Context


def documents(c: Context, history=False):
    items = c.all("""SELECT d.*,u.first_name FROM documents d LEFT JOIN users u ON d.author=u.id
              ORDER BY CASE d.id WHEN 'equipment' THEN 0 WHEN '626' THEN 1 ELSE 2 END, d.version DESC""")
    seen = set()
    out = []
    for r in items:
        if not history and r["id"] in seen:
            continue
        seen.add(r["id"])
        out.append(
            {
                "id": r["id"],
                "version": r["version"],
                "title": r["title"],
                "summary": r["summary"],
                "body": r["body"],
                "required": bool(r["required"]),
                "at": iso(r["created"]),
                "author": r["first_name"],
            }
        )
    return out


_PENDING_RULE = """SELECT 1 FROM documents d WHERE d.required=1 AND NOT EXISTS
    (SELECT 1 FROM consents a WHERE a.user_id={uid} AND a.document=d.id AND a.version>=d.version)
    LIMIT 1"""


def needs_rules(c: Context, uid):
    return bool(c.one(_PENDING_RULE.format(uid="?"), uid))


def staff_ids(c: Context):
    """Candidates for interactive team views. Delivery still uses persistent grants."""
    ids = {row[0] for row in c.all("SELECT user_id FROM grants WHERE staff!='none'")}
    if c.preview_user is not None:
        if c.me["staff"] == "none":
            ids.discard(c.uid)
        else:
            ids.add(c.uid)
    return sorted(ids)


def staff_profiles(c: Context, ids):
    """Read current rights and names for a page of assignments in the same snapshot."""
    if not ids:
        return {}
    maintenance_now = bool(maintenance(c))
    rows = c.all(
        f"""SELECT u.id,u.verified,u.archived,u.first_name,u.profile,u.username,g.staff,g.head,g.media_tech,
                   EXISTS({_PENDING_RULE.format(uid="u.id")}) AS pending,
                   (SELECT json_group_array(r.scope) FROM restrictions r WHERE r.user_id=u.id
                    AND r.ended IS NULL AND (r.until_at IS NULL OR r.until_at>?)) AS scopes
            FROM users u JOIN grants g ON u.id=g.user_id WHERE u.id IN (SELECT value FROM json_each(?))""",
        c.now,
        json.dumps(sorted(ids)),
    )
    result = {}
    for u in rows:
        if c.preview_user and u["id"] == c.uid:
            u = {
                k: c.me[k] if k in ("staff", "head", "media_tech", "profile") else u[k]
                for k in u.keys()
            }
        active = _rights(c, u, set(json.loads(u["scopes"])), maintenance_now, u["pending"])["admin"]
        result[u["id"]] = (u, active)
    return result


def restrictions(c: Context, uid):
    return [
        {
            "id": r["id"],
            "scope": r["scope"],
            "reason": r["reason"],
            "from": iso(r["created"]),
            "until": iso(r["until_at"]),
            "actor": r["name"],
        }
        for r in c.all(
            """
             SELECT r.*,json_extract(u.profile,'$.last') AS name FROM restrictions r JOIN users u ON r.actor=u.id
             WHERE r.user_id=? AND r.ended IS NULL AND (r.until_at IS NULL OR r.until_at>?) ORDER BY r.id""",
            uid,
            c.now,
        )
    ]


def mode(c: Context, section):
    rule = c.cfg["modes"][section]
    start, end = timestamp(rule["from"]), timestamp(rule["until"])
    if (start is not None and c.now < start) or (end is not None and c.now >= end):
        return {"mode": "open"}
    return rule


def maintenance(c: Context):
    row = c.one("SELECT * FROM maintenance WHERE until_at IS NULL OR until_at>?", c.now)
    return {"reason": row["message"], "until": iso(row["until_at"])} if row else None


def rights(c: Context, user=None):
    u = user if user is not None else c.me
    scopes = {r["scope"] for r in restrictions(c, u["id"])}
    return _rights(c, u, scopes, maintenance(c), needs_rules(c, u["id"]))


def _rights(c, u, scopes, under_maintenance, pending):
    service = mode(c, "service")["mode"]
    active = bool(
        not u["archived"]
        and "account" not in scopes
        and not under_maintenance
        and (service != "admin" or u["staff"] != "none")
    )
    member = bool(active and u["verified"] and not pending)
    staff = member and u["staff"] != "none"
    senior = staff and u["staff"] == "senior"
    special = bool(member and (u["head"] or staff) and not scopes & {"equipment", "all"})
    return {
        "active": active,
        "member": member,
        "admin": staff,
        "senior": senior,
        "special": special,
        "register": bool(active and mode(c, "registration")["mode"] == "open"),
    }


def allow(c: Context, gate: str, *, conceal=False):
    if gate == "session":
        return
    if maintenance(c):
        raise Problem(503, "MAINTENANCE", "Идут технические работы. Зайди позже.")
    if not rights(c)[gate]:
        if conceal:
            hidden()
        deny()


def telegram_photo(c: Context, u):
    """Only Telegram's signed profile field, with an unambiguous userpic path."""
    url = u["photo"] or ""
    match = re.fullmatch(r"https://t\.me/i/userpic/([A-Za-z0-9_./-]{1,512})", url)
    if not c.demo and match and all(part not in ("", ".", "..") for part in match[1].split("/")):
        return url
    return None


def summary(c: Context, u, *, own=False):
    profile = json.loads(u["profile"]) if u["profile"] else None
    photo = telegram_photo(c, u) if own else None
    if u["photo"] in ("/art/avatar-a.svg", "/art/avatar-b.svg"):
        photo = u["photo"]
    data = {
        "id": u["id"],
        "username": u["username"],
        "firstName": u["first_name"],
        "profile": profile,
        "verified": bool(u["verified"]),
        "staff": u["staff"],
        "head": bool(u["head"]),
        "mediaTech": u["staff"] != "none",
        "version": u["version"],
        "profileVersion": u["profile_version"],
        "label": "Глава" if u["head"] else (profile or {}).get("level"),
        "source": u["source"],
        "registeredAt": iso(u["verified"]),
        "archived": bool(u["archived"]),
        "photo": photo,
    }
    if own:
        data.update({"start": u["start_page"], "restrictions": restrictions(c, u["id"])})
    return data


def starts(c):
    perms = rights(c)
    return (
        (
            ["home", "admin", "people", "tasks", "day", "orders", "talk/inbox", "week", "state"]
            + (["queue", "sync", "settings"] if perms["senior"] else [])
        )
        if perms["admin"]
        else ["home"]
    )


def expire(c: Context):
    for r in c.all("SELECT * FROM restrictions WHERE ended IS NULL AND until_at<=?", c.now):
        c.sql("UPDATE restrictions SET ended=? WHERE id=?", r["until_at"], r["id"])
        c.sql("UPDATE users SET version=version+1 WHERE id=?", r["user_id"])
        if r["scope"] == "account":
            from .handoff import reactivated

            reactivated(c, r["user_id"])
        n = c.audit(
            r["user_id"], "Срок ограничения истёк", {"scope": r["scope"], "until": iso(r["until_at"])}
        )
        c.notify(f"expired:{n}", r["user_id"], "Срок ограничения истёк. Проверь доступ в профиле.")
