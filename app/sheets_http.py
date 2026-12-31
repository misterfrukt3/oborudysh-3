"""Закрытый транспорт Google Sheets. Ни адреса, ни HTTP-параметры не принимаются от клиентов."""

import json
import os
import re
import stat
from contextlib import contextmanager
from threading import Lock
from time import monotonic
from types import SimpleNamespace

from .common import ROOT

API = "https://sheets.googleapis.com/v4/spreadsheets/"
TOKEN = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
CONFIG = "sheets.json"
ACCOUNT = "sheets-service.json"
MAX_CONFIG = 65536
MAX_RESPONSE = 32 * 1024 * 1024
MESSAGES = {
    "config": "Проверьте локальные настройки подключения таблиц.",
    "disabled": "Обмен с таблицей отключён для этого режима.",
    "access": "Проверьте доступ сервисного аккаунта к таблице.",
    "network": "Таблица временно недоступна.",
    "timeout": "Таблица не ответила вовремя.",
    "limit": "Достигнут лимит запросов к таблице.",
    "format": "Проверьте структуру листа и названия столбцов.",
    "partial": "Получены неполные данные таблицы.",
    "empty": "Список участников пуст или меньше заданного минимума.",
    "invalid": "Проверьте данные в строках таблицы.",
    "duplicate": "В таблице повторяется ключ записи.",
    "collision": "Ключ выгрузки занят другой записью.",
    "oversize": "Таблица или запись превышает допустимый размер.",
    "payload": "Запись не соответствует формату выгрузки.",
    "busy": "Выгрузка уже выполняется.",
}


class SheetsError(Exception):
    """Только фиксированные тексты. Ответы сервера, пути и содержимое ячеек не выводятся."""

    def __init__(self, code):
        self.code = code if code in MESSAGES else "network"
        super().__init__(MESSAGES[self.code])


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


@contextmanager
def private_file(name):
    """Open relative to the actual directory. Reject links, pipes and non-owner permissions."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_-]+\.json", name):
        raise SheetsError("config")
    base = os.open(ROOT / "var", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(base)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SheetsError("config")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=base)
    finally:
        os.close(base)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > MAX_CONFIG
        ):
            raise SheetsError("config")
        yield file


def read_private(name):
    with private_file(name) as file:
        blob = file.read(MAX_CONFIG + 1)
        if len(blob) > MAX_CONFIG:
            raise SheetsError("config")
        data = json.loads(blob, object_pairs_hook=_unique_pairs)
    if not isinstance(data, dict):
        raise SheetsError("config")
    return data


@contextmanager
def single_writer():
    """Один процесс публикует события. Блокировка освобождается и при аварийном завершении."""
    import fcntl

    with private_file(CONFIG) as cfg:
        try:
            fcntl.flock(cfg, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SheetsError("busy") from None
        yield


def _credentials(account, writable):
    from google.oauth2.service_account import Credentials

    # Only ordinary service account material. Do not dispatch on an external credential type.
    if (
        account.get("type") != "service_account"
        or account.get("token_uri") != TOKEN
        or account.get("universe_domain", "googleapis.com") != "googleapis.com"
        or not re.fullmatch(r"[a-z0-9._-]+@[a-z0-9.-]+\.gserviceaccount\.com", account["client_email"])
        or any(
            k in account for k in ("subject", "credential_source", "service_account_impersonation_url")
        )
    ):
        raise SheetsError("config")
    return Credentials.from_service_account_info(
        {k: account[k] for k in ("client_email", "private_key", "private_key_id", "token_uri")},
        scopes=[SCOPE if writable else SCOPE + ".readonly"],
    )


def _send(method, url, *, headers, params=None, data=None, limit=MAX_RESPONSE):
    """Both OAuth and Sheets use this one bounded transport. Never follow a redirect."""
    import requests

    start = monotonic()
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.request(
                method,
                url,
                params=params,
                headers=headers,
                data=data,
                timeout=(4, 12),
                stream=True,
                allow_redirects=False,
            ) as response:
                status = response.status_code
                if status in (401, 403, 404):
                    raise SheetsError("access")
                if status == 429:
                    raise SheetsError("limit")
                if status != 200:
                    raise SheetsError("network")
                body = bytearray()
                for part in response.iter_content(65536):
                    if monotonic() - start > 35:
                        raise SheetsError("timeout")
                    if len(body) + len(part) > limit:
                        raise SheetsError("oversize")
                    body.extend(part)
                return bytes(body)
    except requests.Timeout:
        raise SheetsError("timeout") from None
    except requests.RequestException:
        raise SheetsError("network") from None


def _token_request(url, method="GET", body=None, headers=None, **_):
    if url != TOKEN or method != "POST":
        raise SheetsError("config")
    data = _send("POST", TOKEN, headers=headers, data=body, limit=MAX_CONFIG)
    return SimpleNamespace(status=200, data=data, headers={})


class Google:
    def __init__(self, account, *, writable):
        self._credentials = _credentials(account, writable)
        self._lock = Lock()
        self._writable = writable

    def _token(self):
        with self._lock:
            try:
                if not self._credentials.valid:
                    self._credentials.refresh(_token_request)
                token = self._credentials.token
                if not token or not token.isascii() or not token.isprintable():
                    raise SheetsError("access")
                return token
            except SheetsError:
                raise
            except Exception:
                raise SheetsError("access") from None

    def _request(self, document, *, params=None, payload=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{10,160}", document):
            raise SheetsError("config")
        write = payload is not None
        if write and not self._writable:
            raise SheetsError("disabled")
        url = API + document + (":batchUpdate" if write else "")
        data = None
        if write:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
            if len(data) > 2_000_000:
                raise SheetsError("oversize")
        try:
            body = _send(
                "POST" if write else "GET",
                url,
                headers={
                    "Authorization": "Bearer " + self._token(),
                    "Content-Type": "application/json",
                },
                params=params,
                data=data,
            )
            obj = json.loads(body, object_pairs_hook=_unique_pairs)
        except SheetsError as err:
            if err.code == "access":
                with self._lock:
                    self._credentials.token = None
            raise
        except (ValueError, RecursionError):
            raise SheetsError("partial") from None
        except Exception:
            raise SheetsError("network") from None
        if not isinstance(obj, dict) or obj.get("spreadsheetId") != document:
            raise SheetsError("partial")
        return obj

    def get(self, document, fields, ranges=None):
        params = {"fields": "spreadsheetId,sheets(" + fields + ")"}
        if ranges:
            params["ranges"] = ranges
        response = self._request(document, params=params)
        sheets = response.get("sheets")
        if not isinstance(sheets, list) or not sheets:
            raise SheetsError("partial")
        return sheets

    def batch(self, document, requests):
        result = self._request(document, payload={"requests": requests})
        replies = result.get("replies")
        if (
            not isinstance(replies, list)
            or len(replies) != len(requests)
            or not all(isinstance(reply, dict) for reply in replies)
        ):
            raise SheetsError("partial")
