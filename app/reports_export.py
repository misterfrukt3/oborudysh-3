"""XLSX из той же выборки, что видит старший. Строки никогда не исполняются как формулы."""

import base64
import io
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .stock_excel import MAIN, PACK, REL, XLS


def sheet(rows):
    data = []
    for i, values in enumerate(rows, 1):
        cells = []
        for j, value in enumerate(values):
            ref = chr(65 + j) + str(i)
            if type(value) in (float, int):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                value = "" if value is None else str(value)
                value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", value)
                cells.append(
                    f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
                )
        data.append(f'<row r="{i}">{"".join(cells)}</row>')
    return f'<worksheet xmlns="{MAIN}"><cols><col min="1" max="26" width="23" customWidth="1"/></cols><sheetData>{"".join(data)}</sheetData></worksheet>'


def workbook(sheets):
    content = io.BytesIO()
    names = []
    rel = []
    types = []
    with ZipFile(content, "w", compression=ZIP_DEFLATED) as z:
        for i, (name, rows) in enumerate(sheets.items(), 1):
            names.append(f'<sheet name="{escape(name[:31])}" sheetId="{i}" r:id="rId{i}"/>')
            path = f"worksheets/sheet{i}.xml"
            rel.append(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="{path}"/>')
            types.append(f'<Override PartName="/xl/{path}" ContentType="{XLS}worksheet+xml"/>')
            z.writestr("xl/" + path, sheet(rows))
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>{"".join(names)}</sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{PACK}">{"".join(rel)}</Relationships>',
        )
        z.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{PACK}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        z.writestr(
            "[Content_Types].xml",
            f"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
        <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
        <Default Extension="xml" ContentType="application/xml"/>
        <Override PartName="/xl/workbook.xml" ContentType="{XLS}sheet.main+xml"/>{"".join(types)}</Types>""",
        )
    return {"file": base64.b64encode(content.getvalue()).decode("ascii")}


def analytics(data):
    sheets = {
        "Итоги": [
            ["Период", data["from"], data["to"]],
            ["Сравнение", data["previousFrom"], data["previousTo"]],
            ["Показатель", "Значение", "Предыдущий период"],
            *data["metrics"],
        ]
    }
    for i, t in enumerate(data["tables"], 1):
        sheets[f"{i}. {t['title']}"[:31]] = [t["columns"], *t["rows"]]
    if data.get("months"):
        sheets["Исходы"] = [
            ["Месяц", "Закрыты", "Отказы", "Отмены", "Истёк срок", "Другие исходы", "В работе"],
            *[m["values"] for m in data["months"]],
        ]
    if data.get("catalog"):
        sheets["Каталог"] = [
            ["Категория", "Модели", "Экземпляры", "В рентале", "Дата среза"],
            *[
                [r["label"], r["models"], r["units"], r["rental"], data["updated"]]
                for r in data["catalog"]
            ],
        ]
    return workbook(sheets)


def points(rows):
    return workbook(
        {
            "Баллы": [
                [
                    "Событие",
                    "Дата",
                    "Сотрудник",
                    "ФИО",
                    "Заявка",
                    "День",
                    "Основание",
                    "Ставка",
                    "Начислено",
                    "Статус",
                    "Ошибка",
                    "Исправлено событие",
                    "Кто исправил",
                    "Причина",
                ],
                *[
                    [
                        r["id"],
                        r["at"],
                        r["uid"],
                        r["label"],
                        r.get("bookingLabel"),
                        r["day"],
                        r["title"],
                        r["rate"] / 1000,
                        r["amount"] / 1000,
                        r["state"],
                        r["error"],
                        r["original"],
                        r["actor"],
                        r["reason"],
                    ]
                    for r in rows
                ],
            ]
        }
    )
