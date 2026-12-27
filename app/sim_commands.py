"""Private, local command simulator. No Bot API, external chat identifiers or arbitrary routes."""

from . import access, booking_core, directory, people, registration, reports, safety
from .common import hidden, only

# The only rooms that the local simulator knows. Never accept a Telegram chat ID from the caller.
ROOMS = {"group": "-80101", "channel": "-80102"}
PUBLIC = ("start", "chatid", "forward")
ADMIN = ("test", "digest")
SENIOR = ("checks", "backup", "membersync", "scorestatus", "scoresync")


def ensure_demo(c):
    if not c.demo or c.one("SELECT 1 FROM test_owner UNION ALL SELECT 1 FROM test_guests"):
        hidden()


def gate(parts, b):
    name = parts[0] if parts else ""
    if name in SENIOR or name == "publish":
        return "senior"
    if name in ADMIN:
        return "admin"
    return "session"


def start(c, target):
    """Validate a typed link as the caller. The destination repeats its own regular access check."""
    kind, _, raw = target.partition("_")
    number = booking_core.key(raw)
    booking = None
    if kind == "talk":
        from .talk_core import thread

        if thread(c, number)["booking_id"]:
            hidden()
    elif kind == "work":
        booking = booking_core.booking(c, number)
    else:
        access.allow(c, "member", conceal=True)
        if kind in ("booking", "chat"):
            booking = booking_core.booking(c, number)
        elif kind == "amend":
            from .rental_views import details

            edit = details(c, number)
            if not edit["canEdit"]:
                hidden()
            booking = {"kind": edit["kind"], "ref_no": edit["displayNo"]}
        elif kind == "studio":
            if number not in (626, 628):
                hidden()
        elif kind == "model":
            from .stock import catalog

            if not any(item["id"] == number for item in catalog(c)):
                hidden()
        elif kind == "review":
            access.allow(c, "senior", conceal=True)
            registration.get_application(c, number)
        elif kind == "people":
            people.detail(c, number)
        elif kind == "problems":
            from .work_cases import queue

            access.allow(c, "admin", conceal=True)
            case = queue(c, number)
            booking = {"kind": case["bookingKind"], "ref_no": case["displayNo"]}
        else:
            hidden()
    result = {"route": f"{kind}/{number}", "message": "Ссылка доступна. Открой карточку в приложении."}
    if booking:
        result.update(
            bookingKind=booking["kind"],
            displayNo=booking["ref_no"],
            message=booking_core.booking_label(booking) + ". " + result["message"],
        )
    return result


def exchange(c):
    rows = reports.read(c, ["scorestatus"])["exchange"]
    return [
        {
            **{k: row[k] for k in ("kind", "last", "sent", "waiting", "error")},
            "lastError": row["errors"][0]["message"] if row["errors"] else None,
            "connection": "attention" if row["errors"] else "local",
        }
        for row in rows
    ]


def checks(c):
    data = reports.read(c, ["checks"])
    try:
        directory.read_sheet(c)
    except directory.SheetUnavailable as exc:
        data.update(tableAvailable=False, tableError=str(exc))
    else:
        data.update(tableAvailable=True, tableError=None)
    data["waiting"] += c.one(
        "SELECT count(*) FROM outbox WHERE delivered IS NULL AND discarded IS NULL"
    )[0]
    # The reports adapter tracks work and history in channel_sim. Only a retry after
    # a failed attempt is an availability issue, an ordinary queued row is expected.
    retrying = {
        r[0] for r in c.all("SELECT DISTINCT target FROM channel_sim WHERE sent IS NULL AND attempts>0")
    }
    for key, target in zip(("work", "history"), data["targets"], strict=True):
        target["retrying"] = key in retrying
    # This is a health summary. Details stay on the corresponding senior-only screens.
    return {
        **{
            k: data[k]
            for k in (
                "app",
                "db",
                "last",
                "table",
                "tableAvailable",
                "tableError",
                "targets",
                "waiting",
            )
        },
        "route": "deliveries",
    }


def read(c, parts):
    ensure_demo(c)
    access.allow(c, gate(parts, {}))
    match parts:
        case []:
            rights = access.rights(c)
            return {
                "commands": [
                    *PUBLIC,
                    *(ADMIN if rights["admin"] else ()),
                    *(SENIOR if rights["senior"] else ()),
                ]
            }
        case ["start"]:
            greeting = "Привет! Я Оборудыш 👋 Со мной ты можешь забронировать съёмочное оборудование и студии 626 и 628 Media BMSTU."
            if not c.me["verified"]:
                greeting += " Открой приложение и пройди регистрацию."
            return {"route": "entry", "message": greeting}
        case ["start", target]:
            return start(c, target)
        case ["chatid"] | ["chatid", "private"]:
            return {"chatId": str(c.me["telegram_id"])}
        case ["chatid" | "forward", room] if room in ROOMS:
            return {"chatId": ROOMS[room]}
        case ["forward", "hidden"]:
            return {"status": "hidden"}
        case ["test"]:
            return {"examples": reports.SAMPLES}
        case ["digest"] | ["digest", _]:
            return reports.read(c, parts)
        case ["backup"]:
            return safety.state(c)
        case ["checks"]:
            return checks(c)
        case ["scorestatus"]:
            return {"exchange": exchange(c), "route": "scores"}
    hidden()


def command(c, method, parts, b):
    ensure_demo(c)
    access.allow(c, gate(parts, b))
    if method != "POST":
        hidden()
    match parts:
        case ["test"] | ["digest"] | ["publish"]:
            outcome = reports.command(c, method, parts, b)
            return {**outcome, "route": "deliveries" if parts == ["publish"] else "inbox"}
        case ["membersync"]:
            only(b)
            result = directory.sync(c)
            return {"number": result.pop("run"), "route": "sync", **result}
        case ["scoresync"]:
            only(b)
            result = reports.command(c, method, parts, {})
            number = c.audit(None, "Повтор учебного обмена", result)
            return {"number": number, "route": "scores", **result, "exchange": exchange(c)}
        case ["backup"]:
            only(b)
            result = safety.save(c, {})
            # safety.save records the successful validation in the same writer transaction.
            return {"number": c.one("SELECT last_insert_rowid()")[0], **result}
    hidden()
