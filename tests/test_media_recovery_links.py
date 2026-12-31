"""Cross-check evidence and its references on synthetic, isolated SQLite snapshots."""

from contextlib import closing

import pytest
from test_bot_ops import NOW, PERSON, accept, execute, files, instance, replies, status, update, work
from test_bot_ops_recovery import populate
from test_broadcast_media import SEND, draft
from test_recovery_photos import pilot as pilot
from test_talk import Local
from test_talk_media import picture, stage, uri

from app import bot_ops_backup, broadcast_media, store, talk_broadcast, talk_media
from app.common import packed
from tools import backup, recovery


def confirmed(c, actor, colors=("teal",)):
    c.signed_in(actor)
    ids = [
        talk_media.stage(c, {"broadcast": True, "image": uri(picture(color=color))})["number"]
        for color in colors
    ]
    message = {"mode": "all", "text": "Свет", "photos": [{"upload": n} for n in ids]}
    batch = talk_broadcast.preview(c, message)
    talk_broadcast.send(c, batch["number"], SEND)
    return batch["number"]


def report(s):
    return s.run(lambda c: bot_ops_backup.report(c.db, recovery.migrations(), sealed=False))


def test_backup_refuses_last_missing_jpeg_in_connected_outbox(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, connected=True)) as s:
        n = s.run(confirmed, s.actor)
        assert execute(s, "SELECT status FROM bot_delivery WHERE kind='broadcast'") == [("waiting",)]
        assert report(s)["photos"]["broadcast"] == 1
        assert accept(s, update()) and work(s) and status(s) == ["done"]
        (previous,) = files(s)
        snapshot = previous.read_bytes()
        execute(s, "DELETE FROM broadcast_media WHERE batch=?", n)
        assert not execute(s, "SELECT * FROM broadcast_media")
        assert not execute(s, "PRAGMA foreign_key_check")
        s.clock = lambda: NOW + 900
        with pytest.raises(ValueError, match="фото рассылки"):
            report(s)
        assert accept(s, update(n=2)) and work(s)
        assert status(s) == ["done", "failed"] and files(s) == [previous]
        assert previous.read_bytes() == snapshot
        assert accept(s, update("/checks", 3)) and work(s)
        assert "проверка не пройдена" in replies(s)[-1]
        assert execute(s, "SELECT status FROM bot_delivery WHERE kind='broadcast'") == [("waiting",)]


@pytest.mark.parametrize(
    "damage",
    [
        "DELETE FROM broadcast_media WHERE id=(SELECT max(id) FROM broadcast_media)",
        "UPDATE talk_broadcasts SET data=json_remove(data,'$.photos[1]')",
        """UPDATE talk_broadcasts SET data=json_set(
           data,'$.photos[1]',json_extract(data,'$.photos[0]'))""",
        "UPDATE talk_broadcasts SET data=json_set(data,'$.photosRemovedAt',sent+1)",
        "UPDATE talk_broadcasts SET data=json_set(data,'$.photosRemovedAt',sent+604800)",
    ],
)
def test_album_must_match_every_reference(tmp_path, monkeypatch, damage):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    a = Local(tmp_path / "pilot.sqlite")
    with closing(a.store) as s:
        s.run(confirmed, a.ids["senior"], ("red", "blue"))
        execute(s, damage)
        with pytest.raises(ValueError, match="фото рассылки"):
            backup.copy("pilot", "damaged")


@pytest.mark.parametrize("legacy", [False, True])
def test_expiration_without_files_roundtrips_under_different_clocks(tmp_path, monkeypatch, legacy):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    a = Local(tmp_path / "pilot.sqlite")
    with closing(a.store) as s:
        n = s.run(confirmed, a.ids["senior"])
        original = a.call("senior", f"broadcasts/{n}")
        assert "photosRemovedAt" not in original
        # Both an unconfirmed preview and a sample can legitimately have no upload.
        for shots in ([draft(a)], [2], []):
            preview = a.call("senior", "broadcasts", {"mode": "all", "text": "Афиша", "photos": shots})
            if not shots or shots == [2]:
                a.call("senior", f"broadcasts/{preview['number']}", SEND)
        monkeypatch.setattr(recovery, "time", lambda: a.now)
        if legacy:
            execute(s, "UPDATE talk_broadcasts SET data=json_remove(data,'$.photosRemovedAt')")
            execute(s, "DELETE FROM broadcast_media")
            with pytest.raises(ValueError, match="фото рассылки"):
                backup.copy("pilot", "before")
            execute(s, "UPDATE training SET offset_sec=604800")
        else:
            a.now += talk_media.QUEUE_TTL
            a.tick()
            assert execute(
                s, "SELECT json_extract(data,'$.photosRemovedAt') FROM talk_broadcasts WHERE id=?", n
            ) == [(a.now,)]
            # A different wall clock cannot turn an attested purge into lost evidence.
            monkeypatch.setattr(recovery, "time", lambda: a.now - 14 * 86400)
        assert not execute(s, "SELECT * FROM broadcast_media")
        backup.copy("pilot", "complete")
        path = backup.copy("complete", "restored", restore=True)
        with closing(store.connect(path)) as db:
            stats = recovery.check(db, snapshot=True)["photos"]
            assert (
                "broadcast" not in stats and not db.execute("SELECT * FROM broadcast_media").fetchone()
            )
            ctx = store.Context(db, a.now, True)
            ctx.signed_in(a.ids["senior"])
            restored = talk_broadcast.read(ctx, n)
            assert restored["photosExpired"] and restored["delivered"] == original["delivered"]
            assert "photosRemovedAt" not in restored


def test_connected_expiry_is_atomic_and_does_not_change_fingerprint_on_read(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, True)) as s:
        s.run(confirmed, s.actor)
        s.clock = lambda: NOW + talk_media.QUEUE_TTL

        def abort(c):
            assert broadcast_media.prune(c)
            raise RuntimeError

        with pytest.raises(RuntimeError):
            s.run(abort)
        assert report(s)["photos"]["broadcast"] == 1
        assert s.run(broadcast_media.prune)
        clean = report(s)
        assert not s.run(broadcast_media.prune)
        assert report(s) == clean and "broadcast" not in clean["photos"]
        assert accept(s, update()) and work(s) and status(s) == ["done"]
        (saved,) = files(s)
        with closing(store.connect(saved)) as db:
            result = bot_ops_backup.report(db, recovery.migrations(), sealed=True)
            assert result["tables"]["talk_broadcasts"] == clean["tables"]["talk_broadcasts"]


@pytest.mark.parametrize(
    "damage",
    [
        "DELETE FROM talk_photos",
        "DELETE FROM talk_photos WHERE slot=1",
        "DELETE FROM talk_media",
    ],
)
def test_message_references_cannot_be_emptied(tmp_path, monkeypatch, damage):
    monkeypatch.setattr(backup, "VAR", tmp_path)
    a = Local(tmp_path / "pilot.sqlite")
    with closing(a.store):
        a.ask(text="", photos=[stage(a), stage(a)])
        a.query(damage)
        with pytest.raises(ValueError, match="фото переписки"):
            backup.copy("pilot", "damaged")


def test_active_holding_rejects_unrelated_or_missing_photo(pilot):
    with closing(store.connect(pilot)) as db:
        db.execute("""UPDATE holdings SET data=json_set(data,'$.photos[0]',999)
                      WHERE received IS NULL""")
    with pytest.raises(ValueError, match="Фото"):
        backup.copy("pilot", "missing")


def test_expired_bot_draft_need_not_retain_a_jpeg(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch)) as s:
        monkeypatch.setattr(recovery, "time", lambda: NOW)

        def upload(c):
            c.signed_in(s.actor)
            return talk_media.upload_bot(c, picture())

        key = s.run(upload)
        execute(
            s,
            "INSERT INTO telegram_question_draft VALUES(?,?,?,?)",
            PERSON,
            "synthetic",
            packed({"anonymous": False, "photos": [{"upload": key}]}),
            NOW + 30,
        )
        assert report(s)["photos"]["talkDrafts"] == 1
        execute(s, "DELETE FROM talk_media")
        with pytest.raises(ValueError, match="черновика обращения"):
            report(s)
        monkeypatch.setattr(recovery, "time", lambda: NOW + 30)
        assert "talkDrafts" not in report(s)["photos"]


@pytest.mark.parametrize(
    "damage",
    [
        "INSERT INTO talk_media_cleanup SELECT channel,remote_id,1 FROM talk_media WHERE state='stored'",
        "UPDATE talk_media SET remote_id=4 WHERE state='stored'",
    ],
)
def test_live_remote_cannot_also_be_in_cleanup(tmp_path, monkeypatch, damage):
    with closing(instance(tmp_path, monkeypatch)) as s:
        s.run(lambda c: populate(c.db, s.actor, len(recovery.migrations())))
        assert report(s)["photos"]["talkRemote"] == 1
        execute(s, damage)
        with pytest.raises(ValueError, match="фото переписки"):
            report(s)


def test_early_deletion_cannot_be_excused_by_clock_or_invalid_marker(tmp_path, monkeypatch):
    with closing(instance(tmp_path, monkeypatch, True)) as s:
        s.run(confirmed, s.actor)
        execute(s, "DELETE FROM broadcast_media")
        monkeypatch.setattr(recovery, "time", lambda: NOW + 100 * 86400)
        with pytest.raises(ValueError, match="фото рассылки"):
            report(s)
        execute(s, "UPDATE talk_broadcasts SET data=json_set(data,'$.photosRemovedAt',sent+604799)")
        with pytest.raises(ValueError, match="фото рассылки"):
            report(s)
