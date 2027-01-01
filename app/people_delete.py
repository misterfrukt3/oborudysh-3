"""09.08. Delete only a mistaken/test registration, never operational history."""

import json
import re

from .common import bad, deny, only

DELETED = "Удалена пустая карточка"


def next_user_id(db):
    # Old deep links must never address a different person after deleting the last row.
    return db.execute(
        """SELECT 1+max(coalesce((SELECT max(id) FROM users),0),
           coalesce(max(json_extract(detail,'$.userId')),0)) FROM audit WHERE event=?""",
        (DELETED,),
    ).fetchone()[0]


def next_number(db):
    return db.execute(
        """SELECT 1+max(coalesce((SELECT max(number) FROM applications),33),
           coalesce(max(json_extract(detail,'$.number')),33)) FROM audit WHERE event=?""",
        (DELETED,),
    ).fetchone()[0]


# Every other foreign key, including a reference as operator rather than owner,
# protects the account. New history tables default to protection.
_REGISTRATION = {
    ("grants", "user_id"),
    ("sessions", "user_id"),
    ("registration_drafts", "user_id"),
    ("applications", "user_id"),
    ("dispute_resolutions", "user_id"),
    ("consents", "user_id"),
    ("operation_results", "user_id"),
    ("outbox", "recipient"),
    ("audit", "actor"),
    ("audit", "subject"),
}


_CONNECTED = {("bot_delivery", "owner"), ("bot_exchange", "scope"), ("sync_runs", "scope")}


def _closed_registration(c, u):
    """Allow only settled, attributable receipts. A staff role in any job still blocks deletion."""
    uid = u["id"]
    if c.one(
        "SELECT 1 FROM bot_delivery WHERE chat=? AND status NOT IN ('sent','skipped')", u["telegram_id"]
    ):
        return False
    # Confirm both directions. An outbox entry not yet claimed by the worker,
    # an orphaned delivery or a mismatched decision must not pass this check.
    if c.one(
        """WITH settled AS (
           SELECT d.id AS delivery,o.id AS notice FROM applications a
           JOIN reviews r ON r.application_id=a.id
           JOIN outbox o ON o.recipient=a.user_id AND o.event_key='decision:'||a.number||':'||r.version
           JOIN bot_delivery d ON d.owner=o.recipient AND d.code='outbox:'||o.id
           WHERE a.user_id=?1 AND a.kind='registration' AND o.route='application/'||a.number
           AND o.staff_only=0 AND d.kind='notice' AND d.gate='session' AND d.chat=?2
           AND json(d.body)=json_object('id',o.id,'key',o.event_key)
           AND ((d.status='sent' AND o.delivered IS NOT NULL AND o.discarded IS NULL)
             OR (d.status='skipped' AND o.discarded IS NOT NULL AND o.delivered IS NULL)))
           SELECT 1 FROM bot_delivery WHERE owner=?1 AND id NOT IN (SELECT delivery FROM settled)
           UNION ALL SELECT 1 FROM outbox WHERE recipient=?1 AND id NOT IN (SELECT notice FROM settled)
           UNION ALL SELECT 1 FROM applications a JOIN outbox o ON o.route='review/'||a.number
           JOIN bot_delivery d ON d.code='outbox:'||o.id
           WHERE a.user_id=?1 AND d.status NOT IN ('sent','skipped')""",
        uid,
        u["telegram_id"],
    ):
        return False

    application = c.one(
        "SELECT number,version FROM applications WHERE user_id=? AND kind='registration'", uid
    )
    runs = {r["id"]: r for r in c.all("SELECT * FROM sync_runs WHERE scope=?", uid)}
    for job in c.sql("SELECT * FROM bot_exchange WHERE scope=?", uid):
        if (
            not application
            or job["kind"] != "membersync"
            or not job["owner"]
            or job["started"] is None
            or job["finished"] is None
            or not job["result"]
        ):
            return False
        result = json.loads(job["result"])
        if not isinstance(result, dict) or result.get("changed") != 0 or result.get("issues") != 0:
            return False
        code = job["code"]
        review = re.fullmatch(r"review:([1-9][0-9]*):([1-9][0-9]*):[a-f0-9]{32}", code)
        if review:
            if (
                int(review[1]) != application["number"]
                or int(review[2]) > application["version"]
                or not result.get("finishedAt")
                or "run" in result
            ):
                return False
            continue
        if not re.fullmatch(r"manual:[a-f0-9]{32}", code) or type(result.get("run")) is not int:
            return False
        run = runs.pop(result["run"], None)
        if not run or run["actor"] != job["owner"] or run["at"] != job["finished"]:
            return False
        report = json.loads(run["result"])
        if (
            not isinstance(report, dict)
            or report.get("matched") != 0
            or any(report.get(k) != [] for k in ("changes", "issues", "added", "removed", "unlinked"))
        ):
            return False
    return not runs


def _referenced(c, u):
    from .bot_queue import linked

    connected = bool(c.links and linked(c, c.links.bot_id))
    if connected and not _closed_registration(c, u):
        return True
    for table, field, target in c.all(
        """SELECT m.name,k."from",k."to" FROM sqlite_schema m,pragma_foreign_key_list(m.name) k
           WHERE m.type='table' AND k."table"='users'"""
    ):
        if (table, field) in _REGISTRATION or (connected and (table, field) in _CONNECTED):
            continue
        table = table.replace('"', '""')
        field = field.replace('"', '""')
        if c.one(f'SELECT 1 FROM "{table}" WHERE "{field}"=? LIMIT 1', u[target or "id"]):
            return True
    return False


def eligible(c, u):
    uid = u["id"]
    if (
        uid == c.uid
        or c.preview_user is not None
        or u["archived"]
        or u["staff"] != "none"
        or u["head"]
        or u["actor"] is not None
        or u["source"] == "sheet"
        or u["sheet_key"] is not None
        or u["sheet_snapshot"] is not None
        or u["profile_version"] > 1
        or c.one("SELECT 1 FROM test_owner WHERE NOT EXISTS (SELECT 1 FROM connected_instance)")
    ):
        return False
    if c.demo:
        from .auth import ACTORS

        # Built-in profiles and live phone sessions are targets of the role picker.
        if u["telegram_id"] in (ACTORS["manual"]["id"], ACTORS["trainee"]["id"]) or c.one(
            "SELECT 1 FROM sessions WHERE user_id=? AND transport='local:phone' AND expires>?",
            uid,
            c.wall,
        ):
            return False
    from .directory import same_choice

    choice = c.one("SELECT * FROM dispute_resolutions WHERE user_id=?", uid)
    if choice and (choice["selection"] is not None or not same_choice([], choice)):
        return False
    if c.one("SELECT 1 FROM applications WHERE user_id=? AND kind!='registration'", uid):
        return False
    if c.one(
        """SELECT 1 FROM audit WHERE (actor=?1 OR subject=?1)
           AND (subject IS NOT ?1 OR event NOT IN (
           'Данные Telegram обновлены','Анкета отправлена','Регистрация подтверждена',
           'Нужно исправление','Регистрация отклонена'))""",
        uid,
    ):
        return False
    if c.one("SELECT 1 FROM outbox WHERE recipient=? AND event_key NOT LIKE 'decision:%'", uid):
        return False
    return not _referenced(c, u)


def remove(c, u, body, reason):
    only(body, "action", "version", "kind", "reason", "confirm")
    if body.get("kind") not in ("mistake", "test") or body.get("confirm") is not True:
        bad("Подтверди удаление ошибочного или тестового профиля.")
    if not eligible(c, u):
        deny()
    uid = u["id"]
    # eligible() checked every reference in this same writer transaction. Preserve
    # the delivery ledger and its original deduplication codes, never a message body.
    if c.sql("UPDATE bot_delivery SET owner=NULL,chat=0 WHERE owner=?", uid).rowcount:
        # SQLite can reuse the highest outbox id. A discarded marker above it
        # keeps future notices clear of every reserved outbox:<id> receipt.
        c.sql(
            """INSERT INTO outbox(event_key,recipient,staff_only,message,route,created,discarded)
                 VALUES(?,?,1,'','queue',?,?)""",
            f"retired-profile:{uid}",
            c.uid,
            c.now,
            c.now,
        )
    c.sql("UPDATE bot_exchange SET scope=NULL WHERE scope=?", uid)
    # The report merges its JSON over the current FK. Keep the historical
    # scope in that projection, so an individual check never becomes a global one.
    c.sql("UPDATE sync_runs SET result=json_set(result,'$.scope',scope),scope=NULL WHERE scope=?", uid)
    application = c.one("SELECT id,number FROM applications WHERE user_id=?", uid)
    if application:
        aid, number = application
        c.sql("DELETE FROM reviews WHERE application_id=?", aid)
        c.sql("DELETE FROM application_versions WHERE application_id=?", aid)
        c.sql("DELETE FROM applications WHERE id=?", aid)
        # Keep notification IDs reserved for delivery receipts, retire the obsolete route.
        c.sql(
            """UPDATE outbox SET discarded=coalesce(discarded,?),route='queue'
               WHERE staff_only!=0 AND route=?""",
            c.now,
            f"review/{number}",
        )
    for table in (
        "sessions",
        "consents",
        "dispute_resolutions",
        "registration_drafts",
        "operation_results",
        "grants",
    ):
        c.sql(f"DELETE FROM {table} WHERE user_id=?", uid)
    c.sql("DELETE FROM audit WHERE subject=?", uid)
    c.sql("DELETE FROM outbox WHERE recipient=?", uid)
    c.sql("DELETE FROM users WHERE id=?", uid)
    c.audit(
        None,
        DELETED,
        {
            "userId": uid,
            "number": application and application["number"],
            "kind": body["kind"],
            "reason": reason,
        },
    )
    return {"deleted": True}
