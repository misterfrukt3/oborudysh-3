"""Точки входа для фонового обмена. При импорте нет I/O. Только локальный оператор включает сервис."""

import asyncio
import re
from threading import Lock

from . import sheets_reports
from .sheets_directory import Directory, snapshot
from .sheets_http import ACCOUNT, CONFIG, Google, SheetsError, read_private
from .sheets_reports import Reports

__all__ = ["Sheets", "SheetsError", "load"]


class Sheets:
    def __init__(self, google: Google, directory: Directory | None, reports: Reports | None):
        self._google = google
        self._directory = directory
        self._reports = reports
        self.directory_enabled = directory is not None
        self.reports_enabled = reports is not None
        self._publish = Lock()
        self._read = Lock()

    def _snapshot(self, columns):
        with self._read:
            return snapshot(self._google, self._directory, columns)

    async def read_directory(self, columns: dict) -> dict:
        if not self.directory_enabled:
            raise SheetsError("disabled")
        if not isinstance(columns, dict):
            raise SheetsError("format")
        return await asyncio.to_thread(self._snapshot, columns.copy())

    def _export(self, store, manual):
        # The worker owns both locks until the network call and receipt commit finish,
        # even if the coroutine awaiting it is cancelled.
        with self._publish:
            try:
                return sheets_reports.export(self._google, self._reports, store, manual)
            except OSError:
                raise SheetsError("config") from None

    async def export(self, store, manual: bool = False) -> dict:
        if not self.reports_enabled or store.demo:
            raise SheetsError("disabled")
        if type(manual) is not bool:
            raise SheetsError("config")
        return await asyncio.to_thread(self._export, store, manual)


def _section(cfg, name, parser):
    if name not in cfg:
        return None
    section = cfg[name]
    if not isinstance(section, dict):
        raise SheetsError("config")
    doc = section.get("spreadsheet_id")
    if not isinstance(doc, str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,160}", doc):
        raise SheetsError("config")
    return parser(doc, section)


def load() -> Sheets | None:
    """No client-supplied paths, ambient credentials, URLs or implicit network discovery."""
    try:
        try:
            cfg = read_private(CONFIG)
        except FileNotFoundError:
            return None
        if cfg.get("enabled", False) is False:
            return None
        if cfg["enabled"] is not True or cfg.keys() - {"enabled", "directory", "reports"}:
            raise SheetsError("config")
        directory = _section(cfg, "directory", Directory.parse)
        reports = _section(cfg, "reports", Reports.parse)
        if not directory and not reports:
            raise SheetsError("config")
        if (
            directory
            and reports
            and directory.document == reports.document
            and directory.sheet
            in {
                *sheets_reports.SHEETS.values(),
                sheets_reports.POINTS,
            }
        ):
            raise SheetsError("config")
        return Sheets(Google(read_private(ACCOUNT), writable=reports is not None), directory, reports)
    except SheetsError:
        raise
    except Exception:
        raise SheetsError("config") from None
