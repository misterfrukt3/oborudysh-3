"""Non-blocking, idempotent Sheets work from Telegram and Mini App.

All data and authority checks are local. Only the supplied Sheets client can
make a network request. A failed parse never replaces the last verified rows.
"""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from . import access, bot_queue, directory
from .common import Problem, hidden, iso, packed
from .sheets import SheetsError


def enabled(c, kind):
    return bool(
        c.links
        and not c.demo
        and (c.links.directory if kind == "membersync" else c.links.reports)
        and bot_queue.linked(c, c.links.bot_id)
        and c.one("SELECT 1 FROM connected_instance WHERE bot_id=?", c.links.bot_id)
    )


def directory_job(c, job_id):
    """Only the initiating senior can follow a directory read. No rows or actor IDs."""
    access.allow(c, "senior", conceal=True)
    if c.preview_user or not enabled(c, "membersync"):
        hidden()
    row = c.one(
        "SELECT * FROM bot_exchange WHERE id=? AND owner=? AND kind='membersync'",
        job_id,
        c.uid,
    )
    if not row:
        hidden()
    result = json.loads(row["result"] or "{}")
    return {
        "job": row["id"],
        "status": "finished"
        if row["finished"] is not None
        else "running"
        if row["started"] is not None
        else "waiting",
        "finishedAt": iso(row["finished"]),
        "changed": result.get("changed", 0),
        "issues": result.get("issues", 0),
        "error": result.get("error"),
    }


def request(c, kind, key=None, *, scope=None, review=None):
    access.allow(c, "senior")
    if kind not in {"membersync", "scoresync"} or c.preview_user or not enabled(c, kind):
        raise Problem(
            409, "EXCHANGE_DISABLED", "Внешний обмен отключён. Проверь настройки подключения."
        )
    if review is not None:
        # Keep the application and its expected version across a worker restart.
        key = f"review:{review['number']}:{review['version']}:{uuid4().hex}"
    key = key or "manual:" + uuid4().hex
    c.sql(
        """INSERT OR IGNORE INTO bot_exchange(code,owner,kind,scope,scope_version,created)
             VALUES(?,?,?,?,?,?)""",
        key,
        c.uid,
        kind,
        scope,
        c.user(scope)["version"] if scope else None,
        c.now,
    )
    n = c.one("SELECT id FROM bot_exchange WHERE code=?", key)[0]
    c.changed()
    return {"job": n, "status": "waiting"}


def permitted(c, job):
    if access.maintenance(c) or not enabled(c, job["kind"]):
        return False
    if job["owner"]:
        c.signed_in(job["owner"])
        if not access.rights(c)["senior"]:
            return False
    if job["scope"]:
        person = c.user(job["scope"])
        if not person or job["scope_version"] != person["version"]:
            return False
    if job["code"].startswith("review:"):
        _, number, version, _ = job["code"].split(":")
        return bool(
            c.one(
                """SELECT 1 FROM applications WHERE number=? AND version=? AND status='pending'
               AND user_id=? AND user_id!=?""",
                number,
                version,
                job["scope"],
                job["owner"],
            )
        )
    return True


def complete(c, job, result):
    if not c.sql(
        """UPDATE bot_exchange SET finished=?,result=? WHERE id=? AND finished IS NULL AND started=?""",
        c.now,
        packed(result),
        job["id"],
        job["started"],
    ).rowcount:
        return
    if job["owner"] and access.rights(c, c.user(job["owner"]))["senior"]:
        if result.get("error"):
            message = result["error"]
        elif job["code"].startswith("review:"):
            message = "Таблица обновлена. Проверь совпадения в анкете."
        elif job["kind"] == "membersync":
            message = (
                f"Сверка завершена. Изменений — {result['changed']}. Расхождений — {result['issues']}."
            )
        else:
            message = f"Выгружено — {result['sent']}. Осталось — {result['waiting']}. Ошибок — {result['failed']}."
        c.notify(
            f"sheet-job:{job['id']}",
            job["owner"],
            f"Задание №{job['id']}. {message}",
            "sync" if job["kind"] == "membersync" else "scores",
            staff=True,
        )
    c.changed()


def claim(c):
    if c.demo or not c.links or access.maintenance(c):
        return None
    # A single worker owns this instance. Google writes are keyed; a restarted
    # worker may re-read the same range before confirming a lost result.
    item = c.one(
        """SELECT * FROM bot_exchange WHERE finished IS NULL
                  AND (started IS NULL OR started<=?) ORDER BY id LIMIT 1""",
        c.now - 900,
    )
    if not item:
        if c.one("SELECT 1 FROM bot_exchange WHERE finished IS NULL"):
            return None
        if enabled(c, "membersync") and c.one("SELECT next_check FROM sync_state")[0] <= c.now:
            kind = "membersync"
        elif enabled(c, "scoresync") and c.one(
            "SELECT 1 FROM report_exports WHERE state!='sent' AND retry<=? LIMIT 1", c.now
        ):
            kind = "scoresync"
        else:
            return None
        n = c.sql(
            """INSERT INTO bot_exchange(code,kind,created) VALUES(?,?,?)""",
            "auto:" + uuid4().hex,
            kind,
            c.now,
        ).lastrowid
        item = c.one("SELECT * FROM bot_exchange WHERE id=?", n)
    c.sql("UPDATE bot_exchange SET started=? WHERE id=?", c.now, item["id"])
    job = dict(item)
    job["started"] = c.now
    if not permitted(c, job):
        complete(c, job, {"error": "Доступ или профиль изменился. Обнови данные перед повтором."})
        return None
    job["columns"] = c.cfg["sync"]["columns"]
    return job


def finish(c, job, result, failure):
    if not c.one(
        "SELECT 1 FROM bot_exchange WHERE id=? AND started=? AND finished IS NULL",
        job["id"],
        job["started"],
    ):
        return
    if not permitted(c, job):
        complete(
            c,
            job,
            {"error": "Права, настройки или профиль изменились. Проверь результат в приложении."},
        )
        return
    if job["kind"] == "membersync":
        if c.cfg["sync"]["columns"] != job["columns"]:
            complete(c, job, {"error": "Столбцы изменились. Запроси новую сверку."})
            return
        if not failure:
            try:
                directory.import_sheet(c, result)
            except directory.SheetUnavailable as exc:
                failure = str(exc)
        if failure:
            # Block new automatic confirmations with a stale snapshot. Keep the
            # last good data for change detection and all existing account rights.
            c.sql("UPDATE mock_sheet SET data=json_set(data,'$.available',json('false'))")
        if job["code"].startswith("review:"):
            result = directory.check_application(c, int(job["code"].split(":")[1]), failure)
        else:
            result = directory.sync(c, job["scope"], scheduled=not job["owner"], started=job["started"])
        # Only an automatic failure sets a retry timer.
        if not job["owner"] and failure:
            c.sql("UPDATE sync_state SET next_check=?", c.now + 300)
        if failure:
            result["error"] = failure + " Подтверждённые профили сохранены."
    elif failure:
        c.sql(
            "UPDATE report_exports SET retry=?,error=?,error_at=?,state='error' WHERE state!='sent' AND retry<=?",
            c.now + 300,
            failure,
            c.now,
            c.now,
        )
        result = {"error": failure}
    complete(c, job, result)


async def run_once(store, client):
    if store.demo or not store.links or not client:
        return False
    job = await store.call(claim)
    if not job:
        return False
    failure = result = None
    try:
        if job["kind"] == "membersync":
            result = await client.read_directory(job["columns"])
        else:
            result = await client.export(store, manual=bool(job["owner"]))
    except SheetsError as exc:
        failure = str(exc)
    except Exception:
        # External errors can contain private URLs or cell values.
        failure = "Сервис таблиц временно недоступен."
    await store.call(finish, job, result, failure)
    return True


async def run(store, client, gateway):
    while gateway.live:
        try:
            active = await run_once(store, client)
        except Exception:
            active = False
        await asyncio.sleep(1 if active else 10)
