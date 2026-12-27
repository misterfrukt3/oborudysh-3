"""Границы HTML maxlength в реальных транзакциях на локальных временных БД."""

from test_reports import db as db
from test_talk import local as local

from app.reports_delivery import splits


def exact(limit):
    return "🎥" * (limit // 2)


def too_long(limit):
    # Один лишний символ, пробел после текста, перенос и буква, которую NFC сожмёт до одной.
    return (
        "я" * (limit - 1) + "🎥",
        exact(limit) + " ",
        "а" * (limit - 1) + "\r\n",
        "а" * (limit - 1) + "е\u0308",
    )


def test_appeal_reply_rating_reopen_and_broadcast(local):
    for text in too_long(1600):
        local.call("member", "ask", {"topic": "other", "confirm": True, "text": text}, status=422)
        local.call("senior", "broadcasts", {"mode": "all", "text": text}, status=422)
    assert not local.call("member")["items"]
    assert not local.call("senior", "broadcasts")["history"]

    n = local.ask(text=exact(1600))
    assert local.call("admin", n)["messages"][0]["text"] == exact(1600)
    local.call("admin", n, {"action": "send", "version": 1, "text": exact(1600) + "я"}, status=422)
    local.action("admin", n, "send", text=exact(1600))
    assert [m["text"] for m in local.call("member", n)["messages"]] == [exact(1600)] * 2
    local.action("admin", n, "close")
    closed = local.call("member", n)
    rate = {"action": "rate", "solved": False, "version": closed["version"]}
    for text in too_long(400):
        local.call("member", n, {**rate, "comment": text}, status=422)
    local.call("member", n, {**rate, "comment": exact(400)})
    assert local.call("member", n)["rating"]["comment"] == exact(400)
    retry = {"version": closed["version"], "action": "continue"}
    local.call("member", n, {**retry, "text": " " + exact(1600)}, status=422)
    assert local.call("member", n)["closed"]
    local.call("member", n, {**retry, "text": exact(1600)})
    assert not local.call("member", n)["closed"]

    batch = local.call("senior", "broadcasts", {"mode": "all", "text": exact(1600)})
    preview = local.call("senior", f"broadcasts/{batch['number']}")
    assert preview["text"] == exact(1600) and not preview["sent"]


def test_booking_chat_and_private_note(local):
    path = f"chat/{local.booking()}"
    for who, action in (("member", "send"), ("admin", "note")):
        before = local.call(who, path)
        req = {"action": action, "version": before["version"], "photos": [2]}
        for text in too_long(1000):
            local.call(who, path, {**req, "text": text}, status=422)
        assert local.call(who, path) == before
        local.call(who, path, {**req, "text": exact(1000)})
        assert local.call(who, path)["messages"][-1]["text"] == exact(1000)
    assert len(local.call("member", path)["messages"]) == 1
    assert len(local.call("admin", path)["messages"]) == 2


def test_template_and_category_change_is_atomic(local):
    cfg = local.call("senior", "settings")
    cfg.pop("team")
    cfg["templates"] = [exact(1000)]
    category = cfg["categories"][0]
    category["title"] = exact(80)
    for text in too_long(1000):
        local.call("senior", "settings", {**cfg, "templates": [text]}, method="PUT", status=422)
    for text in too_long(80):
        category["title"] = text
        local.call("senior", "settings", cfg, method="PUT", status=422)
    category["title"] = exact(80)
    local.call("senior", "settings", cfg, method="PUT")
    saved = local.call("senior", "settings")
    assert saved["categories"][0]["title"] == exact(80)
    assert saved["templates"] == [exact(1000)]


def test_queries_are_checked_before_trimming(local, db):
    local.ask(text=exact(100))
    for value, status in ((exact(100), None), (exact(100) + " ", 422), ("а" * 99 + "🎥", 422)):
        query = value.encode().hex()
        result = local.call("member", "find/" + query, status=status)
        db.request("senior", f"scores/export/{query}/-/-/-/-", status=status)
        if not status:
            assert len(result["items"]) == 1
    stats = "stats/overview/2027-01-01/2027-01-31/all/"
    fits = exact(120).encode().hex()
    over = (exact(120) + " ").encode().hex()
    db.request("senior", stats + fits + "/" + fits)
    for scope in (over + "/-", "-/" + over):
        db.request("senior", stats + scope, status=422)


def test_reminders_keep_the_full_message(db):
    cfg = db.request("senior", "reminders")
    data = cfg["data"].copy()
    for field, limit in (("template", 350), ("instruction626", 500), ("instruction628", 500)):
        for text in too_long(limit):
            req = {"version": cfg["version"], "data": {**data, field: text}}
            db.request("senior", "reminders", req, method="PUT", status=422)
        data[field] = exact(limit)
    db.config("senior", "reminders", **data)
    assert db.request("senior", "reminders")["data"] == data


def test_score_correction_preserves_the_reason_and_does_not_duplicate_points(db):
    n = db.booking("626")
    db.change(n, status="closed", closed_at=db.now, data={"actualOpener": db.ids["admin"]})
    original = db.request("senior", "scores")["rows"][0]
    change = {"id": original["id"], "amount": -1}
    for text in too_long(500):
        db.request("senior", "correction", {**change, "reason": text}, status=422)
    db.request("senior", "correction", {**change, "reason": exact(500)})
    assert db.sql("SELECT amount,reason FROM report_scores WHERE kind='correction'") == [
        (-1, exact(500))
    ]


def test_digest_parts_include_group_and_text_in_utf16_units():
    first = {"group": "🎥", "text": exact(1738)}
    second = first.copy()
    assert list(splits([first, second])) == [[first, second]]
    second["text"] += "я"
    assert list(splits([first, second])) == [[first], [second]]
