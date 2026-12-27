"""One-sheet XLSX exchange. Only values from the reviewed table are ever applied."""

import base64
import binascii
import io
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .common import Problem, bad, clean, conflict, digest, only, packed
from .common import units as text_units
from .stock_engine import fold, quantity
from .stock_registry import edit_model
from .stock_units import STATES, change_unit, get_unit, passport_patch, stamp, text, validate_label

HEADERS = (
    "ID модели",
    "Модель",
    "Категория",
    "Производитель",
    "ID экземпляра",
    "Номер",
    "Инвентарный",
    "Серийный",
    "Место",
    "Состояние",
    "Комплектация",
    "Покупка",
    "Гарантия",
    "Стоимость",
)
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACK = "http://schemas.openxmlformats.org/package/2006/relationships"
XLS = "application/vnd.openxmlformats-officedocument.spreadsheetml."
MAX_FILE = 88 * 1024
MAX_ROWS = 2000


def workbook(rows):
    """Inline strings preserve leading zeros and never turn a field into a formula."""
    entries = []
    for i, values in enumerate([HEADERS, *rows], 1):
        cells = []
        for j, value in enumerate(values):
            raw = "" if value is None else str(value)
            raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", raw)
            cells.append(
                f'<c r="{chr(65 + j)}{i}" t="inlineStr"><is><t xml:space="preserve">{escape(raw)}</t></is></c>'
            )
        entries.append(f'<row r="{i}">{"".join(cells)}</row>')
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            f"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
        <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
        <Default Extension="xml" ContentType="application/xml"/>
        <Override PartName="/xl/workbook.xml" ContentType="{XLS}sheet.main+xml"/>
        <Override PartName="/xl/worksheets/sheet1.xml" ContentType="{XLS}worksheet+xml"/></Types>""",
        )
        z.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{PACK}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets><sheet name="Реестр" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{PACK}"><Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        n = len(entries)
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f"""<worksheet xmlns="{MAIN}"><dimension ref="A1:N{n}"/>
             <sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>
             <cols><col min="1" max="14" width="21" customWidth="1"/></cols>
             <sheetData>{"".join(entries)}</sheetData><autoFilter ref="A1:N{n}"/></worksheet>""",
        )
    return base64.b64encode(data.getvalue()).decode("ascii")


def records(c):
    return [
        tuple(x)
        for x in c.all("""SELECT m.id,m.name,g.name,m.brand,u.id,u.number,u.inventory,u.serial,u.place,u.state,
               u.contents,u.purchased,u.warranty,u.cost FROM units u JOIN models m ON m.id=u.model_id
               JOIN stock_categories g ON g.id=m.category_id WHERE u.removed IS NULL AND m.removed IS NULL
               ORDER BY m.id,u.number,u.id""")
    ]


def export(c):
    rows = [(*r[:9], STATES[r[9]], *r[10:]) for r in records(c)]
    return {"file": workbook(rows), "count": len(rows)}


def xml(z, name):
    raw = z.read(name)
    if b"<!" in raw or b"\x00" in raw:
        bad("Используй обычную таблицу XLSX без вложенных документов.")
    return ET.fromstring(raw)


def values(root):
    return "".join(node.text or "" for node in root.iter(f"{{{MAIN}}}t"))


def read_book(encoded):
    if not isinstance(encoded, str) or len(encoded) > MAX_FILE * 4 // 3 + 4:
        bad("Размер таблицы не должен превышать 88 КБ.")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_FILE:
            bad("Слишком большой файл.")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos = z.infolist()
            if (
                len(infos) > 80
                or len(set(z.namelist())) != len(infos)
                or sum(info.file_size for info in infos) > 5_000_000
            ):
                bad("Слишком большая книга. Оставь только лист реестра.")
            root = xml(z, "xl/worksheets/sheet1.xml")
            strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                strings = [values(e) for e in xml(z, "xl/sharedStrings.xml")]
            output = []
            previous = 0
            for line in root.findall(f"{{{MAIN}}}sheetData/{{{MAIN}}}row"):
                n = int(line.attrib["r"])
                if n <= previous or n > MAX_ROWS + 1:
                    bad("Проверь порядок строк и размер листа. Максимум 2000 записей.")
                previous = n
                record = [""] * len(HEADERS)
                seen = set()
                for cell in line.findall(f"{{{MAIN}}}c"):
                    if cell.find(f"{{{MAIN}}}f") is not None:
                        bad(f"В строке {n} есть формула. Вставь только значения.")
                    target = cell.get("r", "")
                    ref = re.fullmatch(r"([A-N])([0-9]+)", target)
                    if not ref or int(ref[2]) != n or target in seen:
                        bad("Используй столбцы из выгрузки реестра.")
                    seen.add(target)
                    kind = cell.get("t", "n")
                    value = cell.findtext(f"{{{MAIN}}}v", "")
                    if kind == "inlineStr":
                        value = values(cell)
                    elif kind == "s":
                        if not value.isdecimal():
                            bad()
                        value = strings[int(value)]
                    elif kind not in ("str", "n"):
                        bad(f"Неподдерживаемая ячейка {target}. Вставь текст или число.")
                    # Model and passport validators must see the original UTF-16
                    # length, including leading and trailing spaces, just like edits.
                    keep = n > 1 and ref[1] in "BCDFGHIKLM"
                    record[ord(ref[1]) - 65] = value if keep else value.strip()
                if any(field.strip() for field in record):
                    output.append((n, record))
            if not output or output[0] != (1, list(HEADERS)):
                bad("Столбцы не совпали с образцом. Скачай свежую выгрузку.")
            return output[1:]
    except (
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        ET.ParseError,
        zipfile.BadZipFile,
        OSError,
        RuntimeError,
        NotImplementedError,
        binascii.Error,
        EOFError,
    ) as exc:
        raise Problem(
            422, "XLSX", "Не удалось прочитать файл. Используй выгрузку в формате XLSX."
        ) from exc


def integer(raw, *, optional=False):
    if not raw and optional:
        return None
    if not re.fullmatch(r"[0-9]{1,14}", raw):
        bad("Проверь числовые поля и номера.")
    return int(raw)


def parse_row(c, line, categories, models, units, by_label):
    (
        mid,
        name,
        group,
        brand,
        uid,
        number,
        inventory,
        serial,
        place,
        state,
        contents,
        purchase,
        warranty,
        cost,
    ) = line
    mid, uid = integer(mid, optional=True), integer(uid, optional=True)
    if len(number) > 6:
        bad("На наклейке может быть не больше шести цифр.")
    number = integer(number)
    if not quantity(number):
        bad("Номер от 1 до 999999.")
    place = text(place, 120, required=True)
    name = clean(text(name, 100, required=True))
    group = text(group, 80, required=True)
    brand = clean(text(brand, 80, required=True))
    if not fold(name) or group not in categories:
        bad("Проверь название и категорию.")
    if mid is not None and mid not in models:
        bad("Модель с таким ID не найдена. Для новой модели оставь ID пустым.")
    if mid is None:
        mid = next((k for k, m in models.items() if fold(m["name"]) == fold(name)), None)
    current = models.get(mid)
    if current and (
        current["name"] != name
        or current["brand"] != brand
        or current["category_id"] != categories[group]
    ):
        bad("Расхождение с карточкой модели. Измени общие сведения в реестре.")
    if uid is not None and uid not in units:
        bad("Паспорт с таким ID не найден. Для нового экземпляра оставь ID пустым.")
    if uid is None:
        uid = by_label.get((mid, number))
    old = units.get(uid)
    if old and old["model_id"] != mid:
        bad("Модель в паспорте отличается.")
    if state and state != STATES[old["state"] if old else "ready"]:
        bad("Состояние меняется в паспорте отдельным действием.")
    data = {
        "number": number,
        "inventory": inventory,
        "serial": serial,
        "contents": contents,
        "purchased": purchase,
        "warranty": warranty,
        "cost": integer(cost, optional=True),
    }
    if not old:
        demo = {
            "id": 0,
            "model_id": mid,
            "number": 0,
            "inventory": "",
            "serial": "",
            "contents": "",
            "purchased": "",
            "warranty": "",
            "cost": None,
        }
        validate_label(c, mid, number)
        patch = passport_patch(c, demo, data)
        diff = {k: [None, v] for k, v in patch.items()}
        diff["place"] = [None, place]
        status = "new" if mid else "newModel"
    else:
        patch = passport_patch(c, old, data)
        if old["place"] != place:
            patch["place"] = place
        diff = {k: [old[k], v] for k, v in patch.items()}
        status = "change" if diff else "same"
        if patch and (old["state"] == "retired" or current["archived"] is not None):
            bad("Архивная запись. Сначала проверь паспорт в реестре.")
    if not old and current and current["archived"] is not None:
        bad("Архивная модель. Сначала восстанови её.")
    return {
        "mid": mid,
        "uid": uid,
        "name": name,
        "brand": brand,
        "categoryId": categories[group],
        "number": number,
        "status": status,
        "diff": diff,
        "version": old["version"] if old else None,
    }


def plan(c, encoded):
    entries = read_book(encoded)
    categories = {r["name"]: r["id"] for r in c.all("SELECT * FROM stock_categories")}
    models = {r["id"]: r for r in c.all("SELECT * FROM models WHERE removed IS NULL")}
    units = {r["id"]: r for r in c.all("SELECT * FROM units WHERE removed IS NULL")}
    by_label = {
        (u["model_id"], u["number"]): uid for uid, u in units.items() if u["state"] != "retired"
    }
    rows = []
    seen = {}
    known = set()
    for n, line in entries:
        try:
            item = parse_row(c, line, categories, models, units, by_label)
            if item["uid"]:
                known.add(item["uid"])
            if item["uid"] and units[item["uid"]]["state"] == "retired":
                tokens = [("id", item["uid"])]
            else:
                tokens = [("label", fold(item["name"]), item["number"])]
                if item["uid"]:
                    tokens.append(("id", item["uid"]))
            for key, idx in (("inventory", 6), ("serial", 7)):
                if identifier := clean(line[idx]):
                    tokens.append((key, identifier.casefold()))
            item["row"] = n
            for token in tokens:
                if token in seen:
                    other = seen[token]
                    other.update(status="error", error=f"Возможный дубль строки {n}.")
                    bad(f"Возможный дубль строки {other['row']}.")
                seen[token] = item
        except Problem as ex:
            # Never present a shortened name as if it were the original model.
            label = line[1].strip() if text_units(line[1]) <= 100 else f"Строка {n}"
            item = {"row": n, "name": label, "status": "error", "error": ex.message}
        rows.append(item)
    absent = [
        f"{models[u['model_id']]['name']} №{u['number']}"
        for uid, u in units.items()
        if uid not in known and u["model_id"] in models
    ]
    return {"rows": rows, "absent": absent, "token": digest(packed([digest(encoded), rows, absent]))}


def ingest(c, b, *, preview):
    only(b, "file", "token", "selected")
    plan_ = plan(c, b.get("file"))
    if preview:
        return plan_
    if b.get("token") != plan_["token"]:
        conflict("Файл или паспорта изменились. Сверь изменения ещё раз.")
    selected = b.get("selected")
    if not isinstance(selected, list) or not selected or not all(type(v) is int for v in selected):
        bad("Отметь строки для применения.")
    selected = set(selected)
    approved = [
        item
        for item in plan_["rows"]
        if item["row"] in selected and item["status"] in ("new", "newModel", "change")
    ]
    if len(approved) != len(selected):
        bad("В выбранных строках есть ошибки или нет изменений.")
    new_models = {}
    for item in approved:
        patch = {k: v[1] for k, v in item["diff"].items()}
        if item["uid"]:
            change_unit(c, get_unit(c, item["uid"]), patch, "Сверка с Excel")
            continue
        mid = item["mid"]
        if not mid:
            identity = (item["name"], item["categoryId"], item["brand"])
            if identity not in new_models:
                new_models[identity] = edit_model(
                    c,
                    {
                        "data": {
                            "categoryId": item["categoryId"],
                            "name": item["name"],
                            "full": item["name"],
                            "brand": item["brand"],
                        }
                    },
                )["number"]
            mid = new_models[identity]
        uid = c.sql(
            "INSERT INTO units(model_id,"
            + ",".join(patch)
            + ") VALUES(?,"
            + ",".join("?" for _ in patch)
            + ")",
            mid,
            *patch.values(),
        ).lastrowid
        stamp(c, get_unit(c, uid), "Добавлен экземпляр", reason="Сверка с Excel")
        c.sql("UPDATE models SET version=version+1 WHERE id=?", mid)
    c.audit(None, "Применена сверка с Excel", {"rows": sorted(selected)})
    return {"changed": len(approved)}
