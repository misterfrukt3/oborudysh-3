"""08.13. Synthetic photo bytes, disposable stores and a local stand-in for Telegram."""

from contextlib import closing
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from test_connected import ADMIN, SENIOR, USER
from test_connected import lab as lab
from test_talk import Local
from test_talk import local as local
from test_talk_media import check, picture, stage, uri

from app import bot_review, store, talk_broadcast, talk_media
from app.common import Problem
from tools import backup, recovery

SEND = {"version": 1, "action": "send", "confirm": True}
RETRY = {"version": 2, "action": "retry", "confirm": True}


def draft(a, **kwargs):
    return stage(a, "senior", broadcast=True, **kwargs)


def test_scoped_uploads_and_frozen_preview(local):
    a = local
    photo = draft(a)
    url = f"photos/{photo['upload']}"
    a.call("member", "photos", {"image": uri(picture()), "broadcast": True}, status=403)
    a.call(
        "senior", "photos", {"image": uri(picture()), "broadcast": True, "private": False}, status=422
    )
    a.call("senior", "photos", {"image": uri(b"broken"), "broadcast": True}, status=422)
    for name in ("admin", "member", "second"):
        a.call(name, url, status=404)
    a.call("second", "photos", {"remove": [photo["upload"]]})
    check(a.call("senior", url), (160, 240))
    a.call("senior", "ask", {"topic": "other", "confirm": True, "photos": [photo]}, status=422)
    base = {"mode": "all", "text": "Общий сбор", "photos": [photo]}
    a.call("second", "broadcasts", base, status=422)
    a.call("senior", "broadcasts", {**base, "text": " "}, status=422)
    for files in ([photo, photo], [photo, 1], [stage(a, "senior")], [photo] * 6):
        a.call("senior", "broadcasts", {**base, "photos": files}, status=422)
    first = a.call("senior", "broadcasts", base)["number"]
    current = a.call("senior", "broadcasts", {**base, "excluded": [a.ids["manual"]]})["number"]
    path = f"broadcasts/{current}"
    a.call("senior", path, {**SEND, "confirm": False}, status=422)
    a.call("senior", path, {**SEND, "photos": []}, status=422)
    a.query("INSERT INTO talk_faults VALUES('broadcast',?)", a.ids["member"])
    key = uuid4().hex
    receipt = a.call("senior", path, SEND, key=key)
    assert a.call("senior", path, SEND, key=key) == receipt
    assert a.call("senior", path)["retryable"] == 1
    assert a.call("senior", f"broadcasts/{first}")["photosExpired"]
    a.call("senior", f"broadcasts/{first}", SEND, status=409)
    a.call("senior", "broadcasts", base, status=422)
    a.call("senior", "photos", {"remove": [photo["upload"]]})
    a.call("member", url, status=404)
    a.call("manual", url, status=404)
    a.query("DELETE FROM talk_faults")
    a.call("senior", path, RETRY)
    check(a.call("member", url), (160, 240))
    assert a.call("member", "bot")["items"][0]["photos"] == [photo]
    assert not a.call("manual", "bot")["items"]
    assert a.query("SELECT count(*) FROM broadcast_media") == [(1,)]
    assert not a.query("SELECT * FROM bot_delivery")
    a.query("UPDATE users SET archived=? WHERE id=?", a.now, a.ids["member"])
    a.call("member", url, status=404)


def test_draft_removal_expiration_quota_and_retry_rights(local, monkeypatch):
    a = local
    monkeypatch.setattr(talk_media, "MAX_DRAFTS", 2)
    photo = draft(a)
    second = stage(a, "senior")
    a.call("senior", "photos", {"broadcast": True, "image": uri(picture())}, status=422)
    a.call("senior", "photos", {"remove": [second["upload"], photo["upload"]]})
    assert not a.query("SELECT * FROM broadcast_media")
    data = {"mode": "all", "text": "Тест", "photos": [draft(a)]}
    n = a.call("senior", "broadcasts", data)["number"]
    a.now += 86400
    a.sign("senior")
    a.call("senior", f"broadcasts/{n}", SEND, status=409)
    a.tick()
    assert not a.query("SELECT * FROM broadcast_media")
    current = draft(a)
    n = a.call("senior", "broadcasts", {**data, "photos": [current]})["number"]
    path = f"broadcasts/{n}"
    a.query("INSERT INTO talk_faults VALUES('broadcast',?)", a.ids["member"])
    a.call("senior", path, SEND)
    a.query("UPDATE users SET archived=? WHERE id=?", a.now, a.ids["member"])
    assert not a.call("senior", path)["retryable"]
    a.call("senior", path, {**RETRY, "retryIds": [a.ids["member"]]}, status=409)
    a.now += 7 * 86400
    a.sign("senior")
    a.sign("admin")
    assert a.call("senior", path)["photosExpired"]
    a.call("senior", path, RETRY, status=409)
    a.call("admin", f"photos/{current['upload']}", status=404)
    a.tick()
    assert not a.query("SELECT * FROM broadcast_media")
    assert a.call("admin", "bot")["items"][0]["photosExpired"]


def test_recovery_verifies_jpeg_digest_and_actor(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    a = Local(tmp_path / "pilot.sqlite")
    try:
        photo = draft(a)
        draft(a)
        data = {"mode": "all", "text": "Проверка", "photos": [photo]}
        n = a.call("senior", "broadcasts", data)["number"]
        a.call("senior", f"broadcasts/{n}", SEND)
        backup.copy("pilot", "snapshot")
        where = backup.copy("snapshot", "restored", restore=True)
        with closing(store.connect(where)) as db:
            stats = recovery.check(db, snapshot=True)["photos"]
            assert stats["broadcast"] == stats["broadcastDrafts"] == 1 and stats["broadcastBytes"] > 0
            c = store.Context(db, a.now, True)
            c.signed_in(a.ids["member"])
            check(talk_media.draft(c, photo["upload"]), (160, 240))
        a.query("UPDATE broadcast_media SET owner=? WHERE batch IS NOT NULL", a.ids["second"])
        with pytest.raises(ValueError, match="фото рассылки"):
            backup.copy("pilot", "badowner")
        a.query(
            "UPDATE broadcast_media SET owner=?,picture=? WHERE batch IS NOT NULL",
            a.ids["senior"],
            b"bad",
        )
        with pytest.raises(ValueError, match="фото рассылки"):
            backup.copy("pilot", "badjpeg")
    finally:
        a.store.close()


def upload(lab, color):
    item = lab.as_user(
        SENIOR, talk_media.stage, {"broadcast": True, "image": uri(picture(color=color))}
    )
    return {"upload": item["number"]}


def prepare(lab, text="Показ <кино> 🎬", colors=("green",), **kwargs):
    photos = [upload(lab, color) for color in colors]
    data = {"mode": "groups", "filters": {"staff": ["none"]}, "text": text, "photos": photos, **kwargs}
    n = lab.as_user(SENIOR, talk_broadcast.preview, data)["number"]
    lab.as_user(SENIOR, talk_broadcast.send, n, SEND)
    return n, photos


def result(lab, n):
    return lab.as_user(SENIOR, talk_broadcast.read, n)


def retry(lab, n):
    return lab.as_user(SENIOR, talk_broadcast.send, n, RETRY)


def album(lab):
    def accept(chat, media, **kwargs):
        return [lab.bot.sent(chat, caption=pic.caption, **kwargs) for pic in media]

    lab.bot.send_media_group = AsyncMock(side_effect=accept)


async def test_connected_single_photo_and_caption_limit(lab):
    with pytest.raises(Problem):
        lab.as_user(SENIOR, talk_broadcast.preview, {"mode": "all", "text": "Тест", "photos": [2]})
    caption = "🎬" * 512
    n, photos = prepare(lab, caption)
    assert not lab.bot.messages
    assert result(lab, n)["pending"] == 1
    with pytest.raises(Problem):
        retry(lab, n)
    await lab.all()
    assert result(lab, n)["delivered"] == 1
    assert not lab.bot.send_message.await_count
    item = lab.bot.send_photo.await_args
    assert item.args[0] == USER and item.kwargs["caption"] == caption and item.kwargs["protect_content"]
    assert item.kwargs["parse_mode"] is None
    assert item.args[1].data == lab.scalar("SELECT picture FROM broadcast_media")
    assert b"TEST-CAMERA-SECRET" not in item.args[1].data
    assert lab.scalar("SELECT body FROM bot_delivery WHERE kind='broadcast'") == f'{{"batch":{n}}}'
    assert not lab.scalar("SELECT count(*) FROM talk_media")
    with pytest.raises(Problem):
        lab.as_user(USER, talk_media.draft, photos[0]["upload"])
    with pytest.raises(Problem):
        retry(lab, n)


async def test_album_order_caption_and_excluded_recipient(lab):
    album(lab)
    n, photos = prepare(
        lab,
        colors=("red", "green", "blue", "teal", "black"),
        filters={"staff": ["none", "admin"]},
        excluded=[lab.ids[ADMIN]],
    )
    await lab.all()
    assert result(lab, n)["delivered"] == 1 and lab.bot.send_media_group.await_count == 1
    call = lab.bot.send_media_group.await_args
    assert call.args == (USER,) and call.kwargs["protect_content"]
    media = call.kwargs["media"]
    assert [pic.caption for pic in media] == ["Показ <кино> 🎬", None, None, None, None]
    assert all(pic.parse_mode is None for pic in media)
    assert [pic.media.data for pic in media] == [
        lab.scalar("SELECT picture FROM broadcast_media WHERE id=?", item["upload"]) for item in photos
    ]


async def test_long_text_retry_only_failed_album(lab):
    text = "🎬" * 800
    n, _ = prepare(lab, text, ("teal", "red"))
    lab.bot.send_media_group = AsyncMock(side_effect=TelegramBadRequest(method=None, message="refused"))
    assert await lab.deliver()
    assert lab.bot.send_message.await_args.args == (USER, text)
    assert result(lab, n)["pending"] == 1 and not result(lab, n)["delivered"]
    await lab.all()
    assert result(lab, n)["retryable"] == 1 and result(lab, n)["audience"][0]["album"]
    album(lab)
    retry(lab, n)
    await lab.all()
    assert result(lab, n)["delivered"] == 1
    assert lab.bot.send_message.await_count == 1 and lab.bot.send_media_group.await_count == 1
    assert all(pic.caption is None for pic in lab.bot.send_media_group.await_args.kwargs["media"])
    assert lab.scalar("SELECT count(*) FROM bot_delivery WHERE kind='broadcast' AND status='sent'") == 2


@pytest.mark.parametrize("reason", ["sender", "recipient", "filter", "photos", "expired"])
async def test_rights_and_integrity_between_text_and_album(lab, reason):
    n, _ = prepare(lab, "и" * 1025)
    assert await lab.deliver()
    if reason == "sender":
        lab.sql("UPDATE grants SET staff='admin' WHERE user_id=?", lab.ids[SENIOR])
    elif reason == "recipient":
        lab.sql("UPDATE users SET archived=? WHERE id=?", lab.now, lab.ids[USER])
    elif reason == "filter":
        lab.sql("UPDATE grants SET staff='admin' WHERE user_id=?", lab.ids[USER])
    elif reason == "photos":
        lab.sql("UPDATE broadcast_media SET picture=?", b"bad")
    else:
        lab.now += 7 * 86400
    await lab.all()
    assert lab.bot.send_message.await_count == 1 and not lab.bot.send_photo.await_count
    assert lab.scalar("SELECT count(*) FROM talk_recipients WHERE delivered IS NOT NULL") == 0
    assert (
        lab.scalar("SELECT count(*) FROM bot_delivery WHERE kind='broadcast' AND status='skipped'") == 1
    )
    if reason != "sender":
        assert result(lab, n)["skipped"] == 1 and result(lab, n)["retryable"] == 0


async def test_unconfirmed_album_requires_manual_review(lab):
    n, _ = prepare(lab, "т" * 1025, ("green", "red"))
    lab.bot.send_media_group = AsyncMock(return_value=[lab.bot.sent(USER)])
    await lab.all()
    assert result(lab, n)["check"] == 1
    with pytest.raises(Problem):
        retry(lab, n)
    issue = lab.as_user(SENIOR, bot_review.issues)[0]
    assert "фотографии" in issue["label"]
    lab.as_user(
        SENIOR, bot_review.resolve, issue["id"], {"action": "received", "attempts": issue["attempts"]}
    )
    await lab.all()
    assert result(lab, n)["delivered"] == 1
    assert lab.bot.send_message.await_count == lab.bot.send_media_group.await_count == 1


async def test_transport_timeout_then_reviewed_text_sends_only_photos(lab):
    n, _ = prepare(lab, "в" * 1025)
    lab.bot.send_message.side_effect = TimeoutError
    await lab.all()
    assert result(lab, n)["check"] == 1 and not lab.bot.send_photo.await_count
    issue = lab.as_user(SENIOR, bot_review.issues)[0]
    lab.as_user(
        SENIOR, bot_review.resolve, issue["id"], {"action": "received", "attempts": issue["attempts"]}
    )
    await lab.all()
    assert result(lab, n)["delivered"] == 1 and lab.bot.send_message.await_count == 1
    assert (
        lab.bot.send_photo.await_count == 1 and lab.bot.send_photo.await_args.kwargs["caption"] is None
    )


async def test_rate_limit_and_access_rechecked_before_retry(lab):
    n, _ = prepare(lab)
    lab.bot.send_photo.side_effect = TelegramRetryAfter(method=None, message="later", retry_after=30)
    await lab.all()
    assert result(lab, n)["pending"] == 1
    with pytest.raises(Problem):
        retry(lab, n)
    lab.sql("UPDATE users SET archived=? WHERE id=?", lab.now, lab.ids[USER])
    lab.now += 30
    await lab.all()
    assert result(lab, n)["skipped"] == 1 and lab.bot.send_photo.await_count == 1


async def test_mixed_retry_never_adds_unseen_failures_or_unknowns(lab):
    n, _ = prepare(lab, filters={"staff": ["none", "admin", "senior"]})

    def partial(chat, *args, **kwargs):
        if chat == ADMIN:
            raise TimeoutError
        if chat == USER:
            raise TelegramBadRequest(method=None, message="rejected")
        return lab.bot.sent(chat, *args, **kwargs)

    lab.bot.send_photo.side_effect = partial
    await lab.all()
    state = result(lab, n)
    assert state["delivered"] == state["check"] == state["failed"] == state["retryable"] == 1
    assert [r["id"] for r in state["audience"] if r["retryable"]] == [lab.ids[USER]]
    for ids in ([], [lab.ids[ADMIN]], [lab.ids[USER], lab.ids[SENIOR]]):
        with pytest.raises(Problem) as e:
            lab.as_user(SENIOR, talk_broadcast.send, n, {**RETRY, "retryIds": ids})
        assert e.value.status == 409
    lab.bot.send_photo.side_effect = lab.bot.sent
    lab.as_user(SENIOR, talk_broadcast.send, n, {**RETRY, "retryIds": [lab.ids[USER]]})
    await lab.all()
    assert lab.bot.send_photo.await_count == 4 and lab.bot.send_photo.await_args.args[0] == USER
    assert result(lab, n)["delivered"] == 2 and result(lab, n)["check"] == 1


def test_single_recipient_match_uses_only_the_required_profile(local, monkeypatch):
    a = local
    n = a.booking("member", "628")
    uid = a.ids["member"]
    filters = {"booking": [n], "kind": ["628"], "org": ["Media BMSTU"]}
    check_user = store.Context.user

    def scoped(c, requested):
        assert requested == uid
        return check_user(c, requested)

    monkeypatch.setattr(store.Context, "user", scoped)
    assert a.store.run(talk_broadcast.matches_recipient, uid, filters)
    a.query("UPDATE bookings SET kind='626' WHERE id=?", n)
    assert not a.store.run(talk_broadcast.matches_recipient, uid, filters)


def test_upload_receipt_rechecks_seniority(local):
    a = local
    key = uuid4().hex
    data = {"image": uri(picture()), "broadcast": True}
    token = a.call("senior", "photos", data, key=key)
    assert a.call("senior", "photos", data, key=key) == token
    a.query("UPDATE grants SET staff='admin' WHERE user_id=?", a.ids["senior"])
    a.call("senior", "photos", data, key=key, status=403)
    a.call("senior", f"photos/{token['number']}", status=404)
    assert a.query("SELECT count(*) FROM broadcast_media") == [(1,)]
