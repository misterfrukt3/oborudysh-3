"""Private photo flow. All bytes, identities, SQLite files and Telegram calls are synthetic."""

import asyncio
import base64
import hashlib
import io
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendDocument
from PIL import Image
from test_foundation import env as env
from test_talk import Local
from test_talk import local as local

from app import http, store, talk_channel, talk_media
from app.common import Problem
from tools import backup, recovery


def picture(fmt="JPEG", size=(600, 400), color="teal"):
    out = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "TEST-CAMERA-SECRET"
    exif[0x0112] = 6
    Image.new("RGB", size, color).save(out, fmt, exif=exif)
    return out.getvalue()


def uri(raw: bytes, fmt="jpeg"):
    return "data:image/" + fmt + ";base64," + base64.b64encode(raw).decode("ascii")


def stage(a, name="member", **kwargs):
    n = a.call(name, "photos", {"image": uri(picture()), **kwargs})["number"]
    return {"upload": n}


def message_photo(a, route, who="member", index=0):
    return a.call(who, route)["messages"][index]["photos"][0]


def check(data, size=(400, 600)):
    raw = base64.b64decode(data["image"].removeprefix("data:image/jpeg;base64,"), validate=True)
    assert b"TEST-CAMERA-SECRET" not in raw
    with Image.open(io.BytesIO(raw)) as img:
        assert img.size == size and img.format == "JPEG" and not img.getexif()
    assert "secret" not in data and "file_id" not in data


@pytest.mark.parametrize("kind", ["equipment", "626", "628"])
def test_scoped_booking_photo_is_one_use_and_not_a_return(local, kind):
    a = local
    booking = a.booking(kind=kind)
    other = a.booking()
    path = f"chat/{booking}"
    media = stage(a, booking=booking)
    upload = f"photos/{media['upload']}"
    a.call("admin", upload, status=404)
    check(a.call("member", upload), (160, 240))
    a.call("manual", "photos", {"booking": booking, "image": uri(picture())}, status=404)
    a.call("admin", "photos", {"remove": [media["upload"]]})
    body = {"action": "send", "version": 0, "photos": [media]}
    for who, wrong in (("admin", path), ("member", f"chat/{other}")):
        a.call(who, wrong, body, status=422)
    assert not a.query("SELECT * FROM talk_threads")
    key = uuid4().hex
    receipt = a.call("member", path, body, key=key)
    assert a.call("member", path, body, key=key) == receipt
    a.call("member", upload, status=404)
    a.call("member", path, {**body, "version": 1}, status=422)
    url = "photo/" + str(message_photo(a, path)["id"])
    check(a.call("member", url))
    a.call("admin", url, status=404)
    a.tick()
    check(a.call("admin", url))
    check(a.call("admin", url + "/preview"), (160, 240))
    a.call("manual", url, status=404)
    a.call("manual", url + "/preview", status=404)
    assert not a.query("SELECT * FROM work_photos")
    assert a.query("SELECT count(*) FROM talk_messages") == [(1,)]
    a.query("UPDATE grants SET staff='none' WHERE user_id=?", a.ids["admin"])
    a.call("admin", url, status=404)
    a.query("UPDATE bookings SET closed_at=?,status='closed' WHERE id=?", a.now, booking)
    a.call("member", "photos", {"booking": booking, "image": uri(picture())}, status=409)
    check(a.call("member", url))


def test_appeal_anonymity_complaint_rechecks_and_private_notes(local):
    a = local
    first = stage(a, "new")
    question = {"topic": "complaint", "subject": a.ids["admin"], "confirm": True, "photos": [first]}
    a.call("new", "ask", {**question, "anonymous": True}, status=422)
    a.call("new", "ask", {**question, "photos": [first, first]}, status=422)
    a.call("new", "ask", {**question, "photos": [first] * 6}, status=422)
    a.call("new", "ask", {**question, "photos": [first, {"upload": 4127}]}, status=422)
    assert not a.query("SELECT * FROM talk_threads")
    n = a.call("new", "ask", question)["number"]
    a.tick()
    url = "photo/" + str(message_photo(a, n, "new")["id"])
    for who in ("admin", "tech", "member"):
        a.call(who, url, status=404)
        a.call(who, "photos", {"thread": n, "image": uri(picture())}, status=404)
    check(a.call("senior", url))
    note = stage(a, "senior", thread=n, private=True)
    a.call("senior", n, {"action": "send", "version": 1, "photos": [note]}, status=422)
    a.action("senior", n, "note", photos=[note])
    a.tick()
    note_url = "photo/" + str(message_photo(a, n, "senior", 1)["id"])
    a.call("new", note_url, status=404)
    a.call("new", note_url + "/preview", status=404)
    check(a.call("second", note_url))
    a.action("senior", n, "category", topic="other")
    a.query("UPDATE grants SET staff='senior' WHERE user_id=?", a.ids["admin"])
    a.call("admin", url, status=404)
    a.call("tech", url, status=404)
    anon = a.ask(anonymous=True)
    for who in ("member", "senior"):
        a.call(who, "photos", {"image": uri(picture()), "thread": anon}, status=422)
        for action in ("send", "note"):
            if who == "member" and action == "note":
                continue
            a.call(who, anon, {"version": 1, "action": action, "photos": [first]}, status=422)
    assert all("image" not in x[0] for x in a.query("SELECT result FROM operation_results"))


def test_partial_local_delivery_and_expiry_with_unresolved_case(local):
    a = local
    booking = a.booking()
    a.query("INSERT INTO talk_faults VALUES ('photo',3)")
    n = a.ask(photos=[stage(a) for _ in range(5)], related=booking)
    a.tick()
    photos = a.call("member", n)["messages"][0]["photos"]
    assert [p["status"] for p in photos] == ["sent", "sent", "retry", "sent", "sent"]
    url = "photo/" + str(photos[2]["id"])
    a.call("admin", url, status=404)
    a.query("DELETE FROM talk_faults")
    a.now += 16
    a.tick()
    check(a.call("admin", url))
    assert a.query("SELECT attempts FROM talk_photos ORDER BY slot") == [(1,), (1,), (2,), (1,), (1,)]
    a.action("admin", n, "close")
    a.query(
        """INSERT INTO work_cases(booking_id,version,reported,reporter,kind,description)
             VALUES(?,1,?,?, 'other','Учебная проблема')""",
        booking,
        a.now,
        a.ids["admin"],
    )
    a.now += 200 * talk_media.DAY
    a.sign("member")
    a.tick()
    check(a.call("member", url))
    a.query("UPDATE work_cases SET resolved=?", a.now)
    a.call("member", url, status=404)
    # No tick between expiry and reopening.
    post = stage(a, thread=n)
    a.action("member", n, "continue", photos=[post])
    a.tick()
    a.call("member", url, status=404)
    assert a.query("SELECT count(*) FROM talk_media") == [(1,)]
    assert a.query("SELECT count(*) FROM talk_messages") == [(2,)]


def test_handling_and_cleanup_of_untrusted_files(local, monkeypatch):
    a = local
    bad_inputs = [
        uri(b"not an image"),
        "data:image/jpeg;base64,(",
        uri(picture("GIF")),
        uri(picture("PNG")),
        uri(picture()[:-3]),
        "x" * 1_900_001,
        False,
    ]
    for v in bad_inputs:
        a.call("member", "photos", {"image": v}, status=422)
    for ref in ({"file_id": "test"}, {"upload": True}, {"upload": 1, "image": uri(picture())}):
        a.call("member", "ask", {"topic": "other", "confirm": True, "photos": [ref]}, status=422)
    assert not a.query("SELECT * FROM talk_media")
    assert a.query("PRAGMA secure_delete") == [(1,)]
    first = stage(a, image=uri(picture("PNG"), "png"))
    a.call("member", "photos", {"remove": [first["upload"]]})
    assert not a.query("SELECT * FROM talk_media")
    again = stage(a)
    monkeypatch.setattr(talk_media, "MAX_DRAFTS", 1)
    a.call("member", "photos", {"image": uri(picture())}, status=422)
    monkeypatch.setattr(talk_media, "LOCAL_LIMIT", 1)
    a.call("manual", "photos", {"image": uri(picture())}, status=409)
    a.now += talk_media.DRAFT_TTL
    a.sign("member")
    a.call("member", "photos/" + str(again["upload"]), status=404)
    a.tick()
    assert not a.query("SELECT * FROM talk_media")
    with pytest.raises(Problem):
        talk_media.normalize(b"x" * (talk_media.RAW_LIMIT + 1))
    monkeypatch.setattr(talk_media, "MAX_PIXELS", 77)
    with pytest.raises(Problem):
        talk_media.normalize(picture())


def test_bot_upload_has_same_access_and_uses_thread_scope(local):
    a = local
    n = a.ask(who="new")

    def write(c):
        c.signed_in(a.ids["new"])
        return talk_media.upload_bot(c, picture(), number=n)

    ref = {"upload": a.store.run(write)}
    a.call(
        "new", "bot", {"action": "reply", "number": n, "version": 1, "confirm": True, "photos": [ref]}
    )
    a.tick()
    check(a.call("admin", "photo/" + str(message_photo(a, n, "admin", 1)["id"])))
    n = a.ask(who="new", anonymous=True)
    with pytest.raises(Problem, match="анонимной"):
        a.store.run(write)


async def test_http_size_access_and_no_cache(env):
    owner = await env.actor("new")
    body = {"image": uri(picture())}
    await env.req("POST", "/talk/photos", body, status=401)
    await owner.cmd("/talk/ask", {"text": "x" * 150_000}, 413)
    await owner.cmd("/talk/photos", {"image": "x" * 2_100_000}, 413)
    large = io.BytesIO()
    Image.effect_noise((700, 700), 85).convert("RGB").save(large, format="JPEG")
    assert large.tell() > 128 * 1024
    x = await owner.cmd("/talk/photos", {"image": uri(large.getvalue())})
    path = "/talk/photos/" + str(x["number"])
    await owner.get(path)
    await (await env.actor("senior")).get(path, 404)
    n = (
        await owner.cmd(
            "/talk/ask", {"topic": "app", "photos": [{"upload": x["number"]}], "confirm": True}
        )
    )["number"]
    await env.tick()
    staff = await env.actor("admin")
    item = (await staff.get("/talk/" + str(n)))["messages"][0]["photos"][0]
    await staff.get("/talk/photo/" + str(item["id"]) + "/preview")


def test_recover_real_drafts_and_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    a = Local(tmp_path / "pilot.sqlite")
    try:
        n = a.ask(photos=[stage(a)])
        draft = stage(a, thread=n)
        a.tick()
        url = "photo/" + str(message_photo(a, n)["id"])
        backup.copy("pilot", "snapshot")
        where = backup.copy("snapshot", "restored", restore=True)
        with closing(store.connect(where)) as db:
            report = recovery.check(db, snapshot=True)
            assert report["photos"]["talk"] == report["photos"]["talkDrafts"] == 1
            assert report["photos"]["talkBytes"] > 0
            c = store.Context(db, a.now, True)
            c.signed_in(a.ids["member"])
            from app import talk

            check(talk.read(c, url.split("/")))
            check(talk_media.draft(c, draft["upload"]), (160, 240))
        invalid = b"bad"
        a.query(
            "UPDATE talk_media SET picture=?,fingerprint=? WHERE photo IS NOT NULL",
            invalid,
            hashlib.sha256(invalid).hexdigest(),
        )
        with pytest.raises(ValueError, match="фото переписки"):
            backup.copy("pilot", "broken")
    finally:
        a.store.close()


class FakeBot:
    def __init__(self):
        self.payloads = []
        self.username = None
        self.fail = ""
        self.after = None

    async def get_chat(self, channel):
        return SimpleNamespace(id=channel, type="channel", username=self.username)

    async def send_document(self, *, chat_id, document, disable_notification, protect_content):
        assert protect_content and disable_notification and document.filename == "attachment.bin"
        if self.fail == "retry":
            raise TelegramRetryAfter(SendDocument(chat_id=chat_id, document=document), "slow", 61)
        self.payloads.append(document.data)
        if self.fail == "timeout":
            raise TimeoutError
        return SimpleNamespace(
            chat=SimpleNamespace(id=chat_id),
            message_id=len(self.payloads),
            document=SimpleNamespace(file_id="synthetic-document", file_size=len(document.data)),
        )

    async def download(self, file_id, *, destination, timeout):
        assert file_id == "synthetic-document" and timeout < 12
        destination.write(self.payloads[0])
        if self.after:
            self.after()


CHANNEL = -1001234567890


def configure_fake(a):
    # All rows are local fixtures. Change just the simulated transport, never create a live bot.
    a.store.demo = False
    a.query("UPDATE sessions SET transport='tg:memory'")
    a.store.run(talk_channel.configure, CHANNEL)
    return FakeBot()


async def test_private_encrypted_channel_and_late_revocation(local):
    a = local
    bot = configure_fake(a)
    n = a.ask(topic="complaint", subject=a.ids["admin"], photos=[stage(a)])
    a.tick()
    assert message_photo(a, n)["status"] == "sending"
    assert not await talk_channel.deliver_one(a.store, bot, None)
    assert not await talk_channel.deliver_one(a.store, bot, CHANNEL - 1)
    bot.fail = "retry"
    assert await talk_channel.deliver_one(a.store, bot, CHANNEL)
    assert message_photo(a, n)["status"] == "retry"
    a.now += 60
    assert not await talk_channel.deliver_one(a.store, bot, CHANNEL)
    a.now += 1
    bot.fail = ""
    raw = a.query("SELECT picture FROM talk_media")[0][0]
    result = await asyncio.gather(*(talk_channel.deliver_one(a.store, bot, CHANNEL) for _ in range(2)))
    assert result.count(True) == 1
    assert len(bot.payloads) == 1 and raw not in bot.payloads[0]
    assert a.query("SELECT state,picture FROM talk_media") == [("stored", None)]
    ref = message_photo(a, n)
    assert ref["status"] == "sent"
    url = "photo/" + str(ref["id"])
    a.call("admin", url, status=404)
    s = a.sessions["senior"]
    params = (s["token"], "memory", s["csrf"], "GET", "talk/" + url, {}, "")
    gateway = SimpleNamespace(bot=bot, talk_channel=CHANNEL)
    response = await http.dispatch_api(a.store, params, reviewer=False, gateway=gateway)
    import json

    check(json.loads(response.text))
    assert "synthetic-document" not in response.text
    original = bot.payloads[0]
    for corrupted in (original[:-1], b"x" * (talk_media.MAX_JPEG + 29)):
        bot.payloads[0] = corrupted
        with pytest.raises(Problem) as e:
            await http.dispatch_api(a.store, params, reviewer=False, gateway=gateway)
        assert e.value.status == 503
    bot.payloads[0] = original
    bot.after = lambda: a.query("UPDATE grants SET staff='none' WHERE user_id=?", a.ids["senior"])
    with pytest.raises(Problem) as e:
        await http.dispatch_api(a.store, params, reviewer=False, gateway=gateway)
    assert e.value.status == 404
    a.action("second", n, "close")
    a.now += 200 * talk_media.DAY
    a.tick()
    assert not a.query("SELECT * FROM talk_media")
    assert a.query("SELECT channel,remote_id FROM talk_media_cleanup") == [(CHANNEL, 1)]


@pytest.mark.parametrize("failure", ["public", "timeout", "crash"])
async def test_no_blind_external_retries(local, failure):
    a = local
    bot = configure_fake(a)
    n = a.ask(photos=[stage(a)])
    if failure == "public":
        bot.username = "public"
    if failure == "crash":
        assert a.store.run(talk_channel._claim, CHANNEL)
        a.now += 301
        a.tick()
    else:
        bot.fail = failure
        assert await talk_channel.deliver_one(a.store, bot, CHANNEL)
    assert message_photo(a, n)["status"] == "review"
    assert not await talk_channel.deliver_one(a.store, bot, CHANNEL)
    assert len(bot.payloads) == int(failure == "timeout")
    a.now += talk_media.QUEUE_TTL
    a.tick()
    assert a.query("SELECT state,picture FROM talk_media") == [("lost", None)]


def test_connected_mode_never_uses_local_fallback(local):
    from app.bot_queue import Links

    a = local
    a.store.links = Links(bot_id=1234)
    assert a.call("member", "ask")["photosEnabled"] is False
    a.call("member", "bot", status=404)
    a.call("member", "bot", {"action": "open", "text": "Тест"}, status=404)
    n = a.ask()
    a.call("member", n, {"version": 1, "action": "send", "text": "Тест", "source": "bot"}, status=404)
    assert a.call("member", n)["photosEnabled"] is False
    assert a.call("member", n)["messages"][0]["text"] == "Нужна помощь"
    a.call("member", "photos", {"image": uri(picture())}, status=409)

    def upload(c):
        c.signed_in(a.ids["member"])
        return talk_media.upload_bot(c, picture())

    with pytest.raises(Problem, match="Канал вложений отключён"):
        a.store.run(upload)
    assert not a.query("SELECT * FROM talk_media")
    configure_fake(a)
    a.store.links = Links(bot_id=1234, media=CHANNEL - 1)
    assert a.call("member", "ask")["photosEnabled"] is False
    a.store.links = Links(bot_id=1234, media=CHANNEL)
    assert a.call("member", "ask")["photosEnabled"] is True
    a.call("member", "ask", {"confirm": True, "topic": "app", "photos": [1]}, status=422)
    a.ask(photos=[stage(a)])
    assert a.query("SELECT channel FROM talk_media") == [(CHANNEL,)]


async def test_failed_delivery_does_not_destroy_open_problem_material(local):
    a = local
    bot = configure_fake(a)
    n = a.booking(status="problem")
    a.action("member", f"chat/{n}", "send", photos=[stage(a, booking=n)])
    bot.fail = "timeout"
    assert await talk_channel.deliver_one(a.store, bot, CHANNEL)
    a.now += talk_media.QUEUE_TTL + 1
    a.tick()
    assert a.query("SELECT state,picture IS NOT NULL FROM talk_media") == [("review", 1)]
    a.query("UPDATE bookings SET status='closed',closed_at=? WHERE id=?", a.now, n)
    a.tick()
    assert a.query("SELECT state,picture FROM talk_media") == [("lost", None)]


async def test_gateway_backup_restores_the_matching_encrypted_attachment(tmp_path):
    """The snapshot must keep the private key in the DB, never the JPEG or key in the report."""
    from test_gateway_recovery import build

    from app import bot_ops_backup, talk, talk_delivery

    scripts = recovery.migrations()
    source = build(tmp_path, version=len(scripts))
    bot = FakeBot()
    live = store.Store(source, demo=False, clock=lambda: 1820000000)
    saved = tmp_path / "restored.sqlite"

    def seed(c):
        user = c.one("SELECT id FROM users ORDER BY id DESC LIMIT 1")[0]
        c.signed_in(user)
        ref = talk_media.upload_bot(c, picture())
        talk.bot(
            c,
            {"action": "ask", "data": {"confirm": True, "topic": "other", "photos": [{"upload": ref}]}},
        )
        return user

    try:
        live.run(talk_channel.configure, CHANNEL)
        owner = live.run(seed)
        assert await talk_channel.deliver_one(live, bot, CHANNEL)
        with closing(store.connect(source)) as db:
            db.execute("BEGIN")
            original = bot_ops_backup.report(db, scripts, sealed=False)
            bot_ops_backup._copy(db, saved)
    finally:
        live.close()
    with closing(store.connect(saved)) as db:
        report = bot_ops_backup.report(db, scripts, sealed=True)
        assert original == report
        assert report["photos"]["talkRemote"] == 1
        assert report["photos"]["talkBytes"] == 0
        assert not db.execute("SELECT 1 FROM sessions").fetchone()
        c = store.Context(db, 1820000000, False)
        c.signed_in(owner)
        ref = talk_delivery.photo(c, c.one("SELECT photo FROM talk_media")[0])
        assert isinstance(ref, talk_channel.Remote)
        assert ref.secret not in str(report) and ref.file_id not in str(report)
        check({"image": talk_channel._unpack(ref, bot.payloads[0])})
        db.execute("UPDATE talk_media SET secret='invalid'")
        with pytest.raises(ValueError, match="закрытое вложение"):
            bot_ops_backup.report(db, scripts, sealed=True)
