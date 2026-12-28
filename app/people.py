"""Access to work projections and independent, auditable grants and restrictions."""

import json

from . import handoff
from .access import allow, restrictions, rights, starts, summary
from .common import (
    LEVELS,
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


def item(c, u, senior):
    data = summary(c, u)
    if not u["verified"]:
        # Never put questionnaire fields in an ordinary administrator's projection.
        if not senior:
            return {"id": u["id"], "verified": False, "profile": None, "version": u["version"]}
        data["pending"] = True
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


def people(c):
    allow(c, "admin")
    senior = rights(c)["senior"]
    result = []
    for r in c.all(
        """SELECT u.*,g.staff,g.head,g.media_tech FROM users u JOIN grants g ON u.id=g.user_id
         WHERE (u.verified IS NOT NULL AND u.archived IS NULL)
            OR (? AND (u.verified IS NOT NULL OR EXISTS (SELECT 1 FROM applications a WHERE a.user_id=u.id)))
         ORDER BY u.verified DESC,u.id""",
        senior,
    ):
        user = c.me if c.preview_user and r["id"] == c.uid else r
        result.append(item(c, user, senior))
    return {"items": result}


def detail(c, uid):
    allow(c, "admin", conceal=True)
    u = c.user(uid)
    senior = rights(c)["senior"]
    if not u or (u["archived"] and not senior):
        hidden()
    data = item(c, u, senior)
    if not senior:
        return data
    actor = c.user(u["actor"]) if u["actor"] else None
    issue = c.one("SELECT * FROM discrepancies WHERE user_id=?", uid)
    data.update(
        {
            "impact": handoff.preview(c, uid),
            "restrictions": restrictions(c, uid),
            "history": c.history(uid),
            "grantAt": iso(u["since"]),
            "grantBy": names(json.loads(actor["profile"])) if actor else "Тестовый состав",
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


def grants(c, u, staff, head, tech, reason):
    if staff not in STAFF or type(head) is not bool or type(tech) is not bool:
        bad()
    if tech and staff == "none":
        field_errors({"mediaTech": "Права Media Tech доступны только администратору."})
    prev = {"staff": u["staff"], "head": bool(u["head"]), "mediaTech": bool(u["media_tech"])}
    new = {"staff": staff, "head": head, "mediaTech": tech}
    if prev == new:
        conflict("Права не изменились.")
    if staff != "senior":
        protect_last(c, u)
    c.sql(
        """UPDATE grants SET staff=?,head=?,media_tech=?,actor=?,since=?,reason=? WHERE user_id=?""",
        staff,
        head,
        tech,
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
    if action == "channel_check":
        only(b, "action", "version", "check")
        return handoff.confirm(c, uid, b.get("check"))
    if action == "sync":
        only(b, "action", "version")
        return sync(c, uid)
    if not reason or units(b["reason"]) > 1000:
        field_errors({"reason": "Укажи основание действия (до 1000 символов)"})
    if not u["verified"] and action not in ("restrict", "lift"):
        deny()
    if u["archived"] and action != "restore":
        deny()
    message = "Права изменились. Проверь доступ в профиле."
    if action == "rights":
        only(b, "action", "version", "staff", "head", "mediaTech", "reason", "plan")
        handoff.apply(
            c,
            u,
            b,
            full=b.get("staff") == "none" and u["staff"] != "none",
            partial=b.get("staff") == "admin" and u["staff"] == "senior",
        )
        grants(c, u, b.get("staff"), b.get("head"), b.get("mediaTech"), reason)
    elif action == "level":
        only(b, "action", "version", "level", "reason")
        if u["source"] != "manual":
            deny()
        level = b.get("level")
        if level not in LEVELS or level not in c.cfg["levels"]:
            field_errors({"level": "Выбери действующий уровень"})
        p = json.loads(u["profile"])
        if p["level"] == level:
            conflict("Уровень не изменился.")
        c.sql(
            "UPDATE users SET profile=?,profile_version=profile_version+1 WHERE id=?",
            packed({**p, "level": level}),
            uid,
        )
        carry_profile_draft(c, u)
        c.audit(uid, "Изменён уровень", {"before": p["level"], "after": level, "reason": reason})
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
        if u["staff"] != "none" or u["head"] or u["media_tech"]:
            grants(c, u, "none", False, False, reason)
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
