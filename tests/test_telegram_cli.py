"""Check a switch from the first stand to the pilot. Use only a temporary DB and fake Bot API."""

import os
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiogram
import pytest
from test_gateway import FakeBot
from test_gateway_recovery import build, connect, snapshots, verify

from tools import gateway_recovery
from tools import telegram_cli as cli
from tools.recovery import migrations


@pytest.fixture
def setup_cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "open"])
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    previous_mask = os.umask(0o077)
    (tmp_path / "var").mkdir()
    path = build(tmp_path / "var", 3)
    key = secrets.token_urlsafe(34)
    name = "pilot_guest_bot"
    account = SimpleNamespace(id=FakeBot().id, username=name)
    fake = SimpleNamespace(
        id=account.id,
        session=SimpleNamespace(close=AsyncMock()),
        get_me=AsyncMock(return_value=account),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")),
    )
    factory = Mock(return_value=fake)
    monkeypatch.setattr(aiogram, "Bot", factory)
    prompt = Mock(return_value=key)
    monkeypatch.setattr(cli.getpass, "getpass", prompt)
    old = {"origin": "https://old.invalid", "name": name, "live": True, "ready": True}
    updated = {"origin": "https://next.invalid", "build": cli.BUILD, "live": False, "ready": True}
    now = {**old}
    history = []

    def ensure():
        if now:
            return dict(now)
        history.append("migrate")
        assert gateway_recovery.prepare(path)
        now.update(updated)
        return dict(now)

    def rpc(action, **kw):
        history.append(action)
        if action == "stop":
            assert now == old
            now.clear()
            return {"stopped": True}
        if action == "activate":
            assert now == updated and kw.get("name") == name and kw.get("token") == key
        else:
            assert action == "invite" and now.get("build") == cli.BUILD
        return {
            **now,
            "name": name,
            "live": True,
            "links": {k: "local-" + k for k in ("nick", "match", "manual")},
            "review": "local-check",
        }

    monkeypatch.setattr(cli, "status", lambda: dict(now))
    monkeypatch.setattr(cli, "running", lambda: bool(now))
    monkeypatch.setattr(cli, "ensure", ensure)
    monkeypatch.setattr(cli, "rpc", rpc)
    try:
        yield SimpleNamespace(
            path=path,
            factory=factory,
            bot=fake,
            key=key,
            old=old,
            now=now,
            updated=updated,
            prompt=prompt,
            history=history,
        )
    finally:
        os.umask(previous_mask)


def test_update_from_foundation_preserves_guest_inbox_queue_and_snapshot(setup_cli, capsys):
    s = setup_cli
    cli.main()
    s.bot.get_me.assert_awaited_once()
    s.bot.get_webhook_info.assert_awaited_once()
    s.bot.session.close.assert_awaited_once()
    assert s.history == ["stop", "migrate", "activate"]
    assert s.now["build"] == cli.BUILD
    text = capsys.readouterr().out
    assert s.key not in text and "local-match" in text and "/start" in text
    assert "next.invalid" in text and "old.invalid" not in text
    assert len(snapshots(s.path)) == 1
    verify(snapshots(s.path)[0], 3, sessions=0, initial=3)
    verify(s.path, len(migrations()), sessions=0, initial=3)
    with connect(s.path) as db:
        assert db.execute("SELECT COUNT(*) FROM models").fetchone() == (20,)
        assert db.execute("SELECT COUNT(*) FROM units").fetchone() == (72,)


@pytest.mark.parametrize("reason", ["enter", "no_tty", "hidden", "invite", "idle", "status", "start"])
def test_no_old_invitations_and_no_forced_switch(setup_cli, monkeypatch, reason):
    s = setup_cli
    if reason in {"invite", "start", "status"}:
        monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", reason])
    elif reason == "enter":
        s.prompt.return_value = "  "
    elif reason == "no_tty":
        monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    elif reason == "hidden":
        s.prompt.side_effect = cli.getpass.GetPassWarning()
    elif reason == "idle":
        s.now["live"] = False
    if reason in {"enter", "status", "start"}:
        cli.main()
    else:
        with pytest.raises(SystemExit):
            cli.main()
    if reason not in {"enter", "hidden"}:
        s.prompt.assert_not_called()
    s.factory.assert_not_called()
    assert not s.history and not snapshots(s.path)
    verify(s.path, 3, sessions=1, initial=3)


@pytest.mark.parametrize(
    "reason", ["wrong_bot", "wrong_name", "wrong_id", "webhook", "error", "replaced", "no_binding"]
)
def test_switch_checks_before_stopping_or_rotating(setup_cli, capsys, reason):
    s = setup_cli
    if reason == "wrong_bot":
        s.bot.id += 1
    elif reason == "wrong_name":
        s.bot.get_me.return_value.username = "other_test"
    elif reason == "wrong_id":
        s.bot.get_me.return_value.id += 1
    elif reason == "webhook":
        s.bot.get_webhook_info.return_value.url = "https://example.invalid"
    elif reason == "error":
        s.bot.get_me.side_effect = OSError(s.key)
    elif reason == "replaced":
        s.bot.get_webhook_info.side_effect = lambda: (
            s.now.update(origin="https://changed.invalid") or SimpleNamespace(url="")
        )
    else:
        with connect(s.path) as db:
            db.execute("DELETE FROM test_owner")
            db.commit()
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert s.key not in str(exc.value) and s.key not in capsys.readouterr().out
    assert not s.history and not snapshots(s.path)
    if reason in {"wrong_bot", "no_binding"}:
        s.bot.get_me.assert_not_awaited()
    if reason != "no_binding":
        s.bot.session.close.assert_awaited_once()
        verify(s.path, 3, sessions=1, initial=3)


def test_competing_start_cannot_receive_token(setup_cli):
    s = setup_cli
    s.updated["live"] = True
    with pytest.raises(SystemExit, match="другой стенд"):
        cli.main()
    assert s.history == ["stop", "migrate"]


def test_current_edition_keeps_invite_command(setup_cli, monkeypatch):
    s = setup_cli
    s.now["build"] = cli.BUILD
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "invite"])
    cli.main()
    s.prompt.assert_not_called()
    s.factory.assert_not_called()
    assert s.history == ["invite"]


def test_bound_bot_reads_wal_without_altering_it(setup_cli):
    s = setup_cli
    with connect(s.path) as db:
        db.execute("PRAGMA wal_autocheckpoint=0")
        for table in ("test_owner", "telegram_inbox", "telegram_welcome", "telegram_cursor"):
            db.execute(f"UPDATE {table} SET bot_id=bot_id+1")
        db.commit()
        assert gateway_recovery.bound_bot(s.path) == s.bot.id + 1
        db.execute("UPDATE test_owner SET bot_id=bot_id+1")
        assert gateway_recovery.bound_bot(s.path) == s.bot.id + 1
        db.rollback()


def test_inconsistent_inbox_stops_switch_before_bot_api(setup_cli):
    s = setup_cli
    with connect(s.path) as db:
        db.execute("UPDATE telegram_inbox SET bot_id=bot_id+1")
        db.commit()
    with pytest.raises(SystemExit, match="Проверка бота не удалась"):
        cli.main()
    s.factory.assert_not_called()
    assert not s.history


@pytest.mark.parametrize(("arg", "target"), [(None, "status"), ("34", 34), ("off", "off")])
def test_local_role_control_does_not_prompt_or_issue_invites(
    setup_cli, monkeypatch, capsys, arg, target
):
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "roles"] + ([arg] if arg else []))
    monkeypatch.setattr(cli, "status", lambda: {"build": cli.BUILD, "live": True})
    control = Mock(return_value={"enabled": target != "off"})
    monkeypatch.setattr(cli, "rpc", control)
    cli.main()
    control.assert_called_once_with("roles", target=target)
    cli.getpass.getpass.assert_not_called()
    reply = capsys.readouterr().out
    assert ("отключены" if target == "off" else "включены") in reply
    assert "https://" not in reply and setup_cli.key not in reply


@pytest.mark.parametrize("arg", ["0", "-1", "1.5", "@admin", "00034", "9999999999999"])
def test_local_role_control_ignores_invalid_application_numbers(setup_cli, monkeypatch, arg):
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "roles", arg])
    control = Mock()
    monkeypatch.setattr(cli, "rpc", control)
    with pytest.raises(SystemExit, match="номер подтверждённой анкеты"):
        cli.main()
    control.assert_not_called()
    cli.getpass.getpass.assert_not_called()


def test_reconnect_current_version_without_disclosing_links(setup_cli, monkeypatch, capsys):
    s = setup_cli
    s.now["build"] = s.old["build"] = cli.BUILD
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "reconnect"])
    cli.main()
    s.bot.get_me.assert_awaited_once()
    s.bot.get_webhook_info.assert_awaited_once()
    s.bot.session.close.assert_awaited_once()
    assert s.history == ["stop", "migrate", "activate"]
    out = capsys.readouterr().out
    assert "./telegram.sh check" in out
    assert all(x not in out for x in (s.key, "https://", "local-match", "local-manual", "local-nick"))
    verify(s.path, len(migrations()), sessions=0, initial=3)


@pytest.mark.parametrize(
    "reason", ["missing", "idle", "legacy", "fault", "no_tty", "cancel", "different", "replaced"]
)
def test_reconnect_does_not_change_other_stands(setup_cli, monkeypatch, reason):
    s = setup_cli
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "reconnect"])
    if reason != "legacy":
        s.now["build"] = cli.BUILD
    if reason == "missing":
        s.now.clear()
    elif reason == "idle":
        s.now["live"] = False
    elif reason == "fault":
        s.now["fault"] = "busy"
    elif reason == "no_tty":
        monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    elif reason == "cancel":
        s.prompt.return_value = ""
    elif reason == "different":
        s.bot.id += 1
    elif reason == "replaced":
        s.bot.get_webhook_info.side_effect = lambda: (
            s.now.update(origin="https://changed.invalid") or SimpleNamespace(url="")
        )
    if reason == "cancel":
        cli.main()
    else:
        with pytest.raises(SystemExit):
            cli.main()
    if reason not in ("cancel", "different", "replaced"):
        s.prompt.assert_not_called()
    if reason not in ("different", "replaced"):
        s.factory.assert_not_called()
    assert not s.history and not snapshots(s.path)
    verify(s.path, 3, sessions=1, initial=3)
