"""Приёмка Б5.3 через HTTP. Только вымышленные актёры и снимки, временная БД."""

import asyncio
import base64
import struct
import zlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_foundation import env as env

from app import schedule, stock
from app.common import iso, packed
from app.http import STORE


def image(color=10):
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    payload = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + bytes((1, 2, color)) * 8) * 8))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


def unit(i):
    return {"id": i, "model": 3 if i >= 6 else 2, "number": i - (5 if i >= 6 else 2)}


async def book(env, user=None, *, kind="equipment", items=None, curator=True, offset=0):
    def create(c):
        return c.sql(
            """INSERT INTO bookings(user_id,kind,starts,ends,items,status,created,updated,title,org,
                 curator,opener,receiver,approved_by,approved_at,data) VALUES(?,?,?,?,?,'approved',?,?,
                 'Вечер кафедры','СО',?,?,?,?,?,?)""",
            (user or env.user).uid,
            kind,
            c.now + offset - 60,
            c.now + offset + 10800,
            packed((items or {"3": 2}) if kind == "equipment" else {}),
            c.now - 600,
            c.now - 600,
            env.admin.uid if curator else None,
            env.admin.uid if kind != "equipment" else None,
            env.tech.uid if kind != "equipment" else None,
            env.senior.uid,
            c.now - 300,
            packed({"needs": ["Белый фон"]} if kind != "equipment" else {}),
        ).lastrowid

    return "/work/" + str(await env.app[STORE].call(create))


@pytest.fixture
async def w(env):
    env.now = int(datetime(2027, 1, 5, 11, tzinfo=UTC).timestamp())
    env.admin, env.senior, env.user, env.tech, env.other = [
        await env.actor(key) for key in ("admin", "senior", "member", "tech", "head")
    ]
    return env


async def run(actor, path, action, status=200, **details):
    version = (await actor.get(path))["version"]
    return await actor.cmd(path, {"action": action, "version": version, **details}, status)


async def photo(actor, path, purpose="receive", color=10, status=200, *, old=None):
    version = (await actor.get(path))["version"]
    body = {"purpose": purpose, "image": image(color), "version": version}
    if old is not None:
        body["old"] = old
    result = await actor.cmd(path + "/photos", body, status)
    return result.get("number")


async def issue(w, units=(6, 7)):
    path = await book(w)
    await run(w.admin, path, "issue", units=list(map(unit, units)))
    return path


async def test_exact_unit_idempotency_and_conflict(w):
    a = await book(w)
    b = await book(w, w.other)
    await run(w.admin, a, "issue", 422, units=[unit(6), unit(6)])
    await run(w.tech, a, "issue", 403, units=[unit(6), unit(7)])
    await run(w.admin, a, "issue", 422, units=[unit(6)], title="Не то мероприятие")
    key = uuid4().hex
    cmd = {"action": "issue", "version": 1, "units": [unit(6), unit(7)]}
    one, two = await asyncio.gather(w.admin.cmd(a, cmd, key=key), w.admin.cmd(a, cmd, key=key))
    assert one == two
    error = await w.admin.cmd(b, cmd, 409)
    assert error["code"] == "UNIT_CHANGED" and "6" in error["fields"]
    assert (await w.admin.get(b))["status"] == "approved"
    assert await w.scalar("SELECT count(*) FROM holdings") == 2
    await w.other.get(a, 404)
    author = await w.user.get(a)
    assert author["status"] == "issued" and len(author["held"]) == 2 and not author["log"]
    assert "models" not in author and "blockers" not in author
    assert (await w.admin.get(b))["blockers"][0]["booking"] == one["number"]


async def test_personal_partial_return_preparation_and_custody(w):
    p = await issue(w)
    await run(w.admin, p, "receive", 422, units=[6])
    no = await photo(w.admin, p)
    await run(w.admin, p, "receive", 422, units=[], photos=[no])
    await run(w.senior, p, "receive", 422, units=[6], photos=[no])
    await run(w.admin, p, "receive", units=[6], photos=[no], note="Есть следы пыли")
    card = await w.admin.get(p)
    assert card["status"] == "issued" and [h["unit"] for h in card["held"]] == [7]
    assert card["issues"] == []
    await run(w.admin, p, "receive", 422, units=[7], photos=[no])

    def available(c):
        c.signed_in(w.admin.uid)
        return {u["id"] for u in stock.available_units(c, int(p.split("/")[-1]), 3)}

    w.now += 1799
    assert 6 not in await w.app[STORE].call(available)
    w.now += 1
    assert 6 in await w.app[STORE].call(available)
    await run(w.admin, p, "receive", units=[7], photos=[await photo(w.admin, p)])
    assert (await w.user.get(p))["status"] == "closed"
    await run(w.admin, p, "receive", 409, units=[7], photos=[no])


async def test_one_time_permission_guarded_at_submission(w):
    path = await issue(w)
    await photo(w.user, path, "submit", status=409)
    opts = {"place": "Рубка", "instruction": "Оставь на полке", "until": iso(w.now + 300)}
    await run(w.admin, path, "permit", **opts)
    pic = await photo(w.user, path, "submit")
    old = await w.user.get(path)
    await run(w.admin, path, "revoke")
    await w.user.cmd(path, {"action": "submit", "version": old["version"], "photos": [pic]}, 409)
    await run(w.user, path, "submit", 409, photos=[pic])
    await run(w.admin, path, "permit", **opts)
    w.now += 300
    await run(w.user, path, "submit", 409, photos=[pic])
    await run(w.senior, path, "permit", place="У стойки", until=iso(w.now + 600))
    assert (await w.user.get(path))["staged"]["submit"] == [pic]
    await run(w.user, path, "submit", photos=[pic], note="Камера на полке")
    submitted = w.now
    assert (await w.admin.get(path))["status"] == "returned"
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL") == 2
    w.now += 1800
    await run(w.admin, path, "receive", units=[6])
    assert await w.scalar("SELECT received FROM holdings WHERE unit_id=6") == w.now
    assert await w.scalar("SELECT at FROM work_events WHERE event='submit'") == submitted
    await run(w.user, path, "submit", 409, photos=[pic])
    assert not (await w.user.get(path))["permit"]


@pytest.mark.parametrize("kind", ["626", "628"])
async def test_studio_requires_author_and_separate_decision(w, kind):
    p = await book(w, kind=kind)
    await run(w.admin, p, "open")
    await run(w.senior, p, "studio", 409, outcome="accept")
    await photo(w.tech, p, "submit", status=403)
    await run(w.user, p, "submit", 422, photos=[])
    picture = await photo(w.user, p, "submit")
    other = await book(w, kind="626" if kind == "628" else "628")
    await run(w.user, other, "submit", 422, photos=[picture])
    await w.admin.get(f"{p}/photos/{picture}", 404)
    await run(w.user, p, "submit", photos=[picture], note="Закончил раньше")
    await w.admin.get(f"{p}/photos/{picture}")
    await run(w.admin, p, "studio", 403, outcome="accept")

    def end(c):
        return schedule.ranges(c, kind, schedule.midnight(c.now))[0][1:3]

    assert (await w.app[STORE].call(end))[0] > w.now
    w.now += 600
    await run(w.tech, p, "studio", outcome="note", note="Вернули стул")
    assert (await w.user.get(p))["status"] == "closed"
    assert await w.app[STORE].call(end) == (w.now, 900)
    assert (
        await w.scalar("SELECT json_extract(data,'$.actualReceiver') FROM bookings WHERE kind=?", kind)
        == w.tech.uid
    )


@pytest.mark.parametrize("old,new,expected", [(6, 8, False), (6, 3, True)])
async def test_exchange_atomic_model_review_only(w, old, new, expected):
    p = await issue(w)
    pic = await photo(w.admin, p, "exchange", old=old)
    await run(w.admin, p, "exchange", 409, old=old, units=[unit(7)], photos=[pic])
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL") == 2
    await run(w.admin, p, "exchange", old=old, units=[unit(new)], photos=[pic])
    card = await w.admin.get(p)
    assert card["reviewPending"] is expected
    assert {h["unit"] for h in card["held"]} == {7, new}
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NOT NULL") == 1
    assert await w.scalar("SELECT count(*) FROM bookings") == 1
    await run(w.admin, p, "receive", units=[new, 7], photos=[await photo(w.admin, p)])
    after = await w.admin.get(p)
    if expected:
        assert after["status"] == "problem" and not after["held"]
        await run(w.admin, p, "review", event=card["reviews"][0]["id"], accept=True)
    assert (await w.admin.get(p))["status"] == "closed"


async def test_initial_edits_and_extra_then_rejected(w):
    p = await book(w)
    await run(w.admin, p, "issue", units=[unit(6), unit(3)])
    card = await w.admin.get(p)
    assert not card["reviewPending"] and len(card["held"]) == 2
    await run(w.admin, p, "extra", units=[unit(8)])
    updated = await w.admin.get(p)
    event = updated["reviews"][0]["id"]
    await run(w.tech, p, "review", 403, event=event, accept=False, reason="Лишний")
    await run(w.admin, p, "review", 422, event=event, accept=False)
    await run(w.senior, p, "review", event=event, accept=False, reason="Верни лишний")
    assert len((await w.user.get(p))["held"]) == 3
    assert await w.scalar("SELECT count(*) FROM work_reviews WHERE state='declined'") == 1
    await run(w.senior, p, "review", 409, event=event, accept=True)


async def test_damage_blocks_only_affected_unit_repair_and_reopen(w):
    p = await issue(w)
    picture = await photo(w.admin, p)
    issue_data = {"unit": 6, "kind": "damage", "description": "Сломался разъём", "location": "Рубка"}
    await run(w.admin, p, "receive", 422, units=[7], issues=[issue_data], photos=[picture])
    closeup = await photo(w.admin, p, color=12)
    await run(
        w.admin,
        p,
        "receive",
        units=[7],
        issues=[{**issue_data, "photo": closeup}],
        photos=[picture, closeup],
    )
    card = await w.admin.get(p)
    assert card["status"] == "problem" and not card["held"]
    no = card["issues"][0]["id"]
    path = f"/work/problems/{no}"
    await w.user.get(path, 403)
    await w.user.get(f"{p}/photos/{picture}", 404)
    upcoming = await book(w, offset=3600)
    await book(w, items={"2": 1}, offset=3600)
    case = await w.tech.get(path)
    assert [a["id"] for a in case["affected"]] == [int(upcoming.split("/")[-1])]
    assert len(case["photos"]) == 2 and len(case["visits"]) == 1
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "fault"
    assert await w.scalar("SELECT state FROM units WHERE id=7") == "ready"
    args = {
        "case": no,
        "revision": case["revision"],
        "verdict": "repair",
        "reason": "Передано в мастерскую",
    }
    await run(w.admin, p, "resolve", 403, **args)
    await run(w.senior, p, "resolve", **args)
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "repair"
    assert (await w.admin.get(p))["status"] == "closed"
    await run(w.senior, p, "reopen", case=no, revision=2, reason="Найдена вторая деталь")
    assert len((await w.senior.get(path))["decisions"]) == 2
    await run(w.senior, p, "resolve", case=no, revision=3, verdict="minor", reason="Уточнение внесено")
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "repair"


async def test_missing_and_lost_are_not_partial_return(w):
    p = await issue(w)
    pic = await photo(w.admin, p)
    await run(
        w.admin,
        p,
        "receive",
        units=[7],
        issues=[{"kind": "missing", "unit": 6, "description": "Не нашли"}],
        photos=[pic],
    )
    card = await w.admin.get(p)
    assert [h["unit"] for h in card["held"]] == [6]
    no = card["issues"][0]["id"]
    await run(w.senior, p, "resolve", case=no, revision=1, verdict="inspect", reason="Ищем")
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL") == 1
    await run(w.senior, p, "resolve", case=no, revision=2, verdict="lost", reason="Поиск завершён")
    assert await w.scalar("SELECT missing FROM units WHERE id=6") == 1
    assert (await w.user.get(p))["status"] == "closed"


async def test_partial_accessory_not_lost_whole(w):
    p = await issue(w)
    await run(
        w.admin,
        p,
        "receive",
        units=[7],
        issues=[{"kind": "incomplete", "unit": 6, "description": "Нет чехла", "location": "Рубка"}],
        photos=[await photo(w.admin, p)],
    )
    no = (await w.admin.get(p))["issues"][0]["id"]
    await run(w.senior, p, "resolve", 422, case=no, revision=1, verdict="lost", reason="Потерян чехол")
    await run(w.senior, p, "resolve", 422, case=no, revision=1, verdict="clear", reason="Пока нет")
    await run(w.admin, p, "part", case=no, photos=[await photo(w.admin, p, "part")])
    await run(w.senior, p, "resolve", case=no, revision=2, verdict="clear", reason="Комплект полный")
    assert (await w.admin.get(p))["status"] == "closed"
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "ready"


@pytest.mark.parametrize("confirm", [True, False])
async def test_mismatch_across_two_holders_and_separate_decisions(w, confirm):
    a = await book(w, items={"3": 1})
    b = await book(w, w.other, items={"3": 1})
    previous = await photo(w.admin, a, "issue")
    await run(
        w.admin,
        a,
        "issue",
        units=[{**unit(6), "condition": "Сверено с первым держателем", "photo": previous}],
        photos=[previous],
    )
    await run(w.admin, b, "issue", units=[unit(8)])
    await run(
        w.admin,
        a,
        "receive",
        issues=[{"kind": "mismatch", "unit": 6, "number": 3, "description": "Предъявлен №3"}],
        photos=[await photo(w.admin, a)],
    )
    shown = (await w.user.get(a))["mismatches"]
    assert len(shown) == 1 and set(shown[0]) == {"name", "expected", "presented"}
    assert (shown[0]["expected"], shown[0]["presented"]) == (1, 3)
    first = await w.admin.get(a)
    second = await w.admin.get(b)
    assert len(first["held"]) == 1 and not second["held"]
    invite = (await w.other.get(b))["handovers"][0]
    assert set(invite) == {"id", "name", "number"}
    await w.other.get(a, 404)
    await w.user.get(b, 404)
    if confirm:
        await run(w.other, b, "handover", case=invite["id"])
        assert (await w.user.get(a))["status"] == "closed"
        current = (await w.other.get(b))["held"]
        assert [h["unit"] for h in current] == [6]
        assert not current[0]["photos"] and not current[0]["condition"]
        await w.other.get(f"{b}/photos/{previous}", 404)
        await w.other.get(f"{a}/photos/{previous}", 404)
        assert (await w.admin.get(f"{a}/photos/{previous}"))["id"] == previous
    await run(
        w.senior,
        b,
        "resolve",
        case=second["issues"][0]["id"],
        revision=1,
        verdict="clear",
        reason="№3 проверен",
    )
    if confirm:
        assert (await w.other.get(b))["status"] == "issued"
    else:
        assert (await w.other.get(b))["status"] == "closed"
        assert (await w.user.get(a))["status"] == "issued"


@pytest.mark.parametrize("effect", ["room", "feature", "none"])
async def test_room_problem_scope_and_future_bookings(w, effect):
    from app.work import blocked_needs

    p = await book(w, kind="628")
    later = await book(w, w.other, kind="628", offset=14400)
    await run(w.user, p, "submit", photos=[await photo(w.user, p, "submit")])
    params = {"feature": "Белый фон"} if effect == "feature" else {}
    await run(
        w.tech, p, "studio", outcome="problem", effect=effect, note="Проверить крепления", **params
    )
    card = await w.senior.get(p)
    no = card["issues"][0]["id"]
    case = await w.senior.get(f"/work/problems/{no}")
    assert bool(case["affected"]) is (effect != "none")
    assert (await w.other.get(later))["status"] == "approved"
    assert await w.scalar("SELECT count(*) FROM studio_blocks WHERE removed IS NULL") == int(
        effect == "room"
    )
    assert await w.app[STORE].call(blocked_needs, "628") == (
        {"Белый фон"} if effect == "feature" else set()
    )
    assert not await w.app[STORE].call(blocked_needs, "626")
    await run(w.senior, p, "resolve", case=no, revision=1, verdict="clear", reason="Проверено")
    assert not await w.app[STORE].call(blocked_needs, "628")
    assert not await w.scalar("SELECT count(*) FROM studio_blocks WHERE removed IS NULL")
    assert (await w.user.get(p))["status"] == "closed"
    assert await w.scalar("SELECT issue_at FROM bookings WHERE id=1") is None


async def test_file_validation_and_privacy(w):
    room = await book(w, kind="626")
    body = {"version": 1, "purpose": "submit"}
    for invalid in ("../../picture.png", "data:text/plain;base64,QQ==", image()[:-4] + "AA==", []):
        await w.user.cmd(room + "/photos", {**body, "image": invalid}, 422)
    await w.user.cmd(room + "/photos", {**body, "image": image(), "path": "picture"}, 422)
    pic = await photo(w.user, room, "submit")
    assert await photo(w.user, room, "submit") == pic
    await w.other.get(f"{room}/photos/{pic}", 404)
    assert (await w.user.get(f"{room}/photos/{pic}"))["image"] == image()
    await run(w.user, room, "submit", 422, photos=[pic, pic])
    await run(w.user, room, "submit", 422, photos=[pic], note="🎥" * 201)
    await run(w.user, room, "submit", photos=[pic], note="🎥" * 200)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 1


async def test_approval_and_schedule_rechecked_on_open_and_command(w):
    p = await book(w, curator=False)
    assert "issue" not in (await w.senior.get(p))["actions"]
    await run(w.senior, p, "issue", 409, units=[unit(6)])
    await w.app[STORE].call(
        lambda c: c.sql(
            "UPDATE bookings SET curator=?,data=? WHERE id=1",
            w.admin.uid,
            packed({"reconfirm": ["opener"]}),
        )
    )
    await run(w.admin, p, "issue", 409, units=[unit(6)])
    await w.app[STORE].call(lambda c: c.sql("UPDATE bookings SET data='{}' WHERE id=1"))
    await w.app[STORE].call(
        lambda c: c.sql("INSERT INTO schedule_offers VALUES(1,?,'[]','Сверка',?)", w.admin.uid, c.now)
    )
    await run(w.admin, p, "issue", 409, units=[unit(6)])
    await w.app[STORE].call(lambda c: c.sql("DELETE FROM schedule_offers"))
    await w.senior.manage(
        w.admin, {"action": "rights", "staff": "none", "head": False, "mediaTech": False}
    )
    await w.admin.cmd(p, {"action": "issue", "version": 1, "units": [unit(6)]}, 403)
    await run(w.senior, p, "issue", 409, units=[unit(6)])
    assert await w.scalar("SELECT count(*) FROM holdings") == 0


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
async def test_real_rental_through_work_and_archive(w, kind):
    me = (await w.user.get())["me"]
    params = {"items": {"3": 1}} if kind == "equipment" else {"needs": ["Белый фон"]}
    submitted = await w.user.cmd(
        "/rental/bookings",
        {
            "kind": kind,
            "start": iso(w.now + 1800),
            "end": iso(w.now + 5400),
            "title": "Репортаж в корпусе",
            "org": me["profile"]["org"][0],
            **params,
        },
    )
    regular = f"/rental/booking/{submitted['number']}"
    work = f"/work/{submitted['number']}"
    await w.senior.cmd(regular, {"action": "approve_take", "version": submitted["version"]})
    w.now += 1800
    if kind == "equipment":
        await run(w.senior, work, "issue", units=[unit(6)])
        await run(w.senior, work, "receive", photos=[await photo(w.senior, work)], units=[6])
    else:
        await run(w.user, work, "submit", photos=[await photo(w.user, work, "submit")])
        await run(w.senior, work, "studio", outcome="accept")
    assert (await w.user.get(regular))["status"] == "closed"
    assert (await w.senior.get(work))["status"] == "closed"
    assert await w.scalar("SELECT count(*) FROM booking_events") == 4
    assert await w.scalar("SELECT count(*) FROM channel_sim WHERE target='history'") == 4


@pytest.mark.parametrize("reply", ["accept", "refuse", "wait"])
async def test_delayed_replacement_is_specific_and_not_reversed(w, reply):
    from app import work

    old = await book(w, w.other, items={"3": 5})
    await run(w.admin, old, "issue", units=[unit(i) for i in range(6, 11)])
    p = await book(w, items={"3": 1})
    await run(w.admin, p, "issue", 409, units=[unit(3)])
    await run(w.admin, p, "offer", items={"2": 1})
    offer = (await w.user.get(p))["proposal"]
    assert offer["before"][0]["name"] != offer["after"][0]["name"]
    assert "owner" not in str(offer)
    if reply != "wait":
        await run(w.user, p, reply)
    await run(w.admin, old, "receive", units=[6], photos=[await photo(w.admin, old)])
    w.now += 1800
    await w.app[STORE].call(work.tick)
    check = await w.admin.get(p)
    assert "proposal" not in check
    assert check["items"] == ({"2": 1} if reply == "accept" else {"3": 1})


async def test_snapshots_and_non_owner_disclosure(w):
    p = await book(w)
    await w.app[STORE].call(lambda c: c.sql("UPDATE units SET pinned='Потёртый корпус' WHERE id=6"))
    await run(w.admin, p, "issue", 422, units=[{**unit(6), "condition": "След от наклейки"}])
    pic = await photo(w.admin, p, "issue")
    await run(
        w.admin,
        p,
        "issue",
        units=[{**unit(6), "left": "Чехол", "condition": "След от наклейки", "photo": pic}],
        photos=[pic],
    )
    await w.app[STORE].call(lambda c: c.sql("UPDATE units SET pinned='Новое замечание' WHERE id=6"))
    item = (await w.user.get(p))["held"][0]
    assert item["pinned"] == "Потёртый корпус" and item["left"] == "Чехол"
    assert item["condition"] == "След от наклейки" and item["photos"] == [pic]
    assert (await w.user.get(f"{p}/photos/{pic}"))["image"] == image()
    await w.other.get(f"{p}/photos/{pic}", 404)
    await run(w.admin, p, "receive", units=[6], photos=[await photo(w.admin, p)])
    await w.user.get(f"{p}/photos/{pic}", 404)


async def test_locked_author_can_only_submit_own_return(w):
    p = await issue(w)
    await run(w.admin, p, "permit", place="Рубка", until=iso(w.now + 600))
    await w.app[STORE].call(
        lambda c: c.sql(
            """INSERT INTO restrictions(user_id,scope,reason,created,actor)
             VALUES(?,'account','Временное ограничение',?,?)""",
            w.user.uid,
            c.now,
            w.senior.uid,
        )
    )
    await run(w.admin, p, "extra", 409, units=[unit(8)])
    pic = await photo(w.user, p, "submit")
    await run(w.user, p, "submit", photos=[pic])
    await run(w.admin, p, "receive", units=[6, 7])
    await w.user.get(p, 404)


async def test_case_hold_keeps_photos_until_resolution(w):
    from app import work

    p = await issue(w)
    pic = await photo(w.admin, p)
    await run(
        w.admin,
        p,
        "receive",
        photos=[pic],
        units=[7],
        issues=[{"kind": "dirt", "unit": 6, "description": "Подозрение на загрязнение"}],
    )
    no = (await w.admin.get(p))["issues"][0]["id"]
    await run(w.senior, p, "resolve", case=no, revision=1, verdict="clear", reason="Проверено")
    await run(w.senior, p, "reopen", case=no, revision=2, reason="Дополнительный осмотр")
    w.now += 366 * 86400
    await w.app[STORE].call(work.tick)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 1
    reviewer = await w.actor("senior")
    await run(reviewer, p, "resolve", case=no, revision=3, verdict="clear", reason="Всё исправно")
    await w.app[STORE].call(work.tick)
    assert await w.scalar("SELECT count(*) FROM work_photos") == 0
    assert await w.scalar("SELECT count(*) FROM work_decisions") == 3
    archived = (await reviewer.get(p))["log"]
    assert any(e["photosExpired"] for e in archived) and all(not e["photos"] for e in archived)
    assert not (await reviewer.get(f"/work/problems/{no}"))["photos"]
    await reviewer.get(f"{p}/photos/{pic}", 404)


async def test_find_missing_unit_keeps_block_until_review(w):
    p = await issue(w)
    await run(
        w.admin,
        p,
        "receive",
        photos=[await photo(w.admin, p)],
        units=[7],
        issues=[{"kind": "missing", "unit": 6, "description": "Ищем батарею"}],
    )
    no = (await w.admin.get(p))["issues"][0]["id"]
    await run(w.admin, p, "receive", photos=[await photo(w.admin, p)], units=[6])
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "fault"
    await run(w.senior, p, "resolve", case=no, revision=2, verdict="clear", reason="Вещь нашлась")
    assert await w.scalar("SELECT state FROM units WHERE id=6") == "ready"


async def test_configurable_limit_and_private_access(w):
    initial = await w.senior.get("/work/settings")
    await w.user.get("/work/settings", 403)
    update = {
        **initial,
        "maximum": 1,
        "places": [{"place": "Тестовый шкаф", "instruction": "Открой дверцу"}],
    }
    await w.admin.cmd("/work/settings", update, 403, method="PUT")
    await w.senior.cmd("/work/settings", update, method="PUT")
    await w.senior.cmd("/work/settings", update, 409, method="PUT")
    p = await issue(w)
    assert (await w.admin.get(p))["places"] == update["places"]
    await run(w.admin, p, "permit", place="Рубка", until=iso(w.now + 600))
    await photo(w.user, p, "submit")
    await photo(w.user, p, "submit", color=11, status=422)


async def test_active_guide_survives_hidden_model(w):
    path = await issue(w)
    await w.app[STORE].call(
        lambda c: c.sql(
            "UPDATE models SET guide='Проверь уровень заряда',guide_url='https://example.invalid/guide',published=0 WHERE id=3"
        )
    )
    card = await w.user.get(path)
    assert all(
        p["guide"] == "Проверь уровень заряда" and p["guideUrl"] == "https://example.invalid/guide"
        for p in card["held"]
    )
    await run(w.admin, path, "receive", units=[6, 7], photos=[await photo(w.admin, path)])
    assert (await w.user.get(path))["status"] == "closed"


async def test_assembly_is_live_grouped_private_and_read_only(w):
    path = await book(w, items={"3": 4})
    await w.app[STORE].call(
        lambda c: c.sql(
            "UPDATE units SET place=CASE WHEN id IN (6,8) THEN 'Шкаф 5' WHEN id=7 THEN 'Полка 2' ELSE '' END WHERE model_id=3"
        )
    )
    a = await w.admin.get(path)
    b = await w.tech.get(path)
    assert a["version"] == b["version"] and a["assembly"] == b["assembly"]
    assert [(g["place"], g["lines"][0]["quantity"]) for g in a["assembly"]] == [
        ("Полка 2", 1),
        ("Шкаф 5", 2),
        ("Место не указано", 1),
    ]
    assert not a["held"] and a["status"] == "approved" and not a["log"]
    assert "assembly" not in (await w.user.get(path))
    assert "Шкаф 5" not in str(await w.user.get(path))
    await w.app[STORE].call(lambda c: c.sql("UPDATE units SET place='' WHERE model_id=3"))
    await w.app[STORE].call(
        lambda c: c.sql("UPDATE bookings SET items=?,version=version+1", packed({"3": 1}))
    )
    assert [(g["place"], g["lines"][0]["quantity"]) for g in (await w.admin.get(path))["assembly"]] == [
        ("", 1)
    ]
    assert await w.scalar("SELECT count(*) FROM holdings") == 0
    await run(w.admin, path, "issue", units=[unit(10)])
    assert "assembly" not in (await w.admin.get(path))
    assert (await w.user.get(path))["held"][0]["number"] == 5


async def test_transferred_receiver_can_grant_single_use_permit(w):
    path = await issue(w)
    await w.senior.cmd(
        "/rental/booking/1",
        {
            "action": "assign",
            "version": (await w.senior.get(path))["version"],
            "slot": "receiver",
            "target": w.tech.uid,
        },
    )
    opts = {"place": "В рубке", "until": iso(w.now + 300)}
    assert "permit" not in (await w.admin.get(path))["actions"]
    await run(w.admin, path, "permit", 403, **opts)
    await run(w.tech, path, "permit", **opts)
    await run(w.admin, path, "revoke", 403)
    await run(w.user, path, "submit", photos=[await photo(w.user, path, "submit")])
    await run(w.tech, path, "receive", units=[6])
    assert not (await w.user.get(path))["permit"]
    await photo(w.user, path, "submit", status=409)


async def test_real_split_visits_and_review_permissions(w):
    path = await book(w)
    await w.senior.cmd(
        "/rental/booking/1",
        {"action": "assign", "slot": "receiver", "target": w.tech.uid, "version": 1},
    )
    assert await w.scalar("SELECT curator FROM bookings") is None
    assert "issue" not in (await w.tech.get(path))["actions"]
    await run(w.tech, path, "issue", 403, units=[unit(6)])
    await run(w.admin, path, "issue", units=[unit(6), unit(7)])
    await run(w.admin, path, "extra", 403, units=[unit(8)])
    await run(w.tech, path, "extra", units=[unit(8)])
    review = (await w.tech.get(path))["reviews"][0]
    await run(w.admin, path, "review", 403, event=review["id"], accept=True)
    await run(w.tech, path, "review", event=review["id"], accept=True)
    opts = {"place": "У стойки", "until": iso(w.now + 300)}
    await run(w.admin, path, "permit", 403, **opts)
    await run(w.tech, path, "permit", **opts)
    await run(w.user, path, "submit", photos=[await photo(w.user, path, "submit")])
    await run(w.admin, path, "receive", 403, units=[6, 7, 8])
    await run(w.tech, path, "receive", units=[6, 7, 8])
    assert (await w.user.get(path))["status"] == "closed"


async def test_schedule_exception_stops_self_submission_after_upload(w):
    path = await issue(w)
    await run(w.admin, path, "permit", place="В рубке", until=iso(w.now + 600))
    pic = await photo(w.user, path, "submit")
    settings = schedule.initial()
    settings["equipment"]["exceptions"] = {"2027-01-05": {"receive": ""}}
    await w.app[STORE].call(
        lambda c: c.sql("INSERT OR REPLACE INTO rental_config VALUES(1,2,?)", packed(settings))
    )
    card = await w.user.get(path)
    assert "submit" not in card["actions"] and card["permit"]
    await run(w.user, path, "submit", 422, photos=[pic])
    await photo(w.user, path, "submit", status=422)
    assert await w.scalar("SELECT count(*) FROM holdings WHERE received IS NULL") == 2


async def test_pending_substitute_expires_as_soon_as_preparation_fits(w):
    from app import work

    old = await book(w, w.other, items={"3": 5})
    await run(w.admin, old, "issue", units=[unit(i) for i in range(6, 11)])
    path = await book(w, items={"3": 1}, offset=1860)
    await run(w.admin, path, "offer", items={"2": 1})
    await run(w.admin, old, "receive", units=[6], photos=[await photo(w.admin, old)])
    await run(w.user, path, "accept", 409)
    await w.app[STORE].call(work.tick)
    assert "proposal" not in (await w.user.get(path))
    assert "6" not in [
        str(u["id"]) for model in (await w.admin.get(path))["models"] for u in model["units"]
    ]


async def test_reports_use_actual_visits_one_card_and_separate_return_photos(w):
    from app import reports_channel

    path = await issue(w)
    await w.app[STORE].call(reports_channel.cards)
    first = await photo(w.admin, path)
    await run(w.admin, path, "receive", units=[6], photos=[first])
    await w.app[STORE].call(reports_channel.cards)
    assert await w.scalar("SELECT count(*) FROM report_scores WHERE booking=1") == 0
    second = await photo(w.senior, path)
    await run(w.senior, path, "receive", units=[7], photos=[second])
    for _ in range(3):
        await w.app[STORE].call(reports_channel.cards)
    assert await w.scalar("SELECT count(*) FROM report_scores WHERE booking=1") == 2
    assert (
        await w.scalar("SELECT count(*) FROM channel_sim WHERE event_key='work:1' AND sent IS NOT NULL")
        == 1
    )
    assert (
        await w.scalar(
            "SELECT count(*) FROM channel_sim WHERE event_key LIKE 'photo:1:%' AND sent IS NOT NULL"
        )
        == 2
    )
    assert (
        await w.scalar(
            f"SELECT json_extract(body,'$.tags') FROM channel_sim WHERE event_key='photo:1:{first}'"
        )
        == "#Оборудование #Оборудование_1 #ЧастичныйВозврат"
    )
    assert (
        await w.scalar(
            f"SELECT json_extract(body,'$.tags') FROM channel_sim WHERE event_key='photo:1:{second}'"
        )
        == "#Оборудование #Оборудование_1 #Возврат"
    )


@pytest.mark.parametrize("urgent", [True, False])
async def test_revoke_after_issue_reassigns_actual_followups_not_historical_issuer(w, urgent):
    path = await issue(w)
    await run(w.admin, path, "extra", units=[unit(8)])
    old = await w.admin.get(path)
    user = await w.senior.get("/people/" + str(w.admin.uid))
    impact = user["impact"]
    assert "receiver:1" in {j["key"] for j in impact["jobs"]}
    plan = {
        "urgent": urgent,
        "version": impact["version"],
        "targets": {} if urgent else {"receiver:1": w.tech.uid},
    }
    await w.senior.manage(
        w.admin, {"action": "rights", "staff": "none", "head": False, "mediaTech": False, "plan": plan}
    )
    await w.admin.cmd(path, {"version": old["version"], "action": "extra", "units": [unit(10)]}, 403)
    if urgent:
        assert "extra" not in (await w.senior.get(path))["actions"]
        await w.tech.cmd(
            "/rental/booking/1",
            {"action": "take", "version": (await w.tech.get(path))["version"], "slot": "receiver"},
        )
    assert {"extra", "exchange", "review", "permit", "receive"} <= set(
        (await w.tech.get(path))["actions"]
    )
    assert {"extra", "exchange", "review", "permit", "receive"} <= set(
        (await w.senior.get(path))["actions"]
    )
    await w.senior.manage(
        w.admin, {"action": "rights", "staff": "admin", "head": False, "mediaTech": False}
    )
    assert not set((await w.admin.get(path))["actions"]) & {
        "extra",
        "review",
        "exchange",
        "permit",
        "receive",
    }
    await run(w.tech, path, "review", event=old["reviews"][0]["id"], accept=True)
    await run(
        w.senior,
        path,
        "exchange",
        old=6,
        units=[unit(9)],
        photos=[await photo(w.senior, path, "exchange", old=6)],
    )
    await run(w.tech, path, "extra", units=[unit(10)])
    final = (await w.tech.get(path))["reviews"][0]["id"]
    await run(w.senior, path, "review", event=final, accept=True)
    await run(w.tech, path, "receive", units=[7, 8, 9, 10], photos=[await photo(w.tech, path)])
    assert await w.scalar("SELECT issuer FROM holdings WHERE unit_id=6") == w.admin.uid
    assert await w.scalar("SELECT receiver FROM holdings WHERE unit_id=6") == w.senior.uid
    assert await w.scalar("SELECT issuer FROM holdings WHERE unit_id=10") == w.tech.uid
    assert (await w.user.get(path))["status"] == "closed"
