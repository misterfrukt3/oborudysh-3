"""HTTP-facing operations. The authorization gate is checked even when returning a past receipt."""

import json
import re
from importlib import import_module

from . import access, auth, directory, people, registration, safety, settings
from .common import KEY_PATTERN, Problem, bad, conflict, digest, hidden, iso, only, packed
from .store import Context


def number(n):
    if not re.fullmatch(r"[1-9][0-9]{0,15}", n):
        hidden()
    return int(n)


def receipt(c, key):
    r = c.one("SELECT * FROM operation_results WHERE user_id=? AND key=?", c.uid, key)
    if r:
        access.allow(c, r["gate"], conceal=True)
    return r


EXTENSIONS = {"stock", "work", "talk", "rental", "tasks", "reports", "sim", "training"}


def extension(name):
    if name not in EXTENSIONS:
        hidden()
    if name == "sim":
        name = "sim_commands"
    return import_module(f".{name}", __package__)


def read(c: Context, path):
    prefix, *parts = path.split("/")
    if prefix in EXTENSIONS:
        return extension(prefix).read(c, parts)
    match path.split("/"):
        case ["bootstrap"] | ["registration"]:
            data = registration.bootstrap(c)
            if c.links:
                data["connected"] = True
                if data["rights"]["senior"]:
                    data["integrations"] = {
                        "work": bool(c.links.work),
                        "history": bool(c.links.history),
                        "reports": c.links.reports,
                        "directory": c.links.directory,
                    }
            return data
        case ["changes"]:
            s = registration.stage(c)[0]
            return {
                "revision": c.revision(),
                "stage": s,
                "now": iso(c.now),
                "uid": c.uid,
                "mode": access.mode(c, "service")["mode"],
                "senior": access.rights(c)["senior"],
            }
        case ["registration", "drafts", scenario]:
            return registration.draft(c, scenario)
        case ["applications"]:
            return registration.queue(c)
        case ["applications", n]:
            a = registration.get_application(c, number(n))
            return registration.card(c, a, staff=c.uid != a["user_id"])
        case ["backups"]:
            if c.operations:
                from .bot_ops_safety import state

                return state(c, enabled=True)
            return safety.state(c)
        case ["people"]:
            return people.people(c)
        case ["people", uid]:
            return people.detail(c, number(uid))
        case ["people", uid, "photo", version]:
            return people.photo(c, number(uid), number(version))
        case ["settings"]:
            return settings.read(c)
        case ["help", "photos", n]:
            return settings.help_photo(c, number(n))
        case ["sync"]:
            return directory.report(c)
        case ["sync", "jobs", job]:
            from .bot_exchange import directory_job

            return directory_job(c, number(job))
        case ["operations", key]:
            r = receipt(c, key)
            if r:
                return json.loads(r["result"])
        case ["test-table"] if c.demo:
            access.allow(c, "senior")
            r = c.one("SELECT data FROM mock_sheet")
            return {"data": json.loads(r[0]), "token": digest(r[0])}
    hidden()


def gate_for(path, b):
    if path[0] in EXTENSIONS:
        return extension(path[0]).gate(path[1:], b)
    if path[0] in ("settings", "people", "sync", "test-table", "backups") or (
        path[0] == "applications" and b.get("action") != "resubmit"
    ):
        return "senior"
    if path == ["me", "preferences"]:
        return "admin"
    if path == ["me", "changes"]:
        return "member"
    return "active"


def command(c, method, path, b):
    if path[0] in EXTENSIONS:
        return extension(path[0]).command(c, method, path[1:], b)
    match (method, path):
        case ("POST", ["registration", "actions"]):
            return registration.act(c, b)
        case ("PUT", ["registration", "drafts", scenario]):
            return registration.draft(c, scenario, b)
        case ("POST", ["me", "changes"]):
            return registration.profile_change(c, b)
        case ("PUT", ["me", "preferences"]):
            return people.preferences(c, b)
        case ("POST", ["applications", n, "actions"]):
            return registration.application_action(c, number(n), b)
        case ("POST", ["people", uid, "actions"]):
            return people.manage(c, number(uid), b)
        case ("POST", ["backups"]):
            return safety.save(c, b)
        case ("PUT", ["settings"]):
            return settings.update(c, b)
        case ("POST", ["settings", "rules", doc]):
            return settings.publish(c, doc, b)
        case ("POST", ["sync", "applications", n]):
            from .common import require_version

            only(b, "version")
            application = registration.get_application(c, number(n))
            if application["user_id"] == c.uid or c.preview_user:
                hidden()
            require_version(b, application["version"])
            if application["status"] != "pending":
                conflict("Анкета уже рассмотрена. Обнови данные.")
            if c.links:
                from .bot_exchange import request

                return request(c, "membersync", scope=application["user_id"], review=application)
            return directory.check_application(c, application["number"])
        case ("POST", ["sync"]):
            only(b)
            if c.links:
                from .bot_exchange import request

                return request(c, "membersync")
            return directory.sync(c)
        case ("PUT", ["test-table"]) if c.demo:
            # Closed fixture adapter: no real URL, arbitrary file name or service credentials.
            only(b, "data", "token")
            r = c.one("SELECT data FROM mock_sheet")[0]
            if digest(r) != b.get("token"):
                conflict()
            data = b.get("data")
            only(data, "header", "rows", "available", "complete")
            if (
                not isinstance(data.get("rows"), list)
                or data.get("header") != json.loads(r)["header"]
                or type(data.get("available")) is not bool
                or type(data.get("complete")) is not bool
                or len(data["rows"]) > 300
            ):
                bad()
            c.sql("UPDATE mock_sheet SET data=?", packed(data))
            c.audit(None, "Изменена имитация таблицы")
            return {"token": digest(packed(data))}
    hidden()


def execute(c: Context, token, transport, csrf, method, path, body, key, role=None):
    auth.authenticate(c, token, transport, csrf if method != "GET" or transport != "memory" else None)
    if role:
        role.apply(c)
        if method != "GET" and path.split("/")[:2] == ["people", str(c.uid)]:
            raise Problem(403, "PREVIEW", "Верни свои права перед изменением своей учётной записи.")
    if method == "GET":
        data = read(c, path)
        if role and path in ("bootstrap", "changes"):
            data["phoneRole"] = role.alias
        if transport == "phone" and path in ("bootstrap", "changes"):
            data["phoneRole"] = next(
                name for name, actor in auth.ACTORS.items() if actor["id"] == c.me["telegram_id"]
            )
        return data
    if path == "tasks/query" and method == "POST":
        return extension("tasks").query(c, body)
    if path == "planning" and method == "POST":
        return extension("rental").preview(c, body)
    if not KEY_PATTERN.fullmatch(key):
        raise Problem(422, "KEY", "Для действия нужен уникальный ключ.")
    parts = path.split("/")
    if parts[0] in ("sim", "training"):
        extension(parts[0]).ensure_demo(c)
    gate = gate_for(parts, body)
    access.allow(c, gate)
    signature = digest(packed([method, path, body]))
    old = receipt(c, key)
    if old:
        if signature != old["fingerprint"]:
            raise Problem(409, "KEY_CONFLICT", "Ключ уже использован для другого действия.")
        return json.loads(old["result"])
    if c.operations and path == "backups" and method == "POST":
        from .bot_ops_safety import save

        result = {"ok": True, **save(c, body, enabled=True, key=key)}
    else:
        result = {"ok": True, **command(c, method, parts, body)}
    if path == "training/reset" and result.get("fresh"):
        # The new scenario has no old sessions or account records.
        return result
    c.sql(
        "INSERT INTO operation_results VALUES(?,?,?,?,?,?)",
        c.uid,
        key,
        signature,
        gate,
        packed(result),
        c.now,
    )
    if role and path == "me/preferences":
        # A replay returns above. It must not replace a more recent selection.
        role.start = body["start"]
    return result
