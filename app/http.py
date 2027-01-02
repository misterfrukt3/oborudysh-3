from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import sqlite3
import time
from contextlib import suppress
from pathlib import Path

from aiohttp import ClientSession, web

from . import auth, channel_routes, jobs, participant_photo, safety, service, talk_channel
from .access import expire
from .common import ROOT, Problem, bad, hidden, packed
from .phone import HEADER as ROLE_HEADER
from .phone import PhoneRoles
from .store import Store
from .telegram import Gateway

STORE = web.AppKey("store", Store)
SECRET = web.AppKey("test_signature_key", str)
GATEWAY = web.AppKey("telegram", Gateway)
PORTRAITS = web.AppKey("participant_photos", ClientSession)
PHONE = web.AppKey("phone_roles", PhoneRoles)
REVIEWER = web.AppKey("reviewer", bool)
PREFIX = "/api/v3/"
LOG = logging.getLogger("foundation")


def error_body(exc, request_id):
    return {
        "code": exc.code,
        "message": exc.message,
        "request_id": request_id,
        **({"fields": exc.fields} if exc.fields else {}),
    }


def check_origin(req):
    sock = req.transport.get_extra_info("sockname")
    host = req.headers.get("Host", "")
    gateway = req.app.get(GATEWAY)
    if gateway:
        if not gateway.origin or gateway.origin != f"https://{host}":
            raise Problem(403, "HOST", "Недоступный адрес.")
    elif not sock or host not in {f"127.0.0.1:{sock[1]}", f"localhost:{sock[1]}"}:
        raise Problem(403, "HOST", "Недоступный адрес.")
    origins = req.headers.getall("Origin", [])
    if (origins or req.method not in ("GET", "HEAD")) and origins != [
        gateway.origin if gateway else f"{req.scheme}://{host}"
    ]:
        raise Problem(403, "ORIGIN", "Открой Оборудыш из своего приложения.")


@web.middleware
async def boundary(req, handler):
    rid = secrets.token_hex(5)
    try:
        try:
            check_origin(req)
            gateway = req.app.get(GATEWAY)
            if gateway and req.path == "/health" and req.method == "GET":
                response = web.json_response(
                    {"ready": bool(gateway.live), "test": not bool(gateway.links)}
                )
            elif gateway and (not gateway.live or not gateway.bot):
                raise Problem(503, "CLOSED", "Вход временно закрыт. Попробуй позже.")
            else:
                response = await handler(req)
        except web.HTTPException as e:
            if e.status == 413:
                raise Problem(413, "SIZE", "Запрос слишком большой.") from e
            hidden()
        except sqlite3.IntegrityError as e:
            raise Problem(409, "CONFLICT", "Запись уже изменилась. Обнови данные.") from e
    except Problem as e:
        response = web.json_response(error_body(e, rid), status=e.status)
    except Exception as e:
        LOG.error("Ошибка %s, код %s", type(e).__name__, rid)
        response = web.json_response(
            {"code": "INTERNAL", "message": "Не удалось выполнить действие.", "request_id": rid},
            status=500,
        )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; img-src 'self' data:; font-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            "X-Frame-Options": "DENY",
            "Cross-Origin-Resource-Policy": "same-origin",
            "X-Request-ID": rid,
        }
    )
    if req.app.get(GATEWAY):
        response.headers.pop("X-Frame-Options", None)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self'; script-src 'self' https://telegram.org/js/; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: https://t.me https://cdn4.telegram-cdn.org; "
            "object-src 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org; "
            "base-uri 'none'; form-action 'self'"
        )
    return response


def no_duplicates(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


async def parse_body(req):
    if req.content_type != "application/json":
        bad("Ожидается JSON.")
    try:
        body = json.loads((await req.read()).decode("utf-8"), object_pairs_hook=no_duplicates)
        packed(body).encode("utf-8")  # reject non-finite numbers and unmatched surrogate escapes
        if not isinstance(body, dict):
            raise ValueError
    except (ValueError, TypeError, RecursionError) as err:
        raise Problem(422, "JSON", "Не удалось прочитать данные.") from err
    return body


async def api(req):
    store = req.app[STORE]
    if req.query_string:
        bad("Передай параметры в теле запроса.")
    path = req.path.removeprefix(PREFIX)
    method = req.method
    if method == "POST" and (
        path == "talk/photos" or re.fullmatch(r"work/[1-9][0-9]{0,15}/photos", path)
    ):
        req = req.clone(client_max_size=2 * 1024 * 1024)
    if method == "PUT" and path == "settings":
        req = req.clone(client_max_size=4 * 1024 * 1024)
    if method == "PUT" and path in ("rental/studios/626/photo", "rental/studios/628/photo"):
        req = req.clone(client_max_size=2 * 1024 * 1024)
    body = await parse_body(req) if method in ("POST", "PUT") else {}
    phone = req.app.get(PHONE)
    handles = req.headers.getall(ROLE_HEADER, [])
    if handles and (
        len(handles) != 1 or not handles[0] or not phone or path in {"session", "test-roles"}
    ):
        hidden()
    if method == "POST" and req.path == "/local/launch" and store.demo:
        if req.app[REVIEWER] and body.get("actor") != "senior":
            hidden()
        return web.json_response(auth.issue_fixture(req.app[SECRET], body, int(store.clock())))
    if method == "POST" and path == "session":
        gateway = req.app.get(GATEWAY)
        secret = gateway.bot.token if gateway else req.app[SECRET]
        username = None
        if gateway:
            # A user can add a username while the Mini App is still open. Only
            # ask Telegram about the ID after signature, freshness and invitation checks.
            user = auth.verify(body.get("initData"), secret, int(store.clock()))
            if not user.get("username") and await store.call(
                lambda c: bool(c.one("SELECT 1 FROM test_guests WHERE telegram_id=?", user["id"]))
            ):
                try:
                    async with asyncio.timeout(4):
                        chat = await gateway.bot.get_chat(user["id"])
                        if chat.id == user["id"] and chat.type == "private":
                            username = chat.username
                except Exception:
                    # No fallback to a name from the browser.
                    username = None
        data, token = await store.call(auth.login, body, secret, bool(gateway), username)
        result = web.json_response(data)
        if "token" not in data:
            result.set_cookie(
                auth.COOKIE,
                token,
                max_age=auth.SESSION_TTL,
                secure=True,
                httponly=True,
                samesite="None",
                path="/",
            )
        return result
    for h in ("Authorization", "X-CSRF-Token", "Idempotency-Key"):
        if len(req.headers.getall(h, [])) > 1:
            bad()
    auth_header = req.headers.get("Authorization", "")
    token = req.cookies.get(auth.COOKIE, "")
    transport = "cookie"
    if auth_header:
        token = auth_header[7:] if auth_header.startswith("Bearer ") else ""
        transport = "memory"
    if not token:
        raise Problem(401, "SESSION", "Нужен вход через Telegram.")
    if req.app[REVIEWER] and path.split("/", 1)[0] in {"test-table", "sim", "training"}:
        hidden()
    if method not in ("GET", "POST", "PUT"):
        hidden()
    params = (
        token,
        transport,
        req.headers.get("X-CSRF-Token", ""),
        method,
        path,
        body,
        req.headers.get("Idempotency-Key", ""),
    )
    personal = False
    if path == "test-roles":
        if not phone:
            hidden()
        return web.json_response(await phone.switch(store, params), dumps=packed)
    if handles:
        # Keep a role's whole operation (including post-commit delivery) inside
        # the lease. A local revoke or switch must not close a store mid-write.
        async with phone.lock:
            room, role_params = await phone.resolve(store, params, handles[0])
            return await dispatch_api(room, role_params, reviewer=False)
    if phone and phone.owner and method == "GET" and path in ("bootstrap", "changes"):
        personal = await phone.check(store, params)
    return await dispatch_api(
        store,
        params,
        reviewer=req.app[REVIEWER],
        personal=personal,
        gateway=req.app.get(GATEWAY),
        portraits=req.app.get(PORTRAITS),
    )


async def dispatch_api(store, params, *, reviewer, personal=False, gateway=None, portraits=None):
    method, path = params[3:5]

    async def respond(data):
        if isinstance(data, participant_photo.Remote):
            data = await participant_photo.retrieve(store, params, portraits, data)
        if personal:
            data["phoneRole"] = "self"
        return web.json_response(data, dumps=packed)

    prefix = path.split("/", 1)[0]
    rental = prefix in {"rental", "planning", "work", "tasks"}
    preview = method == "POST" and path in {"planning", "tasks/query"}
    if (method == "GET" and prefix in READ_PATHS) or preview:
        try:
            data = await store.snapshot(read_snapshot, rental, params)
            return await respond(data)
        except DueEvents:
            pass
    # Expiry must persist even when the subsequent command is rejected.
    await store.call(expire)
    if rental:
        await store.call(jobs.rental.tick)
    try:
        data = await store.call(service.execute, *params)
    except channel_routes.Probe as probe:
        data = await channel_routes.verify_and_commit(store, gateway, probe, params)
    if isinstance(data, talk_channel.Remote):
        if not gateway or method != "GET":
            hidden()
        data = await talk_channel.retrieve(store, params, gateway.bot, gateway.talk_channel, data)
    if method != "GET" and not preview and store.demo and not reviewer:
        await store.call(jobs.deliver)
    return await respond(data)


# Only explicitly reviewed queries can bypass the writer. Chat read receipts, updates and
# new endpoints stay on the serial path. query_only prevents silent writes in that pool.
READ_PATHS = frozenset(
    {
        "changes",
        "bootstrap",
        "registration",
        "me",
        "applications",
        "people",
        "settings",
        "operations",
        "rental",
        "tasks",
        "test-table",
        "backups",
        "training",
    }
)


class DueEvents(Exception):
    pass


def read_snapshot(c, rental, params):
    # Check time-sensitive events in the same consistent snapshot as authorization.
    # An expired item must go through the ordinary transactional expiration path.
    if c.one("SELECT 1 FROM restrictions WHERE ended IS NULL AND until_at<=? LIMIT 1", c.now):
        raise DueEvents
    if rental:
        from .schedule import DAY

        if c.one(
            "SELECT 1 FROM rental_drafts WHERE data IS NOT NULL AND updated<=? LIMIT 1",
            c.now - 10 * DAY,
        ) or c.one(
            "SELECT 1 FROM bookings WHERE status='correction' AND due<=? AND closed_at IS NULL LIMIT 1",
            c.now,
        ):
            raise DueEvents
    return service.execute(c, *params)


async def index(req):
    page = ROOT / "dist-pilot" / "index.html"
    if not page.is_file():
        raise Problem(503, "BUILD", "Сначала собери клиент.")
    if req.app.get(GATEWAY):
        html = page.read_text(encoding="utf-8").replace('data-mode="local"', 'data-mode="telegram"')
        html = "\n".join(
            line
            for line in html.splitlines()
            if "ALS-Sector-Preview" not in line and "local-fonts.css" not in line
        )
        from html import escape

        html = html.replace(
            'data-mode="telegram"',
            'data-mode="telegram" data-bot="'
            + escape(req.app[GATEWAY].bot_name, quote=True)
            + '"'
            + (' data-connected="true"' if req.app[GATEWAY].links else ""),
        )
        html = html.replace(
            "<head>", '<head><script src="https://telegram.org/js/telegram-web-app.js?65"></script>', 1
        )
        return web.Response(text=html, content_type="text/html")
    if req.app[REVIEWER]:
        return web.Response(
            text=page.read_text(encoding="utf-8").replace('data-mode="local"', 'data-mode="reviewer"'),
            content_type="text/html",
        )
    return web.FileResponse(page)


async def assets(req):
    folder = req.match_info["group"]
    root = (ROOT / "dist-pilot" / folder).resolve()
    file = (root / req.match_info["name"]).resolve()
    if req.app.get(GATEWAY) and file.name.lower() in {"als-sector-preview.woff2", "local-fonts.css"}:
        hidden()
    if not file.is_relative_to(root) or not file.is_file():
        hidden()
    return web.FileResponse(file)


async def local_guide(req):
    # The guide is a local QA artifact. Only its fixed public files are readable.
    name = req.match_info.get("asset", "index.html")
    if name not in {
        "index.html",
        "guide.css",
        "guide.js",
        "iris.svg",
        "montserrat-cyrillic.woff2",
        "montserrat-latin.woff2",
    } and not re.fullmatch(
        r"(?:pilot-(?:phone|desktop)-(?:0[1-9]|1[0-4])|(?:phone|desktop)-(?:0[1-9]|1[0-2]))\.png", name
    ):
        hidden()
    folder = ROOT / "docs" / "guide"
    target = folder / name
    if name.endswith(".png") and not target.exists():
        target = folder / "public" / name
    if not target.is_file() or target.is_symlink() or not target.resolve().is_relative_to(folder):
        hidden()
    return web.FileResponse(target)


async def worker(store):
    while True:
        try:
            await store.call(jobs.tick)
        except Exception as e:
            LOG.error("Фоновая обработка · %s", type(e).__name__)
        await asyncio.sleep(5)


def create_app(
    path: Path,
    *,
    demo=False,
    background=True,
    clock=time.time,
    gateway: Gateway | None = None,
    reviewer=False,
    phone: PhoneRoles | None = None,
):
    app = web.Application(middlewares=[boundary], client_max_size=128 * 1024)
    if gateway and (demo or reviewer):
        raise ValueError("Демонстрационные аккаунты доступны только локально.")
    if phone:
        if not gateway:
            raise ValueError("Для ролей на телефоне нужен отдельный тестовый шлюз.")
        app[PHONE] = phone
    app[REVIEWER] = reviewer
    if gateway:
        app[GATEWAY] = gateway
    before = safety.before_start(Path(path)) if demo and not reviewer else None
    links = getattr(gateway, "links", None)
    if links and (phone or links.media != gateway.talk_channel):
        raise ValueError("Для подключения внешних сервисов нужен отдельный экземпляр.")
    app[STORE] = Store(
        Path(path), demo=demo, clock=clock, training_inventory=gateway is not None and not links
    )
    app[STORE].links = links
    app[STORE].operations = bool(gateway and gateway.operations)
    if gateway:
        try:
            if links:
                from .connected import check_binding

                app[STORE].run(check_binding, links)
            elif app[STORE].run(lambda c: bool(c.one("SELECT 1 FROM connected_instance"))):
                raise ValueError("Этот экземпляр нельзя открыть через тестовый бот.")
            app[STORE].run(talk_channel.configure, getattr(gateway, "talk_channel", None))
        except Exception:
            app[STORE].close()
            raise
    if before:
        try:
            safety.ready(Path(path), before)
        except Exception:
            app[STORE].close()
            raise
    app[SECRET] = secrets.token_urlsafe(48)
    if demo:
        app.router.add_post("/local/launch", api)
        if not reviewer:
            for tour in ("guide", "pilot"):
                app.router.add_get(f"/{tour}/", local_guide)
                app.router.add_get(f"/{tour}/{{asset}}", local_guide)
    app.router.add_route("*", PREFIX + "{path:.*}", api)
    app.router.add_get("/", index)
    app.router.add_get(r"/{group:assets|art}/{name:[^/]+}", assets)

    async def life(a):
        if gateway:
            a[PORTRAITS] = participant_photo.client()
        task = asyncio.create_task(worker(a[STORE])) if background else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if phone:
                await phone.shutdown()
            if gateway:
                await a[PORTRAITS].close()
            a[STORE].close()

    app.cleanup_ctx.append(life)
    return app
