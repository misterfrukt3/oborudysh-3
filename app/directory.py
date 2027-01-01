"""Import validated directory snapshots and reconcile linked profiles."""

import json

from .access import allow
from .affiliations import current_units
from .common import (
    AFFILIATIONS,
    EXTERNAL,
    FORM,
    LEVELS,
    MB,
    NICK_PATTERN,
    PERSON,
    Problem,
    affiliation_errors,
    clean,
    conflict,
    differences,
    digest,
    iso,
    names,
    packed,
    participant_level,
    strings,
    validate,
)
from .store import Context

REQUIRED_COLUMNS = ("id", "telegram", "username", "last", "first", "middle", "org", "unit", "level")
SOURCE_COLUMNS = (*REQUIRED_COLUMNS, *AFFILIATIONS)


class SheetUnavailable(Exception):
    pass


def import_sheet(c: Context, raw: dict) -> int:
    """Replace the cached sheet only after validating the entire candidate in the writer transaction.

    The caller fetches complete data and may call sync(c, scheduled=True) in the same transaction.
    This entry point is never exposed to an onboarding client.
    """
    rows, _ = _parse_sheet(c, raw, importing=True)
    data = packed(raw)
    if c.sql("UPDATE mock_sheet SET data=? WHERE id=1 AND data<>?", data, data).rowcount:
        c.changed()
    return len(rows)


def read_sheet(c: Context):
    return _parse_sheet(c, json.loads(c.one("SELECT data FROM mock_sheet")[0]))


_LEVEL_NAMES = {
    "ссф": EXTERNAL,
    "ссо": EXTERNAL,
    "со": EXTERNAL,
    "со/ссф": EXTERNAL,
    "стажер": "Стажёр",
    "активист": "Активист",
    "ментор": "Активист",
    "пенсия": "Активист",
    "глава": "Глава",
    "руководитель": "Глава",
}


def _source_profile(c, row, importing):
    if not strings(row["org"]) or not strings(row["unit"]):
        raise ValueError
    if not all(clean(name) == name for name in (*row["org"], *row["unit"])):
        raise ValueError
    if importing and (MB in row["org"]) != bool(row["unit"]):
        raise ValueError
    levels = row["level"] if isinstance(row["level"], list) else [row["level"]]
    if not levels or not strings(levels) or not all(clean(v) for v in levels):
        raise ValueError
    mapped = [_LEVEL_NAMES.get(clean(v).casefold().replace("ё", "е")) for v in levels]
    if None in mapped:
        if importing:
            raise ValueError
        level = None
    else:
        level = max(mapped, key=(*LEVELS, "Глава").index)
    head = level == "Глава" and MB in row["org"]
    level = participant_level(row["org"], "Активист" if head else level)
    disabled = level not in LEVELS or level not in c.cfg["levels"]
    row["level"] = c.cfg["levels"][0] if disabled else level
    # The five-column directory omits faculty/squad. Only the affected member
    # requires review. lookup, name matching, bind and sync all check affiliation_errors.
    info = validate(row, c.cfg, source=True, allow_incomplete=True)
    return info, disabled, head


def _parse_sheet(c, raw, *, importing=False):
    if not isinstance(raw, dict) or not isinstance(raw.get("rows"), list):
        raise SheetUnavailable("Неверный формат таблицы.")
    if importing and set(raw) != {"available", "complete", "header", "rows"}:
        raise SheetUnavailable("Неверный состав снимка таблицы.")
    if raw.get("available") is not True:
        raise SheetUnavailable("Таблица недоступна.")
    if not raw.get("rows"):
        raise SheetUnavailable("Таблица пуста.")
    if raw.get("complete") is not True:
        raise SheetUnavailable("Получена неполная таблица.")
    cfg = c.cfg["sync"]
    header = raw.get("header", [])
    rows = {}
    canonical = []
    links = dict(c.all("SELECT sheet_key,telegram_id FROM directory_links"))
    try:
        if not strings(header) or len(set(header)) != len(header):
            raise ValueError
        columns = cfg["columns"]
        indices = {k: header.index(columns[k]) for k in REQUIRED_COLUMNS}
        indices.update({k: header.index(columns[k]) for k in AFFILIATIONS if columns.get(k) in header})
        if importing and (len(header) != len(SOURCE_COLUMNS) or len(indices) != len(header)):
            raise ValueError
        if len(set(indices.values())) != len(indices):
            raise ValueError
        # A legacy row may omit just the trailing optional cells. Never shift
        # a required value into another column when the header was reordered.
        legacy = len(REQUIRED_COLUMNS)
        tail_only = set(indices[k] for k in REQUIRED_COLUMNS) == set(range(legacy)) and len(
            header
        ) == len(indices)
        for line in raw["rows"]:
            if not isinstance(line, list):
                raise ValueError
            if not importing and len(line) == legacy and tail_only:
                line = [*line, *([""] * (len(header) - legacy))]
            if len(line) != len(header):
                raise ValueError
            row = {k: line[i] for k, i in indices.items()}
            if importing and any(
                not isinstance(v, str)
                for k, v in row.items()
                if k not in ("telegram", "org", "unit", "level")
            ):
                raise ValueError
            row = current_units(row, submitted=importing)
            for k in AFFILIATIONS:
                if row.get(k) in (None, ""):
                    row.pop(k, None)
            canonical.append([row.get(k, "") for k in SOURCE_COLUMNS])
            key, tid, username = row.pop("id"), row.pop("telegram"), row.pop("username")
            if (
                not clean(key)
                or clean(key) != key
                or len(key) > 256
                or key in rows
                or (tid is not None and (type(tid) is not int or not 0 < tid < 2**52))
            ):
                raise ValueError
            if not isinstance(username, str) or (username and not NICK_PATTERN.fullmatch(username)):
                raise ValueError
            if importing and tid is None and not username:
                raise ValueError
            source_level = row["level"]
            info, disabled, head = _source_profile(c, row, importing)
            # A row claimed by nick+name is permanently tied to the original Telegram ID.
            # A conflicting explicit ID must be reviewed, never substituted.
            if key in links:
                if tid is None:
                    tid = links[key]
                elif tid != links[key]:
                    disabled = True
            rows[key] = {
                "key": key,
                "telegram": tid,
                "username": username or "",
                "data": info,
                "disabled": disabled,
                **({"head": True} if head else {}),
                **({"sourceLevel": source_level} if source_level != info["level"] else {}),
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
    return rows, canonical


def candidates(rows, u):
    return [r for r in rows.values() if r["telegram"] == u["telegram_id"]]


def row_token(row):
    return digest(packed(row))


def initial_name_match(c: Context, data, *, operator_recheck=False):
    """Use a signed Telegram username on a first submission or an offline first-user recheck.

    Never send candidate names or hints about which name component matched to the applicant.
    """
    u = c.me
    nick = (getattr(c, "signed_username", None) or "").casefold()
    if not nick or nick != u["username"].casefold() or u["verified"] or u["sheet_key"]:
        return None
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable:
        return None
    options = [r for r in rows.values() if r["username"].casefold() == nick]
    if len(options) != 1:
        return None
    row = options[0]
    by_id = candidates(rows, u)
    if by_id or row["telegram"] is not None:
        # An ordinary registration with an explicit ID uses the separate confirmation page.
        if not operator_recheck or by_id != [row]:
            return None
    if not _available(c, u, row):
        return None

    def full_name(person):
        return tuple(clean(person.get(k)).casefold() for k in ("last", "first", "middle"))

    name = full_name(data)
    if full_name(row["data"]) != name or sum(full_name(r["data"]) == name for r in rows.values()) != 1:
        return None
    if c.one("SELECT 1 FROM directory_links WHERE telegram_id=?", u["telegram_id"]):
        return None
    # A roster without a stable row key may assign a different key after a rename.
    # A confirmed profile (including an archived one) must not be claimed again.
    for known in c.sql(
        "SELECT username,profile FROM users WHERE verified IS NOT NULL AND id!=?", u["id"]
    ):
        if known["username"].casefold() == nick or full_name(json.loads(known["profile"])) == name:
            return None
    return row


def accept_initial_match(c, row):
    if row["telegram"] is None:
        c.sql(
            "INSERT INTO directory_links(sheet_key,telegram_id) VALUES(?,?)",
            row["key"],
            c.me["telegram_id"],
        )
    save_profile(c, c.me, row["data"], row=row)


def _available(c, u, row):
    return not (
        row["disabled"]
        or set(row["data"]["org"]) & set(c.cfg["disabledOrgs"])
        or affiliation_errors(row["data"], c.cfg)
        or c.one("SELECT 1 FROM users WHERE sheet_key=? AND id!=?", row["key"], u["id"])
    )


def current_binding(c: Context, user) -> bool:
    """A retained membership alone cannot establish a new operator appointment."""
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable:
        return False
    options = candidates(rows, user)
    return (
        len(options) == 1 and options[0]["key"] == user["sheet_key"] and _available(c, user, options[0])
    )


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
    if affiliation_errors(row["data"], c.cfg):
        return None, "incomplete"
    return row, "reliable"


def source_checked_at(c):
    """Last successful source read, including previews that did not apply any profile."""
    last = c.one("SELECT last_success FROM sync_state")[0]
    if c.links:
        latest = c.one(
            """SELECT finished FROM bot_exchange WHERE kind='membersync' AND finished IS NOT NULL
               AND json_type(result,'$.error')='null' ORDER BY id DESC LIMIT 1"""
        )
    else:
        latest = c.one(
            "SELECT at FROM audit WHERE event='Сверка анкеты с таблицей' ORDER BY id DESC LIMIT 1"
        )
    return iso(max(last or 0, latest[0] if latest else 0) or None)


def check_application(c, number, failure=None):
    """Compare only. A review must never apply a new level or decide a disputed form."""
    allow(c, "senior")
    if not failure:
        try:
            read_sheet(c)
        except SheetUnavailable as exc:
            failure = str(exc)
    if not failure:
        c.audit(None, "Сверка анкеты с таблицей", {"number": number})
    elif c.links:
        record_failure(c, failure)
    return {"finishedAt": iso(c.now), "changed": 0, "issues": 0, "error": failure}


def review_matches(c, u, data):
    allow(c, "senior")
    try:
        rows, _ = read_sheet(c)
    except SheetUnavailable as e:
        return {"error": str(e), "items": [], "manualToken": manual_token(u, None)}
    linked = candidates(rows, u)
    result = []
    for row in rows.values():
        strong = row["telegram"] == u["telegram_id"]
        nick = u["username"] and u["username"].casefold() == row["username"].casefold()
        full = names(data).casefold() == names(row["data"]).casefold()
        if not (strong or nick or full):
            continue
        shown = row["data"].copy()
        if row["disabled"]:
            # read_sheet uses a stand-in to validate the rest of the row.
            # It is neither the level in the source nor a recommendation.
            shown.pop("level", None)
        result.append(
            {
                "key": row["key"],
                "username": row["username"],
                "data": shown,
                "head": bool(row.get("head")),
                "relation": (
                    "Несколько записей с этим ID" if len(linked) > 1 else "Совпадает Telegram ID"
                )
                if strong
                else "Только ник"
                if nick
                else "Только ФИО",
                "exact": strong,
                "eligible": bool(strong and _available(c, u, row)),
                "token": row_token(row),
                "disabled": row["disabled"],
                "diff": differences(
                    {**data, "username": u["username"]},
                    {**shown, "username": row["username"]},
                    (*(PERSON if row["disabled"] else FORM[:-1]), "username"),
                ),
            }
        )
    return {"items": result, "manualToken": manual_token(u, linked)}


def manual_token(u, linked):
    """Match the staff decision to the exact profile and candidate rows shown in the dialog."""
    signature = None if linked is None else selection_signature(linked, None)
    return digest(packed(["manual", u["id"], u["version"], signature]))


def confirm_manual(c, u, token):
    # Re-read in the same writer transaction as the decision. An unavailable
    # source is distinct from an available list that has no matching row.
    try:
        linked = candidates(read_sheet(c)[0], u)
    except SheetUnavailable:
        linked = None
    if token != manual_token(u, linked):
        conflict("Данные для проверки изменились. Открой карточку заново и проверь источник.")
    save_profile(c, u, json.loads(u["profile"]), source="manual")


def selection_signature(options, selection):
    # A decision applies only to the same set of candidates. A bound row can
    # keep receiving normal sheet changes. A manually ignored row may change.
    return digest(packed(sorted(r["key"] if selection else row_token(r) for r in options)))


def same_choice(options, choice):
    return selection_signature(options, choice["selection"]) == choice["signature"]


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


def carry_profile_draft(c, u):
    """Only level or verification source changed. No editable field was replaced."""
    c.sql(
        """UPDATE registration_drafts SET base_version=base_version+1
           WHERE user_id=? AND scenario='profile' AND base_version=?""",
        u["id"],
        u["profile_version"],
    )


def sheet_snapshot(row):
    return {
        **row["data"],
        "username": row["username"],
        **({"head": True} if row.get("head") else {}),
    }


def _manual_head_decision(c, uid):
    # grants.actor also changes when only the staff role changes. The last
    # decision about head itself is ordered by audit id, even within one second.
    last = c.one(
        """SELECT json_type(detail,'$.after.head') IS NOT NULL
           FROM audit WHERE subject=? AND (
               json_extract(detail,'$.before.head') != json_extract(detail,'$.after.head')
               OR json_type(detail,'$.diff.head')='array')
           ORDER BY id DESC LIMIT 1""",
        uid,
    )
    return bool(last and last[0])


def save_profile(c, u, data, *, source=None, row=None, rebind=False):
    reset_dispute = row is not None or source == "manual"
    if row:
        source = "sheet"
        key = row["key"]
        snapshot = packed(sheet_snapshot(row))
        previous_head = bool(json.loads(u["sheet_snapshot"] or "{}").get("head"))
        head = bool(row.get("head"))
        # A senior can reconfirm a current row after departure. Re-adding
        # Media to a form alone must never reactivate a directory grant.
        restore = rebind and head and not u["head"] and not _manual_head_decision(c, u["id"])
        if (head != previous_head or restore) and (not head or MB in data["org"]):
            # Only a change of the directory role can replace a separate manual decision.
            # Staff, its audit metadata and all restrictions are independent.
            c.sql("UPDATE grants SET head=? WHERE user_id=?", head, u["id"])
            if rebind and head != bool(u["head"]):
                change = [None, "Глава"] if head else ["Глава", None]
                c.audit(u["id"], "Роль главы обновлена при привязке", {"diff": {"head": change}})
    elif source == "manual":
        key = snapshot = None
    else:
        source, key, snapshot = u["source"], u["sheet_key"], u["sheet_snapshot"]
        if (
            source == "sheet"
            and MB not in data["org"]
            and u["head"]
            and json.loads(snapshot or "{}").get("head")
            and not _manual_head_decision(c, u["id"])
        ):
            c.sql("UPDATE grants SET head=0 WHERE user_id=?", u["id"])
            c.audit(
                u["id"],
                "Роль главы снята после выхода из Media BMSTU",
                {"diff": {"head": ["Глава", None]}},
            )
    p = {k: v for k, v in data.items() if k in FORM and k != "note" and v}
    p["level"] = participant_level(p["org"], p.get("level"))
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
    if u["profile"] and not differences(current_units(json.loads(u["profile"])), p, PERSON):
        carry_profile_draft(c, u)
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
    fields = SOURCE_COLUMNS[2:]
    prior = {line[0]: line for line in previous}
    changes = []
    for line in current:
        key = line[0]
        if key in bound or key not in prior:
            continue
        old = prior[key]
        # The stored snapshot may still have the original nine columns.
        before = current_units(dict(zip(fields, old[2:], strict=False)))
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


def affected_bookings(c, before):
    """Snapshot access changes at the time of application, without editing a reservation."""
    from . import people_impact
    from . import stock_engine as stock

    rows = c.all(
        """SELECT id,ref_no,starts,ends,items,responsible,issue_at FROM bookings
           WHERE user_id=? AND kind='equipment' AND closed_at IS NULL ORDER BY starts,id""",
        before["id"],
    )
    if not rows:
        return []
    after = c.user(before["id"])
    policies = {
        flag: [stock.policy(c, user, flag) for user in (before, after)]
        for flag in {bool(row["responsible"]) for row in rows}
    }
    contents = {}
    for row in rows:
        if row["issue_at"] is None:
            contents[row["id"]] = {int(k) for k in json.loads(row["items"])}
        else:
            # Partial returns and exchanges can leave the original composition out of date.
            contents[row["id"]] = {
                entry[0]
                for entry in c.all(
                    """SELECT u.model_id FROM holdings h JOIN units u ON u.id=h.unit_id
                       WHERE h.booking_id=? AND h.received IS NULL""",
                    row["id"],
                )
            }
    selected = set().union(*contents.values())
    models = {m["id"]: m for m in stock.models(c, selected=selected, summary=True)}
    affected = []
    for row in rows:
        # Use the same model/category restrictions and booking-specific policy as 09.04.
        delta = people_impact._changes(
            (models[k] for k in sorted(contents[row["id"]]) if k in models),
            stock.blocks(c, row["starts"], row["ends"]),
            policies[bool(row["responsible"])],
            c.now,
        )
        if any(delta.values()):
            affected.append(
                {
                    "number": row["id"],
                    "displayNo": row["ref_no"],
                    "issued": row["issue_at"] is not None,
                    **{key: [item["name"] for item in group] for key, group in delta.items()},
                }
            )
    return affected


def record_failure(c, error):
    if c.one("SELECT error FROM sync_state")[0] != error:
        event = c.audit(None, "Ошибка сверки", {"reason": error})
        c.seniors(f"sync-error:{event}", error, "sync", sync=True)
    c.sql("UPDATE sync_state SET error=?", error)


def sync(c: Context, scope=None, *, scheduled=False, started=None):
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
        record_failure(c, error)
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
                if selected == u["sheet_key"] and same_choice(options, choice):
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
            elif missing := affiliation_errors(options[0]["data"], c.cfg):
                reason = (
                    "В таблице не указан отдел Media BMSTU. Уточни данные."
                    if "unit" in missing
                    else "В таблице не указан факультет ССФ или отряд ССО. Уточни данные."
                )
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
            previous = current_units(json.loads(u["sheet_snapshot"]))
            new = sheet_snapshot(row)
            delta = differences(previous, new, (*FORM, "username"))
            head_changed = bool(previous.get("head")) != bool(new.get("head"))
            if not delta and not head_changed:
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
            for k, (parent, _, _) in AFFILIATIONS.items():
                if parent not in proposed["org"]:
                    proposed.pop(k, None)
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
            if head_changed and (not new.get("head") or MB in proposed["org"]):
                old_head = bool(c.one("SELECT head FROM grants WHERE user_id=?", u["id"])[0])
                if old_head != bool(new.get("head")):
                    actual["head"] = ["Глава" if old_head else None, "Глава" if not old_head else None]
            before = c.user(u["id"]) if "level" in actual or "head" in actual else None
            if actual:
                save_profile(c, u, proposed, row=row)
            else:
                c.sql("UPDATE users SET sheet_snapshot=? WHERE id=?", packed(new), u["id"])
            if "username" in delta:
                actual["username"] = delta["username"]  # Never overwrite the identity from Telegram.
            if actual:
                changes.append(
                    {
                        "id": u["id"],
                        "name": names(proposed),
                        "diff": actual,
                        "org": proposed["org"],
                        "affected": affected_bookings(c, before) if before else [],
                    }
                )
                event = c.audit(u["id"], "Сверка с общей таблицей", {"diff": actual})
                c.notify(
                    f"sync:{event}", u["id"], "Данные участника обновлены по таблице. Проверь профиль."
                )
        if scope is None:
            c.sql("UPDATE sync_state SET last_success=?,snapshot=?,error=NULL", c.now, packed(raw))
            if not scheduled:
                # A successful full read started at or after the scheduled time
                # covers that slot. Never consume a slot crossed while waiting for HTTP.
                due = c.one("SELECT next_check FROM sync_state")[0]
                if due <= (c.now if started is None else started):
                    interval = 60 * info["interval"]
                    next_check = due + ((c.now - due) // interval + 1) * interval
                    c.sql("UPDATE sync_state SET next_check=?", next_check)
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
    affected = set()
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
            affected.update(r["number"] for r in item.get("affected", []))
    if cfg["notify"] and changed + issues + added + removed + unlinked:
        msg = (
            f"Сверка · изменений {changed}, повышений {up}, понижений {down}, "
            f"смен организаций {org}, расхождений {issues}, затронутых активных заявок {len(affected)}, "
            f"новых строк {added}, исчезнувших {removed}, правок без привязки {unlinked}."
        )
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
    if not row or not _available(c, u, row):
        conflict("Связь с аккаунтом не подтверждена.")
    save_profile(c, u, row["data"], row=row, rebind=True)
    remember_choice(c, u, row["key"], rows)
