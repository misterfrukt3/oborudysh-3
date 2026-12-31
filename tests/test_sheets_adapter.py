"""Isolated API boundary. Only requests' transport is replaced, including for OAuth."""

import asyncio
import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import directory, registration, reports_scores, sheets
from app import sheets_http as http
from app.common import EXTERNAL, MB, fixture, packed
from app.sheets_reports import FINAL_HEADER, POINTS_HEADER
from app.store import Store, create_user

HEADER = ["ФИО", "ТГ", "Отделы Media BMSTU", "Роль Media BMSTU", "Организации"]
PERSON = ["Пример Учебный", "@Demo_Test", "Фото, Дизайн", "Активист", "Клуб примеров"]


def cell(value):
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    field = "stringValue" if isinstance(value, str) else "numberValue"
    return {"userEnteredValue": {field: value}, "effectiveValue": {field: value}}


def response(obj, status=200):
    body = obj if isinstance(obj, bytes) else packed(obj).encode()
    return nullcontext(SimpleNamespace(status_code=status, iter_content=lambda _size: [body]))


class Transport:
    """A tiny Sheets v4 grid. Mutate cells only if the entire batch is applicable."""

    def __init__(self):
        self.src, self.dst, self.token = (uuid4().hex for _ in range(3))
        self.config = {
            "enabled": True,
            "directory": {"spreadsheet_id": self.src},
            "reports": {"spreadsheet_id": self.dst},
        }
        self.calls, self.batches, self.errors = [], [], []
        self.before = self.after = None
        self.tabs = {}
        self.tab("Люди", [HEADER, PERSON])
        self.tab("Заявки", [])
        self.tab("Баллы", [])

    def tab(self, title, rows, height=1000, width=26):
        self.tabs[title] = {
            "properties": {
                "sheetId": len(self.tabs)
                if title not in self.tabs
                else self.tabs[title]["properties"]["sheetId"],
                "title": title,
                "sheetType": "GRID",
                "gridProperties": {"rowCount": height, "columnCount": width},
            },
            "data": [{"rowData": [{"values": [cell(v) for v in row]} for row in rows]}],
        }

    def values(self, title):
        return [
            [next(iter(c.get("userEnteredValue", {}).values()), None) for c in r["values"]]
            for r in self.tabs[title]["data"][0]["rowData"]
        ]

    def _batch(self, ops):
        tabs = deepcopy(self.tabs)
        for op in ops:
            if "addSheet" in op:
                p = op["addSheet"]["properties"]
                assert p["title"] not in tabs
                tabs[p["title"]] = {"properties": {**p, "sheetType": "GRID"}, "data": [{"rowData": []}]}
                continue
            index = {t["properties"]["sheetId"]: t for t in tabs.values()}
            if "appendDimension" in op:
                a = op["appendDimension"]
                assert a["dimension"] == "ROWS"
                index[a["sheetId"]]["properties"]["gridProperties"]["rowCount"] += a["length"]
                continue
            u = op["updateCells"]
            start = u["start"]
            assert start["columnIndex"] == 0 and u["fields"] == "userEnteredValue"
            t = index[start["sheetId"]]
            rows = t["data"][0]["rowData"]
            i = start["rowIndex"]
            assert 0 <= i < t["properties"]["gridProperties"]["rowCount"]
            while i >= len(rows):
                rows.append({"values": []})
            cells = u["rows"][0]["values"]
            assert all(
                set(v.get("userEnteredValue", {})) <= {"stringValue", "numberValue"} for v in cells
            )
            rows[i]["values"][: len(cells)] = cells
        self.tabs = tabs
        self.batches.append(ops)

    def send(self, session, method, url, *, params, headers, data, **kw):
        try:
            assert not session.trust_env and kw == {
                "timeout": (4, 12),
                "stream": True,
                "allow_redirects": False,
            }
            self.calls.append(method)
            if url == http.TOKEN:
                assert method == "POST" and b"assertion" in data
                return response(
                    {"access_token": self.token, "expires_in": 3600, "token_type": "Bearer"}
                )
            assert headers["Authorization"] == "Bearer " + self.token
            if self.before:
                return self.before()
            if method == "POST":
                assert url == http.API + self.dst + ":batchUpdate"
                ops = json.loads(data)["requests"]
                self._batch(ops)
                if self.after:
                    self.after()
                return response({"spreadsheetId": self.dst, "replies": [{} for _ in ops]})
            assert method == "GET"
            if "ranges" in params:
                (address,) = params["ranges"]
                quoted, _, area = address.partition("!A")
                assert quoted[0] == quoted[-1] == "'"
                title = quoted[1:-1].replace("''", "'")
                src = title == self.config.get("directory", {}).get("sheet", "Люди")
                doc = self.src if src else self.dst
                assert "effectiveValue" in params["fields"]
                assert ("userEnteredValue" in params["fields"]) != src
                grid = deepcopy(self.tabs[title])
                if src:
                    assert not area
                else:
                    start = self.config["reports"].get("header_rows", {}).get(title, 1)
                    assert area == str(start) + (":P" if title == "Баллы" else ":J")
                    data = grid["data"][0]
                    data["startRow"] = start - 1
                    data["rowData"] = data["rowData"][start - 1 :]
                    for row in data["rowData"]:
                        row["values"] = row["values"][: 16 if title == "Баллы" else 10]
                result = [grid]
            else:
                doc = self.dst
                result = [{"properties": t["properties"]} for k, t in self.tabs.items() if k != "Люди"]
            assert url == http.API + doc
            return response({"spreadsheetId": doc, "sheets": result})
        except (AssertionError, KeyError) as err:
            self.errors.append(type(err).__name__)
            raise


@pytest.fixture(scope="module")
def account():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return {
        "type": "service_account",
        "client_email": f"fixture@{uuid4().hex}.iam.gserviceaccount.com",
        "token_uri": http.TOKEN,
        "private_key_id": uuid4().hex,
        "private_key": key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
    }


@pytest.fixture(autouse=True)
def wire(tmp_path, monkeypatch):
    net = Transport()
    monkeypatch.setattr(requests.Session, "request", lambda s, *a, **kw: net.send(s, *a, **kw))
    with TemporaryDirectory(dir=tmp_path) as root:
        monkeypatch.setattr(http, "ROOT", Path(root))
        yield net
    assert not net.errors


def private(name, obj):
    folder = http.ROOT / "var"
    folder.mkdir(mode=0o700, exist_ok=True)
    file = folder / name
    file.write_text(packed(obj), encoding="utf-8")
    file.chmod(0o600)
    return file


@pytest.fixture
def load(wire, account):
    private(http.ACCOUNT, account)

    def start():
        private(http.CONFIG, wire.config)
        return sheets.load()

    return start


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "fake.sqlite", demo=False, clock=lambda: 1_800_000_000)
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def columns():
    return fixture("settings")["sync"]["columns"]


def person(c, username="demo_test", *, profile=False):
    uid = create_user(
        c.db, {"id": uuid4().int % (2**48) + 1, "username": username, "first_name": "Тест"}, c.now
    )
    if profile:
        c.sql(
            "UPDATE users SET profile=?,verified=created WHERE id=?",
            packed({"last": "Пример", "first": "Учебный"}),
            uid,
        )
    return uid


async def test_off_by_default_rejects_non_private_or_external_configuration(wire, account):
    assert sheets.load() is None
    with pytest.raises(sheets.SheetsError):
        http.read_private("../invalid.json")
    private(http.CONFIG, {"enabled": False})
    assert sheets.load() is None
    cfg = private(http.CONFIG, wire.config)
    with pytest.raises(sheets.SheetsError):
        sheets.load()
    keyfile = private(http.ACCOUNT, account)
    keyfile.chmod(0o644)
    with pytest.raises(sheets.SheetsError):
        sheets.load()
    keyfile.rename(keyfile.with_suffix(".mock"))
    keyfile.symlink_to(keyfile.with_suffix(".mock"))
    with pytest.raises(sheets.SheetsError):
        sheets.load()
    keyfile.unlink()
    for change in (
        {"type": "external_account"},
        {"token_uri": "https://invalid.example/"},
        {"subject": "x"},
    ):
        private(http.ACCOUNT, account | change)
        with pytest.raises(sheets.SheetsError) as raised:
            sheets.load()
        assert raised.value.code == "config"
    private(http.ACCOUNT, account)
    for change in (
        {"enabled": "true"},
        {"host": "invalid.example"},
        {"directory": {"spreadsheet_id": "../../invalid"}},
        {"directory": wire.config["directory"] | {"columns": {"username": "ФИО"}}},
        {"reports": wire.config["reports"] | {"header_rows": {"Чужой": 1}}},
        {"directory": {"spreadsheet_id": wire.dst, "sheet": "Баллы"}},
    ):
        private(http.CONFIG, wire.config | change)
        with pytest.raises(sheets.SheetsError):
            sheets.load()
    cfg.write_text('{"enabled":true,"enabled":false}')
    with pytest.raises(sheets.SheetsError):
        sheets.load()
    assert not wire.calls


async def test_scopes_and_disabled_directions(wire, load, store, columns):
    reports = wire.config.pop("reports")
    client = load()
    assert client.directory_enabled and not client.reports_enabled
    assert client._google._credentials.scopes == [http.SCOPE + ".readonly"]
    with pytest.raises(sheets.SheetsError):
        await client.export(store)
    wire.config.pop("directory")
    wire.config["reports"] = reports
    client = load()
    assert client.reports_enabled and not client.directory_enabled
    with pytest.raises(sheets.SheetsError):
        await client.read_directory(columns)
    with pytest.raises(sheets.SheetsError):
        await client.export(SimpleNamespace(demo=True))
    assert not wire.calls


async def test_five_columns_import_signed_name_and_nick(store, columns, load, wire):
    wire.tab(
        "Люди",
        [
            HEADER,
            [],
            [None, None, "-", "—", "–"],
            ["ФИО", "ТГ", "Отдел, Прод, VFX", "-", "Организации"],
            PERSON,
            ["Образец Тест", "fixture_alt", "-", "-", "Клуб один, Клуб два"],
        ],
    )
    client = load()
    raw = await client.read_directory(columns)
    assert raw["header"] == [columns[k] for k in directory.SOURCE_COLUMNS]
    assert len(raw["rows"]) == 2 and raw["complete"] is raw["available"] is True
    assert raw["rows"][0][1:] == [
        None,
        "demo_test",
        "Пример",
        "Учебный",
        "",
        [MB, "Клуб примеров"],
        ["Фото", "Дизайн"],
        "Активист",
        "",
        "",
    ]
    assert store.run(directory.import_sheet, raw) == 2

    def check(c):
        user = person(c)
        c.signed_in(user)
        assert directory.lookup(c) == (None, "nick")
        form = {"first": "Учебный", "last": "Пример"}
        assert directory.initial_name_match(c, form) is None
        c.signed_username = "Demo_TEST"
        assert directory.initial_name_match(c, form | {"middle": "Другое"}) is None
        hit = directory.initial_name_match(c, form)
        assert hit["data"]["level"] == "Активист" and not hit.get("head")
        assert c.one("SELECT staff FROM grants WHERE user_id=?", user)[0] == "none"
        assert directory.read_sheet(c)[0][raw["rows"][1][0]]["data"]["level"] == EXTERNAL
        return user

    store.run(check)
    wire.tab("Люди", [HEADER, ["Другое Имя", "DEMO_TEST", "Видео", "Глава", "-"], PERSON])
    other = await client.read_directory(columns)
    assert other["rows"][1][0] == raw["rows"][0][0]
    store.run(directory.import_sheet, other)

    def ambiguous(c):
        c.signed_in(person(c))
        c.signed_username = "demo_test"
        return directory.initial_name_match(c, {"first": "Учебный", "last": "Пример"})

    assert store.run(ambiguous) is None
    assert wire.calls == ["POST", "GET", "GET"]


async def test_custom_map_roles_and_external_memberships(wire, load, store, columns):
    title = "Пример ' А"
    wire.config["directory"].update(
        sheet=title,
        columns={
            "id": "Код",
            "telegram": "ID",
            "first": "Имя",
            "last": "Фамилия",
            "username": "Ник",
            "unit": "Отдел",
            "level": "Роль",
            "org": "Участие",
            "faculty": "Факультет",
            "squad": "Отряд",
        },
    )
    cfg = store.run(lambda c: c.cfg)
    header = ["Имя", "Отдел", "Код", "Роль", "Фамилия", "Участие", "Ник", "ID", "Факультет", "Отряд"]
    roles = ["Пенсия", "Ментор", "Стажёр, ССФ", "Активист; Глава", "Руководитель", "ССО"]
    records = [
        [
            "Имя",
            "Фото, Видео, Прод, Дизайн, SMM, VFX" if i < 5 else "",
            "key-" + str(i),
            role,
            "Пример",
            "ССФ, ССО",
            "nick_" + str(i),
            str(uuid4().int % 2**48 + 1),
            cfg["faculties"][0],
            cfg["squads"][0],
        ]
        for i, role in enumerate(roles)
    ]
    wire.tab(title, [header, *records])
    raw = await load().read_directory(columns)
    assert store.run(directory.import_sheet, raw) == len(roles)
    rows = store.run(directory.read_sheet)[0]
    assert [r["data"]["level"] for r in rows.values()] == [
        "Активист",
        "Активист",
        "Стажёр",
        "Активист",
        "Активист",
        EXTERNAL,
    ]
    assert [bool(r.get("head")) for r in rows.values()] == [False, False, False, True, True, False]
    assert set(rows["key-0"]["data"]["unit"]) == {
        "Фотоотдел",
        "Видеоотдел",
        "Прод",
        "Дизайн",
        "SMM",
        "VFX",
    }
    assert rows["key-1"]["telegram"] == int(records[1][7])
    assert not store.run(lambda c: c.one("SELECT 1 FROM grants WHERE staff!='none'"))


@pytest.mark.parametrize(
    ("records", "code"),
    [
        ([], "empty"),
        ([HEADER], "empty"),
        ([HEADER, PERSON, PERSON], "duplicate"),
        ([HEADER[:-1], PERSON], "format"),
        ([HEADER + ["тг"], PERSON], "format"),
        ([HEADER, PERSON, ["Пример Учебный"]], "invalid"),
        ([HEADER, [*PERSON[:3], "Админ", "-"]], "invalid"),
        ([HEADER, [*PERSON[:3], "Старший админ", "-"]], "invalid"),
        ([HEADER, [*PERSON[:2], "Media Tech", "Глава", "-"]], "invalid"),
        ([HEADER, [*PERSON[:3], "—", "-"]], "invalid"),
        ([HEADER, [*PERSON[:3], {"effectiveValue": {"errorValue": {"type": "N_A"}}}, "-"]], "invalid"),
    ],
)
async def test_reject_entire_bad_snapshot(wire, load, columns, records, code):
    wire.tab("Люди", records)
    with pytest.raises(sheets.SheetsError) as err:
        await load().read_directory(columns)
    assert err.value.code == code


async def test_cache_survives_incomplete_grid_or_incompatible_sheet(wire, load, store, columns):
    client = load()
    first = await client.read_directory(columns)
    store.run(directory.import_sheet, first)
    saved = store.run(lambda c: c.one("SELECT data FROM mock_sheet")[0])
    wire.config["directory"]["min_rows"] = 2
    with pytest.raises(sheets.SheetsError) as err:
        await load().read_directory(columns)
    assert err.value.code == "empty"
    wire.tabs["Люди"]["data"][0]["startRow"] = 1
    with pytest.raises(sheets.SheetsError) as err:
        await client.read_directory(columns)
    assert err.value.code == "partial"
    wire.tab("Люди", [HEADER, [*PERSON[:2], "Неизвестный отдел", *PERSON[3:]]])
    raw = await client.read_directory(columns)
    with pytest.raises(directory.SheetUnavailable):
        store.run(directory.import_sheet, raw)
    assert store.run(lambda c: c.one("SELECT data FROM mock_sheet")[0]) == saved


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (302, "network"),
        (403, "access"),
        (429, "limit"),
        (503, "network"),
        (200, "partial"),
    ],
)
async def test_redact_transport_error(wire, load, columns, status, code):
    wire.before = lambda: response(wire.token.encode(), status)
    with pytest.raises(sheets.SheetsError) as err:
        await load().read_directory(columns)
    assert err.value.code == code
    assert wire.token not in str(err.value) and wire.src not in str(err.value)


def booking(c, uid, kind="equipment", reason="", **details):
    return c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,title,org,status,created,updated,closed_at,data)
           VALUES(?,?,?,?,?,?,'closed',?,?,?,?)""",
        uid,
        kind,
        c.now - 7200,
        c.now - 3600,
        "Внутренний текст",
        MB,
        c.now - 8000,
        c.now,
        c.now,
        packed({"reason": reason, **details}),
    ).lastrowid


def pending(c):
    return [dict(row) for row in c.all("SELECT * FROM report_exports ORDER BY key")]


def examples(c):
    uid, other = person(c, profile=True), person(c, "second_test", profile=True)
    c.signed_in(other)
    booking(c, uid, reason="=1+1")
    room = booking(c, uid, "626", reason="+2", actualOpener=uid, actualReceiver=other)
    booking(c, uid, "628", reason="@Пример")
    row = c.one("SELECT * FROM bookings WHERE id=?", room)
    reports_scores.award(c, row)
    reports_scores.award(c, row)
    key = c.one("SELECT id FROM report_scores WHERE kind='open626'")[0]
    reports_scores.correct(c, {"id": key, "amount": -25, "reason": "-Тест"})
    return uid, other, key


async def test_four_tabs_separate_identity_scores_archive_and_literals(wire, load, store):
    uid, other, key = store.run(examples)
    wire.config["reports"].update(create_missing=True, header_rows={"Заявки": 2})
    wire.tab("Заявки", [["Строка архива"]], height=2)
    client = load()
    assert await client.export(store) == {"sent": 6, "failed": 0, "waiting": 0}
    assert not store.run(lambda c: c.one("SELECT 1 FROM report_sheet"))
    assert wire.values("Заявки")[:2] == [["Строка архива"], list(FINAL_HEADER)]
    assert wire.values("Заявки")[2][8] == "=1+1"
    assert wire.values("626")[1][8] == "+2"
    assert wire.values("628")[1][8] == "@Пример"
    assert "Внутренний текст" not in packed(wire.batches)
    scores = wire.values("Баллы")
    assert scores[0] == list(POINTS_HEADER) and len(scores) == 4
    first = next(r for r in scores if r[2] == key)
    assert first[3] == str(uid) and first[6] == "626" and first[11] == first[12]
    assert {r[3] for r in scores[1:]} == {str(uid), str(other)}
    assert len({r[4] for r in scores[1:]}) == 1
    correction = next(r for r in scores if r[13] == key)
    assert correction[12:] == [-0.025, key, str(other), "-Тест"]
    assert all(r["state"] == "sent" for r in store.run(pending))
    calls = list(wire.calls)
    assert await client.export(store, manual=True) == {"sent": 0, "failed": 0, "waiting": 0}
    assert wire.calls == calls


async def test_lost_reply_and_restart_read_back_instead_of_duplicate(wire, load, store):
    store.run(lambda c: booking(c, person(c)))

    def timeout():
        raise requests.Timeout(wire.token)

    wire.after = timeout
    client = load()
    assert await client.export(store) == {"sent": 0, "failed": 1, "waiting": 1}
    (event,) = store.run(pending)
    assert (
        wire.token not in event["error"] and event["state"] == "error" and event["retry"] > event["at"]
    )
    assert len(wire.batches) == 1 and len(wire.values("Заявки")) == 2
    calls = list(wire.calls)
    assert (await client.export(store))["waiting"] == 1 and wire.calls == calls
    wire.after = None
    restarted = load()
    assert await restarted.export(store, manual=True) == {"sent": 1, "failed": 0, "waiting": 0}
    assert len(wire.batches) == 1 and len(wire.values("Заявки")) == 2


async def test_same_second_change_while_http_in_flight(wire, load, store):
    bid = store.run(lambda c: booking(c, person(c), reason="До"))

    def edit():
        store.run(
            lambda c: c.sql("UPDATE bookings SET data=? WHERE id=?", packed({"reason": "После"}), bid)
        )

    client = load()
    wire.after = edit
    assert await client.export(store) == {"sent": 0, "failed": 0, "waiting": 1}
    assert wire.values("Заявки")[1][8] == "До"
    wire.after = None
    assert await client.export(store) == {"sent": 1, "failed": 0, "waiting": 0}
    assert wire.values("Заявки")[1][8] == "После" and len(wire.values("Заявки")) == 2


async def test_points_need_name_and_never_overwrite_an_event(wire, load, store):
    def score(c):
        uid = person(c)
        reports_scores.add(c, "fixture", uid, "bonus", 75)
        return uid

    uid = store.run(score)
    client = load()
    assert (await client.export(store))["failed"] == 1 and not wire.calls
    store.run(
        lambda c: c.sql(
            "UPDATE users SET profile=?,verified=created WHERE id=?",
            packed({"first": "Тест", "last": "Пример"}),
            uid,
        )
    )
    assert (await client.export(store, manual=True))["sent"] == 1
    header, row = wire.values("Баллы")
    row[12] = 2
    wire.tab("Баллы", [header, row])
    store.run(lambda c: c.sql("UPDATE report_exports SET state='waiting'"))
    assert (await client.export(store))["failed"] == 1
    assert len(wire.batches) == 1 and wire.values("Баллы")[1][12] == 2


async def test_concurrent_export_batches_and_exclusive_writer(wire, load, store):
    def many(c):
        uid = person(c)
        for _ in range(153):
            booking(c, uid)

    store.run(many)
    client = load()
    with http.single_writer(), pytest.raises(sheets.SheetsError) as err:
        await load().export(store)
    assert err.value.code == "busy" and not wire.calls
    result = await asyncio.gather(client.export(store), client.export(store))
    assert sorted(r["sent"] for r in result) == [3, 150]
    assert len({r[0] for r in wire.values("Заявки")[1:]}) == 153
    assert len(wire.batches) == 2


async def test_real_registration_binds_only_signed_id_and_preserves_no_admin(
    wire, load, store, columns
):
    wire.tab("Люди", [HEADER, [*PERSON[:3], "Руководитель", "Клуб один, Клуб два"]])
    client = load()
    raw = await client.read_directory(columns)

    def enroll(c):
        directory.import_sheet(c, raw)
        uid = person(c)
        c.sql("UPDATE users SET step='check' WHERE id=?", uid)
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
        c.signed_in(uid)
        c.signed_username = "demo_test"
        assert registration.stage(c) == ("manual", None, "nick")
        form = {"first": "Учебный", "last": "Пример", "unit": ["Видео"], "org": [MB], "level": "Стажёр"}
        reply = registration.act(
            c, {"action": "submit", "version": c.me["version"], "scenario": "manual", "data": form}
        )
        assert reply["status"] == "approved"
        user = c.user(uid)
        assert user["head"] and not user["media_tech"] and user["staff"] == "none"
        assert json.loads(user["profile"])["org"] == [MB, "Клуб один", "Клуб два"]
        return uid

    uid = store.run(enroll)
    again = await client.read_directory(columns)

    def changed_nick(c):
        c.sql("UPDATE users SET username='changed_example' WHERE id=?", uid)
        directory.import_sheet(c, again)
        c.signed_in(uid)
        assert directory.lookup(c)[1] == "reliable"
        c.signed_in(person(c))
        c.signed_username = "demo_test"
        assert directory.lookup(c) == (None, "nick")
        assert directory.initial_name_match(c, {"first": "Учебный", "last": "Пример"}) is None

    store.run(changed_nick)


async def test_five_column_ssf_without_faculty_needs_review_only_for_affected_member(
    wire, load, store, columns
):
    wire.tab("Люди", [HEADER, PERSON, ["Пример Другой", "third_example", "-", "-", "ССФ, ССО"]])
    raw = await load().read_directory(columns)
    assert store.run(directory.import_sheet, raw) == 2

    def inspect(c):
        c.signed_in(person(c, "third_example"))
        c.signed_username = "third_example"
        assert directory.initial_name_match(c, {"first": "Другой", "last": "Пример"}) is None
        row = directory.read_sheet(c)[0][raw["rows"][1][0]]
        assert row["data"]["level"] == EXTERNAL
        assert row["data"]["org"] == ["ССФ", "ССО"]

    store.run(inspect)


async def test_not_our_header_duplicate_key_or_formula_leave_existing_rows_intact(wire, load, store):
    bid = store.run(lambda c: booking(c, person(c)))
    client = load()
    key = f"v3:equipment:{bid}"
    row = [key, "Оборудыш 3.0", "equipment", str(bid)]
    formula = {"userEnteredValue": {"formulaValue": "=1+1"}, "effectiveValue": {"numberValue": 2}}
    for rows in (
        [["Архив"]],
        [FINAL_HEADER, row, row],
        [FINAL_HEADER, [key, "Архив"]],
        [FINAL_HEADER, [*row, formula]],
        [FINAL_HEADER, [formula]],
    ):
        wire.tab("Заявки", rows)
        original = deepcopy(wire.tabs)
        assert await client.export(store, manual=True) == {"sent": 0, "failed": 1, "waiting": 1}
        assert wire.tabs == original and not wire.batches


async def test_one_missing_tab_does_not_stop_others_or_mark_it_as_sent(wire, load, store):
    def make(c):
        uid = person(c)
        for kind, state in (("equipment", "cancelled"), ("626", "rejected")):
            bid = booking(c, uid, kind, reason="Причина теста")
            c.sql("UPDATE bookings SET status=? WHERE id=?", state, bid)

    store.run(make)
    client = load()
    assert await client.export(store) == {"sent": 1, "failed": 1, "waiting": 1}
    wire.tab("626", [])
    assert await client.export(store, manual=True) == {"sent": 1, "failed": 0, "waiting": 0}
    assert wire.values("Заявки")[1][7:9] == ["cancelled", "Причина теста"]
    assert wire.values("626")[1][7:9] == ["rejected", "Причина теста"]
    assert len(wire.batches) == 2


async def test_lost_score_reply_same_names_two_staff_and_no_second_post(wire, load, store):
    wire.config["reports"].update(create_missing=True)
    store.run(examples)

    def lose_only_points():
        target = wire.batches[-1][-1]["updateCells"]["start"]["sheetId"]
        if target == wire.tabs["Баллы"]["properties"]["sheetId"]:
            raise requests.Timeout(wire.token)

    wire.after = lose_only_points
    client = load()
    assert await client.export(store) == {"sent": 3, "failed": 3, "waiting": 3}
    before = deepcopy(wire.batches)
    assert await load().export(store, manual=True) == {"sent": 3, "failed": 0, "waiting": 0}
    assert before == wire.batches
    awards = [r for r in wire.values("Баллы")[1:] if r[13] is None]
    assert len(awards) == len({r[3] for r in awards}) == 2
    assert {r[12] for r in awards} == {0.025}


async def test_size_cap_truncated_json_and_wrong_document(wire, load, columns):
    client = load()
    await client.read_directory(columns)
    wire.before = lambda: response({"spreadsheetId": wire.dst, "sheets": [wire.tabs["Люди"]]})
    with pytest.raises(sheets.SheetsError) as err:
        await client.read_directory(columns)
    assert err.value.code == "partial"
    wire.before = lambda: response(b'{"x":')
    with pytest.raises(sheets.SheetsError) as err:
        await client.read_directory(columns)
    assert err.value.code == "partial"
    with pytest.raises(sheets.SheetsError) as err:
        http._send(
            "GET", http.API + wire.src, headers={"Authorization": "Bearer " + wire.token}, limit=2
        )
    assert err.value.code == "oversize"


async def test_whole_large_snapshot_in_one_request_survives_shorter_replacement(
    wire, load, store, columns
):
    rows = [
        [
            "Образец Учебный",
            f"person_{n}",
            "Фото",
            "Ментор",
            "Клуб",
            {"effectiveValue": {"boolValue": True}},
        ]
        for n in range(1200)
    ]
    header = [*HEADER, "Служебное"]
    wire.tab("Люди", [header, *rows], height=2000)
    client = load()
    first = await client.read_directory(columns)
    assert len(first["rows"]) == 1200 and wire.calls == ["POST", "GET"]

    def apply(c, raw):
        directory.import_sheet(c, raw)
        directory.sync(c, scheduled=True)

    store.run(apply, first)
    wire.tab("Люди", [header, rows[-1]])
    reduced = await client.read_directory(columns)
    with pytest.raises(directory.SheetUnavailable):
        store.run(apply, reduced)
    assert len(store.run(directory.read_sheet)[0]) == 1200


async def test_manual_batch_lost_reply_then_renamed_staff_keeps_points(wire, load, store):
    def make(c):
        uid = person(c, profile=True)
        for i in range(151):
            reports_scores.add(c, f"fixture-{i}", uid, "bonus", 100)
        return uid

    uid = store.run(make)

    def disconnect():
        if len(wire.batches) == 2:
            raise requests.ConnectionError(wire.token)

    wire.after = disconnect
    result = await load().export(store, manual=True)
    assert result == {"sent": 150, "failed": 1, "waiting": 1}
    store.run(
        lambda c: c.sql(
            "UPDATE users SET profile=? WHERE id=?", packed({"first": "Тест", "last": "Другое"}), uid
        )
    )
    assert await load().export(store, manual=True) == {"sent": 1, "failed": 0, "waiting": 0}
    assert len(wire.batches) == 2 and len(wire.values("Баллы")) == 152
    assert {r[3] for r in wire.values("Баллы")[1:]} == {str(uid)}


async def test_reopened_booking_cannot_be_exported(wire, load, store):
    def make(c):
        bid = booking(c, person(c))
        c.sql("UPDATE bookings SET closed_at=NULL,status='pending' WHERE id=?", bid)

    store.run(make)
    result = await load().export(store)
    assert result == {"sent": 0, "failed": 1, "waiting": 1}
    assert not wire.calls
