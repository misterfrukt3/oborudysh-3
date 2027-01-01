"""Публикация из уже зафиксированного журнала. Во время HTTP нет транзакций SQLite."""

from collections import defaultdict
from dataclasses import dataclass
from secrets import randbelow

from . import reports_scores
from .common import iso, packed
from .sheets_grid import FORMULA, Grid, read_grid
from .sheets_http import SheetsError, single_writer

SOURCE = "Оборудыш 3.0"
SHEETS = {"equipment": "Заявки", "626": "626", "628": "628"}
POINTS = "Баллы"
FINAL_HEADER = (
    "Ключ",
    "Источник",
    "Тип",
    "ID заявки",
    "Номер",
    "Начало",
    "Конец",
    "Итог",
    "Причина",
    "Завершено",
)
POINTS_HEADER = (
    "Ключ",
    "Источник",
    "Событие",
    "Сотрудник",
    "ФИО",
    "Дата",
    "Тип заявки",
    "ID заявки",
    "Заявка",
    "День",
    "Основание",
    "Ставка",
    "Начислено",
    "Исправлено событие",
    "Кто исправил",
    "Причина",
)
BATCH = 150


@dataclass(frozen=True, repr=False)
class Reports:
    document: str
    header_rows: dict
    create_missing: bool

    @classmethod
    def parse(cls, document, settings):
        create = settings.get("create_missing", False)
        rows = settings.get("header_rows", {})
        if (
            settings.keys() - {"spreadsheet_id", "header_rows", "create_missing"}
            or type(create) is not bool
            or not isinstance(rows, dict)
            or rows.keys() - {*SHEETS.values(), POINTS}
            or any(type(v) is not int or not 1 <= v <= 100_000 for v in rows.values())
        ):
            raise SheetsError("config")
        return cls(document, rows, create)


@dataclass(repr=False)
class Item:
    record: dict
    payload: dict | None
    error: str | None = None

    @property
    def key(self):
        return self.record["key"]

    def cells(self):
        p = self.payload
        r = self.record
        if not p:
            raise SheetsError("payload")
        if r["kind"] == "final":
            if (
                p["source"] != SOURCE
                or not p["closed"]
                or r["sheet"] != SHEETS.get(p["kind"])
                or self.key != f"v3:{p['kind']}:{p['id']}"
                or r["ref"] != str(p["id"])
            ):
                raise SheetsError("payload")
            return [
                self.key,
                SOURCE,
                p["kind"],
                str(p["id"]),
                p["number"],
                p["starts"],
                p["ends"],
                p["outcome"],
                p["reason"],
                p["closed"],
            ]
        if (
            r["kind"] != "points"
            or r["sheet"] != POINTS
            or self.key != "points:" + p["id"]
            or p["kind"] not in reports_scores.LABELS
        ):
            raise SheetsError("payload")
        return [
            self.key,
            SOURCE,
            p["id"],
            str(p["uid"]),
            p["label"],
            iso(p["at"]),
            p.get("bookingKind"),
            str(p["booking"]) if p["booking"] is not None else None,
            p.get("bookingLabel"),
            p["day"],
            reports_scores.LABELS[p["kind"]],
            p["rate"] / 1000,
            p["amount"] / 1000,
            p["original"],
            str(p["actor"]) if p["actor"] is not None else None,
            p["reason"],
        ]


def _pending(c, manual):
    if c.demo:
        raise SheetsError("disabled")
    rows = c.all(
        """SELECT * FROM report_exports WHERE state!='sent' AND (? OR retry<=?)
           ORDER BY at,key LIMIT ?""",
        manual,
        c.now,
        -1 if manual else BATCH,
    )
    payloads = reports_scores.payloads(c, rows)
    return [Item(dict(r), payloads.get((r["kind"], r["ref"]))) for r in rows]


def _finish(c, items):
    sent = failed = 0
    if items:
        # Even two edits in the same second must not confirm a payload that changed in flight.
        fresh = reports_scores.payloads(c, [x.record for x in items])
        for item in items:
            r = item.record
            if fresh.get((r["kind"], r["ref"])) != item.payload:
                continue
            err = item.error
            delay = min(3600, 300 * 2 ** min(4, r["attempts"]))
            updated = c.sql(
                """UPDATE report_exports SET state=?,attempts=attempts+1,retry=?,sent=?,error=?,error_at=?
                   WHERE key=? AND state=? AND attempts=? AND at=? AND sheet=? AND ref=? AND kind=?""",
                "error" if err else "sent",
                c.now + delay if err else 0,
                None if err else c.now,
                err,
                c.now if err else None,
                item.key,
                r["state"],
                r["attempts"],
                r["at"],
                r["sheet"],
                r["ref"],
                r["kind"],
            ).rowcount
            if err:
                failed += updated
            else:
                sent += updated
    if sent or failed:
        c.sql("UPDATE report_health SET sync=?", c.now)
        c.changed()
    return {
        "sent": sent,
        "failed": failed,
        "waiting": c.one("SELECT count(*) FROM report_exports WHERE state!='sent'")[0],
    }


def _update(sheet_id, row_index, values):
    cells = []
    for value in values:
        if value is None or value == "":
            cells.append({})
        elif type(value) in (float, int):
            cells.append({"userEnteredValue": {"numberValue": value}})
        elif isinstance(value, str) and len(value) <= 50000:
            # Even '=...', '+...', '-...' and '@...' are literal cells, never formulas.
            cells.append({"userEnteredValue": {"stringValue": value}})
        else:
            raise SheetsError("payload")
    return {
        "updateCells": {
            "start": {"sheetId": sheet_id, "rowIndex": row_index, "columnIndex": 0},
            "rows": [{"values": cells}],
            "fields": "userEnteredValue",
        }
    }


def _row(values, width):
    return [None if v == "" else v for v in values[:width]] + [None] * max(0, width - len(values))


def _plan(grid, title, first, items, creating):
    """Only address owned rows by absolute index, never append after an ambiguous failure."""
    header = list(POINTS_HEADER if title == POINTS else FINAL_HEADER)
    width = len(header)
    if first >= grid.height:
        raise SheetsError("format")
    data = grid.rows
    requests = []
    if creating:
        requests.append(
            {
                "addSheet": {
                    "properties": {
                        "sheetId": grid.sheet_id,
                        "title": title,
                        "gridProperties": {"rowCount": grid.height, "columnCount": grid.width},
                    }
                }
            }
        )
    if len(data) <= first:
        if grid.width < width:
            raise SheetsError("format")
        requests.append(_update(grid.sheet_id, first, header))
    elif _row(data[first], width) != header:
        raise SheetsError("format")
    positions = {}
    pending = {x.key for x in items}
    for i, row in enumerate(data[first + 1 :], first + 1):
        if not row:
            continue
        key = row[0]
        if key is FORMULA:
            raise SheetsError("collision")
        if key in pending:
            if key in positions:
                raise SheetsError("duplicate")
            positions[key] = i
    next_row = max(first + 1, len(data))
    writes = []
    for item in items:
        try:
            values = item.cells()
            index = positions.get(item.key)
            if index is not None:
                saved = _row(data[index], width)
                if FORMULA in saved or saved[:4] != values[:4]:
                    raise SheetsError("collision")
                if saved == _row(values, width):
                    continue
                # A posted score is immutable. A correction always has its own event key.
                if title == POINTS:
                    raise SheetsError("collision")
            else:
                index = next_row
            write = _update(grid.sheet_id, index, values)
            if index == next_row:
                next_row += 1
            writes.append((item, write))
        except SheetsError as error:
            item.error = str(error)
    if next_row > grid.height:
        requests.append(
            {
                "appendDimension": {
                    "sheetId": grid.sheet_id,
                    "dimension": "ROWS",
                    "length": next_row - grid.height,
                }
            }
        )
    return requests, writes


def _deliver(google, config, title, items, tab_ids):
    creating = title not in tab_ids
    first = config.header_rows.get(title, 1) - 1
    if creating:
        if not config.create_missing or first:
            raise SheetsError("format")
        sid = randbelow(2**30) + 1
        while sid in tab_ids.values():
            sid = randbelow(2**30) + 1
        tab_ids[title] = sid
        grid = Grid(sid, max(1000, len(items) + 1), 26, [])
    else:
        grid = read_grid(
            google,
            config.document,
            title,
            source=False,
            start=first,
            columns=len(POINTS_HEADER if title == POINTS else FINAL_HEADER),
        )
        if grid.sheet_id != tab_ids[title]:
            raise SheetsError("collision")
    prefix, changes = _plan(grid, title, first, items, creating)
    # Never blindly retry a POST. A subsequent run reads back the remote key and all cells.
    offset = 0
    while offset < len(changes):
        size = 0
        requests = prefix if not offset else []
        end = offset
        while end < len(changes) and end - offset < BATCH:
            change = changes[end][1]
            size += len(packed(change).encode())
            if end > offset and size > 1_500_000:
                break
            requests.append(change)
            end += 1
        try:
            google.batch(config.document, requests)
        except SheetsError as err:
            for item, _ in changes[offset:]:
                item.error = str(err)
            return
        offset = end


def _tabs(google, document):
    tabs = {}
    for entry in google.get(document, "properties(sheetId,title)"):
        try:
            info = entry["properties"]
            title, sid = info["title"], info["sheetId"]
        except (KeyError, TypeError):
            raise SheetsError("partial") from None
        if not isinstance(title, str) or type(sid) is not int or title in tabs:
            raise SheetsError("partial")
        tabs[title] = sid
    return tabs


def export(google, config, store, manual):
    with single_writer():
        items = store.run(_pending, manual)
        grouped = defaultdict(list)
        for item in items:
            if not item.payload:
                item.error = (
                    "Нет ФИО сотрудника" if item.record["kind"] == "points" else "Заявка снова открыта"
                )
            elif item.record["sheet"] not in {*SHEETS.values(), POINTS}:
                item.error = str(SheetsError("payload"))
            else:
                grouped[item.record["sheet"]].append(item)
        if grouped:
            try:
                tabs = _tabs(google, config.document)
            except SheetsError as error:
                for group in grouped.values():
                    for item in group:
                        item.error = str(error)
            else:
                for title, group in grouped.items():
                    try:
                        _deliver(google, config, title, group, tabs)
                    except SheetsError as error:
                        for item in group:
                            item.error = str(error)
        return store.run(_finish, items)
