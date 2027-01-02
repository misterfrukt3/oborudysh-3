"""08.09. Временная база, тестовые актёры и синтетические кадры без Telegram."""

import json
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_foundation import env as env
from test_recovery_migrations import old_pilot
from test_work import book, issue, photo, run, unit
from test_work import w as w

from app import bot_transport, reports_channel, store, work_media, work_retention
from app.common import iso
from app.http import STORE
from app.work_common import MOSCOW
from tools import recovery

SETTINGS = "/work/settings"
DAY = 86400


def stamp(at):
    return int(datetime.fromisoformat(at).replace(tzinfo=MOSCOW).timestamp())


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        ("2027-01-31 00:17:23", 1, "2027-02-28 00:17:23"),
        ("2027-12-31 23:59:59", 2, "2028-02-29 23:59:59"),
        ("2028-02-29 14:30:00", 12, "2029-02-28 14:30:00"),
        ("2027-03-01 01:10:00", 12, "2028-03-01 01:10:00"),
        ("2027-01-31 11:15:00", 120, "2037-01-31 11:15:00"),
    ],
)
def test_calendar_months_in_moscow(start, months, expected):
    assert work_retention.deadline(stamp(start), months) == stamp(expected)


async def change(actor, term):
    cfg = await actor.get(SETTINGS)
    update = {**cfg, "retentionMonths": term, "confirmShortening": term < cfg["retentionMonths"]}
    await actor.cmd(SETTINGS, update, method="PUT")


async def sweep(w):
    await w.app[STORE].call(work_media.tick)
    await w.app[STORE].snapshot(lambda c: work_retention.validate_expirations(c.db, c.now))


async def corrupted_copy(w, statement, *params):
    """Keep foreign keys valid but change one piece of evidence in a rolled-back transaction."""

    def check(c):
        c.sql("SAVEPOINT broken")
        try:
            assert c.sql(statement, *params).rowcount == 1
            assert not c.all("PRAGMA foreign_key_check")
            with pytest.raises(ValueError, match="Фото"):
                work_retention.validate_expirations(c.db, c.now)
        finally:
            c.sql("ROLLBACK TO broken")
            c.sql("RELEASE broken")

    await w.app[STORE].call(check)


async def test_senior_only_confirmation_conflict_receipt_and_previous_clients(w):
    cfg = await w.senior.get(SETTINGS)
    assert cfg["retentionMonths"] == 12
    update = {**cfg, "retentionMonths": 1}
    for visitor in [w.user, w.admin]:
        await visitor.get(SETTINGS, 403)
        await visitor.cmd(SETTINGS, {**update, "confirmShortening": True}, 403, method="PUT")
    for term in [True, 0, -1, 121, None, "12", 1.5]:
        invalid = {**update, "retentionMonths": term, "confirmShortening": True}
        await w.senior.cmd(SETTINGS, invalid, 422, method="PUT")
    for extra in [{}, {"confirmShortening": False}, {"confirmShortening": 1}]:
        await w.senior.cmd(SETTINGS, {**update, **extra}, 422, method="PUT")
    assert await w.senior.get(SETTINGS) == cfg
    key = uuid4().hex
    body = {**update, "confirmShortening": True}
    first = await w.senior.cmd(SETTINGS, body, method="PUT", key=key)
    assert await w.senior.cmd(SETTINGS, body, method="PUT", key=key) == first
    other = await w.actor("second")
    await other.cmd(SETTINGS, {**cfg, "retentionMonths": 120}, 409, method="PUT")
    current = await other.get(SETTINGS)
    assert current == {**update, "version": cfg["version"] + 1}
    previous = {k: v for k, v in current.items() if k != "retentionMonths"}
    await other.cmd(SETTINGS, {**previous, "maximum": 3}, method="PUT")
    assert (await other.get(SETTINGS))["retentionMonths"] == 1
    log = "SELECT {field} FROM audit WHERE json_extract(detail,'$.retentionMonths') IS NOT NULL"
    assert await w.scalar(log.format(field="count(*)")) == 1
    assert await w.scalar(log.format(field="actor")) == w.senior.uid
    audit = json.loads(await w.scalar(log.format(field="detail")))
    assert (audit["previousRetentionMonths"], audit["retentionMonths"]) == (12, 1)
    await change(other, 120)
    assert (await other.get(SETTINGS))["retentionMonths"] == 120


async def test_retroactive_term_uses_each_acceptance_while_remainder_is_held(w, monkeypatch):
    path = await issue(w)
    first = await photo(w.admin, path)
    w.now += 181
    at = w.now
    await run(w.admin, path, "receive", units=[6], photos=[first], note="Принят первый")
    # Срок действует и на старые сдачи. Лишь истёкшие снимки перестают открываться.
    end = work_retention.deadline(at, 1)
    w.now = end - 1
    reviewer = await w.actor("senior")
    await change(reviewer, 1)
    await sweep(w)
    assert (await reviewer.get(f"{path}/photos/{first}"))["id"] == first
    w.now = end
    await reviewer.get(f"{path}/photos/{first}", 404)
    line = (await reviewer.get(path))["log"][0]
    assert not line["photos"] and line["photosExpired"] and line["note"] == "Принят первый"
    assert await w.scalar("SELECT count(*) FROM work_photos") == 1  # GET без записи
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 0
    assert await w.scalar("SELECT started FROM work_expired_photos") == at
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL") == 1
    # Восстановление различает штатное истечение срока и обрыв привязки даже после его продления.
    await change(reviewer, 24)
    await reviewer.get(f"{path}/photos/{first}", 404)
    monkeypatch.setattr(recovery, "time", lambda: w.now)
    assert await w.app[STORE].snapshot(
        lambda c: recovery._photos(c.db, c.one("PRAGMA user_version")[0], 0)["attached"] == 0
    )
    second = await photo(reviewer, path)
    await run(reviewer, path, "receive", units=[7], photos=[second])
    await sweep(w)
    log = (await reviewer.get(path))["log"]
    assert log[0]["photos"] == [second] and log[1]["photosExpired"]
    assert await w.scalar("SELECT count(*) FROM work_expired_photos") == 1


async def test_self_submission_and_late_inspection_are_one_partial_return(w):
    path = await issue(w)
    await change(w.senior, 1)
    await run(w.admin, path, "permit", place="Рубка", until=iso(w.now + 600))
    first = await photo(w.user, path, "submit")
    w.now += 60
    await run(w.user, path, "submit", photos=[first])
    at = w.now
    w.now += 1800
    inspection = await photo(w.admin, path)
    await run(w.admin, path, "receive", units=[6], photos=[inspection])
    assert not (await w.admin.get(path))["submitted"]
    await run(w.admin, path, "permit", place="Рубка", until=iso(w.now + 600))
    next_picture = await photo(w.user, path, "submit")
    await run(w.user, path, "submit", photos=[next_picture])
    w.now = work_retention.deadline(at, 1)
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_expired_photos WHERE started=?", at) == 2
    assert await w.scalar("SELECT id FROM work_photos") == next_picture
    w.now += 1800
    await sweep(w)
    receiver = await w.actor("admin")
    assert (await receiver.get(path))["submittedPhotos"] == [next_picture]
    await run(receiver, path, "receive", units=[7])
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_expired_photos") == 3


async def test_failure_rolls_back_expiry_and_next_batch_keeps_history(w, monkeypatch):
    path = await issue(w)
    photos = [await photo(w.admin, path, color=color) for color in (20, 30)]
    await run(w.admin, path, "receive", units=[6], photos=photos)
    w.now = work_retention.deadline(w.now, 1)
    reviewer = await w.actor("senior")
    cfg = await reviewer.get(SETTINGS)
    await reviewer.cmd(SETTINGS, {**cfg, "retentionMonths": 1}, 422, method="PUT")
    await sweep(w)
    assert (await reviewer.get(path))["log"][0]["photos"] == photos
    await change(reviewer, 1)
    monkeypatch.setattr(work_retention, "BATCH", 1)

    def interrupt(c):
        work_media.tick(c)
        assert c.one("SELECT count(*) FROM work_expired_photos")[0] == 1
        raise RuntimeError("Прервано")

    with pytest.raises(RuntimeError, match="Прервано"):
        await w.app[STORE].call(interrupt)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 2
    assert not await w.scalar("SELECT count(*) FROM work_expired_photos")
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 1
    for pic in photos:
        await reviewer.get(f"{path}/photos/{pic}", 404)
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_expired_photos") == 2
    # Новая проблема с оставшейся вещью не превращает предыдущее истечение в потерю.
    w.now += 60
    current = await photo(reviewer, path)
    await run(
        reviewer,
        path,
        "receive",
        photos=[current],
        issues=[{"kind": "dirt", "unit": 7, "description": "Проверка"}],
    )
    await sweep(w)
    assert (await reviewer.get(path))["status"] == "problem"
    assert await w.scalar("SELECT id FROM work_photos") == current


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_studio_keeps_unchecked_photos_and_problem_until_final_decision(w, kind):
    path = await book(w, kind=kind)
    await change(w.senior, 1)
    pic = await photo(w.user, path, "submit")
    w.now += 120
    at = w.now
    await run(w.user, path, "submit", photos=[pic], note="Закончил")
    w.now = work_retention.deadline(at, 1)
    await sweep(w)
    reviewer = await w.actor("senior")
    assert (await reviewer.get(path))["submittedPhotos"] == [pic]
    closeup = await photo(reviewer, path, "studio")
    await run(
        reviewer, path, "studio", outcome="problem", effect="none", note="Проверка", photos=[closeup]
    )
    no = (await reviewer.get(path))["issues"][0]["id"]
    await run(reviewer, path, "resolve", case=no, revision=1, verdict="inspect", reason="Уточняем")
    await sweep(w)
    case = f"/work/problems/{no}"
    assert {x["id"] for x in (await reviewer.get(case))["photos"]} == {pic, closeup}
    w.now += 120
    await run(reviewer, path, "resolve", case=no, revision=2, verdict="clear", reason="Готово")
    assert not (await reviewer.get(case))["photos"]
    await sweep(w)
    assert await w.scalar("SELECT count(*) FROM work_expired_photos WHERE started=?", at) == 2
    await corrupted_copy(w, "UPDATE work_expired_photos SET removed=removed-60 WHERE photo=?", pic)
    await run(reviewer, path, "reopen", case=no, revision=3, reason="Повторно")
    await sweep(w)
    assert not (await reviewer.get(case))["photos"]
    assert (await reviewer.get(path))["log"][-1]["note"] == "Закончил"


async def test_linked_problem_protects_closed_booking_even_on_reopen(w):
    await change(w.senior, 1)
    a = await book(w, items={"3": 1})
    b = await book(w, w.other, items={"3": 1})
    await run(w.admin, a, "issue", units=[unit(6)])
    await run(w.admin, b, "issue", units=[unit(8)])
    pic = await photo(w.admin, a)
    await run(
        w.admin,
        a,
        "receive",
        photos=[pic],
        issues=[{"kind": "mismatch", "unit": 6, "number": 3, "description": "Предъявлен №3"}],
    )
    no = (await w.admin.get(b))["issues"][0]["id"]
    await run(w.other, b, "handover", case=(await w.other.get(b))["handovers"][0]["id"])
    assert (await w.admin.get(a))["status"] == "closed"
    await run(w.senior, b, "resolve", case=no, revision=1, verdict="clear", reason="Проверено")
    await run(w.senior, b, "reopen", case=no, revision=2, reason="Сверяем")
    w.now = work_retention.deadline(w.now, 1)
    reviewer = await w.actor("senior")
    await sweep(w)
    assert (await reviewer.get(f"{a}/photos/{pic}"))["id"] == pic
    case = f"/work/problems/{no}"
    assert [x["id"] for x in (await reviewer.get(case))["photos"]] == [pic]
    w.now += 120
    await run(reviewer, b, "resolve", case=no, revision=3, verdict="clear", reason="Сверено")
    await sweep(w)
    await reviewer.get(f"{a}/photos/{pic}", 404)
    # A was already closed. At this earlier point the associated case in B was still open.
    await corrupted_copy(w, "UPDATE work_expired_photos SET removed=removed-60 WHERE photo=?", pic)
    w.now += 60
    await run(reviewer, b, "reopen", case=no, revision=4, reason="Обращение после истечения")
    await sweep(w)


@pytest.mark.parametrize("event", ["issue", "exchange"])
async def test_condition_follows_handover_without_disclosing_original_booking(w, event):
    a = await book(w, items={"3": 1})
    b = await book(w, w.other, items={"3": 1})
    await run(w.admin, b, "issue", units=[unit(8)])
    if event == "exchange":
        await run(w.admin, a, "issue", units=[unit(7)])
        old = {"old": 7}
        views = [await photo(w.admin, a, event, **old)]
    else:
        old, views = {}, []
    outgoing = await photo(w.admin, a, event, color=11, **old)
    await run(
        w.admin,
        a,
        event,
        **old,
        photos=[*views, outgoing],
        units=[{**unit(6), "condition": "След на корпусе", "photo": outgoing}],
    )
    await run(
        w.admin,
        a,
        "receive",
        photos=[await photo(w.admin, a)],
        issues=[{"kind": "mismatch", "unit": 6, "number": 3, "description": "Предъявлен №3"}],
    )
    no = (await w.admin.get(b))["issues"][0]["id"]
    await run(w.other, b, "handover", case=(await w.other.get(b))["handovers"][0]["id"])
    await run(w.senior, b, "resolve", case=no, revision=1, verdict="clear", reason="Сверено")
    assert (await w.admin.get(a))["status"] == "closed"
    w.now += 366 * DAY
    await sweep(w)
    senior = await w.actor("senior")
    current = await w.actor("head")
    assert (await senior.get(f"{a}/photos/{outgoing}"))["id"] == outgoing
    await current.get(f"{a}/photos/{outgoing}", 404)
    await current.get(f"{b}/photos/{outgoing}", 404)
    await corrupted_copy(w, "DELETE FROM work_photos WHERE id=?", outgoing)
    await run(
        senior,
        b,
        "receive",
        photos=[await photo(senior, b)],
        issues=[{"kind": "dirt", "unit": 6, "description": "Следы на корпусе"}],
    )
    await sweep(w)
    assert (await senior.get(f"{a}/photos/{outgoing}"))["id"] == outgoing
    await corrupted_copy(w, "DELETE FROM work_photos WHERE id=?", outgoing)
    report = next(x for x in (await senior.get(b))["issues"] if x["id"] != no)
    await run(senior, b, "resolve", case=report["id"], revision=1, verdict="clear", reason="Готово")
    await sweep(w)
    await senior.get(f"{a}/photos/{outgoing}", 404)


async def test_exchange_keeps_condition_frame_for_new_holder_and_expired_receipt_separate(w):
    path = await issue(w)
    await change(w.senior, 1)
    overview = await photo(w.admin, path, "exchange", old=6)
    outgoing = await photo(w.admin, path, "exchange", old=6, color=11)
    await run(
        w.admin,
        path,
        "exchange",
        old=6,
        photos=[overview, outgoing],
        units=[{**unit(8), "condition": "След на корпусе", "photo": outgoing}],
    )
    draft = await photo(w.admin, path)
    w.now += 7 * DAY
    await sweep(w)
    assert not await w.scalar("SELECT count(*) FROM work_photos WHERE id=?", draft)
    w.now = work_retention.deadline(w.now - 7 * DAY, 1)
    await sweep(w)
    assert await w.scalar("SELECT photo FROM work_expired_photos") == overview
    user = await w.actor("member")
    assert (await user.get(f"{path}/photos/{outgoing}"))["id"] == outgoing
    assert (await (await w.actor("admin")).get(path))["log"][0]["photos"] == [outgoing]


async def test_accessory_starts_its_own_term(w):
    path = await issue(w)
    await change(w.senior, 1)
    original = await photo(w.admin, path)
    await run(
        w.admin,
        path,
        "receive",
        units=[7],
        photos=[original],
        issues=[{"kind": "incomplete", "unit": 6, "description": "Нет чехла", "location": "Рубка"}],
    )
    no = (await w.admin.get(path))["issues"][0]["id"]
    start = w.now
    w.now += 1000
    extra = await photo(w.admin, path, "part")
    await run(w.admin, path, "part", case=no, photos=[extra])
    await run(w.senior, path, "resolve", case=no, revision=2, verdict="clear", reason="Проверено")
    w.now = work_retention.deadline(start, 1)
    await sweep(w)
    assert await w.scalar("SELECT id FROM work_photos") == extra
    w.now += 1000
    await sweep(w)
    assert not await w.scalar("SELECT count(*) FROM work_photos")


async def test_history_does_not_publish_expired_frame_before_or_after_sweep(w):
    path = await issue(w)
    await change(w.senior, 1)
    pic = await photo(w.admin, path)
    await run(w.admin, path, "receive", units=[6, 7], photos=[pic])
    key = f"photo:{path.split('/')[-1]}:{pic}"

    def render(c):
        # Имитация только закрытого канала. Сетевой транспорт не создаётся.
        c.links = SimpleNamespace(history=-99)
        reports_channel.history(c)
        return bot_transport.render_history(c, {"chat": -99}, {"key": key})

    w.now = work_retention.deadline(w.now, 1) - 1
    assert (await w.app[STORE].call(render))["photo"]
    w.now += 1
    assert await w.app[STORE].call(render) is None
    await sweep(w)
    assert await w.app[STORE].call(render) is None
    assert await w.scalar("SELECT sent FROM channel_sim WHERE event_key=?", key) is None


async def test_expiry_leaves_delivered_history_and_message_receipt_intact(w):
    path = await issue(w)
    await change(w.senior, 1)
    pic = await photo(w.admin, path)
    await run(w.admin, path, "receive", units=[6, 7], photos=[pic])
    key = f"photo:{path.split('/')[-1]}:{pic}"
    await w.app[STORE].call(reports_channel.history)
    await w.app[STORE].call(reports_channel.history)

    def simulate(c):
        c.sql(
            """INSERT INTO bot_delivery(code,kind,chat,gate,body,created,status,sent,message)
               VALUES(?,'history',-99,'channel','{}',?,'sent',?,13)""",
            "event:" + key,
            c.now,
            c.now,
        )

    def receipts(c):
        return (
            tuple(c.one("SELECT * FROM channel_sim WHERE event_key=?", key)),
            tuple(c.one("SELECT * FROM bot_delivery WHERE code=?", "event:" + key)),
            c.one("SELECT count(*) FROM bot_delivery")[0],
        )

    await w.app[STORE].call(simulate)
    before = await w.app[STORE].snapshot(receipts)
    w.now = work_retention.deadline(w.now, 1)
    await sweep(w)
    assert not await w.scalar("SELECT count(*) FROM work_photos")
    assert await w.app[STORE].snapshot(receipts) == before


def test_upgrade_preserves_existing_rows_and_validates_actual_deadline(tmp_path, monkeypatch):
    path = old_pilot(tmp_path, monkeypatch, 30)
    uptake = stamp("2027-03-01 01:10:00")
    expiry = stamp("2028-03-01 01:10:00")
    with closing(store.connect(path)) as db:
        db.execute("UPDATE work_config SET version=7,maximum=8")
        db.execute("UPDATE work_events SET at=?", (uptake,))
        db.execute("UPDATE work_photos SET added=?", (uptake - 2 * DAY,))
        db.execute("UPDATE bookings SET closed_at=?", (uptake,))
    with closing(store.Store(path, demo=True, clock=lambda: expiry - 1)) as pilot:
        cfg = pilot.run(work_media.config)
        assert cfg["version"] == 7 and cfg["maximum"] == 8 and cfg["retentionMonths"] == 12
        pilot.run(work_media.tick)
        assert pilot.run(lambda c: c.one("SELECT count(*) FROM work_photos")[0]) == 1
        pilot.clock = lambda: expiry
        pilot.run(work_media.tick)
        pilot.run(lambda c: work_retention.validate_expirations(c.db, c.now))
        for mutation in [
            "UPDATE work_expired_photos SET started=started-1",
            "UPDATE work_expired_photos SET photo=42",
            "UPDATE work_expired_photos SET months=13",
            "UPDATE work_expired_photos SET removed=removed+1",
            "DELETE FROM work_retention",
        ]:
            with closing(store.connect(path)) as db:
                db.execute("BEGIN")
                db.execute(mutation)
                with pytest.raises(ValueError):
                    work_retention.validate_expirations(db, expiry)
                db.rollback()
