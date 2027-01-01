"""Напоминания по актуальным назначениям с проверкой перед каждой отправкой."""

import json
from collections import defaultdict

from . import access, schedule, stock_engine
from .booking_core import assigned, merge_notice, name
from .common import digest
from .rental_actions import legacy_correction_hint
from .reports_channel import contact, models
from .reports_config import VISITS, clock, date_id, options, reminder_time, render
from .reports_delivery import deliver, expire, reserved, seen
from .reports_digest import (
    PERIODS,
    after_approval,
    common,
    describe,
    doc,
    entry,
    held,
    hm,
    line,
    personal,
    personal_actions,
    ref,
    snapshot,
    task_line,
)
from .schedule import DAY, fmt, midnight, moscow


def active(c, due, until, changed=0):
    return changed <= due <= c.now < min(until, due + 3600)


def add(groups, uid, mode, key, item, *, group=""):
    item["events"] = [key]
    item["key"] = key
    groups[uid, mode, group].append(item)


def flush(c, groups):
    for (uid, mode, group), items in groups.items():
        items = [x for x in items if not seen(c, x["key"])]
        if not items:
            continue
        # A failed group keeps its original key even if a transferred visit disappears.
        runs = defaultdict(list)
        for item in items:
            old = c.one(
                """SELECT p.run FROM report_parts p, json_each(p.keys_json) k
                WHERE p.state IN ('waiting','check') AND json_extract(k.value,'$.id')=? LIMIT 1""",
                item["key"],
            )
            runs[old[0] if old else ""].append(item)
        for run, part in runs.items():
            body = doc("Напоминание" if len(part) == 1 else "Напоминания", c.now, "", "")
            body["items"] = part
            key = run or mode + ":" + digest(str((uid, group, [x["key"] for x in part])))
            deliver(c, mode, uid, body, run=key, audience="member" if mode == "owner" else "admin")


def admin_visits(c, s, uid, opt, groups):
    cfg = opt["data"]
    due_items = {}
    for a in personal_actions(s, uid):
        if a["action"] not in VISITS:
            continue
        for rule in cfg["visits"][a["action"]]:
            due = reminder_time(a["at"], rule)
            if not due or not active(c, due, a["at"], opt["updated"]):
                continue
            n = a["row"]["id"]
            if c.one(
                """SELECT 1 FROM booking_events WHERE booking_id=? AND at>? AND
              (json_extract(detail,'$.changes.'||?) IS NOT NULL OR json_extract(detail,'$.changes.curator') IS NOT NULL
              OR json_extract(detail,'$.changes.'||?) IS NOT NULL)""",
                n,
                due,
                a["slot"],
                "starts" if a["slot"] == "opener" else "ends",
            ):
                continue
            key = f"visit:{uid}:{a['key']}:{a['at']}:{due}"
            if not seen(c, key):
                due_items.setdefault(a["key"], (a, []))[1].append(key)
    for period in PERIODS:
        due = midnight(c.now) + clock(cfg[period + "Time"])
        if not cfg[period] or not active(c, due, midnight(c.now) + DAY, opt["updated"]):
            continue
        body = personal(c, s, uid, period, cfg)
        for item in body["items"]:
            if item["key"] in due_items:
                matching = [
                    k
                    for k in due_items[item["key"]][1]
                    if k.endswith(":" + str(due)) and not seen(c, k)
                ]
                if matching:
                    item["events"] = matching
        deliver(c, "personal", uid, body, run=f"personal:{period}:{uid}:{date_id(c.now)}", due=due)
    for a, keys in due_items.values():
        for key in keys:
            if reserved(c, key):
                continue
            item = task_line(c, a, midnight(c.now), "Предстоит визит")
            add(groups, uid, "visit", key, item, group="" if cfg["group"] else key)


def heading(c, row, cfg, slot, at):
    return render(
        cfg, name(c, row["user_id"]) or "Привет", ref(row), fmt(at), contact(c, assigned(row, slot))
    )


def start_text(c, row, cfg):
    """The opening reminder belongs to the confirmed room and appointment."""
    text = heading(c, row, cfg, "opener", row["starts"]) + " " + row["title"] + "."
    if row["kind"] != "equipment":
        rule = schedule.settings(c)[row["kind"]]
        data = json.loads(row["data"])
        receiver = contact(c, assigned(row, "receiver"))
        text += f" До {hm(row['ends'])}. Приём · {receiver}. {rule['location']}. {rule['instructions']}"
        if data.get("needs"):
            text += "\nДополнительно · " + ", ".join(data["needs"])
            if data.get("assistance"):
                text += " · " + data["assistance"]
    return text


def risk(c, s, row, ready):
    """Recheck the current composition and spare units, including on delivery retry."""
    latest = max(ready.values())
    for nxt in s["rows"]:
        if (
            nxt["kind"] != "equipment"
            or nxt["status"] not in ("approved", "pending")
            or nxt["id"] == row["id"]
            or nxt["ends"] <= c.now
        ):
            continue
        at = max(nxt["starts"], c.now)
        if at >= latest:
            continue
        fields = json.loads(nxt["items"])
        for mid in fields:
            if at >= ready.get(mid, 0):
                continue
            model = stock_engine.models(c, int(mid))
            if not model:
                continue
            need = stock_engine.demand(c, at, at + 60, nxt["id"], int(mid))
            free = stock_engine.stock_intervals(model[0], need, at, at + 60)
            if min(t["available"] for t in free) < fields[mid]:
                yield nxt, mid
                break


def delay_notices(c, s, staff_opts, groups):
    # Сдача снимает претензию к автору. Занятость номера до приёма остаётся.
    sources = {}
    ready = defaultdict(dict)
    for row in s["rows"]:
        if row["kind"] != "equipment" or not row["held"]:
            continue
        eta = 0 if row["status"] == "returned" else row["extra"].get("eta") or 0
        if c.now < row["ends"] and eta <= row["ends"]:
            continue
        n = row["id"]
        sources[n] = row
        for item in row["held"]:
            ready[n][str(item["model_id"])] = max(c.now, eta) + stock_engine.PREP
    # Между двумя проверками сотрудник мог принять часть выдачи или закрыть её
    # целиком. В прогноз входит только действующий остаток подготовки.
    for receipt in c.all(
        f"""SELECT b.id,b.kind,b.ref_no,b.receiver,b.curator,b.status,
                   u.model_id,max(h.received) AS received
            FROM holdings h JOIN bookings b ON b.id=h.booking_id JOIN units u ON u.id=h.unit_id
            WHERE h.received>? AND h.received>b.ends AND b.kind='equipment' AND {stock_engine.ELIGIBLE}
            GROUP BY h.booking_id,u.model_id""",
        c.now - stock_engine.PREP,
    ):
        n = receipt["id"]
        sources.setdefault(n, dict(receipt))
        ready[n].setdefault(str(receipt["model_id"]), receipt["received"] + stock_engine.PREP)
    threatened = set()
    notified = set()
    for n, row in sources.items():
        waiting = {str(item["model_id"]) for item in row.get("held", [])}
        for nxt, mid in risk(c, s, row, ready[n]):
            threatened.add(n)
            key = f"risk:{n}:{nxt['id']}:{nxt['starts']}"
            text = (
                f"{ref(nxt)} · выдача {fmt(nxt['starts'])} под угрозой. На подготовку нужно 30 минут."
            )
            if mid not in waiting:
                detail = f"Техника по заявке «{ref(row)}» принята и ещё на подготовке."
            elif row["status"] == "returned":
                detail = f"Автор сообщил о сдаче по заявке «{ref(row)}». Нужен приём."
            else:
                detail = f"Ожидается возврат по заявке «{ref(row)}»."
            for owner in {assigned(row, "receiver"), nxt["owners"]["opener"]} - {None}:
                if owner in staff_opts and "delay" in staff_opts[owner]["data"]["events"]:
                    add(
                        groups,
                        owner,
                        "event",
                        key + ":" + str(owner),
                        line(c, nxt, key, "Возможна задержка", text + " " + detail),
                    )
            # Заявителю достаточно одной подсказки без номеров чужих броней.
            holder_key = f"risk:{nxt['id']}:{nxt['starts']}:holder"
            if holder_key in notified or seen(c, key + ":holder"):
                continue
            if access.rights(c, c.user(nxt["user_id"]))["member"]:
                notified.add(holder_key)
                add(
                    groups,
                    nxt["user_id"],
                    "owner",
                    holder_key,
                    entry(
                        holder_key,
                        "Возможна задержка",
                        text,
                        f"booking/{nxt['id']}",
                        number=nxt["id"],
                        displayNo=nxt["ref_no"],
                        kind=nxt["kind"],
                        version=nxt["version"],
                    ),
                )
    return threatened


def owner_notices(c, row, opt, staff_opts, groups, threatened, *, studio_closed=False):
    n = row["id"]
    cfg = opt["data"]
    starts = row["starts"]
    ends = row["ends"]
    gear = row["kind"] == "equipment"
    data = row["extra"]
    uid = row["user_id"]
    status = row["status"]
    receiver = row["owners"]["receiver"]
    member = access.rights(c, c.user(uid))["member"]

    def message(action, group, text, time, **kwargs):
        if not member:
            return
        key = f"owner:{n}:{action}:{time}"
        if (
            action == "start"
            and c.links
            and c.one(
                """SELECT 1 FROM bot_delivery WHERE kind='notice'
               AND status IN ('waiting','sending','check') AND owner=?
               AND json_extract(body,'$.reminder.key')=? LIMIT 1""",
                uid,
                key,
            )
        ):
            return
        if not seen(c, key):
            add(
                groups,
                uid,
                "owner",
                key,
                entry(
                    key,
                    group,
                    text,
                    f"booking/{n}",
                    number=n,
                    displayNo=row["ref_no"],
                    kind=row["kind"],
                    chat=f"chat/{n}",
                    version=row["version"],
                    **kwargs,
                ),
            )

    if status == "approved" and starts > c.now and not studio_closed:
        interval = cfg["pickup" if gear else "studio"]
        due = starts - interval * 60
        # Approval inside the last hour is combined with this reminder.
        approved = row["approved_at"] or row["created"]
        if interval and active(c, max(due, approved), starts, opt["updated"]):
            text = start_text(c, row, cfg)
            message(
                "start",
                "Согласовано · скоро начало" if approved >= due else "Скоро начало",
                text,
                starts,
                arrival=True,
                rules=row["kind"] if not gear else None,
            )
    if gear and status in ("issued", "problem") and row["held"]:
        due_text = heading(c, row, cfg, "receiver", ends) + " На руках · " + describe(row["held"]) + "."
        issued = row["issue_at"] or row["starts"]
        for minutes in set((cfg["returnDay"], cfg["returnHour"])) - {0}:
            due = ends - minutes * 60
            if issued < due and active(c, due, ends, opt["updated"]):
                message(
                    "return" + str(minutes),
                    "Срок возврата",
                    due_text,
                    ends,
                    detail=f"work/{n}",
                    delay=status == "issued",
                )
        forecast = data.get("eta")
        if row["late"]:
            if receiver and n not in threatened and "delay" in staff_opts[receiver]["data"]["events"]:
                key = f"late:{n}:{receiver}:{ends}"
                text = f"{ref(row)} · {fmt(ends)} · {contact(c, uid)} · {describe(row['held'])}"
                if forecast:
                    text += " · Ожидается к " + fmt(forecast)
                add(
                    groups,
                    receiver,
                    "event",
                    key,
                    line(c, row, key, "Не вернули к сроку", text, chat=f"chat/{n}"),
                )
            if cfg["overdue"] and max(ends + cfg["delay"] * 60, forecast or 0) <= c.now:
                message(
                    "late",
                    "Уточни время возврата",
                    due_text,
                    ends,
                    detail=f"work/{n}",
                    delay=status == "issued",
                )
    if not gear and status in ("issued", "approved") and starts <= c.now and not row["submitted_at"]:
        due = ends - cfg["finish"] * 60
        now = ends <= c.now
        if (
            now
            and cfg["end"]
            and c.now < ends + 3600
            or not now
            and cfg["finish"]
            and active(c, due, ends, opt["updated"])
        ):
            message(
                "finish" if not now else "ended",
                "Пора сдать студию" if now else "Скоро завершение",
                heading(c, row, cfg, "receiver", ends) + " " + cfg["instruction" + row["kind"]],
                ends,
                detail=f"work/{n}",
                submit=True,
            )


def changes(c, delta, kind):
    text = []
    for field in ("kind", "starts", "ends", "items", "data"):
        if field not in delta:
            continue
        before, after = delta[field]
        if field == "data":
            before, after = (json.loads(v).get("needs", []) for v in (before, after))
            if before == after:
                continue
            before, after = (", ".join(v) or "без дополнительных потребностей" for v in (before, after))
        elif field == "items":
            before, after = (", ".join(models(c, json.loads(v))) or "нет" for v in (before, after))
        elif field != "kind":
            before, after = fmt(before), fmt(after)
        text.append(f"{before} → {after}")
    return ". ".join(text)


def receipt_actions(c, row, action, item, cfg):
    if action not in ("issue", "extra", "exchange"):
        return
    item["dispute"] = True
    if (
        action == "issue"
        and row["status"] == "issued"
        and row["issue_at"]
        and c.now < row["ends"]
        and any(
            minutes and row["ends"] - minutes * 60 == row["issue_at"]
            for minutes in (cfg["returnDay"], cfg["returnHour"])
        )
    ):
        item["text"] += " Приём · " + contact(c, assigned(row, "receiver")) + "."
        item.update(detail=f"work/{row['id']}", delay=True)


def events(c, s, staff_opts, groups, channel):
    for e in c.all(
        """SELECT b.*,e.id eid,e.event,e.actor,e.version ev_version,e.at,e.detail,w.event action
       FROM booking_events e JOIN bookings b ON b.id=e.booking_id
       LEFT JOIN work_events w ON w.booking_id=b.id AND w.version=e.version
       WHERE e.at>? AND e.version=b.version ORDER BY e.id""",
        c.now - 3600,
    ):
        n = e["id"]
        key = f"event:{e['eid']}"
        d = json.loads(e["detail"])
        data = json.loads(e["data"])
        delta = d.get("changes", {})
        status = e["status"]
        uid = e["user_id"]
        action = e["action"]
        targets = {assigned(e, k) for k in ("opener", "receiver")} - {None}
        staff_kind = "change"
        label = e["event"]
        text = ref(e) + " · " + label
        prefix = text
        if d.get("reason"):
            text += ". " + d["reason"]
        owner_prefix = text
        if d.get("summary"):
            text += ". " + d["summary"]
        if hint := legacy_correction_hint(c, e, studio_closed=False):
            text += ". " + hint
        elif e["due"]:
            text += ". До " + fmt(e["due"])
        altered = changes(c, delta, e["kind"])
        if altered:
            text += ". " + altered
        if action in ("issue", "extra", "receive", "exchange", "studio", "submit"):
            text += f". {fmt(e['at'])} · {name(c, e['actor'])}."
            if status == "issued":
                actual = held(c, n)
                text += (
                    f" На руках · {len(actual)} шт. · {describe(actual)}. Верни до {fmt(e['ends'])}."
                )
            elif status == "returned":
                text += " Снимки получены. Ожидается проверка."
            elif status == "problem":
                text += " Заявка пока не закрыта. Нужна проверка."
            elif status == "closed":
                text += " Проверка завершена. Закрыто."
        if status in ("approved", "pending"):
            text += (
                " Выдача или открытие · "
                + contact(c, assigned(e, "opener"))
                + ". Приём · "
                + contact(c, assigned(e, "receiver"))
                + "."
            )
        if status == "cancelled":
            staff_kind = "cancel"
        elif action == "submit":
            staff_kind = "photo"
            targets = {assigned(e, "receiver")}
        elif action == "eta" or e["event"] == "Прогноз прибытия":
            staff_kind = "delay"
            targets = {assigned(e, "receiver" if action == "eta" else "opener")}
            when = data.get("eta" if action == "eta" else "arrival")
            if when:
                text += " " + fmt(when)
        elif any(k in delta for k in ("curator", "opener", "receiver")):
            staff_kind = "assign"
            targets.update(delta[k][0] for k in ("curator", "opener", "receiver") if k in delta)
        repeat = (
            d.get("repeat")
            and status == "pending"
            and after_approval(c, e)
            or c.one(
                "SELECT 1 FROM work_reviews WHERE booking_id=? AND version=? AND state='pending'",
                n,
                e["version"],
            )
        )
        if repeat:
            staff_kind = "review"
            text += ". Ближайший срок · " + fmt(e["ends"] if e["issue_at"] else e["starts"])
            if e["kind"] == "equipment":
                targets = ({e["curator"]} & set(s["staff"])) - {uid}
            else:
                role = schedule.settings(c)[e["kind"]]["approval"]
                targets = {ident for ident, p in s["staff"].items() if p[role] and ident != uid}
            if not targets:
                body = doc("Нужно повторно согласовать", c.now, "orders/repeat", "Проверить изменения")
                body["items"] = [line(c, e, key, "Проверить изменения", text)]
                deliver(c, "attention", None, body, run=key + ":channel", due=e["at"])
        if c.links and label in ("Предложена передача", "Отказ от передачи коллеге"):
            # The invitation and the reply have dedicated recipients and buttons.
            targets.clear()
        if c.links and label == "Визиты приняты в рубке":
            # The desk has already collected each previous employee's visits into one notice.
            targets.difference_update(d.get("previous", {}).values())
        for ident in (targets & set(staff_opts)) - {uid}:
            opt = staff_opts[ident]
            if staff_kind not in opt["data"]["events"] or opt["updated"] > e["at"]:
                continue
            if ident == e["actor"] and not repeat:
                continue
            item = line(
                c,
                e,
                key,
                "Нужно повторно согласовать" if repeat else label,
                text,
                detail=f"work/{n}",
                chat=f"chat/{n}",
            )
            if merge_notice(c, e, ident, item, prefix=prefix):
                add(groups, ident, "event", key + ":" + str(ident), item)
        if (
            action == "eta"
            or e["event"] == "Прогноз прибытия"
            or status == "cancelled"
            and uid == e["actor"]
        ):
            continue
        if not access.rights(c, c.user(uid))["member"]:
            continue
        interval = channel["pickup" if e["kind"] == "equipment" else "studio"]
        if (
            d.get("approved")
            and interval
            and e["starts"] - interval * 60 <= e["at"] < e["starts"]
            and e["starts"] > c.now
        ):
            reminders = groups.get((uid, "owner", ""), [])
            for item in reminders:
                if item["key"] == f"owner:{n}:start:{e['starts']}":
                    if not merge_notice(c, e, uid, item):
                        reminders.remove(item)
                    break
            continue
        if repeat:
            text += " Заявка снова на рассмотрении."
        item = entry(
            key,
            "Статус заявки",
            text,
            f"booking/{n}",
            number=n,
            displayNo=e["ref_no"],
            kind=e["kind"],
            chat=f"chat/{n}",
            version=e["version"],
        )
        # The handover receipt already names the time, all the stickers and
        # the due time. Keep that single receipt when merging with its event.
        if action in ("issue", "extra", "exchange", "receive"):
            owner_prefix = item["text"]
        if merge_notice(c, e, uid, item, prefix=owner_prefix):
            receipt_actions(c, e, action, item, channel)
            add(groups, uid, "owner", key + ":owner", item)


def current(c, part):
    """Rebuild the scheduled message with today's rules before sending or retrying."""
    if part["mode"] in ("manual", "publish", "test"):
        return json.loads(part["body"])
    # Use the same scheduling decisions as tick, without advancing any live job.
    # The probe is scoped to this transaction, and deliver() only collects its candidate.
    c.report_probe = {"run": part["run"], "due": part["due"]}
    try:
        tick(c)
        candidate = c.report_probe.get("body")
    finally:
        del c.report_probe
    if not candidate:
        return None
    original = json.loads(part["body"])
    if not candidate["items"]:
        return original if all(i["key"] == "empty" for i in original["items"]) else None
    by_key = {i["key"]: i for i in candidate["items"]}
    return {**candidate, "items": [by_key[i["key"]] for i in original["items"] if i["key"] in by_key]}


def tick(c):
    from . import reports_alerts

    s = snapshot(c)
    channel = options(c, "channel")
    cfg = channel["data"]
    groups = defaultdict(list)
    if not hasattr(c, "report_probe"):
        c.report_live = set()
    staff_opts = {uid: options(c, "personal", uid) for uid in s["staff"]}
    for uid, opt in staff_opts.items():
        admin_visits(c, s, uid, opt, groups)
    threatened = delay_notices(c, s, staff_opts, groups)
    closed = schedule.closed_studio_bookings(c, s["rows"])
    for r in s["rows"]:
        if "owners" in r:
            owner_notices(
                c, r, channel, staff_opts, groups, threatened, studio_closed=r["id"] in closed
            )
    events(c, s, staff_opts, groups, cfg)
    reports_alerts.escalate(c, s["staff"])
    flush(c, groups)
    for period in PERIODS:
        due = midnight(c.now) + clock(cfg[period + "Time"])
        if cfg[period] and active(c, due, midnight(c.now) + DAY, channel["updated"]):
            body = common(c, s, period, automatic=True, config=cfg)
            deliver(c, "channel", None, body, run=f"channel:{period}:{date_id(c.now)}", due=due)
    monthly_due = midnight(c.now) + clock(cfg["monthlyTime"])
    if (
        cfg["monthly"]
        and moscow(c.now).day == 1
        and active(c, monthly_due, midnight(c.now) + DAY, channel["updated"])
    ):
        from .reports_stats import monthly

        people = (
            [None]
            if cfg["monthlyTarget"] == "channel"
            else [u for u, p in s["staff"].items() if p["senior"]]
        )
        for ident in people:
            key = f"monthly:{ident}:{date_id(c.now)}"
            if not c.one("SELECT 1 FROM report_runs WHERE key=? AND state='sent'", key):
                deliver(
                    c,
                    "monthly",
                    ident,
                    monthly(c),
                    run=key,
                    due=monthly_due,
                    audience="senior" if ident else "admin",
                )
    if hasattr(c, "report_probe"):
        return
    expire(c)
    c.sql("UPDATE report_health SET tick=?", c.now)
