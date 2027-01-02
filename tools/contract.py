"""Offline OpenAPI 3.1 generator for the JSON pilot. Importing it never writes files."""

import argparse
import json
import re
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
SCHEMA_VERSION = 33
PILOT_VERSION = json.loads((OUTPUT.parents[1] / "package.json").read_text())["version"]
T = {"type": "string"}
INT = {"type": "integer"}
B = {"type": "boolean"}
L = {"type": "array", "items": T}
OBJ = {"type": "object"}
ROWS = {"type": "array", "items": OBJ}
IDS = {"type": "array", "items": INT}
OWN_ACCESSORIES = {
    "type": "array",
    "items": {"type": "string", "pattern": "^(lens|battery)(:[1-9][0-9]*)?$"},
    "uniqueItems": True,
    "description": "Свой объектив или аккумулятор для модели камеры в составе. Пример — lens:4. Старые отметки без номера допустимы только для единственной модели камеры.",
}
OWN_REVIEW = {
    "type": "array",
    "items": {"enum": ["lens", "battery"]},
    "uniqueItems": True,
    "readOnly": True,
    "description": "Старая отметка без модели при нескольких камерах. Уточняется в разделе совместимости и не засчитывается автоматически.",
}
NSTR = {"type": ["string", "null"]}
NINT = {"type": ["integer", "null"]}
INSTANT = {**T, "format": "date-time"}
DATE = {**T, "format": "date"}
KEY = {**T, "pattern": "^[A-Za-z0-9_-]{16,96}$"}
COUNTS = {
    **OBJ,
    "additionalProperties": {"type": "integer", "minimum": 1},
    "description": "Идентификаторы моделей в строковых ключах, количества в значениях.",
}
KIND = {**T, "enum": ["equipment", "626", "628"]}
JPEG_URI = {**T, "pattern": "^data:image/jpeg;base64,"}
RETENTION = {
    **INT,
    "minimum": 1,
    "maximum": 120,
    "default": 12,
    "description": "Срок хранения фото каждой сдачи в календарных месяцах по Москве. Нерешённые случаи защищены.",
}


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def object_(mandatory="", **props):
    return {
        "type": "object",
        **({"required": mandatory.split()} if mandatory else {}),
        "properties": props,
    }


def enum(*choices):
    return {"type": "string", "enum": list(choices)}


def array(name):
    return {"type": "array", "items": ref(name)}


def json_type(schema):
    return {"content": {"application/json": {"schema": schema}}}


ROLE = enum(
    "self",
    "me-trainee",
    "me-manual",
    "me-member",
    "me-head",
    "me-admin",
    "me-senior",
    *json.loads((OUTPUT.parents[1] / "fixtures" / "actors.json").read_text()),
)
schemas = {
    "PhoneRole": object_("actor", actor=enum(*ROLE["enum"], "expired", "available-senior"), found=B),
    "RoleSession": object_(
        "boot session",
        boot=ref("Bootstrap"),
        session={
            **T,
            "description": "Случайный ключ учебного сеанса, только в памяти окна. Пустая строка при возврате в свой профиль.",
        },
    ),
    "Error": object_(
        "code message request_id",
        code=T,
        message=T,
        request_id=T,
        fields={"type": "object", "additionalProperties": T},
    ),
    "Receipt": object_(
        "ok",
        ok={"const": True},
        number={"type": ["integer", "string"]},
        version=INT,
        status=T,
        job=INT,
        preview=ref("LevelPreview"),
        deleted=B,
        helpPhotoIds=IDS,
        current=T,
        active=INT,
    ),
    "Init": object_(
        "initData",
        initData={**T, "writeOnly": True},
        transport={**enum("memory", "cookie"), "default": "cookie"},
    ),
    "Session": object_(
        "account csrf expiresAt",
        account=INT,
        csrf=T,
        expiresAt=INSTANT,
        token={**T, "description": "Только при transport=memory."},
    ),
    "Data": object_(
        last=T,
        first=T,
        middle=T,
        unit=L,
        org=L,
        faculty={**T, "description": "Для ССФ. В готовой анкете выбери факультет из config.faculties."},
        squad={**T, "description": "Для ССО. В готовой анкете выбери отряд из config.squads."},
        other=T,
        note=T,
        level=enum("СО/ССФ", "Стажёр", "Активист"),
        explanation=T,
    ),
    "MatchRow": object_(
        "key data relation exact eligible disabled token diff",
        key=T,
        data=ref("Data"),
        username=T,
        relation=T,
        head=B,
        exact={**B, "description": "У строки совпал Telegram ID участника."},
        eligible={**B, "description": "Строку можно выбрать для привязки после проверки."},
        disabled={**B, "description": "Уровень неактивен. В data и diff его нет."},
        token=T,
        diff=OBJ,
    ),
    "ReviewMatches": object_(
        "items manualToken",
        items=array("MatchRow"),
        error=T,
        manualToken={
            **T,
            "description": "Для решения manual. Сохрани значение при открытии подтверждения.",
        },
    ),
    "ApplicationMatches": object_(
        "items reviewToken",
        items=array("MatchRow"),
        checkedAt=NSTR,
        error=T,
        reviewToken={
            **T,
            "description": "Снимок сравнения, включая совпадения ника и имени. Нужен для одобрения первой анкеты.",
        },
    ),
    "Person": object_(
        "id version",
        id=INT,
        version=INT,
        profileVersion=INT,
        impact=ref("Impact"),
        canDelete=B,
        hasTelegramPhoto={
            **B,
            "description": "Только в карточке подтверждённого участника для администратора.",
        },
        sync={"anyOf": [ref("ReviewMatches"), {"type": "null"}]},
        verified=B,
        username=T,
        staff=enum("none", "admin", "senior"),
        head=B,
        mediaTech=B,
        profile={"anyOf": [ref("Data"), {"type": "null"}]},
    ),
    "ParticipantPhoto": object_("image", image={"anyOf": [JPEG_URI, {"type": "null"}]}),
    "Rights": object_(
        "member admin senior special", member=B, admin=B, senior=B, special=B, active=B, register=B
    ),
    "Document": object_(
        "id version summary body", id=T, version=INT, summary=T, body=T, required=B, title=T
    ),
    "Version": object_(
        "version data submittedAt", version=INT, data=ref("Data"), submittedAt=T, explanation=T
    ),
    "Application": object_(
        "number version status kind data history",
        number=INT,
        version=INT,
        status=enum("pending", "approved", "rejected", "correction"),
        kind=enum("registration", "change"),
        data=ref("Data"),
        history=array("Version"),
        matches=ref("ApplicationMatches"),
        dueAt=T,
        username=T,
        submittedAt=T,
        stale=B,
        late=B,
    ),
    "Bootstrap": object_(
        "me rights stage rules revision",
        me=ref("Person"),
        rights=ref("Rights"),
        stage=enum(
            "intro",
            "rules",
            "username",
            "match",
            "wrong",
            "other",
            "manual",
            "waiting",
            "member",
            "locked",
            "paused",
            "maintenance",
        ),
        revision=INT,
        now=INSTANT,
        matchReason=NSTR,
        phoneRole=ROLE,
        training=object_(generation=T, offset=INT),
        demo=B,
        connected=B,
        integrations=object_(work=B, history=B, reports=B, directory=B),
        starts=L,
        needsConsent=B,
        config=object_(organizations=L, departments=L, faculties=L, squads=L, disabledOrgs=L, levels=L),
        match={"anyOf": [object_("data token", data=ref("Data"), token=T, head=B), {"type": "null"}]},
        inbox=array("Notification"),
        rules=array("Document"),
        application={"anyOf": [ref("Application"), {"type": "null"}]},
    ),
    "Draft": object_(
        "version baseVersion data",
        version=INT,
        baseVersion=INT,
        previousBase={
            **INT,
            "description": "Исходная версия черновика, если подтверждённые поля профиля изменились.",
        },
        data={"anyOf": [ref("Data"), {"type": "null"}]},
    ),
    "Registration": object_(
        "version action",
        version=INT,
        action=enum("start", "accept", "branch", "back", "confirm", "submit"),
        scenario=enum("manual", "other", "wrong"),
        versions={"type": "object", "additionalProperties": INT},
        matchToken=T,
        draftVersion=INT,
        data=ref("Data"),
    ),
    "ApplicationAction": object_(
        "version action",
        version=INT,
        action=enum("approve", "reject", "return", "resubmit"),
        reviewToken={**T, "description": "При approve для регистрации передай matches.reviewToken."},
        fields=L,
        level=T,
        reason=T,
        explanation=T,
        data=ref("Data"),
        profileVersion=INT,
        draftVersion=INT,
    ),
    "Manage": object_(
        "version action",
        version=INT,
        action=enum(
            "rights",
            "restrict",
            "lift",
            "archive",
            "restore",
            "level_preview",
            "level",
            "delete",
            "manual",
            "bind",
            "sync",
            "channel_check",
        ),
        staff=enum("none", "admin", "senior"),
        head=B,
        reason=T,
        restriction=INT,
        check=INT,
        confirm=B,
        kind=enum("mistake", "test"),
        cancel=IDS,
        plan=ref("Handoff"),
        scopes=L,
        replace=INT,
        until={"type": ["string", "null"], "format": "date-time"},
        level=T,
        token={
            **T,
            "description": "При manual обязателен sync.manualToken. При bind нужен token строки. Для level используй preview.token после level_preview.",
        },
    ),
    "People": object_("items", items=array("PeopleRow")),
    "Queue": object_(
        "items",
        items={
            "type": "array",
            "items": object_("number kind version", number=INT, version=INT, kind=T),
        },
    ),
    "Notification": object_("id message route at", id=INT, message=T, route=T, at=T),
    "Contact": object_("name username", name=T, username=T),
    "HelpAttachment": object_(
        "kind title", kind=enum("photo", "video", "link"), title=T, url=T, image=T, photo=INT
    ),
    "HelpPicture": object_("image", image=T),
    "HintTemplate": object_("key title text", key=T, title=T, text=T),
    "FAQ": object_(
        "category question answer", category=T, question=T, answer=T, materials=array("HelpAttachment")
    ),
    "SheetSettings": object_(
        "interval threshold summaryMinutes notify recipients columns",
        interval=INT,
        threshold=INT,
        summaryMinutes=INT,
        notify=B,
        recipients={"type": "array", "items": INT},
        columns={"type": "object", "additionalProperties": T},
    ),
    "SettingsPatch": object_(
        contacts=array("Contact"),
        fallback=ref("Contact"),
        organizations=L,
        departments=L,
        faculties=L,
        squads=L,
        levels=L,
        disabledOrgs=L,
        reminderMinutes=INT,
        reminderText=T,
        reasons=L,
        restrictionReasons=L,
        terms={"type": "array", "items": INT},
        modes={"type": "object"},
        requireNote=B,
        help=array("FAQ"),
        bookingHints={"type": "object", "additionalProperties": T},
        sync=ref("SheetSettings"),
    ),
    "Settings": object_(
        "version data",
        version=INT,
        data=ref("SettingsPatch"),
        columns=L,
        hintTemplates=array("HintTemplate"),
        documents=array("Document"),
        history={"type": "array", "items": {"type": "object"}},
    ),
    "ProfileChange": object_(
        "version data", version=INT, comparedVersion=INT, draftVersion=INT, data=ref("Data")
    ),
    "SyncReport": object_(
        "count matched manual day next issues runs",
        count=INT,
        matched=INT,
        manual=INT,
        day=INT,
        next=T,
        last={"type": ["string", "null"]},
        error={"type": ["string", "null"]},
        issues={"type": "array", "items": {"type": "object"}},
        runs=array("SyncRun"),
    ),
    "ChangedBooking": object_(
        "number displayNo issued gained lost", number=INT, displayNo=INT, issued=B, gained=L, lost=L
    ),
    "SyncChange": object_(id=INT, name=T, diff=OBJ, affected=array("ChangedBooking")),
    "SyncRun": object_(
        "id at checked matched changes issues added removed",
        id=INT,
        at=T,
        scope={"type": ["integer", "null"]},
        error={"type": ["string", "null"]},
        checked=INT,
        matched=INT,
        changes=array("SyncChange"),
        issues={"type": "array", "items": {"type": "object"}},
        unlinked={"type": "array", "items": {"type": "object"}},
        added=L,
        removed=L,
    ),
    "Start": object_("version start", version=INT, start=T),
    "Rules": object_("version required summary body", version=INT, required=B, summary=T, body=T),
    "Table": object_("data token", data={"type": "object"}, token=T),
    "Changes": object_(
        "revision stage now uid mode senior",
        revision=INT,
        stage=T,
        now=T,
        uid=INT,
        mode=T,
        senior=B,
        phoneRole=ROLE,
    ),
    "Empty": {**OBJ, "maxProperties": 0},
    "Launch": object_("actor", actor=T, found=B, expired=B),
    "LaunchResult": object_("initData", initData=T),
    "Health": object_("ready test", ready=B, test={"const": True}),
    "SettingsUpdate": object_("version data", version=INT, data=ref("SettingsPatch")),
    "Impact": object_(
        "version own jobs team check checkState",
        version=T,
        own=ROWS,
        jobs=ROWS,
        team=ROWS,
        check=NINT,
        checkState={**NSTR, "enum": ["automatic", "manual", None]},
    ),
    "Handoff": object_(version=T, urgent=B, targets={**OBJ, "additionalProperties": NINT}),
    "Snapshot": object_("at size version bookings", at=INSTANT, size=INT, version=INT, bookings=INT),
    "Backups": object_(
        "available",
        available=B,
        due=NSTR,
        failed=NSTR,
        manual={"anyOf": [ref("Snapshot"), {"type": "null"}]},
        weekly={"anyOf": [ref("Snapshot"), {"type": "null"}]},
    ),
    "BackupResult": object_("ok snapshot", ok={"const": True}, snapshot=ref("Snapshot")),
    "SyncResult": {
        "anyOf": [
            object_(
                "ok changed issues",
                ok={"const": True},
                run=INT,
                changed=INT,
                issues=INT,
                error=NSTR,
                finishedAt=NSTR,
            ),
            object_("ok job status", ok={"const": True}, job=INT, status=enum("waiting")),
        ]
    },
    "DirectoryJob": object_(
        "job status changed issues error finishedAt",
        job=INT,
        status=enum("waiting", "running", "finished"),
        changed=INT,
        issues=INT,
        error=NSTR,
        finishedAt=NSTR,
    ),
    "CheckVersion": object_("version", version=INT),
    "WorkRoute": object_(
        "version simulated current options active checks pending reviews token",
        version=INT,
        simulated=B,
        current=NSTR,
        options=array("ChannelOption"),
        active=INT,
        checks=INT,
        pending=INT,
        reviews=INT,
        token=T,
    ),
    "ChannelOption": object_("key name", key=T, name=T),
    "ChangeChannel": object_(
        "version token target confirm", version=INT, token=T, target=T, confirm={"const": True}
    ),
    "LevelPreview": object_(
        "token before after gained lost bookings held",
        token=T,
        before=T,
        after=T,
        gained=array("LevelModel"),
        lost=array("LevelModel"),
        bookings=array("LevelBooking"),
        held=array("HeldModel"),
    ),
    "LevelModel": object_("id name", id=INT, name=T, count=INT),
    "LevelBooking": object_(
        "number start end status gained lost",
        number=INT,
        start=INSTANT,
        end=INSTANT,
        status=T,
        gained=array("LevelModel"),
        lost=array("LevelModel"),
    ),
    "HeldModel": object_(
        "number name unit end returned", number=INT, name=T, unit=NINT, end=INSTANT, returned=B
    ),
}

# These objects describe common fields. Several operations accept different fields depending
# on the specific action and caller. Validation of the combination belongs to the endpoint.
schemas.update(
    {
        "Watch": object_("enabled", enabled=B),
        "Confirm": object_("confirmed", confirmed=B),
        "Correction": object_("id amount reason", id=T, amount=INT, reason=T),
        "DeliveryCheck": object_("delivered", delivered=B),
        "TransportCheck": object_(
            "action attempts", action=enum("received", "retry", "discard"), attempts=INT, message=INT
        ),
        "Generation": object_("generation", generation=INT),
        "Template": object_("data", data=OBJ),
        "Commands": object_("commands", commands=L),
        "Link": object_("route message", route=T, message=T),
        "ChatID": object_("chatId", chatId=T),
        "Forward": {"anyOf": [ref("ChatID"), object_("status", status=enum("hidden"))]},
        "TalkSettings": object_(
            "version categories templates warnMinutes urgentMinutes chatMonths appealMonths",
            version=INT,
            categories=ROWS,
            templates=L,
            warnMinutes=INT,
            urgentMinutes=INT,
            chatMonths=INT,
            appealMonths=INT,
        ),
        "UnitBlockPreview": object_("ok token", ok={"const": True}, token=T),
        "ImportPreview": object_("ok rows token", ok={"const": True}, rows=ROWS, token=T),
        "Projection": {**OBJ, "description": "Состав полей зависит от состояния и действующих прав."},
        "Collection": object_("items", items=ROWS),
        "VersionData": object_("version data", version=INT, data=OBJ),
        "AlertSettings": object_(
            "enabled channelHours seniorHours recipients",
            enabled=B,
            channelHours={**INT, "minimum": 1, "maximum": 720},
            seniorHours={**INT, "minimum": 1, "maximum": 720},
            recipients=IDS,
        ),
        "AlertUpdate": object_("version data", version=INT, data=ref("AlertSettings")),
        "ReminderSettings": object_(
            "version data alerts",
            version=INT,
            data=OBJ,
            alerts=object_(
                "version data team decisionHours",
                version=INT,
                data=ref("AlertSettings"),
                decisionHours=INT,
                team={"type": "array", "items": object_("id name", id=INT, name=T)},
            ),
        ),
        "NewRecord": object_("data", version=INT, data=OBJ),
        "File": object_(
            "file",
            file={**T, "contentEncoding": "base64", "description": "Книга XLSX в JSON."},
            count=INT,
        ),
        "ModelParts": {
            "type": "array",
            "maxItems": 20,
            "items": object_(
                "name quantity",
                name={**T, "minLength": 1, "maxLength": 120},
                quantity={**INT, "minimum": 1, "maximum": 999999},
            ),
            "description": "Состав одной неделимой единицы. Суммарная запись до 500 знаков UTF-16. Пустой массив снимает состав, пропуск сохраняет прежний.",
        },
        "RegistryModel": object_("id name", id=INT, name=T, packageParts=ref("ModelParts")),
        "Registry": object_(categories=ROWS, blocks=ROWS, models=array("RegistryModel")),
        "ModelDetail": object_("model units", model=ref("RegistryModel"), units=ROWS),
        "ModelCreate": object_("data", data=object_(packageParts=ref("ModelParts"))),
        "ModelUpdate": object_(
            "version data", version=INT, data=object_(packageParts=ref("ModelParts"))
        ),
        "Passport": object_("unit team", unit=OBJ, team=ROWS, token=T),
        "ModelAction": object_(
            "action version",
            action=enum("archive", "restore", "remove"),
            version=INT,
            reason=T,
            confirmed=B,
        ),
        "AddUnits": object_("version numbers place", version=INT, numbers=IDS, place=T, contents=T),
        "UnitAction": object_(
            "action version",
            action=enum("edit", "move", "note", "unpin", "problem", "remove", "state"),
            version=INT,
            data=OBJ,
            reason=T,
            place=T,
            note=T,
            photo=T,
            token=T,
            confirmed=B,
            state=T,
            pin=B,
        ),
        "Block": object_(
            models=IDS, categories=IDS, starts=NSTR, until=NSTR, reason=T, hidden=B, token=T
        ),
        "StockImport": object_("file", file={**T, "contentEncoding": "base64"}, token=T, selected=IDS),
        "Kit": object_(
            id=INT, version=INT, name=T, description=T, items=COUNTS, shared=B, published=B, remove=B
        ),
        "Cart": object_(
            "version data",
            version=INT,
            data={"type": ["object", "null"]},
            updated=NSTR,
            expires=NSTR,
            ownReview=OWN_REVIEW,
        ),
        "CartUpdate": object_(
            "version data",
            version=INT,
            data={"type": ["object", "null"]},
            studioVersion={
                **INT,
                "minimum": 1,
                "description": "При копировании из открытой брони студии передай её текущую версию вместе с data.linked.",
            },
        ),
        "BookingBrief": object_(
            "number displayNo version kind status title start end",
            number={**INT, "description": "Постоянный идентификатор брони в маршрутах и командах"},
            displayNo={**INT, "description": "Номер для показа вместе с видом ресурса или студией"},
            linkedDisplayNo=NINT,
            linkedKind={"type": ["string", "null"]},
            version=INT,
            kind=KIND,
            status=T,
            title=T,
            originalStudioClosed={
                **B,
                "description": "На исходное время студия закрыта. Предложить другой интервал или студию.",
            },
            start=INSTANT,
            end=INSTANT,
            org=T,
        ),
        "BookingList": object_("items", items=array("BookingBrief"), next=NINT),
        "BookingReference": object_(
            "id displayNo kind label", id=INT, displayNo=INT, kind=KIND, label=T
        ),
        "BookingReferences": object_("items", items=array("BookingReference")),
        "RentalHome": object_(
            "items total draft", items=array("BookingBrief"), total=INT, draft=ref("Cart"), board=INT
        ),
        "NewBooking": object_(
            "kind start end title org",
            kind=KIND,
            start=INSTANT,
            end=INSTANT,
            title=T,
            org=T,
            note=T,
            items=COUNTS,
            own=OWN_ACCESSORIES,
            responsible=B,
            purpose=T,
            linked=NINT,
            kit=NINT,
            needs=L,
            assistance=T,
            draftVersion=INT,
        ),
        "BookingAction": object_(
            "version action",
            version=INT,
            action=enum(
                "edit",
                "accept_offer",
                "keep_time",
                "cancel",
                "approve",
                "approve_take",
                "take",
                "assign",
                "release",
                "transfer",
                "answer_transfer",
                "confirm",
                "propose",
                "decline",
                "correct",
                "cancel_staff",
            ),
            kind=KIND,
            start=INSTANT,
            end=INSTANT,
            items=COUNTS,
            own=OWN_ACCESSORIES,
            note=T,
            purpose=T,
            needs=L,
            assistance=T,
            reason=T,
            slot=T,
            target=INT,
            accept=B,
            invite=INT,
            options=ROWS,
            teamUnavailable=B,
            index=INT,
        ),
        "RoomPhotoState": object_("version available", version={**INT, "minimum": 0}, available=B),
        "RentalRules": object_(
            "data photos",
            data=OBJ,
            blocked=OBJ,
            blocks=ROWS,
            active=ROWS,
            version=INT,
            photos=object_("626 628", **{room: ref("RoomPhotoState") for room in ("626", "628")}),
        ),
        "StudioPhoto": object_("image", image=JPEG_URI),
        "StudioPhotoUpdate": object_(
            "version image",
            version={**INT, "minimum": 0},
            image={
                "anyOf": [
                    {**T, "pattern": "^data:image/(jpeg|png);base64,", "maxLength": 1900000},
                    {"type": "null"},
                ],
                "description": "Фото помещения. null удаляет опубликованное фото только этой студии.",
            },
        ),
        "StudioBlock": object_(
            room=enum("626", "628"), start=INSTANT, end=INSTANT, reason=T, remove=INT
        ),
        "CatalogPage": object_(
            "ids categories page size total query category",
            ids=IDS,
            categories=L,
            page=INT,
            size=INT,
            total=INT,
            query=T,
            category=T,
            onlyFree=B,
            compatibility=OBJ,
        ),
        "CatalogItem": object_(
            "id name",
            id=INT,
            name=T,
            kind=T,
            photo=T,
            category=T,
            total=INT,
            packageParts=ref("ModelParts"),
            available=INT,
            availableNow={
                **INT,
                "description": "Сейчас свободно при просмотре без срока. Количество для будущей съёмки ограничено total.",
            },
            allowed=B,
            reason=NSTR,
            guide=T,
            guideUrl=T,
            description=T,
        ),
        "PlanningQuery": {
            "anyOf": [
                object_(
                    "kind",
                    kind=KIND,
                    start=INSTANT,
                    end=INSTANT,
                    month=DATE,
                    day=DATE,
                    week={
                        **B,
                        "description": "Для студий — доступность обеих комнат с понедельника по воскресенье по Москве.",
                    },
                    items=COUNTS,
                    model=INT,
                    kit={
                        **INT,
                        "description": "Для view=kits проверить версию доступного пользователю набора.",
                    },
                    view={**enum("catalog", "cart", "kits"), "default": "catalog"},
                    onlyFree={
                        **B,
                        "description": "Для каталога с выбранным сроком отфильтровать доступные модели до разбивки на страницы.",
                    },
                    page={**INT, "minimum": 0, "maximum": 1000000, "default": 0},
                    q={**T, "maxLength": 100},
                    category={**T, "maxLength": 100},
                    responsible=B,
                    exclude=INT,
                    needs=L,
                ),
                object_(
                    "view",
                    view=enum("mine"),
                    history=B,
                    cursor=NINT,
                    q=T,
                    kind=T,
                    state=T,
                    after=DATE,
                    before=DATE,
                ),
            ]
        },
        "PlanningResult": {
            "anyOf": [
                object_(
                    "now warnings error fields",
                    now=INSTANT,
                    warnings={"type": "array"},
                    error=T,
                    code=T,
                    opensAt={**INSTANT, "description": "Точный момент открытия подачи при TOO_EARLY."},
                    fields=OBJ,
                    pauses={
                        **OBJ,
                        "description": "Пауза приёма новых заявок по ресурсам. При изменении прежней заявки поле отсутствует.",
                        "propertyNames": KIND,
                        "additionalProperties": object_("reason until", reason=T, until=NSTR),
                    },
                    models=array("CatalogItem"),
                    catalog=ref("CatalogPage"),
                    kitVersion=INT,
                    days={
                        **OBJ,
                        "description": "Для техники по московским датам. Без состава и выбранной модели показываем график.",
                        "additionalProperties": object_(
                            "state issue receive byAgreement",
                            state=enum("free", "some", "busy", "schedule", "closed"),
                            byAgreement={
                                **B,
                                "description": "Для передачи вне обычных часов нужна договорённость с куратором.",
                            },
                            issue={"type": "array", "items": L},
                            receive={"type": "array", "items": L},
                        ),
                    },
                    rooms=OBJ,
                    week={
                        **OBJ,
                        "description": "Даты YYYY-MM-DD. Для каждой студии возвращаются hours, free и обезличенные busy.",
                    },
                    suggestions=ROWS,
                ),
                ref("BookingList"),
            ]
        },
        "Work": object_(
            "number version status kind actions",
            number=INT,
            version=INT,
            kind=KIND,
            status=T,
            held=ROWS,
            actions=L,
            staged={
                **OBJ,
                "description": "Снимки текущего сотрудника по назначению. Для обмена ключ exchange:<unit> содержит id исходного экземпляра из held[].unit.",
            },
            hints=OBJ,
            originalStudioClosed=B,
            own=OWN_ACCESSORIES,
            ownReview=OWN_REVIEW,
            title=T,
            admin=B,
            senior=B,
            start=INSTANT,
            end=INSTANT,
            now=INSTANT,
        ),
        "WorkAction": object_(
            "action version",
            version=INT,
            action=enum(
                "permit",
                "revoke",
                "submit",
                "receive",
                "issue",
                "extra",
                "exchange",
                "eta",
                "offer",
                "accept",
                "withdraw",
                "refuse",
                "review",
                "open",
                "studio",
                "part",
                "handover",
                "resolve",
                "reopen",
            ),
            photos=IDS,
            units={
                "anyOf": [
                    IDS,
                    {
                        "type": "array",
                        "items": object_(
                            "id model number", id=INT, model=INT, number=INT, condition=T, photo=NINT
                        ),
                    },
                ]
            },
            old=INT,
            damage=T,
            location=NSTR,
            opener=INT,
            note=T,
            place=T,
            instruction=T,
            until=INSTANT,
            eta=INSTANT,
            items=COUNTS,
            event=INT,
            reason=T,
            accept=B,
            issues=ROWS,
            case=INT,
            revision=INT,
            verdict=T,
            effect=T,
            feature=NSTR,
            outcome=enum("accept", "note", "problem"),
        ),
        "WorkSettings": object_(
            "version maximum places retentionMonths",
            version=INT,
            maximum=INT,
            places=ROWS,
            retentionMonths=RETENTION,
        ),
        "WorkSettingsUpdate": object_(
            "version maximum places",
            version=INT,
            maximum=INT,
            places=ROWS,
            retentionMonths=RETENTION,
            confirmShortening={**B, "description": "Значение true обязательно при сокращении срока."},
        ),
        "StagePhoto": object_(
            "version purpose",
            version=INT,
            purpose=enum("submit", "receive", "exchange", "studio", "issue", "extra", "part"),
            conditionUnits={
                **IDS,
                "minItems": 1,
                "maxItems": 1000,
                "uniqueItems": True,
                "description": "При загрузке фото для issue или extra сверх общего лимита укажи уникальные ID доступных экземпляров с новым замечанием. При подтверждении для каждого нужна своя фотография.",
            },
            old={
                **INT,
                "description": "Только для exchange. Обязательный id исходной вещи из held[].unit.",
            },
            image={**T, "pattern": "^data:image/png;base64,", "maxLength": 1900000},
            remove=INT,
        ),
        "WorkPhoto": object_("id image at", id=INT, image=T, at=INSTANT),
        "TaskOverview": object_(
            "date issue receive pending correction approved",
            date=DATE,
            issue=INT,
            receive=INT,
            pending=INT,
            correction=INT,
            approved=INT,
        ),
        "TaskQuery": object_(
            "view",
            view=enum(
                "orders", "search", "applicants", "day", "week", "tasks", "digest", "assignment", "desk"
            ),
            date=DATE,
            resource=T,
            quick=T,
            mode=T,
            group=T,
            filters=OBJ,
            page=INT,
            number=INT,
            slot=T,
            uid=INT,
        ),
        "PublicPresence": {
            **object_("name free until", name=T, free=B, until=INSTANT),
            "additionalProperties": False,
        },
        "Board": object_(
            "people count watching now",
            people=array("PublicPresence"),
            count=INT,
            watching=B,
            now=INSTANT,
        ),
        "Desk": object_("version now visits", version=INT, now=INSTANT, visits=ROWS),
        "DeskAction": object_(
            "action version",
            action=enum("claim", "leave", "presence"),
            version=INT,
            visible=B,
            audience=enum("members"),
            free=B,
            until=NSTR,
            busy=ROWS,
            visits=ROWS,
        ),
        "Take": object_("version key", version=INT, key=T, signature=NSTR, accept=B),
        "TaskPreference": object_(
            "action",
            action=enum("clear", "remember", "save", "remove"),
            query=T,
            label=T,
            filters=OBJ,
            id=INT,
        ),
        "Dialog": object_(
            "number version messages",
            number=NINT,
            version=INT,
            messages=ROWS,
            unread=INT,
            title=T,
            mine=B,
            anonymous=B,
            route=T,
        ),
        "TalkPhotos": {
            "type": "array",
            "maxItems": 5,
            "items": {"anyOf": [object_("upload", upload=INT), {**INT, "minimum": 1, "maximum": 6}]},
            "description": "Ссылки на собственные загрузки. Числа 1–6 обозначают учебные образцы.",
        },
        "TalkUpload": {
            "anyOf": [
                object_(
                    "image",
                    image={**T, "maxLength": 1900000, "pattern": "^data:image/(jpeg|png);base64,"},
                    booking=INT,
                    thread=INT,
                    private=B,
                    broadcast=B,
                ),
                object_("remove", remove={**IDS, "minItems": 1, "maxItems": 5}),
            ]
        },
        "TalkPhoto": object_(image=T, sample=INT, delivered=NSTR, expires=NSTR),
        "Question": object_(
            "topic",
            topic=T,
            text=T,
            anonymous=B,
            subject=NINT,
            related=NINT,
            confirm=B,
            replyInBot=B,
            photos=ref("TalkPhotos"),
        ),
        "DialogAction": object_(
            "action",
            action=enum(
                "send",
                "note",
                "continue",
                "read",
                "work",
                "skip",
                "transfer",
                "category",
                "close",
                "rate",
            ),
            version=INT,
            ids=IDS,
            text=T,
            topic=T,
            reply=NINT,
            to=INT,
            solved=B,
            comment=T,
            photos=ref("TalkPhotos"),
        ),
        "BotAction": object_(
            "action",
            action=enum("open", "ask", "reply"),
            number=INT,
            version=INT,
            confirm=B,
            text=T,
            data=ref("Question"),
            photos=ref("TalkPhotos"),
            reply=NINT,
        ),
        "Broadcast": object_(text=T, mode=T, filters=OBJ, excluded=IDS, photos=ref("TalkPhotos")),
        "BroadcastAction": object_(
            "action version", action=enum("send", "retry"), confirm=B, version=INT, retryIds=IDS
        ),
        "Messages": object_("messages", messages=ROWS),
        "Digest": object_("title items", title=T, day=T, items=ROWS, token=T, route=T, empty=B, skip=B),
        "Period": object_("period", period=T),
        "Publish": object_("period token confirm", period=T, token=T, confirm={"const": True}),
        "Arrival": object_("number version arrival", number=INT, version=INT, arrival=INSTANT),
        "Demand": object_(
            "model quantity starts ends",
            model=INT,
            quantity=INT,
            starts=INSTANT,
            ends=INSTANT,
            booking=NINT,
        ),
        "Sample": object_(
            "sample",
            sample=enum(
                "new",
                "approve",
                "repeat",
                "issue",
                "return",
                "overdue",
                "studio",
                "support",
                "morning",
                "evening",
                "personal",
            ),
        ),
        "Exchange": object_("exchange", exchange=ROWS),
        "Samples": object_("examples", examples={**OBJ, "additionalProperties": T}),
        "ScriptClock": object_(
            "now wall version offset resettable times events",
            now=INSTANT,
            wall=INSTANT,
            version=INT,
            offset=INT,
            resettable=B,
            times=ROWS,
            events=ROWS,
        ),
        "Advance": object_("version target", version=INT, target=T),
        "Reset": object_("version confirm", version=INT, confirm={"const": True}),
        "ResetResult": object_("ok fresh", ok={"const": True}, fresh={"const": True}),
    }
)
schemas["PeopleRow"] = {
    **schemas["Person"],
    "required": [*schemas["Person"]["required"], "hasEquipment", "overdue", "hasActive", "hasIssues"],
    "properties": {
        **schemas["Person"]["properties"],
        "hasEquipment": B,
        "overdue": B,
        "hasActive": B,
        "hasIssues": B,
    },
}
schemas["LinkedBooking"] = {
    **schemas["BookingBrief"],
    "required": [*schemas["BookingBrief"]["required"], "canCancel"],
    "properties": {**schemas["BookingBrief"]["properties"], "canCancel": B},
}
schemas["Booking"] = {
    **schemas["BookingBrief"],
    "properties": {
        **schemas["BookingBrief"]["properties"],
        "items": COUNTS,
        "models": {**OBJ, "additionalProperties": T},
        "modelInfo": {**OBJ, "additionalProperties": object_("photo category", photo=T, category=T)},
        "staff": OBJ,
        "canEdit": B,
        "accessConflicts": {**OBJ, "additionalProperties": T},
        "own": OWN_ACCESSORIES,
        "ownReview": OWN_REVIEW,
        "canCancel": B,
        "canReturn": B,
        "links": array("LinkedBooking"),
        "purpose": T,
        "responsible": B,
        "needs": L,
        "assistance": T,
    },
}

# Cookie reads need CSRF as well. The memory transport requires it on POST/PUT only.
READ_AUTH = [{"cookie": [], "csrf": []}, {"memory": []}]
WRITE_AUTH = [{"cookie": [], "csrf": []}, {"memory": [], "csrf": []}]
QUERY = {"/planning", "/tasks/query"}
OUTSIDE = {"/local/launch", "/health"}
NO_SESSION = OUTSIDE | {"/session"}
SESSION = "Любой действующий сеанс"
ACTIVE = "Активный аккаунт"
MEMBER = "Подтверждённый участник"
ADMIN = "Администратор или старший"
SENIOR = "Старший администратор"
OWNER = "Автор или администратор с доступом к брони"
DIALOG = "Автор обращения или сотрудник с доступом к нему"
DEMO = "Только учебная база без реальной доставки"
WORK = "Держатель, назначенный сотрудник или старший в пределах доступных действий"
ERRORS = {
    "401": "Нужен повторный вход. Данные запуска или сеанс недействительны.",
    "403": "Нет прав, приглашения или подтверждения источника запроса.",
    "404": "Ресурс отсутствует, недоступен или скрыт от текущего пользователя.",
    "409": "Изменились версия, доступность или состав. Возможен конфликт ключа операции.",
    "413": "Превышен допустимый размер тела запроса.",
    "422": "Не прошла проверка JSON, параметров или обязательных полей.",
    "500": "Внутренняя ошибка. Сохрани request_id для проверки.",
    "503": "Сервис или операция временно недоступны.",
}
PARAMETERS = {
    "Origin": {
        "name": "Origin",
        "in": "header",
        "required": True,
        "schema": T,
        "description": "Точный origin открытого приложения, включая схему и нестандартный порт.",
    },
    "Key": {
        "name": "Idempotency-Key",
        "in": "header",
        "required": True,
        "schema": KEY,
        "description": "Новый случайный ключ для отдельной команды. Для повтора одной команды сохрани прежний ключ.",
    },
}
PARAM_TYPES = {
    "ids": {**T, "pattern": "^[1-9][0-9]{0,15}(-[1-9][0-9]{0,15}){0,499}$"},
    "key": KEY,
    "date": DATE,
    "from": DATE,
    "to": DATE,
    "previousFrom": DATE,
    "previousTo": DATE,
    "direction": enum("before", "after", "at"),
    "scenario": {**T, "pattern": "^(manual|other|wrong|profile|application-[1-9][0-9]*)$"},
    "room": enum("private", "group", "channel"),
    "studio": enum("626", "628"),
    "version": {**INT, "minimum": 1},
    "source": enum("group", "channel", "hidden"),
    "target": {
        **T,
        "pattern": "^((booking|model|chat|talk|work|review|people|problems|amend)_[1-9][0-9]{0,15}|studio_(626|628))$",
    },
    "kind": enum("all", "equipment", "626", "628"),
    "section": enum("overview", "gear", "rooms", "people", "staff", "support", "quality"),
}
for name in (
    "number",
    "displayNo",
    "id",
    "unit",
    "model",
    "photo",
    "message",
    "person",
    "part",
    "category",
    "block",
):
    PARAM_TYPES[name] = {**INT, "minimum": 1, "maximum": 9999999999999999}
for name in ("orgHex", "unitHex", "termHex", "queryHex"):
    PARAM_TYPES[name] = {
        **T,
        "description": "Текст в UTF-8, каждый байт записан двумя шестнадцатеричными цифрами.",
    }

paths = {}


def operation(method, path, title, access, model, body=None, description=""):
    path = "/" + path
    write = method != "get"
    auth = path not in NO_SESSION
    keyed = write and auth and path not in QUERY and path != "/test-roles"
    parameters = [
        {
            "in": "path",
            "name": name,
            "required": True,
            "schema": T if path == "/settings/rules/{id}" else PARAM_TYPES.get(name, T),
        }
        for name in re.findall(r"{(\w+)}", path)
    ]
    if write:
        parameters.append({"$ref": "#/components/parameters/Origin"})
    if keyed:
        parameters.append({"$ref": "#/components/parameters/Key"})
    prefix = path.split("/")[1]
    if prefix in ("training", "sim", "test-table"):
        description = f"{DEMO}. " + description
    if path in QUERY:
        description += " Вычисление без ключа операции и сохранения квитанции."
    op = {
        "tags": [prefix],
        "operationId": method + "_" + re.sub("[^A-Za-z0-9]+", "_", path).strip("_"),
        "summary": title,
        "description": f"{access}. {description}".strip(),
        "x-access": access,
        "x-idempotency": "reset" if path == "/training/reset" else "receipt" if keyed else "none",
        "parameters": parameters,
        "responses": {
            "200": {
                "description": "Успешный ответ JSON.",
                **json_type(ref(model)),
                "headers": {
                    "X-Request-ID": {"$ref": "#/components/headers/RequestID"},
                    "Cache-Control": {"$ref": "#/components/headers/NoStore"},
                },
            },
            **{code: {"$ref": "#/components/responses/Error" + code} for code in ERRORS},
        },
    }
    if path in OUTSIDE:
        op["servers"] = [{"url": "/"}]
    if not auth:
        op["security"] = []
    elif write:
        op["security"] = WRITE_AUTH
    if body:
        op["requestBody"] = {"required": True, **json_type(ref(body))}
    if method in paths.setdefault(path, {}):
        raise ValueError(f"{method} {path}")
    paths[path][method] = op


def get(path, title, access=SESSION, result="Projection", detail=""):
    operation("get", path, title, access, result, description=detail)


def post(path, title, access, body="Empty", detail="", result="Receipt"):
    operation("post", path, title, access, result, body, detail)


def put(path, title, access, body="VersionData", detail=""):
    operation("put", path, title, access, "Receipt", body, detail)


# Outside /api/v3 there are also HTML and asset routes. Only JSON endpoints are documented here.
get("health", "Готовность отдельного шлюза", "Только на тестовом шлюзе без сеанса", "Health")
post(
    "local/launch",
    "Получить учебные данные запуска",
    "Локальный деморежим без сеанса",
    "Launch",
    "Допустим только известный псевдоним. В режиме наблюдателя разрешён только senior.",
    "LaunchResult",
)
post(
    "session",
    "Обменять подписанные данные запуска на сеанс",
    "Без сеанса",
    "Init",
    "Срок данных запуска до 300 секунд. Сеанс действует 12 часов. На шлюзе требуется приглашение.",
    "Session",
)
post(
    "test-roles",
    "Сменить учебную роль или вернуться в личный профиль",
    "Только назначенный на Mac участник тестового бота",
    "PhoneRole",
    "Без заголовка X-Training-Session. Вход проверяется по личному сеансу. self возвращает личный профиль. "
    "expired проверяет отказ во входе. Указать found=true можно только у missing. "
    "available-senior выбирает действующего старшего в учебной комнате. В boot.phoneRole возвращается "
    "выбранный персонаж. Если всем старшим нужно принять новые правила, откроется экран согласия. "
    "Роли me-* действуют в своём профиле до смены роли или завершения сеанса. "
    "Media Tech действует у обоих типов администраторов. "
    "При смене роли предыдущий ключ этого окна теряет силу. "
    "Для примерки и работы в учебной базе передавай ключ в X-Training-Session вместе с личным сеансом на каждом запросе, кроме session и test-roles.",
    "RoleSession",
)
for name in ("bootstrap", "registration"):
    get(name, "Состояние входа, профиль и действующие права", SESSION, "Bootstrap")
get("changes", "Текущая ревизия, состояние входа и серверное время", SESSION, "Changes")
get(
    "operations/{key}",
    "Найти собственную квитанцию",
    SESSION,
    "Receipt",
    "Сервер проверяет уровень доступа к сохранённому результату. Для сброса учебного сценария квитанции нет.",
)
get("registration/drafts/{scenario}", "Прочитать черновик анкеты", ACTIVE, "Draft")
put(
    "registration/drafts/{scenario}",
    "Сохранить черновик анкеты",
    ACTIVE,
    "Draft",
    "version относится к черновику, baseVersion к исходному профилю или анкете.",
)
post(
    "registration/actions",
    "Перейти на другой шаг или отправить анкету",
    ACTIVE,
    "Registration",
    "Нужна me.version. Для accept передай версии правил, для confirm значение match.token.",
)
post(
    "me/changes",
    "Запросить изменение своего профиля",
    MEMBER,
    "ProfileChange",
    "Нужна me.profileVersion. Если у черновика есть previousBase, после сверки передай текущую me.profileVersion и в comparedVersion.",
)
put(
    "me/preferences",
    "Выбрать стартовый экран",
    ADMIN,
    "Start",
    "Используй me.version и одно из значений starts.",
)
get("applications", "Очередь регистрации и изменений профиля", SENIOR, "Queue")
get("applications/{number}", "Анкета с разрешённой историей", "Автор или старший", "Application")
post(
    "applications/{number}/actions",
    "Проверить или исправить анкету",
    "Автор для resubmit, старший для решения",
    "ApplicationAction",
    "Нужна версия анкеты. Для одобрения регистрации передай matches.reviewToken. При исправлении сведений профиля учитывается и profileVersion.",
)
get("people", "Список пользователей", ADMIN, "People")
get("people/{id}", "Рабочая карточка пользователя", ADMIN, "Person", "Старший видит impact и историю.")
get(
    "people/{id}/photo/{version}",
    "Фотография участника из Telegram",
    ADMIN,
    "ParticipantPhoto",
    "Используй версию открытой карточки. Если загрузка недоступна, image равно null. Исходная ссылка не возвращается.",
)
post(
    "people/{id}/actions",
    "Изменить права, ограничения или профиль",
    SENIOR,
    "Manage",
    "Учитывай version карточки. Для manual передай token=sync.manualToken, для bind — token выбранной строки. Для смены уровня передай token из level_preview. Удаление пустой карточки требует kind, reason и confirm. Передача поручений и выборочная отмена требуют актуальной impact.version в plan.",
)
get("settings", "Настройки, документы и история", SENIOR, "Settings")
get("help/photos/{id}", "Посмотреть опубликованный снимок из справки", SESSION, "HelpPicture")
put("settings", "Обновить настройки", SENIOR, "SettingsUpdate")
post(
    "settings/rules/{id}",
    "Опубликовать новую версию правил",
    SENIOR,
    "Rules",
    "Укажи идентификатор документа из rules и его версию.",
)
get("sync", "Посмотреть сверки и расхождения", SENIOR, "SyncReport")
post("sync", "Запросить сверку профилей с таблицей", SENIOR, result="SyncResult")
post(
    "sync/applications/{number}",
    "Обновить сравнение по открытой анкете",
    SENIOR,
    "CheckVersion",
    "Сверка не выдаёт права и не выносит решение по анкете.",
    result="SyncResult",
)
get("sync/jobs/{job}", "Проверить своё задание сверки", SENIOR, "DirectoryJob")
get("test-table", "Прочитать учебную таблицу", SENIOR, "Table")
put("test-table", "Изменить учебную таблицу", SENIOR, "Table", "Нужен token из последнего чтения.")
get("backups", "Узнать доступность и результаты резервирования", SENIOR, "Backups")
post(
    "backups",
    "Создать и проверить ручную копию",
    SENIOR,
    detail="Только именованный локальный пилот. Файл остаётся на сервере.",
    result="BackupResult",
)

# Registry and scheduling
get("stock", "Категории, модели и ограничения выдачи", ADMIN, "Registry")
get("stock/models/{model}", "Карточка модели и экземпляры", ADMIN, "ModelDetail")
get("stock/units/{unit}", "Паспорт экземпляра и влияние ремонта", ADMIN, "Passport")
get("stock/export", "Выгрузить реестр в XLSX", SENIOR, "File")
post("stock/models", "Создать модель", SENIOR, "ModelCreate")
put("stock/models/{model}", "Обновить модель", SENIOR, "ModelUpdate")
post("stock/models/{model}", "Архивировать, восстановить или удалить модель", SENIOR, "ModelAction")
post(
    "stock/models/{model}/units",
    "Добавить экземпляры",
    SENIOR,
    "AddUnits",
    "Укажи текущую версию модели.",
)
post(
    "stock/units/{unit}",
    "Обновить паспорт или состояние",
    "Сотрудник для note, move и problem, старший для остальных действий",
    "UnitAction",
    "Для state нужен token из паспорта с актуальными последствиями изменения.",
)
post("stock/categories", "Создать категорию", SENIOR, "NewRecord")
put("stock/categories/{category}", "Обновить категорию", SENIOR)
post(
    "stock/blocks/preview",
    "Проверить последствия ограничения выдачи",
    SENIOR,
    "Block",
    result="UnitBlockPreview",
)
post(
    "stock/blocks",
    "Ввести ограничение выдачи",
    SENIOR,
    "Block",
    "Нужен token из предварительной проверки.",
)
post("stock/blocks/{block}", "Досрочно снять ограничение выдачи", SENIOR, "Confirm")
post(
    "stock/import/preview",
    "Проверить файл реестра",
    SENIOR,
    "StockImport",
    "Книга XLSX до 88 КиБ в base64.",
    "ImportPreview",
)
post(
    "stock/import/apply",
    "Применить выбранные строки реестра",
    SENIOR,
    "StockImport",
    "Повтори file, добавь token проверки и selected с номерами строк.",
)
get("rental", "Ближайшие брони и корзина", MEMBER, "RentalHome")
get(
    "rental/returns",
    "Собственные незакрытые сдачи",
    SESSION,
    "Collection",
    "Доступно и при ограничении аккаунта. Во время технических работ список пуст.",
)
get("rental/draft", "Состояние и срок хранения корзины", MEMBER, "Cart")
put(
    "rental/draft",
    "Сохранить или очистить корзину",
    MEMBER,
    "CartUpdate",
    "Для очистки передай data со значением null.",
)
get("rental/kits", "Личные и доступные общие наборы", MEMBER, "Collection")
post(
    "rental/kits",
    "Создать, изменить или убрать набор",
    "Владелец личного набора или старший для общих",
    "Kit",
    "Для изменения нужны id и version. При создании не передавай version.",
)
get("rental/config", "Настройки расписания, ограничения и активные брони", SENIOR, "RentalRules")
put("rental/config", "Изменить параметры расписания", SENIOR)
post("rental/blocks", "Добавить или убрать исключение в расписании студии", SENIOR, "StudioBlock")
get("rental/refusals", "Причины отказа", ADMIN)
get("rental/policy", "Правила и ограничения доступности", MEMBER, "RentalRules")
get("rental/studios/{studio}/photo/{version}", "Фотография студии", MEMBER, "StudioPhoto")
put(
    "rental/studios/{studio}/photo",
    "Обновить или удалить фотографию студии",
    SENIOR,
    "StudioPhotoUpdate",
)
get("rental/day/{date}", "Окна обеих студий на московскую дату", MEMBER)
get("rental/mine", "Список моих броней", MEMBER, "BookingList")
post(
    "planning",
    "Рассчитать доступность или запросить список своих броней",
    MEMBER,
    "PlanningQuery",
    "Для техники view выбирает catalog, cart или kits. При нехватке в cart models включает доступные замены. Параметры page, q и category доступны только в catalog без model. Для личного списка передай view=mine с фильтрами и курсором. В расчёте проверяй поля error и fields даже при HTTP 200. Резерв не создаётся.",
    "PlanningResult",
)
post(
    "rental/bookings",
    "Забронировать технику или студию",
    MEMBER,
    "NewBooking",
    "Для техники нужны items и актуальная draftVersion из корзины. Для студий передавай needs и assistance при необходимости.",
)
get("rental/booking/{number}", "Карточка брони", OWNER, "Booking")
post(
    "rental/booking/{number}",
    "Обработать или изменить бронь",
    OWNER,
    "BookingAction",
    "Укажи version карточки. Предложения, согласование, назначения и передача визитов проверяются с учётом роли, времени и текущего статуса.",
)

# Transfers, the team dashboard and messages
get("work/settings", "Правила и места самостоятельной сдачи", SENIOR, "WorkSettings")
put("work/settings", "Изменить правила сдачи", SENIOR, "WorkSettingsUpdate")
get("work/problems", "Очередь проблем", ADMIN, "Collection")
get(
    "work/problems/{number}",
    "Карточка проблемы и её решения",
    ADMIN,
    detail="В пути указывается номер проблемы. Решение отправляется по номеру брони.",
)
get(
    "work/{number}",
    "Фактические передачи, доступные действия и вложения",
    OWNER,
    "Work",
    "При блокировке владельцу остаются доступные операции сдачи по начавшейся брони.",
)
post(
    "work/{number}",
    "Зафиксировать действие по выдаче или сдаче",
    WORK,
    "WorkAction",
    "Передай версию брони и поля выбранного действия. Для resolve и reopen нужны права старшего, номер case и revision проблемы.",
)
post(
    "work/{number}/photos",
    "Подготовить или убрать свой снимок",
    WORK,
    "StagePhoto",
    "Передай версию брони, purpose и одно из полей image или remove. Для exchange укажи old из held[].unit и при добавлении, и при удалении. Предел JSON 2 МиБ. Полученный number относится к снимку. Привязка завершается отдельным действием.",
)
get(
    "work/{number}/photos/{photo}",
    "Открыть разрешённый снимок",
    OWNER,
    "WorkPhoto",
    "До привязки снимок доступен только загрузившему его пользователю при сохранении прав.",
)
get("tasks/board", "Опубликованные статусы доступности", MEMBER, "Board")
post(
    "tasks/board",
    "Подписаться на свободное время или отключить подписку",
    MEMBER,
    "Watch",
)
get("tasks/overview", "Счётчики выдачи, приёма и активных заявок на технику", ADMIN, "TaskOverview")
get("tasks/desk", "Текущая доступность сотрудников и свободные визиты", ADMIN, "Desk")
get("tasks/state", "Состояние техники и занятость", ADMIN)
get("tasks/person/{person}", "Рабочая карточка участника", ADMIN)
get("tasks/meta", "Параметры фильтров и поиска", ADMIN)
post(
    "tasks/query",
    "Построить рабочий список или проверить назначение",
    ADMIN,
    "TaskQuery",
    "Поле view выбирает план, поиск, список авторов по номеру, очередь, проверку дежурства или назначения.",
    "Projection",
)
post(
    "tasks/desk",
    "Изменить доступность или взять визиты",
    ADMIN,
    "DeskAction",
    "Нужна версия дежурства. Для claim передай выбранные визиты и актуальные подписи проверки. При presence с visible=true передай audience=members и free. Без публикации пропусти audience.",
)
post("tasks/take", "Взять свободную задачу", ADMIN, "Take", "Здесь version относится к брони.")
post(
    "tasks/preferences",
    "Сохранить поиск, очистить историю или изменить фильтры",
    ADMIN,
    "TaskPreference",
)
get("talk", "Доступные обращения и переписка", SESSION, "Collection")
get("talk/counters", "Доступные счётчики сообщений", SESSION)
get(
    "talk/find/{queryHex}",
    "Поиск среди доступных диалогов",
    SESSION,
    "Collection",
    "Запрос в UTF-8 hex, максимум 100 символов после декодирования.",
)
get("talk/settings", "Темы, шаблоны, сроки и получатели", SENIOR)
put("talk/settings", "Изменить настройки обращений", SENIOR, "TalkSettings")
get("talk/stats", "Статистика поддержки", SENIOR)
get("talk/ask", "Темы и допустимые связи для вопроса", SESSION)
post(
    "talk/ask",
    "Задать вопрос",
    SESSION,
    "Question",
    "Доступно до регистрации и при ограничениях. В анонимном режиме нет вложений и привязки к брони.",
)
get("talk/bot", "Локальный личный диалог с поддержкой", SESSION, "Collection")
post(
    "talk/bot",
    "Имитировать начало вопроса, отправку или ответ",
    SESSION,
    "BotAction",
    "open ничего не отправляет. Вопрос и продолжение из чата подтверждаются явно.",
)
post(
    "talk/photos",
    "Загрузить фото или убрать его из черновика",
    SESSION,
    "TalkUpload",
    "Один снимок до 2 МиБ на запрос. Для брони укажи booking, для существующего обращения thread. "
    "Для нового обращения оба номера отсутствуют. Черновик видит только отправитель.",
)
get("talk/photos/{photo}", "Посмотреть своё фото до отправки", SESSION, "TalkPhoto")
get("talk/photo/{photo}", "Открыть фото переписки с проверкой доступа", DIALOG, "TalkPhoto")
get("talk/photo/{photo}/preview", "Показать миниатюру доступного снимка", DIALOG, "TalkPhoto")
get("talk/broadcasts", "Фильтры и история учебных рассылок", SENIOR)
post("talk/broadcasts", "Подготовить предпросмотр рассылки", SENIOR, "Broadcast")
get(
    "talk/broadcasts/find/{displayNo}",
    "Найти брони для рассылки по видимому номеру",
    SENIOR,
    "BookingReferences",
    "У одного номера до трёх совпадений. Выбери тип ресурса и передай постоянный id в критериях рассылки.",
)
get(
    "talk/broadcasts/selected/{ids}",
    "Показать подписи выбранных броней",
    SENIOR,
    "BookingReferences",
    "До 500 постоянных идентификаторов через дефис. Чтобы ограничить длину адреса, интерфейс запрашивает до 100 за раз.",
)
get("talk/broadcasts/{number}", "Карточка рассылки и результат доставки", SENIOR)
post(
    "talk/broadcasts/{number}", "Подтвердить рассылку или повторить доставку", SENIOR, "BroadcastAction"
)
for route, who, title in [
    ("talk/{number}", DIALOG, "Диалог обращения"),
    ("talk/chat/{number}", OWNER, "Переписка по брони"),
]:
    get(route, title, who, "Dialog")
    get(route + "/unread", title + " с первого непрочитанного сообщения", who, "Dialog")
    get(
        route + "/{direction}/{message}",
        title + " до, после или начиная с сообщения",
        who,
        "Dialog",
        "Используй идентификатор сообщения из этой переписки. При переходе по цитате at включает само сообщение.",
    )
    post(
        route,
        "Действие в диалоге",
        who,
        "DialogAction",
        "Для read передай ids видимых сообщений. Для остальных действий действует проверка версии диалога и прав сотрудника. Создание чата по брони начинается с отправки первого сообщения.",
    )

# Reports and the local command simulator share the same digest, examples and exchange.
get("reports/inbox", "Мои учебные уведомления", MEMBER, "Messages")
get("reports/arrival/{number}", "Срок и прогноз прибытия", "Автор брони")
post("reports/arrival", "Обновить прогноз прибытия", "Автор брони", "Arrival")
post("reports/demand", "Зафиксировать неудовлетворённый спрос", MEMBER, "Demand")
get("reports/personal", "Мои настройки сводок и визитов", ADMIN, "VersionData")
get(
    "reports/personal/{period}",
    "Предпросмотр моей сводки",
    ADMIN,
    "Digest",
    "Допустимы morning и evening.",
)
put("reports/personal", "Обновить мои уведомления", ADMIN)
post(
    "reports/personal",
    "Получить мою сводку в личной очереди",
    ADMIN,
    "Period",
    "Период morning или evening.",
)
get("reports/channel", "Учебный рабочий канал и история", ADMIN, "Messages")
get("reports/card/{number}", "Проверить актуальность карточки брони в канале", ADMIN)
get("reports/reminders", "Общие напоминания и шаблоны", SENIOR, "ReminderSettings")
put("reports/reminders", "Обновить общие напоминания", SENIOR)
put("reports/alerts", "Настроить поиск куратора выдачи и адресатов", SENIOR, "AlertUpdate")
post("reports/template", "Проверить шаблон в личной очереди", SENIOR, "Template")
get("reports/scores", "Журнал и ставки баллов", SENIOR)
put("reports/rates", "Изменить ставки для новых событий", SENIOR)
post("reports/correction", "Добавить корректировку по исходному событию", SENIOR, "Correction")
get("reports/scores/export", "Выгрузить начисления в XLSX", SENIOR, "File")
get(
    "reports/scores/export/{termHex}/{first}/{last}/{event}/{state}",
    "Выгрузить отфильтрованные начисления",
    SENIOR,
    "File",
    "Для пропуска фильтра используй дефис. Границы first и last включительно в формате ГГГГ-ММ-ДД.",
)
get("reports/work-route", "Проверить каналы и последствия переключения", SENIOR, "WorkRoute")
put(
    "reports/work-route",
    "Сменить рабочий канал",
    SENIOR,
    "ChangeChannel",
    "Укажи target из options, token и version. Бот перепроверит закрытый канал и возможность публикации. Архив останется на месте.",
)
get("reports/deliveries", "Проблемы и история доставки", SENIOR)
post("reports/deliveries/{part}", "Подтвердить результат доставки части", SENIOR, "DeliveryCheck")
post("reports/transport/{part}", "Сверить неподтверждённую отправку Telegram", SENIOR, "TransportCheck")
post("reports/remove-card/{number}", "Убрать карточку из учебного канала", SENIOR, "Generation")
get("reports/stats", "Параметры фильтров статистики", SENIOR)
for suffix in ("", "/{previousFrom}/{previousTo}"):
    filters = "/{section}/{from}/{to}/{kind}/{orgHex}/{unitHex}" + suffix
    analytics = "Даты включительно. Дефис снимает фильтр организации или отдела. Для support нужен kind=all без остальных фильтров."
    if suffix:
        analytics += " Явные границы периода сравнения."
    else:
        analytics += " Сравнение с предыдущим периодом той же длины."
    get("reports/stats" + filters, "Статистика за период", SENIOR, detail=analytics)
    get("reports/excel" + filters, "Выгрузить отчёт в XLSX", SENIOR, "File", analytics)
    post(
        "reports/brief" + filters,
        "Получить краткий отчёт в своей учебной очереди",
        SENIOR,
        detail=analytics,
    )
for prefix in ("reports", "sim"):
    for name in ("summary", "digest") if prefix == "reports" else ("digest",):
        path = f"{prefix}/{name}"
        get(path, "Общая сводка на сегодня", ADMIN, "Digest")
        get(
            path + "/{period}",
            "Предпросмотр общей сводки",
            ADMIN,
            "Digest",
            "Выбери today, tomorrow, open, late, unclaimed или московскую дату ГГГГ-ММ-ДД.",
        )
        post(path, "Получить общую сводку только себе", ADMIN, "Period")
    post(
        prefix + "/publish",
        "Опубликовать общую сводку в учебном канале",
        SENIOR,
        "Publish",
        "Нужны те же period и token из предпросмотра, а также confirm=true. При изменении данных повтори проверку.",
    )
    post(prefix + "/test", "Получить один пример уведомления в личной очереди", ADMIN, "Sample")
    get(prefix + "/checks", "Проверить состояние локальных служб и очередей", SENIOR)
    get(prefix + "/scorestatus", "Посмотреть обмен баллами и итогами заявок", SENIOR, "Exchange")
    post(prefix + "/scoresync", "Повторить неподтверждённый обмен с учебной таблицей", SENIOR)
get("sim", "Доступные имитации команд", SESSION, "Commands")
get("sim/start", "Приветствие и обычный вход", SESSION, "Link")
get(
    "sim/start/{target}",
    "Проверить переход к объекту",
    "Сеанс с доступом к объекту",
    "Link",
    "Передай тип и номер через подчёркивание. Приложение повторяет проверку при открытии.",
)
get("sim/chatid", "Идентификатор личного учебного чата", SESSION, "ChatID")
get("sim/chatid/{room}", "Идентификатор выбранного учебного чата", SESSION, "ChatID")
get(
    "sim/forward/{source}",
    "Источник учебной пересылки",
    SESSION,
    "Forward",
    "Пересылка не создаёт обращение и не подключает канал.",
)
get("sim/test", "Названия примеров уведомлений", ADMIN, "Samples")
get("sim/backup", "Состояние локального резервирования", SENIOR, "Backups")
post(
    "sim/backup",
    "Создать и проверить ручную копию",
    SENIOR,
    detail="Требуется именованный локальный пилот.",
    result="BackupResult",
)
post("sim/membersync", "Сверить учебные профили и получить номер задания", SENIOR)
get("training", "Учебное время, события и доступные моменты перехода", SENIOR, "ScriptClock")
post(
    "training/advance",
    "Перейти к выбранному учебному событию",
    SENIOR,
    "Advance",
    "Используй version и ключ target из times.",
)
post(
    "training/reset",
    "Восстановить начальное учебное состояние",
    SENIOR,
    "Reset",
    "Только при resettable=true. Создаётся проверенная копия. Успешный сброс удаляет прежние сеансы и квитанции. Повторять автоматически нельзя.",
    "ResetResult",
)

spec = {
    "openapi": "3.1.0",
    "info": {
        "title": "Оборудыш · API пилота",
        "version": PILOT_VERSION,
        "description": "JSON API локального пилота и отдельного тестового шлюза. Запросы без строки параметров. Модели показывают общие поля. Набор обязательных полей для конкретного действия определяет сервер. Ответы зависят от прав и состояния объекта.",
        "x-storage-schema": SCHEMA_VERSION,
    },
    "servers": [{"url": "/api/v3"}],
    "security": READ_AUTH,
    "components": {
        "securitySchemes": {
            "cookie": {
                "type": "apiKey",
                "in": "cookie",
                "name": "__Host-oborudysh",
                "description": "Secure, HttpOnly, SameSite=None, Path=/.",
            },
            "memory": {
                "type": "http",
                "scheme": "bearer",
                "description": "Значение token из сеанса в памяти.",
            },
            "training": {
                "type": "apiKey",
                "in": "header",
                "name": "X-Training-Session",
                "description": "Дополнительный ключ отдельной учебной базы одного приглашённого аккаунта. Работает только вместе с исходным сеансом.",
            },
            "csrf": {
                "type": "apiKey",
                "in": "header",
                "name": "X-CSRF-Token",
                "description": "Значение csrf из текущего сеанса. Нужно на всех POST и PUT после входа, а с cookie также на GET.",
            },
        },
        "parameters": PARAMETERS,
        "headers": {
            "RequestID": {"schema": T, "description": "Код запроса для сопоставления с ошибкой."},
            "NoStore": {"schema": {"const": "no-store"}},
        },
        "responses": {
            "Error" + code: {
                "description": title,
                **json_type(ref("Error")),
                "headers": {
                    "X-Request-ID": {"$ref": "#/components/headers/RequestID"},
                    "Cache-Control": {"$ref": "#/components/headers/NoStore"},
                },
            }
            for code, title in ERRORS.items()
        },
        "schemas": schemas,
    },
    "paths": paths,
}


def render():
    return json.dumps(spec, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Сравнить с сохранённым контрактом без записи"
    )
    args = parser.parse_args()
    content = render().encode("utf-8")
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_bytes() != content:
            raise SystemExit("Контракт изменился. Запусти python -m tools.contract.")
    else:
        OUTPUT.write_bytes(content)
    print(f"OpenAPI · путей {len(paths)}, операций {sum(map(len, paths.values()))}")


if __name__ == "__main__":
    main()
