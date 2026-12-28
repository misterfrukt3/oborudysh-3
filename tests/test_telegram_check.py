import os
from unittest.mock import Mock, call

import pytest

from tools import telegram_cli as cli


@pytest.fixture
def ready(tmp_path, monkeypatch):
    # No socket, bot, external DNS lookup, or real tunnel.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli.sys, "argv", ["telegram_cli", "check"])
    server = {
        "ready": True,
        "live": True,
        "origin": "https://" + "example." + "trycloudflare.com",
        "name": "sample_bot",
        "build": cli.BUILD,
    }
    monkeypatch.setattr(cli, "status", lambda: server)
    for name in ("rpc", "ensure", "read_token", "stopped"):
        monkeypatch.setattr(cli, name, Mock(side_effect=AssertionError(name)))
    folder = tmp_path / "dist-pilot"
    (folder / "assets").mkdir(parents=True)
    tag = b'<script src="/assets/index-test.js"></script>'
    (folder / "index.html").write_bytes(tag)
    (folder / "assets/index-test.js").write_bytes(b"test")
    answers = [
        [200, b'{"test":true,"ready":true}'],
        [200, b'<html data-mode="telegram" data-bot="sample_bot">' + tag],
        [200, b"test"],
        [401, b"{}"],
    ]
    tls = Mock()
    monkeypatch.setattr(cli.http.client, "HTTPSConnection", tls)

    def respond():
        status, body = answers.pop(0)
        return Mock(status=status, read=lambda n: body[:n])

    tls.return_value.getresponse.side_effect = respond
    original = os.umask(0o077)
    try:
        yield server, answers, tls
    finally:
        os.umask(original)


def test_online_read_only(ready, capsys):
    server, answers, tls = ready
    cli.main()
    tls.assert_called_once_with(server["origin"].removeprefix("https://"), timeout=8)
    assert tls.return_value.request.call_args_list == [
        call("GET", p) for p in ("/health", "/", "/assets/index-test.js", "/api/v3/bootstrap")
    ]
    assert not answers
    tls.return_value.close.assert_called_once()
    out = capsys.readouterr().out
    assert cli.BUILD in out and "1033" in out and "trycloudflare" not in out


@pytest.mark.parametrize(
    "change",
    [
        {"ready": False},
        {"live": False},
        {"fault": "ошибка"},
        {"retrying": True},
        {"pending": {"menus": 1}},
        {"build": "old"},
        {"origin": "https://example.invalid"},
        {"origin": "http://127.0.0.1"},
    ],
)
def test_check_never_launches_or_rotates(ready, change):
    server, _, tls = ready
    server.update(change)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert server["origin"] not in str(exc.value)
    tls.assert_not_called()


@pytest.mark.parametrize(
    ("index", "reply", "expected"),
    [
        (0, (302, b""), "HTTP 302"),
        (0, (200, b"not JSON"), "не совпало"),
        (0, (200, b'{"test":true,"ready":false}'), "не совпало"),
        (1, (200, b'<html data-mode="local">'), "не совпало"),
        (2, (200, b"stale"), "не совпало"),
        (3, (200, b"unexpected"), "HTTP 200"),
    ],
)
def test_check_requires_test_mode_bundle_and_closed_profile(ready, index, reply, expected):
    _, answers, tls = ready
    answers[index] = reply
    with pytest.raises(SystemExit, match=expected):
        cli.main()
    assert tls.return_value.request.call_count == index + 1
    tls.return_value.close.assert_called_once()


@pytest.mark.parametrize(("failure", "label"), [(cli.socket.gaierror, "DNS"), (TimeoutError, "HTTPS")])
def test_network_error_does_not_log_address(ready, failure, label):
    server, _, tls = ready
    tls.return_value.request.side_effect = failure(server["origin"])
    with pytest.raises(SystemExit, match=label) as exc:
        cli.main()
    assert server["origin"] not in str(exc.value)
    tls.return_value.close.assert_called_once()
