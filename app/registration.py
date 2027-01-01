"""Registration state is derived server-side. Submitted records take precedence over all onboarding links."""

import json

from .access import allow, documents, maintenance, mode, needs_rules, rights, starts, summary
from .affiliations import current_units
from .common import (
    AFFILIATIONS,
    FORM,
    PERSON,
    Problem,
    affiliation_errors,
    bad,
    conflict,
    deny,
    differences,
    digest,
    field_errors,
    fixture,
    hidden,
    iso,
    level_name,
    names,
    note,
    only,
    packed,
    participant_level,
    require_version,
    same,
    strings,
    units,
    validate,
    validate_draft,
)
from .directory import (
    SheetUnavailable,
    accept_initial_match,
    candidates,
    initial_name_match,
    lookup,
    read_sheet,
    review_matches,
    row_token,
    save_profile,
    source_checked_at,
)
from .store import Context

WAIT = 12 * 3600
ISSUES = "Ты пока не исправил данные, которые отметил старший"
SCENARIOS = ("wrong", "other", "manual")


def latest(c, uid):
    return c.one("SELECT * FROM applications WHERE user_id=? ORDER BY id DESC LIMIT 1", uid)


def stage(c):
    u = c.me
    if maintenance(c):
        return "maintenance", None, None
    perm = rights(c)
    if not perm["active"]:
        return "locked", None, None
    if u["verified"]:
        return ("member" if perm["member"] else "rules"), None, None
    if latest(c, u["id"]):
        return "waiting", None, None
    if not perm["register"]:
        return "paused", None, None
    if u["step"] in ("intro", "rules"):
        return u["step"], None, None
    if needs_rules(c, u["id"]):
        return "rules", None, None
    if not u["username"]:
        return "username", None, None
    if u["step"] in ("other", "manual"):
        if u["step"] == "other":
            return "other", None, None
        _, reason = lookup(c)
        return "manual", None, reason
    row, reason = lookup(c)
    if row:
        return ("wrong" if u["step"] == "wrong" else "match"), row, reason
    return "manual", None, reason


def form_config(c, *, matched=None, application=None):
    # A club outside the public picker may only come from the author's verified
    # profile, or the exact ID match they are correcting. Never trust a draft.
    if c.me["profile"]:
        orgs = json.loads(c.me["profile"]).get("org", [])
    elif matched is not None:
        orgs = matched["data"]["org"]
    elif application and application["scenario"] == "wrong":
        # A submitted dispute hides the directory row. Keep only the author's
        # submitted clubs. A temporary outage must not prevent manual review.
        extra = [x for x in application["data"]["org"] if x not in c.cfg["organizations"]]
        if not extra:
            return c.cfg
        try:
            rows, _ = read_sheet(c)
        except SheetUnavailable:
            orgs = extra
        else:
            # lookup() rejects a whole row if one organization is closed.
            # On correction validate each remaining choice separately instead.
            options = candidates(rows, c.me)
            if len(options) != 1 or options[0]["disabled"]:
                return c.cfg
            orgs = [x for x in extra if x in options[0]["data"]["org"]]
    else:
        return c.cfg
    return {**c.cfg, "organizations": list(dict.fromkeys([*c.cfg["organizations"], *orgs]))}


def public_config(c, config):
    cfg = {
        k: config[k]
        for k in (
            "contacts",
            "fallback",
            "departments",
            "faculties",
            "squads",
            "levels",
            "organizations",
            "disabledOrgs",
            "help",
            "requireNote",
        )
    }
    if c.links:
        # A first installation has no operator contacts yet. The senior settings
        # retain editable samples, but a member must not be sent to a sample account.
        original = fixture("settings")
        samples = {p["username"].casefold() for p in [original["fallback"], *original["contacts"]]}
        cfg["contacts"] = [p for p in cfg["contacts"] if p["username"].casefold() not in samples]
        if cfg["fallback"]["username"].casefold() in samples:
            cfg["fallback"] = {"name": "Помощь", "username": ""}
    return {
        **cfg,
        "service": mode(c, "service"),
        "registration": mode(c, "registration"),
        "maintenance": maintenance(c),
    }


def bootstrap(c: Context):
    s, row, reason = stage(c)
    current = latest(c, c.uid)
    permitted = rights(c)
    visible = current is not None and s in ("waiting", "member")
    application = card(c, current) if visible else None
    config = form_config(c, matched=row if s == "wrong" else None, application=application)
    me = summary(c, c.me, own=True)
    me["start"] = me["start"] if me["start"] in starts(c) else "home"
    return {
        "me": me,
        "rights": permitted,
        "stage": s,
        "now": iso(c.now),
        "revision": c.revision(),
        "rules": documents(c),
        "config": public_config(c, config),
        "matchReason": reason,
        "match": {"data": row["data"], "token": row_token(row), "head": bool(row.get("head"))}
        if row
        else None,
        "application": application,
        "starts": starts(c),
        "needsConsent": needs_rules(c, c.uid),
        "demo": c.demo,
        **(
            {"training": {"generation": c.training["generation"], "offset": c.training["offset_sec"]}}
            if c.training and not c.one("SELECT 1 FROM test_owner")
            else {}
        ),
        "inbox": [
            {"id": r["id"], "at": iso(r["delivered"]), "message": r["message"], "route": r["route"]}
            for r in c.all(
                """SELECT * FROM outbox WHERE delivered IS NOT NULL AND recipient=?
                              AND (staff_only=0 OR (staff_only=2 AND ?=1) OR ?=1) ORDER BY id DESC LIMIT 12""",
                c.uid,
                permitted["admin"],
                permitted["senior"],
            )
        ]
        if s not in ("maintenance", "locked")
        else [],
    }


def advance(c, step):
    c.sql("UPDATE users SET step=?,version=version+1 WHERE id=?", step, c.uid)
    c.changed()
    return {"version": c.me["version"] + 1}


def act(c, b):
    allow(c, "active")
    require_version(b, c.me["version"])
    s, row, _ = stage(c)
    action = b.get("action")
    if s == "waiting":
        conflict("Анкета уже отправлена. Открой её текущий статус.")
    if s == "paused":
        deny()
    if action == "accept" and s == "rules":
        only(b, "action", "version", "versions")
        expected = {d["id"]: d["version"] for d in documents(c)}
        if packed(expected) != packed(b.get("versions")):
            conflict("Правила изменились. Прочитай свежую версию.")
        for key, v in expected.items():
            c.sql("INSERT OR IGNORE INTO consents VALUES(?,?,?,?)", c.uid, key, v, c.now)
        return advance(c, "member" if c.me["verified"] else "check")
    if c.me["verified"]:
        conflict("Профиль уже подтверждён.")
    allow(c, "register")
    if action == "start" and s == "intro":
        only(b, "action", "version")
        return advance(c, "rules")
    if action == "back":
        only(b, "action", "version")
        prev = {
            "wrong": "check",
            "other": "check",
            "manual": "rules",
            "match": "rules",
            "rules": "intro",
            "username": "rules",
        }
        if s in prev:
            return advance(c, prev[s])
    if action == "branch" and s == "match" and b.get("scenario") in ("wrong", "other"):
        only(b, "action", "version", "scenario")
        return advance(c, b["scenario"])
    if action == "confirm" and s == "match":
        only(b, "action", "version", "matchToken")
        if not row or b.get("matchToken") != row_token(row):
            conflict("Запись изменилась. Сверь профиль ещё раз.")
        save_profile(c, c.me, row["data"], row=row)
        c.audit(c.uid, "Профиль подтверждён по Telegram ID", {"level": row["data"]["level"]})
        c.sql("DELETE FROM registration_drafts WHERE user_id=?", c.uid)
        return {"version": c.me["version"] + 1}
    if action == "submit" and s in SCENARIOS and b.get("scenario") == s:
        only(b, "action", "version", "scenario", "data", "draftVersion")
        check_draft(b, own_draft(c, s, 0))
        if not c.me["username"]:
            deny()
        data = validate(b.get("data"), form_config(c, matched=row if s == "wrong" else None))
        if s == "manual" and (match := initial_name_match(c, data)):
            # Use only the verified source for the new profile. Form values cannot grant access.
            accept_initial_match(c, match)
            c.audit(c.uid, "Профиль подтверждён по нику и ФИО", {"level": match["data"]["level"]})
            c.sql("DELETE FROM registration_drafts WHERE user_id=?", c.uid)
            return {"version": c.me["version"] + 1, "status": "approved"}
        return submit(c, "registration", s, data)
    conflict("Переход недоступен. Проверь текущий шаг.")


def own_draft(c, scenario, base):
    # A decision is not a new submission. For a profile edited elsewhere,
    # keep the original version until the author compares the new information.
    return c.one(
        """SELECT * FROM registration_drafts WHERE user_id=? AND scenario=?
           AND (base_version=? OR (?='profile' AND base_version<?))
           ORDER BY base_version DESC LIMIT 1""",
        c.uid,
        scenario,
        base,
        scenario,
        base,
    )


def check_draft(body, saved):
    # Older clients omit the optional precondition. A form that sends it
    # must not silently submit and delete a newer draft from another window.
    if "draftVersion" in body and (
        type(body["draftVersion"]) is not int
        or body["draftVersion"] != (saved["version"] if saved else 0)
    ):
        raise Problem(
            409, "DRAFT_CHANGED", "Черновик изменился в другом окне. Проверь сохранённые данные."
        )


def draft(c: Context, scenario, body=None):
    allow(c, "active")
    s, *_ = stage(c)
    current = latest(c, c.uid)
    change = False
    if scenario in SCENARIOS and s == scenario:
        base = 0
    elif (
        scenario == "profile"
        and s == "member"
        and (not current or current["status"] in ("approved", "rejected"))
    ):
        base = c.me["profile_version"]
        change = True
    elif (
        current
        and scenario == f"application-{current['number']}"
        and current["status"] != "approved"
        and s in ("waiting", "member")
    ):
        base = current["version"]
        change = current["kind"] == "change"
    else:
        hidden()
    d = own_draft(c, scenario, base)
    original_base = d["base_version"] if d else base
    v = d["version"] if d else 0
    if body is None:
        return {
            "data": current_units(json.loads(d["data"])) if d else None,
            "baseVersion": base,
            **({"previousBase": original_base} if original_base != base else {}),
            "version": v,
        }
    only(body, "baseVersion", "version", "data")
    require_version(body, v)
    if type(body.get("baseVersion")) is not int or body["baseVersion"] != base:
        conflict()
    data = validate_draft(current_units(body.get("data"), submitted=True), change, cfg=c.cfg)
    c.sql(
        "INSERT OR REPLACE INTO registration_drafts VALUES(?,?,?,?,?,?)",
        c.uid,
        scenario,
        original_base,
        packed(data),
        v + 1,
        c.now,
    )
    return {"version": v + 1}


def profile_change(c, b):
    allow(c, "member")
    only(b, "version", "data", "comparedVersion", "draftVersion")
    base = c.me["profile_version"]
    require_version(b, base)
    prior = own_draft(c, "profile", base)
    check_draft(b, prior)
    if (
        prior
        and prior["base_version"] != base
        and (type(b.get("comparedVersion")) is not int or b["comparedVersion"] != base)
    ):
        conflict("Профиль обновился. Сравни изменения с текущими данными и подтверди отправку.")
    latest_app = latest(c, c.uid)
    if latest_app and latest_app["status"] in ("pending", "correction"):
        conflict("Запрос уже отправлен. Открой его в профиле.")
    data = validate(b.get("data"), form_config(c), change=True)
    if not differences(current_units(json.loads(c.me["profile"])), data, PERSON):
        field_errors({"form": "Данные не изменились."})
    return submit(c, "change", "profile", data)


def submit(c, kind, scenario, data, *, existing=None, explanation=""):
    due = c.now + WAIT
    baseline = c.me["profile"] if kind == "change" else None
    if existing is None:
        from .people_delete import next_number

        number = next_number(c.db)
        v = 1
        aid = c.sql(
            """INSERT INTO applications(number,user_id,kind,scenario,status,version,submitted,due,
          base_version,baseline,username) VALUES(?,?,?,?,'pending',1,?,?,?,?,?)""",
            number,
            c.uid,
            kind,
            scenario,
            c.now,
            due,
            c.me["profile_version"],
            baseline,
            c.me["username"],
        ).lastrowid
    else:
        aid, number, v = existing["id"], existing["number"], existing["version"] + 1
        c.sql(
            """UPDATE applications SET status='pending',version=?,submitted=?,due=?,last_reminder=NULL,
                 base_version=?,baseline=?,username=? WHERE id=?""",
            v,
            c.now,
            due,
            c.me["profile_version"],
            baseline,
            c.me["username"],
            aid,
        )
    c.sql(
        "INSERT INTO application_versions VALUES (?,?,?,?,?,?,?)",
        aid,
        v,
        packed(data),
        explanation,
        c.now,
        due,
        baseline,
    )
    if kind == "registration":
        c.sql("UPDATE users SET step='waiting',version=version+1 WHERE id=?", c.uid)
    c.sql(
        """DELETE FROM registration_drafts WHERE user_id=? AND
           (scenario IN (?,?) OR (?!='change' AND scenario IN ('wrong','other','manual')))""",
        c.uid,
        scenario,
        f"application-{number}",
        kind,
    )
    c.audit(
        c.uid,
        "Анкета отправлена" if kind == "registration" else "Изменение профиля отправлено",
        {"number": number, "version": v},
    )
    c.seniors(f"submit:{number}:{v}", f"На проверке анкета №{number}.", "review/" + str(number))
    return {"number": number, "version": v, "status": "pending"}


def get_application(c, number):
    a = c.one("SELECT * FROM applications WHERE number=?", number)
    if not a or (a["user_id"] != c.uid and not rights(c)["senior"]):
        hidden()
    allow(c, "active", conceal=True)
    return a


def comparison(c, u, data):
    """The reviewer decides against the exact and weak matches seen with this submission."""
    matches = review_matches(c, u, data)
    matches["checkedAt"] = source_checked_at(c)
    source = matches.pop("manualToken")
    shown = sorted((item["token"], item["relation"]) for item in matches["items"])
    matches["reviewToken"] = digest(packed([source, data, shown, matches.get("error")]))
    return matches


def card(c, a, *, staff=False):
    u = c.user(a["user_id"])
    if staff:
        allow(c, "senior", conceal=True)
    elif u["id"] != c.uid:
        hidden()
    history = []
    for r in c.all(
        """SELECT v.*,r.action,r.reason,r.fields,r.level,r.actor,r.at, u.profile AS reviewer
          FROM application_versions v LEFT JOIN reviews r USING(application_id,version)
          LEFT JOIN users u ON r.actor=u.id WHERE v.application_id=? ORDER BY v.version""",
        a["id"],
    ):
        data = json.loads(r["data"])
        review = None
        if r["action"]:
            review = {
                "action": r["action"],
                "at": iso(r["at"]),
                "fields": json.loads(r["fields"]),
                "level": r["level"],
            }
            if staff or r["action"] != "approve":
                review["reason"] = r["reason"]
            if staff:
                review["actor"] = names(json.loads(r["reviewer"]))
        baseline = json.loads(r["baseline"]) if r["baseline"] else None
        prior = history[-1]["data"] if history else baseline
        history.append(
            {
                "version": r["version"],
                "data": data,
                "explanation": r["explanation"],
                "submittedAt": iso(r["submitted"]),
                "dueAt": iso(r["due"]),
                "review": review,
                "baseline": baseline,
                "diff": differences(
                    current_units(prior), current_units(data), PERSON if a["kind"] == "change" else FORM
                )
                if prior
                else {},
            }
        )
    obj = {
        "number": a["number"],
        "version": a["version"],
        "kind": a["kind"],
        "status": a["status"],
        "data": current_units(history[-1]["data"]),
        "history": history,
        "submittedAt": iso(a["submitted"]),
        "dueAt": iso(a["due"]),
        "late": a["status"] == "pending" and c.now >= a["due"],
        "username": u["username"],
        "stale": a["kind"] == "change"
        and a["status"] != "approved"
        and a["base_version"] != u["profile_version"],
        "baseline": current_units(history[-1]["baseline"]),
        "review": history[-1]["review"],
        "scenario": a["scenario"],
    }
    if staff:
        obj.update(
            {
                "id": u["id"],
                "matches": comparison(c, u, obj["data"]),
                "profile": json.loads(u["profile"]) if u["profile"] else None,
                "submittedUsername": a["username"],
                "head": bool(u["head"]),
            }
        )
    return obj


def queue(c):
    allow(c, "senior")
    return {
        "items": [
            {
                "number": a["number"],
                "kind": a["kind"],
                "version": a["version"],
                "submittedAt": iso(a["submitted"]),
                "dueAt": iso(a["due"]),
                "late": a["due"] <= c.now,
                "name": names(json.loads(a["data"])),
                "username": a["username"],
                "mine": c.uid == a["user_id"],
            }
            for a in c.all("""SELECT a.*,v.data FROM applications a JOIN application_versions v
          ON v.application_id=a.id AND v.version=a.version WHERE a.status='pending' ORDER BY a.submitted,a.id""")
        ]
    }


def application_action(c, number, b):
    a = get_application(c, number)
    action = b.get("action")
    if action == "resubmit":
        if a["user_id"] != c.uid:
            hidden()
        return resubmit(c, a, b)
    allow(c, "senior")
    if a["user_id"] == c.uid:
        deny()
    require_version(b, a["version"])
    if a["status"] != "pending":
        conflict("Решение уже принято. Открой последнюю версию анкеты.")
    return decide(c, a, b)


def resubmit(c, a, b):
    only(b, "version", "action", "data", "explanation", "profileVersion", "draftVersion")
    require_version(b, a["version"])
    change = a["kind"] == "change"
    allow(c, "member" if change else "register")
    if a["status"] == "approved" or latest(c, c.uid)["id"] != a["id"]:
        conflict("Доступна более новая версия.")
    if not change and (not c.me["username"] or c.me["verified"]):
        deny()
    check_draft(b, own_draft(c, f"application-{a['number']}", a["version"]))
    obj = card(c, a)
    data = validate(
        current_units(b.get("data"), submitted=True), form_config(c, application=obj), change=change
    )
    explanation = note(b.get("explanation"))
    if units(explanation) > 2000:
        field_errors({"explanation": "Сократи пояснение до 2000 символов"})
    if change:
        if obj["stale"] and (
            type(b.get("profileVersion")) is not int or b["profileVersion"] != c.me["profile_version"]
        ):
            conflict("Исходный профиль изменился. Сравни данные и подтверди отправку заново.")
        if not differences(current_units(json.loads(c.me["profile"])), data, PERSON):
            field_errors({"form": "Данные не изменились."})
    review = obj["review"]
    if review and not explanation:
        unchanged = {
            k: ISSUES
            for k in review["fields"]
            if (k not in AFFILIATIONS or AFFILIATIONS[k][0] in data["org"])
            and same(obj["data"].get(k), data.get(k))
        }
        field_errors(unchanged)
    if (
        not explanation
        and not differences(obj["data"], data)
        and a["status"] == "pending"
        and not obj["stale"]
    ):
        conflict("Такая анкета уже на проверке.")
    return submit(c, a["kind"], a["scenario"], data, existing=a, explanation=explanation)


def decide(c, a, b):
    action = b.get("action")
    if action not in ("approve", "return", "reject"):
        bad()
    change = a["kind"] == "change"
    u = c.user(a["user_id"])
    if not u or u["archived"]:
        conflict("Профиль в архиве.")
    level = None
    errors = {}
    reason = note(b.get("reason"))
    fields = b.get("fields", [])
    if not reason or units(b["reason"]) > 2000:
        errors["reason"] = (
            (
                "Укажи основание решения"
                if action == "approve"
                else "Объясни, что исправить"
                if action == "return"
                else "Укажи причину отказа"
            )
            if not reason
            else "Не больше 2000 символов"
        )
    data = json.loads(
        c.one(
            "SELECT data FROM application_versions WHERE application_id=? AND version=?",
            a["id"],
            a["version"],
        )[0]
    )
    if action == "approve":
        only(b, "version", "action", "reason", *([] if change else ["level", "reviewToken"]))
        # A previous release may have accepted parent organizations alone.
        # Keep the submitted snapshot intact and require correction before approval.
        data = current_units(data)
        errors.update(affiliation_errors(data, c.cfg))
        if change:
            if a["base_version"] != u["profile_version"]:
                conflict("Профиль уже изменился. Верни запрос автору для сверки.")
        else:
            if u["verified"] or not u["username"]:
                conflict("Для подтверждения нужно актуальное имя пользователя Telegram.")
            closed = [x for x in data["org"] if x in c.cfg["disabledOrgs"]]
            if closed:
                errors["org"] = (
                    f"Регистрация в «{'», «'.join(closed)}» закрыта. Верни анкету на исправление."
                )
            level = participant_level(data["org"], b.get("level"))
            if level not in c.cfg["levels"] or b.get("level") != level:
                errors["level"] = "Выбери уровень доступа"
    else:
        only(b, "version", "action", "reason", "fields")
        allowed = set(FORM)
        if change:
            allowed.discard("level")
        for key in ("other", "unit"):
            if key not in data:
                allowed.discard(key)
        for key, (parent, _, _) in AFFILIATIONS.items():
            if parent not in data.get("org", []):
                allowed.discard(key)
        if not strings(fields) or set(fields) - allowed or (not fields and action == "return"):
            errors["fields"] = "Отметь, что нужно исправить"
    field_errors(errors)
    status = {"return": "correction", "reject": "rejected", "approve": "approved"}[action]
    if action == "approve":
        if change:
            save_profile(c, u, {**data, "level": json.loads(u["profile"])["level"]})
        else:
            if b.get("reviewToken") != comparison(c, u, data)["reviewToken"]:
                conflict("Данные для сверки изменились. Открой анкету заново и проверь совпадения.")
            save_profile(c, u, {**data, "level": level}, source="manual")
    c.sql(
        "INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)",
        a["id"],
        a["version"],
        c.uid,
        c.now,
        action,
        packed(list(dict.fromkeys(fields))),
        reason,
        level,
    )
    c.sql("UPDATE applications SET status=?,version=version+1 WHERE id=?", status, a["id"])
    scenario = f"application-{a['number']}"
    if action == "approve":
        c.sql("DELETE FROM registration_drafts WHERE user_id=? AND scenario=?", u["id"], scenario)
    else:
        # The author may have started correcting the pending answers. A review
        # changes only the decision. Never promote private edits into the history.
        c.sql(
            """UPDATE registration_drafts SET base_version=base_version+1
               WHERE user_id=? AND scenario=? AND base_version=?""",
            u["id"],
            scenario,
            a["version"],
        )
    n = a["number"]
    label = {
        "approve": ("Изменения профиля приняты" if change else "Регистрация подтверждена"),
        "return": "Нужно исправление",
        "reject": "Запрос отклонён" if change else "Регистрация отклонена",
    }[action]
    c.audit(
        u["id"],
        label,
        {"number": n, "version": a["version"], "level": level, "fields": fields, "reason": reason},
    )
    message = f"Анкета №{n}. {label}."
    if action == "approve" and not change:
        message += f" Уровень доступа — {level_name(level)}."
    elif action != "approve":
        message += f" {reason}"
    c.notify(f"decision:{n}:{a['version']}", u["id"], message, f"application/{n}")
    return {"number": n, "version": a["version"] + 1, "status": status}


def reminders(c):
    for a in c.all(
        """SELECT * FROM applications WHERE status='pending' AND due<=?
              AND (last_reminder IS NULL OR last_reminder<=?)""",
        c.now,
        c.now - c.cfg["reminderMinutes"] * 60,
    ):
        n = a["number"]
        c.seniors(f"late:{n}:{a['version']}:{c.now}", f"№{n}. " + c.cfg["reminderText"], f"review/{n}")
        c.sql("UPDATE applications SET last_reminder=? WHERE id=?", c.now, a["id"])
        c.changed()
