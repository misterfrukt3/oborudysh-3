"""Server-side verification and a closed, strictly local issuer for fictional accounts."""

import hmac
import json
import re
import secrets
from urllib.parse import parse_qsl, urlencode

from aiogram.utils.web_app import safe_parse_webapp_init_data

from .common import NICK_PATTERN, Problem, bad, digest, fixture, hidden, iso, only, packed
from .store import Context, create_user

INIT_TTL = 300
SESSION_TTL = 12 * 3600
COOKIE = "__Host-oborudysh"
ACTORS = fixture("actors")


def issue_fixture(secret, body, now):
    only(body, "actor", "found", "expired")
    name = body.get("actor")
    if not isinstance(name, str) or name not in ACTORS:
        hidden()
    if any(type(body.get(k, False)) is not bool for k in ("found", "expired")):
        bad()
    actor = ACTORS[name].copy()
    if name == "missing" and body.get("found"):
        actor["username"] = "demo_yana"
    return {"initData": sign_fixture(secret, actor, now - 301 if body.get("expired") else now)}


def sign_fixture(secret, actor, when):
    # The signing key is random at process start. No user-supplied identity is signed by HTTP.
    fields = {"user": packed(actor), "query_id": secrets.token_urlsafe(16), "auth_date": str(when)}
    key = hmac.digest(b"WebAppData", secret.encode(), "sha256")
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    return urlencode({**fields, "hash": hmac.digest(key, check.encode(), "sha256").hex()})


def invalid():
    return Problem(401, "BAD_INIT", "Не удалось подтвердить вход. Заново открой Оборудыш.")


def verify(raw, secret, now):
    if not isinstance(raw, str) or not raw or len(raw) > 16384:
        raise invalid()
    try:
        pairs = parse_qsl(
            raw, strict_parsing=True, keep_blank_values=True, errors="strict", max_num_fields=40
        )
        values = dict(pairs)
        if (
            len(pairs) != len(values)
            or any(not k or not v or "\n" in k + v or "\r" in k + v for k, v in pairs)
            or not re.fullmatch(r"[0-9]{1,11}", values.get("auth_date", ""))
        ):
            raise ValueError
        init = safe_parse_webapp_init_data(token=secret, init_data=raw)
        user = json.loads(values["user"])
        if (
            not isinstance(user, dict)
            or not isinstance(user.get("first_name"), str)
            or not init.user
            or type(user["id"]) is not int
            or not 0 < user["id"] < 2**52
            or user.get("is_bot")
            or not user.get("first_name")
            or len(user["first_name"]) > 150
        ):
            raise ValueError
        if user.get("username") is not None and not NICK_PATTERN.fullmatch(user["username"]):
            raise ValueError
        if user.get("photo_url") is not None and not isinstance(user.get("photo_url"), str):
            raise ValueError
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as err:
        raise invalid() from err
    age = now - int(values["auth_date"])
    if age < 0 or age > INIT_TTL:
        raise Problem(401, "EXPIRED_INIT", "Срок входа истёк. Заново открой Оборудыш.")
    return user


def login(ctx: Context, body, secret, invited_only=False, trusted_username=None):
    only(body, "initData", "transport")
    transport = body.get("transport", "cookie")
    if transport not in ("cookie", "memory"):
        bad()
    user = verify(body.get("initData"), secret, ctx.wall)
    signed_username = user.get("username")
    if (
        invited_only
        and ctx.links
        and ctx.one("SELECT 1 FROM connected_instance WHERE bot_id=?", ctx.links.bot_id)
    ):
        # A signed direct Mini App launch is also a valid first contact in this
        # instance. This path cannot insert into the invitation-only stand.
        ctx.sql("INSERT OR IGNORE INTO test_guests VALUES(?,?,'manual')", user["id"], ctx.now)
    if invited_only and not ctx.one("SELECT 1 FROM test_guests WHERE telegram_id=?", user["id"]):
        raise Problem(403, "INVITE", "Вход по приглашению. Открой личную ссылку от владельца теста.")
    if (
        invited_only
        and not user.get("username")
        and isinstance(trusted_username, str)
        and NICK_PATTERN.fullmatch(trusted_username)
    ):
        user["username"] = trusted_username
    old = ctx.one("SELECT * FROM users WHERE telegram_id=?", user["id"])
    if not old:
        uid = create_user(ctx.db, user, ctx.now)
        ctx.changed()
    else:
        uid = old["id"]
        username = user.get("username") or ""
        photo = user.get("photo_url") or ""
        changed = (username, photo, user["first_name"]) != (
            old["username"],
            old["photo"],
            old["first_name"],
        )
        ctx.sql(
            "UPDATE users SET username=?,first_name=?,photo=?,last_seen=?,version=version+? WHERE id=?",
            username,
            user["first_name"],
            photo,
            ctx.now,
            int(changed),
            uid,
        )
        if changed:
            ctx.uid = uid
            ctx.audit(uid, "Данные Telegram обновлены", {"username": [old["username"], username]})
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    until = ctx.wall + SESSION_TTL
    ctx.sql("DELETE FROM sessions WHERE expires<=?", ctx.wall)
    ctx.sql(
        "INSERT INTO sessions(hash,user_id,csrf_hash,expires,transport,signed_username) VALUES (?,?,?,?,?,?)",
        digest(token),
        uid,
        digest(csrf),
        until,
        ("tg:" if invited_only else "local:") + transport,
        signed_username,
    )
    return {
        "csrf": csrf,
        "account": uid,
        "expiresAt": iso(until),
        **({"token": token} if transport == "memory" else {}),
    }, token


def authenticate(ctx: Context, token, transport, csrf):
    s = ctx.one(
        "SELECT * FROM sessions WHERE hash=? AND transport=? AND expires>?",
        digest(token),
        ("local:" if ctx.demo else "tg:") + transport,
        ctx.wall,
    )
    if not s:
        raise Problem(401, "SESSION", "Сеанс истёк. Войди снова, чтобы продолжить.")
    if csrf is not None and (not csrf or not hmac.compare_digest(s["csrf_hash"], digest(csrf))):
        raise Problem(403, "CSRF", "Не удалось подтвердить действие. Открой приложение заново.")
    ctx.signed_in(s["user_id"])
    ctx.signed_username = s["signed_username"]
