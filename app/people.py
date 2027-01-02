"""Access to work projections and independent, auditable grants and restrictions."""

import json

from . import handoff, participant_photo, people_delete, people_impact
from .access import allow, restrictions, rights, starts, summary, telegram_photo
from .booking_core import assigned
from .common import (
    bad,
    conflict,
    deny,
    field_errors,
    hidden,
    iso,
    names,
    note,
    only,
    packed,
    require_version,
    strings,
    timestamp,
    units,
)
from .directory import bind, carry_profile_draft, confirm_manual, review_matches, sync
from .schedule import DAY, midnight

SCOPES = {
    "equipment": "Техника",
    "626": "Студия 626",
    "628": "Студия 628",
    "all": "Все новые брони",
    "account": "Аккаунт",
}
STAFF = ("none", "admin", "senior")


def preferences(c, b):
    allow(c, "admin")
    only(b, "version", "start")
    require_version(b, c.me["version"])
    if b.get("start") not in starts(c):
        deny()
    if c.preview_user is not None:
        # Keep a rehearsal's choice in the temporary role, never in users.
        return {"version": c.me["version"]}
    c.sql("UPDATE users SET start_page=?,version=version+1 WHERE id=?", b["start"], c.uid)
    c.changed()
    return {"version": c.me["version"] + 1}


def item(c, u, senior, *, listing=None):
    data = summary(c, u)
    if not u["verified"]:
        # Never put questionnaire fields in an ordinary administrator's projection.
        if not senior:
            return {"id": u["id"], "verified": False, "profile": None, "version": u["version"]}
        data["pending"] = True
    if listing is not None:
        # A list row includes the same staff metadata, obtained in one batch.
        data["photo"] = None
        data.update(listing)
        return data
    if u["staff"] != "none":
        data.update(handoff.counters(c, u["id"]))
    if senior:
        data.update(
            {
                "restricted": bool(restrictions(c, u["id"])),
                "channelCheck": bool(
                    c.one(
                        "SELECT 1 FROM staff_channel_checks WHERE user_id=? AND done IS NULL", u["id"]
                    )
                ),
                "issue": bool(c.one("SELECT 1 FROM discrepancies WHERE user_id=?", u["id"])),
                "lastSeen": iso(u["last_seen"]),
            }
        )
    return data


def _activity(c, directory):
    """Flags for visible, verified applicants only. No chat, title or case text."""
    today = midnight(c.now)
    for row in c.sql(
        """SELECT user_id,kind,starts,ends,issue_at,opener,receiver,curator
           FROM bookings WHERE closed_at IS NULL"""
    ):
        owner = directory.get(row["user_id"])
        if owner and owner["verified"]:
            owner["hasActive"] = True
        # Match handoff.counters: two visits may belong to one staff member,
        # but their active booking is counted only once.
        counted = set()
        for slot in handoff.SLOTS:
            if slot == "opener" and row["issue_at"]:
                continue
            uid = assigned(row, slot)
            employee = directory.get(uid)
            if not employee or "activeJobs" not in employee:
                continue
            if uid not in counted:
                employee["activeJobs"] += 1
                counted.add(uid)
            stamp = row["starts" if slot == "opener" else "ends"]
            if today <= stamp < today + DAY:
                employee["visitsToday"] += 1

    # tasks_state.unit_status keeps a submitted unit on the holder but does
    # not treat time spent waiting for staff inspection as a late return.
    for uid, overdue in c.sql(
        """SELECT b.user_id, max(b.status!='returned' AND b.ends<=?)
           FROM holdings h JOIN units u ON u.id=h.unit_id JOIN bookings b ON b.id=h.booking_id
           WHERE h.received IS NULL AND u.removed IS NULL GROUP BY b.user_id""",
        c.now,
    ):
        owner = directory.get(uid)
        if owner and owner["verified"]:
            owner.update(hasEquipment=True, overdue=bool(overdue))

    # Same predicate as tasks_orders.PROBLEM, including cases still open
    # after a return. A profile discrepancy is a separate, senior-only flag.
    for (uid,) in c.sql(
        """SELECT user_id FROM bookings WHERE status='problem'
           UNION SELECT b.user_id FROM work_cases w JOIN bookings b ON b.id=w.booking_id
                 WHERE w.resolved IS NULL"""
    ):
        owner = directory.get(uid)
        if owner and owner["verified"]:
            owner["hasIssues"] = True


def people(c):
    allow(c, "admin")
    senior = rights(c)["senior"]
    directory = {}
    for r in c.sql(
        """SELECT u.*,g.staff,g.head,g.media_tech,
             CASE WHEN ?1 THEN EXISTS(SELECT 1 FROM restrictions x WHERE x.user_id=u.id AND x.ended IS NULL
                 AND (x.until_at IS NULL OR x.until_at>?2)) END AS restricted,
             CASE WHEN ?1 THEN EXISTS(SELECT 1 FROM staff_channel_checks s
                 WHERE s.user_id=u.id AND s.done IS NULL) END AS channel_check,
             CASE WHEN ?1 THEN EXISTS(SELECT 1 FROM discrepancies d WHERE d.user_id=u.id) END AS issue
         FROM users u JOIN grants g ON u.id=g.user_id
         WHERE (u.verified IS NOT NULL AND u.archived IS NULL)
            OR (?1 AND (u.verified IS NOT NULL OR u.id IN (SELECT user_id FROM applications)))
         ORDER BY u.verified DESC,u.id""",
        senior,
        c.now,
    ):
        user = c.me if c.preview_user and r["id"] == c.uid else r
        listing = {"hasEquipment": False, "overdue": False, "hasActive": False, "hasIssues": False}
        if user["staff"] != "none":
            listing.update(visitsToday=0, activeJobs=0)
        if senior:
            listing.update(
                restricted=bool(r["restricted"]),
                channelCheck=bool(r["channel_check"]),
                issue=bool(r["issue"]),
                lastSeen=iso(user["last_seen"]),
            )
        directory[user["id"]] = item(c, user, senior, listing=listing)
    _activity(c, directory)
    return {"items": list(directory.values())}


def _readable(c, uid):
    allow(c, "admin", conceal=True)
    u = c.user(uid)
    senior = rights(c)["senior"]
    if not u or (u["archived"] and not senior):
        hidden()
    return u, senior


def _portrait(c, u):
    if u["verified"] and c.preview_user is None:
        return telegram_photo(c, u)
    return None


def photo(c, uid, version):
    u, _ = _readable(c, uid)
    url = _portrait(c, u)
    if not url or version != u["version"]:
        hidden()
    return participant_photo.Remote(url)


def detail(c, uid):
    u, senior = _readable(c, uid)
    data = item(c, u, senior)
    if u["verified"]:
        data["hasTelegramPhoto"] = bool(_portrait(c, u))
    if not senior:
        return data
    actor = c.user(u["actor"]) if u["actor"] else None
    issue = c.one("SELECT * FROM discrepancies WHERE user_id=?", uid)
    data.update(
        {
            "impact": handoff.preview(c, uid),
            "canDelete": people_delete.eligible(c, u),
            "restrictions": restrictions(c, uid),
            "history": c.history(uid),
            "grantAt": iso(u["since"]),
            "grantBy": names(json.loads(actor["profile"]))
            if actor
            else ("Первичное назначение" if c.links else "Тестовый состав"),
            "grantReason": u["reason"],
            "issueText": issue["reason"] if issue else None,
            "lastSync": iso(
                c.one(
                    """SELECT max(at) FROM (
                SELECT last_success AS at FROM sync_state UNION ALL
                SELECT at FROM sync_runs WHERE scope=? AND json_extract(result,'$.error') IS NULL
            )""",
                    uid,
                )[0]
            ),
            "sync": review_matches(c, u, json.loads(u["profile"])) if u["verified"] else None,
            "terms": c.cfg["terms"],
            "reasons": c.cfg["restrictionReasons"],
            "applications": [
                dict(a)
                for a in c.all(
                    "SELECT number,kind,status FROM applications WHERE user_id=? ORDER BY id DESC", uid
                )
            ],
        }
    )
    return data


def protect_last(c, u):
    others = c.all(
        """SELECT u.id FROM users u JOIN grants g ON g.user_id=u.id
                    WHERE g.staff='senior' AND u.archived IS NULL AND u.id!=?""",
        u["id"],
    )
    if u["staff"] == "senior" and not any(
        not any(r["scope"] == "account" for r in restrictions(c, r["id"])) for r in others
    ):
        conflict("Должен остаться хотя бы один действующий старший.")


def grants(c, u, staff, head, reason):
    if staff not in STAFF or type(head) is not bool:
        bad()
    prev = {"staff": u["staff"], "head": bool(u["head"]), "mediaTech": u["staff"] != "none"}
    new = {"staff": staff, "head": head, "mediaTech": staff != "none"}
    if prev == new:
        conflict("Права не изменились.")
    if staff != "senior":
        protect_last(c, u)
    c.sql(
        """UPDATE grants SET staff=?,head=?,actor=?,since=?,reason=? WHERE user_id=?""",
        staff,
        head,
        c.uid,
        c.now,
        reason,
        u["id"],
    )
    if staff == "none" or (staff != "senior" and u["start_page"] not in ("admin", "people", "home")):
        c.sql("UPDATE users SET start_page='home' WHERE id=?", u["id"])
    if u["staff"] != staff and staff != "senior":
        c.sql(
            "UPDATE outbox SET discarded=? WHERE recipient=? AND staff_only=1 AND delivered IS NULL",
            c.now,
            u["id"],
        )
    c.audit(u["id"], "Права изменены", {"before": prev, "after": new, "reason": reason})


def restrict(c, u, b, reason):
    only(b, "action", "version", "scopes", "until", "reason", "replace", "cancel", "plan")
    scopes = b.get("scopes")
    if not strings(scopes) or not scopes or set(scopes) - set(SCOPES):
        field_errors({"scopes": "Выбери область ограничения"})
    if len(scopes) > 1 and set(scopes) & {"account", "all"}:
        bad("Выбери направления или один общий запрет.")
    until = timestamp(b.get("until"))
    if until is not None and until <= c.now:
        field_errors({"until": "Укажи будущую дату и время по Москве"})
    if "account" in scopes:
        protect_last(c, u)
    handoff.apply(c, u, b, full="account" in scopes and u["staff"] != "none", allow_cancel=True)
    if b.get("replace") is not None:
        lift(c, u, b["replace"], reason)
    for scope in dict.fromkeys(scopes):
        if c.one(
            "SELECT id FROM restrictions WHERE user_id=? AND scope=? AND ended IS NULL", u["id"], scope
        ):
            conflict("Это ограничение уже действует. Используй «Изменить».")
        c.sql(
            "INSERT INTO restrictions(user_id,scope,reason,actor,created,until_at) VALUES(?,?,?,?,?,?)",
            u["id"],
            scope,
            reason,
            c.uid,
            c.now,
            until,
        )
        c.audit(u["id"], "Доступ ограничен", {"scope": scope, "until": iso(until), "reason": reason})


def lift(c, u, rid, reason):
    if type(rid) is not int:
        bad()
    r = c.one("SELECT * FROM restrictions WHERE id=? AND user_id=? AND ended IS NULL", rid, u["id"])
    if not r:
        hidden()
    c.sql("UPDATE restrictions SET ended=?,ended_by=? WHERE id=?", c.now, c.uid, rid)
    c.audit(u["id"], "Ограничение снято", {"scope": r["scope"], "reason": reason})


def manage(c, uid, b):
    allow(c, "senior")
    u = c.user(uid)
    if not u:
        hidden()
    require_version(b, u["version"])
    reason = note(b.get("reason"))
    action = b.get("action")
    if action == "level_preview":
        only(b, "action", "version", "level", "reason")
        return {"preview": people_impact.preview(c, u, b.get("level"))}
    if action == "channel_check":
        only(b, "action", "version", "check")
        return handoff.confirm(c, uid, b.get("check"))
    if action == "sync":
        only(b, "action", "version")
        if c.links:
            from .bot_exchange import request

            return request(c, "membersync", scope=uid)
        return sync(c, uid)
    if not reason or units(b["reason"]) > 1000:
        field_errors({"reason": "Укажи основание действия (до 1000 символов)"})
    if action == "delete":
        return people_delete.remove(c, u, b, reason)
    if not u["verified"] and action not in ("restrict", "lift"):
        deny()
    if u["archived"] and action != "restore":
        deny()
    message = "Права изменились. Проверь доступ в профиле."
    if action == "rights":
        # pilot.12 sent false even when the optional switch was hidden.
        # It is no longer a writable permission. Never accept a separate grant.
        if b.get("mediaTech") is False:
            b = {k: v for k, v in b.items() if k != "mediaTech"}
        only(b, "action", "version", "staff", "head", "reason", "plan")
        handoff.apply(
            c,
            u,
            b,
            full=b.get("staff") == "none" and u["staff"] != "none",
            partial=b.get("staff") == "admin" and u["staff"] == "senior",
        )
        grants(c, u, b.get("staff"), b.get("head"), reason)
    elif action == "level":
        only(b, "action", "version", "level", "reason", "token")
        level = b.get("level")
        preview = people_impact.preview(c, u, level)
        if b.get("token") != preview["token"]:
            conflict("Проверь последствия изменения уровня ещё раз. Данные могли измениться.")
        p = json.loads(u["profile"])
        c.sql(
            "UPDATE users SET profile=?,profile_version=profile_version+1 WHERE id=?",
            packed({**p, "level": level}),
            uid,
        )
        carry_profile_draft(c, u)
        c.audit(
            uid,
            "Изменён уровень",
            {"before": p["level"], "after": level, "reason": reason, "source": "manual"},
        )
        message = "Уровень доступа изменён. Открой профиль."
    elif action == "restrict":
        restrict(c, u, b, reason)
        from .schedule import moscow

        expiry = timestamp(b.get("until"))
        term = moscow(expiry).strftime("до %d.%m.%Y %H:%M мск") if expiry is not None else "без срока"
        labels = ", ".join(SCOPES[k] for k in b["scopes"])
        contacts = c.cfg["contacts"] or [c.cfg["fallback"]]
        message = (
            f"Доступ ограничен · {labels} · {term}. {reason} Можно вернуть технику, сдать начатую студию и обратиться за помощью. Связь — "
            + ", ".join("@" + x["username"] for x in contacts)
        )
    elif action == "lift":
        only(b, "action", "version", "restriction", "reason")
        lift(c, u, b.get("restriction"), reason)
        message = "Ограничение снято. Открой профиль."
    elif action == "archive":
        only(b, "action", "version", "reason", "plan", "cancel")
        handoff.apply(c, u, b, full=u["staff"] != "none", allow_cancel=True)
        if u["staff"] != "none" or u["head"]:
            grants(c, u, "none", False, reason)
        c.sql("UPDATE users SET archived=? WHERE id=?", c.now, uid)
        c.audit(uid, "Профиль в архиве", {"reason": reason})
        message = "Профиль перенесён в архив. " + reason
    elif action == "restore" and u["archived"]:
        only(b, "action", "version", "reason")
        c.sql("UPDATE users SET archived=NULL WHERE id=?", uid)
        c.audit(uid, "Профиль восстановлен", {"reason": reason})
        message = "Профиль восстановлен."
    elif action in ("bind", "manual"):
        only(b, "action", "version", "reason", "token")
        if action == "bind":
            bind(c, u, b.get("token"))
        else:
            confirm_manual(c, u, b.get("token"))
        c.audit(uid, "Источник данных изменён", {"reason": reason, "source": action})
        message = "Подтверждён источник данных профиля."
    else:
        bad()
    if action not in ("bind", "manual"):
        c.sql("UPDATE users SET version=version+1 WHERE id=?", uid)
    handoff.refresh(c, uid)
    version = u["version"] + 1
    c.notify(f"account:{uid}:{version}", uid, message)
    return {"version": version}
