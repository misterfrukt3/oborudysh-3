"""One simulated organisation sheet. Reads never make a nickname an account binding."""

import json

from .access import allow
from .common import (
    FORM,
    LEVELS,
    MB,
    NICK_PATTERN,
    Problem,
    clean,
    conflict,
    differences,
    digest,
    iso,
    names,
    packed,
    validate,
)
from .store import Context


class SheetUnavailable(Exception):
    pass


def read_sheet(c: Context):
    raw = json.loads(c.one("SELECT data FROM mock_sheet")[0])
    if not raw.get("available"):
        raise SheetUnavailable("Таблица недоступна.")
    if not raw.get("rows"):
        raise SheetUnavailable("Таблица пуста.")
    if not raw.get("complete"):
        raise SheetUnavailable("Получена неполная таблица.")
    cfg = c.cfg["sync"]
    header = raw.get("header", [])
    rows = {}
    try:
        if len(set(header)) != len(header):
            raise ValueError
        indices = {k: header.index(name) for k, name in cfg["columns"].items()}
        if len(set(indices.values())) != len(indices):
            raise ValueError
        for line in raw["rows"]:
            if not isinstance(line, list) or len(line) != len(header):
                raise ValueError
            row = {k: line[i] for k, i in indices.items()}
            key, tid, username = row.pop("id"), row.pop("telegram"), row.pop("username")
            if (
                not clean(key)
                or key in rows
                or (tid is not None and (type(tid) is not int or not 0 < tid < 2**52))
            ):
                raise ValueError
            if username and not NICK_PATTERN.fullmatch(username):
                raise ValueError
            disabled = row.get("level") not in LEVELS or row.get("level") not in c.cfg["levels"]
            if disabled:
                if not clean(row.get("level")):
                    raise ValueError
                row["level"] = c.cfg["levels"][0]
            info = validate(row, c.cfg, source=True)
            rows[key] = {
                "key": key,
                "telegram": tid,
                "username": username or "",
                "data": info,
                "disabled": disabled,
            }
    except (IndexError, KeyError, ValueError, TypeError, Problem) as e:
        raise SheetUnavailable(
            "Не хватает обязательных полей. Проверь столбцы и полноту таблицы."
        ) from e
    state = c.one("SELECT snapshot FROM sync_state")
    if state["snapshot"]:
        before = json.loads(state["snapshot"])
        prior = {row[0] for row in before}
        missing = len(prior - set(rows))
        if missing and missing * 100 >= len(prior) * cfg["threshold"]:
            raise SheetUnavailable(
                f"Исчезло слишком много строк ({missing} из {len(prior)}). Сверка остановлена."
            )
    # Persist source columns in a stable logical order, regardless of sheet layout.
    columns = ("id", "telegram", "username", "last", "first", "middle", "org", "unit", "level")
    canonical = [[line[indices[k]] for k in columns] for line in raw["rows"]]
    return rows, canonical


def candidates(rows, u):
    return [r for r in rows.values() if r["telegram"] == u["telegram_id"]]


def row_token(row):
    return digest(packed(row))


def lookup(c: Context):
    """Public onboarding projection. A weak match never reveals any sheet fields."""
    u = c.me
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable:
        return None, "unavailable"
    options = candidates(rows, u)
    if not options:
        nick = u["username"].casefold()
        nick_only = bool(nick and any(nick == r["username"].casefold() for r in rows.values()))
        return None, "nick" if nick_only else "absent"
    if len(options) != 1:
        return None, "ambiguous"
    row = options[0]
    if row["disabled"] or set(row["data"]["org"]) & set(c.cfg["disabledOrgs"]):
        return None, "manual"
    if c.one("SELECT 1 FROM users WHERE sheet_key=? AND id!=?", row["key"], u["id"]):
        return None, "ambiguous"
    return row, "reliable"


def review_matches(c, u, data):
    allow(c, "senior")
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable as e:
        return {"error": str(e), "items": []}
    linked = candidates(rows, u)
    result = []
    for row in rows.values():
        strong = row["telegram"] == u["telegram_id"]
        nick = u["username"] and u["username"].casefold() == row["username"].casefold()
        full = names(data).casefold() == names(row["data"]).casefold()
        if not (strong or nick or full):
            continue
        result.append(
            {
                "key": row["key"],
                "username": row["username"],
                "data": row["data"],
                "relation": (
                    "Несколько записей с этим ID" if len(linked) > 1 else "Совпадает Telegram ID"
                )
                if strong
                else "Только ник"
                if nick
                else "Только ФИО",
                "eligible": bool(strong and not row["disabled"]),
                "token": row_token(row),
                "disabled": row["disabled"],
                "diff": differences(
                    {**data, "username": u["username"]},
                    {**row["data"], "username": row["username"]},
                    (*FORM[:-1], "username"),
                ),
            }
        )
    return {"items": result}


def selection_signature(options, selection):
    # A decision applies only to the same set of candidates. A bound row can
    # keep receiving normal sheet changes. A manually ignored row may change.
    return digest(packed(sorted(r["key"] if selection else row_token(r) for r in options)))


def remember_choice(c, u, selection, rows):
    signature = selection_signature(candidates(rows, u), selection)
    c.sql(
        "INSERT OR REPLACE INTO dispute_resolutions VALUES(?,?,?,?,?)",
        u["id"],
        selection,
        signature,
        c.uid,
        c.now,
    )


def save_profile(c, u, data, *, source=None, row=None):
    reset_dispute = row is not None or source == "manual"
    if row:
        source = "sheet"
        key = row["key"]
        snapshot = packed({**row["data"], "username": row["username"]})
    elif source == "manual":
        key = snapshot = None
    else:
        source, key, snapshot = u["source"], u["sheet_key"], u["sheet_snapshot"]
    p = {k: v for k, v in data.items() if k in FORM and k != "note" and v}
    if not p.get("level") or p["level"] not in LEVELS:
        conflict("Проверь уровень участника.")
    c.sql(
        """UPDATE users SET profile=?,source=?,sheet_key=?,sheet_snapshot=?,profile_version=profile_version+1,
        version=version+1,step='member',verified=coalesce(verified,?) WHERE id=?""",
        packed(p),
        source,
        key,
        snapshot,
        c.now,
        u["id"],
    )
    if reset_dispute:
        c.sql("DELETE FROM discrepancies WHERE user_id=?", u["id"])
    if source == "manual" and reset_dispute:
        try:
            rows, _ = read_sheet(c)
            remember_choice(c, u, None, rows)
        except SheetUnavailable:
            c.sql("DELETE FROM dispute_resolutions WHERE user_id=?", u["id"])


def discrepancy(c, u, reason):
    old = c.one("SELECT reason FROM discrepancies WHERE user_id=?", u["id"])
    if old and old[0] == reason:
        return False
    c.sql("INSERT OR REPLACE INTO discrepancies VALUES(?,?,?)", u["id"], reason, c.now)
    c.audit(u["id"], "Нужна проверка данных", {"reason": reason})
    return True


def unlinked_changes(c, previous, current):
    """Report source-only changes separately. They do not create or promote accounts."""
    bound = {
        r[0]
        for r in c.all("SELECT sheet_key FROM users WHERE sheet_key IS NOT NULL AND archived IS NULL")
    }
    fields = ("username", "last", "first", "middle", "org", "unit", "level")
    prior = {line[0]: line for line in previous}
    changes = []
    for line in current:
        key = line[0]
        if key in bound or key not in prior:
            continue
        old = prior[key]
        before = dict(zip(fields, old[2:], strict=True))
        after = dict(zip(fields, line[2:], strict=True))
        diff = differences(before, after, fields)
        if old[1] != line[1]:
            # Show only that the link changed. Neither numeric identifier belongs in the report.
            diff["telegram"] = [
                "Прежняя запись" if old[1] else "Нет связи",
                "Новая запись" if line[1] else "Нет связи",
            ]
        if diff:
            changes.append({"key": key, "name": names(after), "diff": diff, "org": after["org"]})
    return changes


def sync(c: Context, scope=None, *, scheduled=False):
    if not scheduled:
        allow(c, "senior")
    info = c.cfg["sync"]
    if scheduled:
        c.sql("UPDATE sync_state SET next_check=?", c.now + 60 * info["interval"])
    changes = []
    issues = []
    additions = []
    removed = []
    unlinked = []
    error = None
    checked = matched = 0
    try:
        rows, raw = read_sheet(c)
    except SheetUnavailable as e:
        error = str(e) + " Действующие профили сохранены."
        if c.one("SELECT error FROM sync_state")[0] != error:
            event = c.audit(None, "Ошибка сверки", {"reason": error})
            c.seniors(f"sync-error:{event}", error, "sync", sync=True)
        c.sql("UPDATE sync_state SET error=?", error)
    else:
        prior = c.one("SELECT snapshot FROM sync_state")[0]
        if scope is None and prior:
            previous = json.loads(prior)
            before = {line[0] for line in previous}
            unlinked = unlinked_changes(c, previous, raw)
            additions = sorted(set(rows) - before)
            removed = sorted(before - set(rows))
        for u in c.all(
            """SELECT * FROM users WHERE verified IS NOT NULL AND archived IS NULL
                          AND (? IS NULL OR id=?)""",
            scope,
            scope,
        ):
            checked += 1
            options = candidates(rows, u)
            choice = c.one("SELECT * FROM dispute_resolutions WHERE user_id=?", u["id"])
            if choice:
                selected = choice["selection"]
                if (
                    selected == u["sheet_key"]
                    and selection_signature(options, selected) == choice["signature"]
                ):
                    options = [r for r in options if r["key"] == selected]
                else:
                    c.sql("DELETE FROM dispute_resolutions WHERE user_id=?", u["id"])
            prior_issue = c.one("SELECT reason FROM discrepancies WHERE user_id=?", u["id"])
            reason = None
            if u["source"] == "manual":
                if options:
                    reason = "Ручная проверка. В таблице есть запись с этим ID."
                else:
                    if prior_issue:
                        c.sql("DELETE FROM discrepancies WHERE user_id=?", u["id"])
                        c.changed()
                    continue
            elif not options:
                reason = "Строка исчезла или изменился Telegram ID."
            elif len(options) != 1 or options[0]["key"] != u["sheet_key"]:
                reason = "Неоднозначная связь с таблицей."
            elif options[0]["disabled"]:
                reason = "В таблице указан неактивный уровень."
            if reason:
                fresh = discrepancy(c, u, reason)
                issues.append(
                    {
                        "id": u["id"],
                        "name": names(json.loads(u["profile"])),
                        "reason": reason,
                        "new": fresh,
                    }
                )
                continue
            row = options[0]
            previous = json.loads(u["sheet_snapshot"])
            new = {**row["data"], "username": row["username"]}
            delta = differences(previous, new, (*FORM, "username"))
            if not delta:
                matched += 1
                if prior_issue:
                    c.sql("DELETE FROM discrepancies WHERE user_id=?", u["id"])
                    c.changed()
                continue
            # Apply only columns that changed in the source since its last successful read.
            # An approved correction is not rolled back by an unchanged old sheet.
            profile = json.loads(u["profile"])
            proposed = profile.copy()
            for k, (_, value) in delta.items():
                if k != "username":
                    if value:
                        proposed[k] = value
                    else:
                        proposed.pop(k, None)
            if MB not in proposed["org"]:
                proposed.pop("unit", None)
            try:
                proposed = validate(proposed, c.cfg, source=True)
            except Problem:
                reason = "Изменения таблицы расходятся с подтверждённым профилем."
                issues.append(
                    {
                        "id": u["id"],
                        "name": names(profile),
                        "reason": reason,
                        "new": discrepancy(c, u, reason),
                    }
                )
                continue
            matched += 1
            if prior_issue:
                c.sql("DELETE FROM discrepancies WHERE user_id=?", u["id"])
                c.changed()
            actual = differences(profile, proposed)
            if actual:
                save_profile(c, u, proposed, row=row)
            else:
                c.sql("UPDATE users SET sheet_snapshot=? WHERE id=?", packed(new), u["id"])
            if "username" in delta:
                actual["username"] = delta["username"]  # Never overwrite the identity from Telegram.
            if actual:
                changes.append(
                    {"id": u["id"], "name": names(proposed), "diff": actual, "org": proposed["org"]}
                )
                event = c.audit(u["id"], "Сверка с общей таблицей", {"diff": actual})
                c.notify(
                    f"sync:{event}", u["id"], "Данные участника обновлены по таблице. Проверь профиль."
                )
        if scope is None:
            c.sql("UPDATE sync_state SET last_success=?,snapshot=?,error=NULL", c.now, packed(raw))
    result = {
        "at": iso(c.now),
        "error": error,
        "checked": checked,
        "matched": matched,
        "changes": changes,
        "issues": issues,
        "added": additions,
        "removed": removed,
        "unlinked": unlinked,
    }
    n = c.sql(
        "INSERT INTO sync_runs(at,actor,scope,result) VALUES(?,?,?,?)",
        c.now,
        c.uid,
        scope,
        packed(result),
    ).lastrowid
    c.changed()
    return {"run": n, "error": error, "changed": len(changes), "issues": len(issues)}


def summary_tick(c):
    s = c.one("SELECT * FROM sync_state")
    cfg = c.cfg["sync"]
    if s["next_summary"] > c.now:
        return
    last = s["summary_from"]
    changed = issues = up = down = org = added = removed = unlinked = 0
    for run in c.all("SELECT * FROM sync_runs WHERE id>? ORDER BY id", last):
        last = run["id"]
        result = json.loads(run["result"])
        added += len(result["added"])
        removed += len(result["removed"])
        changed += len(result["changes"])
        unlinked += len(result.get("unlinked", []))
        issues += sum(1 for item in result["issues"] if item["new"])
        for item in result["changes"]:
            if "level" in item["diff"]:
                a, b = item["diff"]["level"]
                up += int(LEVELS.index(a) < LEVELS.index(b))
                down += int(LEVELS.index(a) > LEVELS.index(b))
            org += int("org" in item["diff"])
    if cfg["notify"] and changed + issues + added + removed + unlinked:
        msg = f"Сверка · изменений {changed}, повышений {up}, понижений {down}, смен организаций {org}, расхождений {issues}, новых строк {added}, исчезнувших {removed}, правок без привязки {unlinked}."
        c.seniors(f"summary:{last}", msg, "sync", sync=True)
    c.sql(
        "UPDATE sync_state SET next_summary=?,summary_from=?", c.now + 60 * cfg["summaryMinutes"], last
    )


def report(c: Context):
    allow(c, "senior")
    state = c.one("SELECT * FROM sync_state")
    runs = c.all("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 50")
    issues = [
        {
            "id": r["user_id"],
            "name": names(json.loads(r["profile"])),
            "reason": r["reason"],
            "at": iso(r["at"]),
        }
        for r in c.all(
            "SELECT d.*,u.profile FROM discrepancies d JOIN users u ON u.id=d.user_id WHERE u.archived IS NULL"
        )
    ]
    return {
        "last": iso(state["last_success"]),
        "next": iso(state["next_check"]),
        "error": state["error"],
        "count": c.one("SELECT count(*) FROM users WHERE verified IS NOT NULL AND archived IS NULL")[0],
        "manual": c.one("SELECT count(*) FROM users WHERE source='manual' AND archived IS NULL")[0],
        "matched": c.one("""SELECT count(*) FROM users WHERE source='sheet' AND archived IS NULL
                     AND id NOT IN (SELECT user_id FROM discrepancies)""")[0],
        "day": c.one(
            "SELECT count(*) FROM audit WHERE event='Сверка с общей таблицей' AND at>=?", c.now - 86400
        )[0],
        "issues": issues,
        "runs": [{"id": r["id"], "scope": r["scope"], **json.loads(r["result"])} for r in runs],
    }


def bind(c, u, token):
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable as exc:
        conflict(str(exc))
    row = next((r for r in candidates(rows, u) if row_token(r) == token and not r["disabled"]), None)
    if not row or c.one("SELECT 1 FROM users WHERE sheet_key=? AND id!=?", row["key"], u["id"]):
        conflict("Связь с аккаунтом не подтверждена.")
    save_profile(c, u, row["data"], row=row)
    remember_choice(c, u, row["key"], rows)
