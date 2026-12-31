"""Чтение одного целого листа одной версией Sheets API, без поблочного смешивания снимков."""

from dataclasses import dataclass
from math import isfinite

from .sheets_http import SheetsError

PROPERTIES = "properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount))"
FORMULA = object()


@dataclass(frozen=True)
class Grid:
    sheet_id: int
    height: int
    width: int
    rows: list


def _scalar(cell, *, source):
    if not isinstance(cell, dict):
        raise SheetsError("partial")
    if not source:
        entered = cell.get("userEnteredValue")
        if (entered is None and cell.get("effectiveValue")) or "formulaValue" in (entered or {}):
            # Neither a calculated key nor a spilled result is a safe write target.
            return FORMULA
        value = entered
    else:
        value = cell.get("effectiveValue")
    if value is None or value == {}:
        return None
    if not isinstance(value, dict) or len(value) != 1:
        raise SheetsError("partial")
    kind, val = next(iter(value.items()))
    if (kind == "stringValue" and isinstance(val, str)) or (
        kind == "numberValue" and (type(val) is int or (type(val) is float and isfinite(val)))
    ):
        return val
    # An error in a mapped source column is invalid. Ignore unrelated checkbox columns.
    return FORMULA


def read_grid(google, document, title, *, source, start=0, columns=None):
    fields = "effectiveValue" if source else "userEnteredValue,effectiveValue"
    fields = PROPERTIES + ",data(startRow,startColumn,rowData(values(" + fields + ")))"
    # The source is always complete. In reports even a GET excludes archive rows and side columns.
    address = "'" + title.replace("'", "''") + "'"
    if not source:
        address += f"!A{start + 1}:{chr(64 + columns)}"
    sheets = google.get(document, fields, [address])
    try:
        (sheet,) = sheets
        properties = sheet["properties"]
        grid = properties["gridProperties"]
        height, width = grid["rowCount"], grid["columnCount"]
        sheet_id = properties["sheetId"]
        (data,) = sheet["data"]
        if (
            properties["title"] != title
            or properties["sheetType"] != "GRID"
            or type(sheet_id) is not int
            or sheet_id < 0
            or type(height) is not int
            or type(width) is not int
            or height < 1
            or width < 1
            or data.get("startRow", 0) != start
            or data.get("startColumn", 0) != 0
        ):
            raise SheetsError("partial")
        if not source:
            if width < columns or start >= height:
                raise SheetsError("format")
            width = columns
        if height > 100_000 or width > 256 or height * width > 4_000_000:
            raise SheetsError("oversize")
        # Sheets omits the unused tail and represents empty rows/cells as {}.
        records = data.get("rowData", [])
        if not isinstance(records, list) or len(records) > height - start:
            raise SheetsError("partial")
        rows = [[] for _ in range(start)]
        for record in records:
            values = record.get("values", [])
            if not isinstance(values, list) or len(values) > width:
                raise SheetsError("partial")
            rows.append([_scalar(cell, source=source) for cell in values])
        # Formatting can extend the physical grid beyond the last entered value.
        while len(rows) > start and not any(v is not None for v in rows[-1]):
            rows.pop()
        return Grid(sheet_id, height, width, rows)
    except (TypeError, KeyError, ValueError, AttributeError):
        raise SheetsError("partial") from None
