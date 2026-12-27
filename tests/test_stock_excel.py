"""XLSX preview and apply, using only in-memory ZIP archives from a synthetic database."""

import base64
import io
import zipfile

import pytest
from test_stock_engine import exercise as exercise
from test_stock_registry import get, post, unit

from app.common import Problem
from app.stock_excel import read_book, workbook


def test_excel_noop_selective_change_and_stale_preview(exercise):
    def scenario(c):
        export = get(c, "export")
        assert export["count"] == 72
        assert base64.b64decode(export["file"])[:2] == b"PK"
        plan = post(c, "import/preview", {"file": export["file"]})
        assert all(r["status"] == "same" for r in plan["rows"]) and not plan["absent"]
        sample = [row for _, row in read_book(export["file"])[:2]]
        sample[0][8] = "Учебная полка А"
        sample[1][8] = "Учебная полка Б"
        source = workbook(sample)
        plan = post(c, "import/preview", {"file": source})
        assert [x["status"] for x in plan["rows"]] == ["change", "change"]
        assert len(plan["absent"]) == 70
        assert get(c, "units/1")["unit"]["place"] != sample[0][8]
        apply = {"file": source, "selected": [2], "token": plan["token"]}
        unit(c, 1, "note", note="Проверена оптика")
        with pytest.raises(Problem) as ex:
            post(c, "import/apply", apply)
        assert ex.value.status == 409
        plan = post(c, "import/preview", {"file": source})
        assert post(c, "import/apply", {**apply, "token": plan["token"]})["changed"] == 1
        assert get(c, "units/1")["unit"]["place"] == sample[0][8]
        assert get(c, "units/2")["unit"]["place"] != sample[1][8]
        assert get(c, "export")["count"] == 72

    exercise(scenario)


def test_new_models_remain_unpublished_and_identical_import_is_safe(exercise):
    def scenario(c):
        line = [
            "",
            "Пример XL",
            "Звук",
            "Учебный",
            "",
            "11",
            "СВ-11",
            "S-11",
            "Полка 1",
            "Готов",
            "Провод",
            "",
            "",
            0,
        ]
        second = [*line[:5], 13, "СВ-13", "S-13", *line[8:]]
        source = workbook([line, second])
        plan = post(c, "import/preview", {"file": source})
        assert [r["status"] for r in plan["rows"]] == ["newModel", "newModel"]
        assert (
            post(c, "import/apply", {"token": plan["token"], "file": source, "selected": [2, 3]})[
                "changed"
            ]
            == 2
        )
        model = next(m for m in get(c)["models"] if m["name"] == "Пример XL")
        assert model["accounted"] == 2 and not model["published"]
        again = post(c, "import/preview", {"file": source})
        assert all(x["status"] == "same" for x in again["rows"])
        assert get(c, "export")["count"] == 74

    exercise(scenario)


def test_duplicate_labels_wrong_serial_and_state_are_rejected(exercise):
    def scenario(c):
        row = read_book(get(c, "export")["file"])[0][1]
        duplicate = [*row[:5], "11", "Д-11", "S-11", *row[8:]]
        duplicate[4] = ""
        replacement = [*duplicate[:5], "12", "Д-11", "S-12", *row[8:]]
        retired = [*row[:9], "Списан", *row[10:]]
        collision = [*row[:7], "DEMO-01-02", *row[8:]]
        source = workbook([duplicate, duplicate, replacement, retired, collision])
        plan = post(c, "import/preview", {"file": source})
        assert all(r["status"] == "error" for r in plan["rows"])
        with pytest.raises(Problem):
            post(c, "import/apply", {"file": source, "selected": [2], "token": plan["token"]})
        assert get(c, "export")["count"] == 72

    exercise(scenario)


def test_missing_wrong_format_and_formula_never_imported(exercise):
    def scenario(c):
        original = get(c, "export")["file"]
        target = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(base64.b64decode(original))) as z,
            zipfile.ZipFile(target, "w", compression=8) as w,
        ):
            for name in z.namelist():
                w.writestr(name, z.read(name).replace(b"<is>", b"<f>1+1</f><is>", 1))
        for bad in ("not-base64", "", base64.b64encode(target.getvalue()).decode(), "a" * 128000):
            with pytest.raises(Problem) as ex:
                post(c, "import/preview", {"file": bad})
            assert ex.value.status == 422

    exercise(scenario)
