"""07.05–08. Parameterized, paged order register and a private search history."""

import json
import re
import unicodedata

from . import access, rental_views, reports_digest
from .booking_core import key, opening_pending, profile_name, team
from .common import bad, clean, hidden, limited, names, only, organization_names, packed
from .schedule import DAY, parse_day, settings

PAGE = 20
SORTS = {
    "nearest": """CASE WHEN b.closed_at IS NOT NULL THEN -b.closed_at WHEN b.due IS NOT NULL THEN b.due
       WHEN b.status='returned' THEN coalesce(b.submitted_at,b.updated)
       WHEN b.issue_at IS NULL THEN b.starts ELSE b.ends END""",
    "new": "b.created DESC,b.id DESC",
    "old": "b.created,b.id",
    "asc": "b.ref_no",
    "desc": "b.ref_no DESC",
    "start": "b.starts",
    "end": "b.ends",
}
IDS = ("user", "staff", "approved", "issued", "received", "model", "instance")
FLAGS = ("mine", "unclaimed", "problem", "help")
ORDERS = ("active", "archive", "first", "repeat", "check", "priority", "unclaimed", "attention")
SEARCH = ("people", "active", "held", "studio", "archive")
HELD = "EXISTS(SELECT 1 FROM holdings h WHERE h.booking_id=b.id AND h.received IS NULL)"
# После приёма вещь исчезает из b.items. Ищем её по тем же данным модели,
# что и до выдачи, с инвентарным и серийным номерами этого экземпляра.
FOUND_UNITS = """SELECT i.id FROM units i JOIN models m ON m.id=i.model_id
    WHERE task_match(:q,m.name,m.full,m.brand,m.tags,i.inventory,i.serial)"""
PROBLEM = "(b.status='problem' OR EXISTS(SELECT 1 FROM work_cases w WHERE w.booking_id=b.id AND w.resolved IS NULL))"
REPEAT = f"""(EXISTS(SELECT 1 FROM work_reviews r WHERE r.booking_id=b.id AND r.state='pending')
            OR (b.status='pending' AND json_extract(b.data,'$.repeat') IS 1
            AND (b.approved_at IS NOT NULL OR EXISTS(SELECT 1 FROM booking_events
                WHERE booking_id=b.id AND {reports_digest.APPROVAL_EVIDENCE}))))"""
# Срок ожидания начинается с последней подачи на решение. Правка комментария
# не сбрасывает этот момент, а время до выдачи всегда берём из текущей версии.
AGE = "coalesce(json_extract(b.data,'$.submittedAt'),b.created)"
PRIORITY = f"""CASE WHEN b.kind='equipment' AND b.status='pending' THEN
               CASE WHEN b.starts<:soon THEN 3 WHEN {AGE}<=:late THEN 2
                    WHEN {AGE}<=:waiting THEN 1 ELSE 0 END ELSE 0 END"""


def norm(value):
    return clean(value).casefold().replace("ё", "е").lstrip("@№#").strip()


def reference(query):
    """An explicit № refers to the displayed booking number, never a serial or database key."""
    match = re.fullmatch(
        r"(?:(техника|(?:студия )?62[68]) *(?:· *)?)?[№#] *([0-9]+)", clean(query).casefold()
    )
    if not match:
        return None
    kind = (match[1] or "").removeprefix("студия ")
    number = int(match[2])
    return ("equipment" if kind == "техника" else kind), (number if number < 2**63 else 0)


def matches(needle, *fields):
    haystack = norm(" ".join(str(x) for x in fields if x is not None))
    return all(word in haystack for word in needle.split())


def person_view(u):
    p = json.loads(u["profile"] or "{}")
    return {
        "id": u["id"],
        "name": names(p) or u["first_name"],
        "username": u["username"],
        "org": organization_names(p),
        "units": p.get("unit", []),
    }


def applicants(c, body):
    """Match the displayed number, which is unique within each resource."""
    only(body, "view", "number", "resource")
    number = body.get("number")
    kind = body.get("resource", "")
    if (
        type(number) is not int
        or not 1 <= number < 2**63
        or kind not in ("", "equipment", "626", "628")
    ):
        bad()
    # Restrict the projection to the active directory. No titles or contacts.
    rows = c.all(
        """SELECT DISTINCT b.user_id FROM bookings b JOIN users u ON u.id=b.user_id
           WHERE u.verified IS NOT NULL AND u.archived IS NULL AND b.ref_no=?
             AND (?='' OR b.kind=?) ORDER BY b.user_id""",
        number,
        kind,
        kind,
    )
    return {"ids": [row["user_id"] for row in rows]}


def _person_matches(needle, profile, first_name, username):
    p = json.loads(profile or "{}")
    return matches(needle, names(p) or first_name, username, *organization_names(p), *p.get("unit", []))


def search_users(c, needle):
    return [
        person_view(u)
        for u in c.all(
            "SELECT id,username,first_name,profile FROM users WHERE verified IS NOT NULL AND archived IS NULL"
        )
        if not needle or _person_matches(needle, u["profile"], u["first_name"], u["username"])
    ]


def metadata(c):
    people = search_users(c, "")
    instances = c.all("""SELECT u.id,u.number,u.model_id,u.inventory,m.name,m.numbered FROM units u
        JOIN models m ON m.id=u.model_id WHERE u.removed IS NULL ORDER BY m.name,u.number""")
    return {
        "staff": team(c),
        "people": [{"name": u["name"], "id": u["id"]} for u in people],
        "organizations": sorted(
            set(c.cfg["organizations"])
            | {r[0] for r in c.all("SELECT DISTINCT org FROM bookings")}
            | {org for u in people for org in u["org"]}
        ),
        "units": c.cfg["departments"],
        "models": [
            dict(r) for r in c.all("SELECT id,name FROM models WHERE removed IS NULL ORDER BY name")
        ],
        "instances": [
            {
                "id": r["id"],
                "model": r["model_id"],
                "name": r["name"]
                + (f" №{r['number']}" if r["numbered"] else f" · учёт {r['id']}")
                + (" · " + r["inventory"] if r["inventory"] else ""),
            }
            for r in instances
        ],
        "status": rental_views.LABELS,
        "recent": [
            r[0]
            for r in c.all(
                "SELECT query FROM task_search WHERE user_id=? ORDER BY id DESC LIMIT 5", c.uid
            )
        ],
        "presets": [
            {"id": r["id"], "label": r["label"], "filters": json.loads(r["filters"])}
            for r in c.all("SELECT * FROM task_presets WHERE user_id=? ORDER BY id DESC", c.uid)
        ],
    }


def filters(data):
    only(
        data,
        "query",
        "kind",
        "status",
        "from",
        "to",
        "dates",
        "org",
        "memberOrg",
        "department",
        "sort",
        *IDS,
        *FLAGS,
    )
    f = {}
    for k, v in data.items():
        if k in FLAGS:
            if type(v) is not bool:
                bad()
            if v:
                f[k] = v
        elif v != "":
            f[k] = str(key(v)) if k in IDS else limited(v, 100, k)
    if f.get("kind", "") not in ("", "equipment", "626", "628") or f.get("dates", "bookings") not in (
        "bookings",
        "actions",
    ):
        bad()
    if f.get("sort", "nearest") not in SORTS or f.get("status", "pending") not in rental_views.LABELS:
        bad()
    for k in ("from", "to"):
        if k in f:
            parse_day(f[k])
    if f.get("from", "") > f.get("to", "9999"):
        bad("Начало периода не может быть позже окончания.")
    return f


def preferences(c, b):
    action = b.get("action")
    if action == "clear":
        only(b, "action")
        c.sql("DELETE FROM task_search WHERE user_id=?", c.uid)
    elif action == "remember":
        only(b, "action", "query")
        q = limited(b.get("query"), 100, "query", required=True)
        needle = clean(q).casefold() if reference(q) else norm(q)
        c.sql(
            "INSERT OR REPLACE INTO task_search(user_id,query,needle) VALUES(?,?,?)", c.uid, q, needle
        )
        c.sql(
            """DELETE FROM task_search WHERE user_id=? AND id NOT IN
            (SELECT id FROM task_search WHERE user_id=? ORDER BY id DESC LIMIT 5)""",
            c.uid,
            c.uid,
        )
    elif action == "save":
        only(b, "action", "label", "filters")
        f = filters(b.get("filters"))
        label = limited(b.get("label"), 100, "label", required=True)
        c.sql(
            """INSERT INTO task_presets(user_id,label,filters) VALUES(?,?,?)
                ON CONFLICT(user_id,label) DO UPDATE SET filters=excluded.filters""",
            c.uid,
            label,
            packed(f),
        )
    elif action == "remove":
        only(b, "action", "id")
        if not c.sql(
            "DELETE FROM task_presets WHERE user_id=? AND id=?", c.uid, key(b.get("id"))
        ).rowcount:
            hidden()
    else:
        bad()
    c.changed()
    return {}


def clauses(c, f, group, search):
    where = (
        []
        if group is None
        else ["b.closed_at IS NOT NULL" if group == "archive" else "b.closed_at IS NULL"]
    )
    args = {k: int(v) if k in IDS else v for k, v in f.items()}
    for k, column in {
        "kind": "kind",
        "status": "status",
        "org": "org",
        "user": "user_id",
        "approved": "approved_by",
    }.items():
        if k in f:
            where.append(f"b.{column}=:{k}")
    if "memberOrg" in f:
        where.append("""EXISTS(SELECT 1 FROM json_each(u.profile,'$.org')
            WHERE value=:memberOrg OR (value='Другая' AND json_extract(u.profile,'$.other')=:memberOrg))""")
    if "department" in f:
        where.append("EXISTS(SELECT 1 FROM json_each(u.profile,'$.unit') WHERE value=:department)")
    if "help" in f:
        where.append(
            "EXISTS(SELECT 1 FROM json_each(b.data,'$.needs') WHERE value='Помощь Media Tech')"
        )
    if "problem" in f:
        where.append(PROBLEM)
    if "instance" in f:
        where.append("EXISTS(SELECT 1 FROM holdings h WHERE h.booking_id=b.id AND h.unit_id=:instance)")
    if "model" in f:
        where.append("""(EXISTS(SELECT 1 FROM json_each(b.items) z WHERE CAST(z.key AS INTEGER)=:model)
            OR EXISTS(SELECT 1 FROM holdings h JOIN units i ON i.id=h.unit_id WHERE h.booking_id=b.id AND i.model_id=:model))""")
    for k, col, studio, events in (
        ("issued", "issuer", "actualOpener", "'open','issue','extra'"),
        ("received", "receiver", "actualReceiver", "'receive','studio'"),
    ):
        if k in f:
            where.append(f"""(EXISTS(SELECT 1 FROM holdings h WHERE h.booking_id=b.id AND h.{col}=:{k})
                OR json_extract(b.data,'$.{studio}')=:{k}
                OR EXISTS(SELECT 1 FROM work_events e WHERE e.booking_id=b.id AND e.actor=:{k} AND e.event IN ({events})))""")
    # Keep date and assignee attached to the same visit, especially after a split.
    has_day = "from" in f or "to" in f
    acts = has_day and f.get("dates") == "actions"
    if has_day:
        args["lo"] = parse_day(f["from"]) if "from" in f else 0
        args["hi"] = parse_day(f["to"]) + DAY if "to" in f else 10**12
        if not acts:
            where.append("b.ends>:lo AND b.starts<:hi")
    free = bool(f.get("unclaimed")) or group == "unclaimed"
    if free or "mine" in f or "staff" in f or acts:
        choices = []
        for slot in ("opener", "receiver"):
            owner = f"coalesce(b.{slot}, CASE WHEN b.kind='equipment' THEN b.curator END)"
            rules = []
            if free:
                rules.extend(
                    [
                        "b.status IN ('approved','issued','problem','pending','returned')",
                        f"{owner} IS NULL",
                    ]
                )
                if slot == "opener":
                    rules.append("b.issue_at IS NULL AND b.status IN ('approved','pending')")
                else:
                    rules.append(f"(b.status!='problem' OR {HELD})")
            if "staff" in f:
                rules.append(f"{owner}=:staff")
            if "mine" in f:
                args["me"] = c.uid
                rules.extend(["b.user_id!=:me", f"{owner}=:me"])
            if acts:
                at = (
                    "coalesce(b.issue_at,b.starts)"
                    if slot == "opener"
                    else "coalesce(json_extract(b.data,'$.receivedAt'),b.submitted_at,b.ends)"
                )
                rules.append(f"{at}>=:lo AND {at}<:hi")
            choices.append("(" + " AND ".join(rules) + ")")
        where.append("(" + " OR ".join(choices) + ")")
    if group == "first":
        where.append("b.status='pending' AND NOT " + REPEAT)
    if group == "repeat":
        where.append(REPEAT)
    if group == "check":
        where.append("b.status='returned'")
    if group == "priority":
        # Older handbacks without an opening mark can still mention that visit.
        where.append(
            """json_array_length(b.data,'$.reconfirm')>0 AND (
                 (b.status IN ('pending','approved') AND b.issue_at IS NULL)
                 OR EXISTS (SELECT 1 FROM json_each(b.data,'$.reconfirm') WHERE value='receiver')
            )"""
        )
    if not search and group != "archive":
        limits = settings(c)["priority"]
        args.update(
            soon=c.now + 3600 * limits["soon"],
            late=c.now - 3600 * limits["late"],
            waiting=c.now - 3600 * limits["waiting"],
        )
        if group == "attention":
            where.append(f"({PRIORITY})>=2")
    if search:
        if group == "studio":
            where.append("b.kind!='equipment'")
        elif group == "held":
            where.append(HELD)
        elif group == "active":
            where.extend(["b.kind='equipment'", "NOT " + HELD])
    q = norm(f.get("query", ""))
    if ref := reference(f.get("query", "")):
        kind, args["refno"] = ref
        where.append("b.ref_no=:refno")
        if kind:
            args["resource"] = kind
            where.append("b.kind=:resource")
        # No model or author substring search is needed for an explicit reference.
        args["q"] = q
        return " FROM bookings b JOIN users u ON u.id=b.user_id WHERE " + " AND ".join(where), args
    if group is None:
        # All groups share one filtered set in _search_page. Each of the two
        # equipment branches must match a single model or a single actual unit.
        args["q"] = q
        where.append("""(task_booking(u.required,b.ref_no,b.title,b.org,b.kind)
            OR (EXISTS(SELECT 1 FROM found_models) AND EXISTS(
                SELECT 1 FROM json_each(b.items) z WHERE CAST(z.key AS INTEGER) IN found_models))
            OR (EXISTS(SELECT 1 FROM found_units) AND EXISTS(
                SELECT 1 FROM holdings h WHERE h.booking_id=b.id AND h.unit_id IN found_units)))""")
        return " FROM bookings b JOIN authors u ON u.id=b.user_id WHERE " + " AND ".join(where), args
    if q:
        args["q"] = q
        where.append(f"""(task_match(:q, b.ref_no,b.title,b.org,b.kind,u.username,
                    json_extract(u.profile,'$.first'),json_extract(u.profile,'$.middle'),json_extract(u.profile,'$.last'),
                    json_extract(u.profile,'$.org'),json_extract(u.profile,'$.other'),json_extract(u.profile,'$.unit'))
            OR EXISTS(SELECT 1 FROM json_each(b.items) z JOIN models m ON m.id=CAST(z.key AS INTEGER)
                       WHERE task_match(:q,m.name,m.full,m.brand,m.tags))
            OR EXISTS(SELECT 1 FROM holdings h
                WHERE h.booking_id=b.id AND h.unit_id IN ({FOUND_UNITS})))""")
    return " FROM bookings b JOIN users u ON u.id=b.user_id WHERE " + " AND ".join(where), args


def _required(needle, *author):
    """Terms already present on the author need not occur in the booking itself."""
    text = clean(" ".join(str(x) for x in author if x is not None)).casefold().replace("ё", "е")
    return " ".join(word for word in needle.split() if word not in text)


def _booking_match(needed, number, title, org, kind):
    if not needed:
        return True
    # Terms are already split. Spaces between fields prevent cross-field substrings.
    text = unicodedata.normalize("NFC", f"{number} {title} {org} {kind}").casefold().replace("ё", "е")
    return needed in text if " " not in needed else all(word in text for word in needed.split())


def _search_page(c, f, group, offset):
    """Reuse one pass for all counters and the requested page, even on a miss."""
    c.db.create_function("task_required", -1, _required, deterministic=True)
    c.db.create_function("task_booking", 5, _booking_match, deterministic=True)
    where, args = clauses(c, f, None, True)
    groups = {
        "active": "m.closed_at IS NULL AND m.kind='equipment' AND NOT m.held",
        "held": "m.closed_at IS NULL AND m.held",
        "studio": "m.closed_at IS NULL AND m.kind!='equipment'",
        "archive": "m.closed_at IS NOT NULL",
    }
    totals = ", ".join(
        f"count(*) FILTER(WHERE {condition}) AS {name}" for name, condition in groups.items()
    )
    count_keys = list(groups)
    # On a booking tab we need a count, not a second copy of the whole directory.
    # A reference such as №12 never searches for a person.
    if group != "people" and "refno" not in args:
        c.db.create_function("task_person", 4, _person_matches, deterministic=True)
        totals += """, (SELECT count(*) FROM authors WHERE listed AND
                         task_person(:q,profile,first_name,username)) AS people"""
        count_keys.append("people")
    query = f"""WITH authors AS MATERIALIZED (
        SELECT id,profile,first_name,username,verified IS NOT NULL AND archived IS NULL AS listed,
               task_required(:q,username,json_extract(profile,'$.first'),
               json_extract(profile,'$.middle'),json_extract(profile,'$.last'),
               json_extract(profile,'$.org'),json_extract(profile,'$.other'),json_extract(profile,'$.unit')) AS required FROM users),
        found_models AS MATERIALIZED (
            SELECT id FROM models WHERE task_match(:q,name,full,brand,tags)),
        found_units AS MATERIALIZED ({FOUND_UNITS}),
        matched AS MATERIALIZED (
            SELECT b.id,b.kind,b.closed_at,CASE WHEN b.closed_at IS NULL THEN {HELD} ELSE 0 END AS held
            {where}),
        totals AS (SELECT {totals} FROM matched m)
    """
    if group == "people":
        result = c.db.execute(query + " SELECT * FROM totals", args).fetchone()
        return dict(result), []
    # Keep counters on empty pages. Sort only IDs before fetching the brief rows.
    order = SORTS[f.get("sort", "nearest")] + ",b.id"
    args.update(limit=PAGE, offset=offset)
    query += f""", page_ids AS (
        SELECT b.id FROM matched m JOIN bookings b ON b.id=m.id
        WHERE {groups[group]} ORDER BY {order} LIMIT :limit OFFSET :offset)
        SELECT totals.*,b.*,u.first_name,u.profile
        FROM totals LEFT JOIN bookings b ON b.id IN page_ids LEFT JOIN users u ON u.id=b.user_id
        ORDER BY {order}"""
    result = c.db.execute(query, args).fetchall()
    return {k: result[0][k] for k in count_keys}, [r for r in result if r["id"] is not None]


def orders(c, b):
    only(b, "view", "group", "filters", "page")
    search = b["view"] == "search"
    group = b.get("group", "people" if search else "active")
    if not search and group == "decisions":
        access.allow(c, "senior", conceal=True)
        return {"items": reports_digest.decisions(reports_digest.snapshot(c))}
    page = b.get("page", 0)
    if group not in (SEARCH if search else ORDERS) or type(page) is not int or not 0 <= page <= 1000000:
        bad()
    f = filters(b.get("filters", {}))
    offset = page * PAGE
    c.db.create_function("task_match", -1, matches, deterministic=True)
    needle = norm(f.get("query", ""))
    people = (
        search_users(c, needle)
        if search and (group == "people" or not needle) and not reference(f.get("query", ""))
        else []
    )
    if search and needle:
        counts, records = _search_page(c, f, group, offset)
    else:
        counts = {}
        for category in SEARCH if search else (group,):
            if category != "people":
                where, args = clauses(c, f, category, search)
                counts[category] = c.db.execute("SELECT COUNT(*)" + where, args).fetchone()[0]
        records = []
        if group != "people":
            where, args = clauses(c, f, group, search)
            args.update(limit=PAGE, offset=offset)
            order = SORTS[f.get("sort", "nearest")]
            if (
                not search
                and "sort" not in f
                and (group in ("first", "repeat", "attention") or f.get("status") == "pending")
            ):
                order = "CASE WHEN decision_rank>=2 THEN decision_rank ELSE 0 END DESC," + order
            rank = "0" if search or group == "archive" else PRIORITY
            records = c.db.execute(
                f"SELECT b.*,u.first_name,u.profile,{rank} AS decision_rank"
                + where
                + " ORDER BY "
                + order
                + ",b.id LIMIT :limit OFFSET :offset",
                args,
            ).fetchall()
    if search:
        counts = {"people": len(people), **counts}
    rows = rental_views.briefs(c, records)
    for row, item in zip(records, rows, strict=True):
        if not search and (rank := row["decision_rank"]):
            submitted = json.loads(row["data"]).get("submittedAt") or row["created"]
            item["decisionPriority"] = {1: "waiting", 2: "priority", 3: "urgent"}[rank]
            item["waitingHours"] = max(0, (c.now - submitted) // 3600)
            if rank == 3:
                item["urgent"] = True
        item.update(
            applicant=row["user_id"],
            user=profile_name(row),
            availableTask=bool(
                not row["closed_at"]
                and row["status"] in ("pending", "approved", "issued", "returned", "problem")
                and ((opening_pending(row) and not item["opener"]) or not item["receiver"])
            ),
        )
    return {
        "counts": counts,
        "rows": rows,
        "people": people[offset : offset + PAGE] if group == "people" else [],
        "more": counts[group] > offset + PAGE,
        "page": page,
        "group": group,
    }
