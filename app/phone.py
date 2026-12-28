"""One explicitly selected test-bot guest may rehearse with fictitious accounts.

The Telegram identity authorizes every request. A second, short-lived handle
only selects a role inside a separate SQLite store. It has no Telegram adapter.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import tempfile
from contextlib import suppress
from pathlib import Path

from . import access, auth, registration, safety
from .common import Problem, bad, digest, hidden, only, packed
from .store import Store

HEADER = "X-Training-Session"


def invited(c, tid):
    row = c.one(
        """SELECT bot_id FROM test_owner
        WHERE EXISTS(SELECT 1 FROM test_guests WHERE telegram_id=?)""",
        tid,
    )
    return row and row[0]


def approved_guest(c, number):
    row = c.one(
        """SELECT u.telegram_id FROM applications a JOIN users u ON a.user_id=u.id
        JOIN test_guests g ON g.telegram_id=u.telegram_id
        WHERE a.number=? AND a.kind='registration' AND a.status='approved'
          AND u.verified IS NOT NULL AND u.archived IS NULL""",
        number,
    )
    if not row:
        raise Problem(
            404, "OWNER", "Нет подтверждённой анкеты участника тестового бота с таким номером."
        )
    return row[0]


def authenticate_owner(c, grant, token, transport, csrf, method, personal):
    auth.authenticate(c, token, transport, csrf if transport == "cookie" or method != "GET" else None)
    tid = c.me["telegram_id"]
    if (
        not grant
        or tid != grant["user"]
        or invited(c, tid) != grant["bot"]
        or not access.rights(c)["active"]
    ):
        return None
    if personal:
        return {**registration.bootstrap(c), "phoneRole": "self"}
    return True


def forget(c, binding):
    c.sql("DELETE FROM sessions WHERE transport='local:phone' AND csrf_hash=?", digest(binding))


def select_fixture(c, alias, found, binding, secret):
    # Test dates do not extend the validity of the signed launch or the parent session.
    actual = "anna" if alias == "expired" else alias
    actor = auth.ACTORS[actual]
    prior = c.one("SELECT username FROM users WHERE telegram_id=?", actor["id"])
    launch = auth.issue_fixture(
        secret,
        {
            "actor": actual,
            "expired": alias == "expired",
            "found": found or bool(actual == "missing" and prior and prior[0]),
        },
        c.wall,
    )
    session, token = auth.login(c, {**launch, "transport": "memory"}, secret)
    uid = session["account"]
    if actual == "trainee" and not prior:
        profile = {
            "first": "Вера",
            "last": "Луговая",
            "org": ["Media BMSTU"],
            "unit": ["Фотоотдел"],
            "level": "Стажёр",
        }
        c.sql(
            """UPDATE users SET profile=?, source='manual', profile_version=1,
            verified=?,step='member' WHERE id=?""",
            packed(profile),
            c.now,
            uid,
        )
        c.sql("INSERT INTO consents SELECT ?,id,version,? FROM documents", uid, c.now)
    # A previous role on this device stops working in the same commit.
    # A different WebView has a separate parent session and remains independent.
    forget(c, binding)
    c.sql(
        "UPDATE sessions SET transport='local:phone',csrf_hash=? WHERE hash=?",
        digest(binding),
        digest(token),
    )
    c.signed_in(uid)
    return {"boot": {**registration.bootstrap(c), "phoneRole": actual}, "session": token}


def open_room(path, clock):
    if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError("Нужна отдельная база для учебных ролей.")
    previous = safety.before_start(path)
    room = Store(path, demo=True, clock=clock)
    try:
        if previous:
            safety.ready(path, previous)

        def clean(c):
            if c.one("SELECT 1 FROM test_owner UNION ALL SELECT 1 FROM test_guests"):
                raise ValueError("В учебной базе есть реальные участники.")
            if not {row[0] for row in c.all("SELECT telegram_id FROM users")} <= {
                a["id"] for a in auth.ACTORS.values()
            }:
                raise ValueError("В учебной базе обнаружен неизвестный профиль.")
            c.sql("DELETE FROM sessions")

        room.run(clean)
        return room
    except BaseException:
        room.close()
        raise


class PhoneRoles:
    """The host-only grant is changed via a private control socket, never over HTTP."""

    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.file = self.directory / "phone-owner.json"
        self.secret = secrets.token_urlsafe(48)
        self.lock = asyncio.Lock()
        self.room = None
        self.task = None
        self.owner = None
        if self.file.exists() and not self.file.is_symlink():
            try:
                entry = json.loads(self.file.read_bytes())
                if (
                    isinstance(entry, dict)
                    and type(entry.get("bot")) is int
                    and type(entry.get("user")) is int
                    and isinstance(entry.get("room"), str)
                    and re.fullmatch(r"phone-[a-f0-9]{16}", entry["room"])
                    and self.file.stat().st_mode & 0o077 == 0
                ):
                    self.owner = entry
            except (OSError, ValueError):
                pass

    async def grant(self, store, number):
        if type(number) is not int or not 1 <= number <= 10**12:
            bad()
        tid = await store.snapshot(approved_guest, number)
        await self.enable(store, tid)

    async def enable(self, store, telegram_id):
        if store.demo or type(telegram_id) is not int:
            hidden()
        bot = await store.snapshot(invited, telegram_id)
        if not bot:
            hidden()
        async with self.lock:
            if self.owner:
                if self.owner["user"] == telegram_id and self.owner["bot"] == bot:
                    return
                raise Problem(
                    409, "OWNER", "Роли уже включены для другого аккаунта. Сначала отключи их."
                )
            entry = {"bot": bot, "user": telegram_id, "room": "phone-" + secrets.token_hex(8)}
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as out:
                out.write(packed(entry).encode())
                out.flush()
                os.fsync(out.fileno())
            os.replace(out.name, self.file)
            self.owner = entry

    async def shutdown(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        if self.room:
            self.room.close()
            self.room = None

    async def disable(self):
        async with self.lock:
            self.file.unlink(missing_ok=True)
            self.owner = None
            await self.shutdown()

    async def check(self, store, params, personal=False):
        if not self.owner:
            return None
        owner = self.owner
        permitted = await store.snapshot(authenticate_owner, owner, *params[:4], personal)
        return permitted if self.owner is owner else None

    async def switch(self, store, params):
        token, _, _, method, _, body, _ = params
        if method != "POST":
            hidden()
        only(body, "actor", "found")
        alias = body.get("actor")
        found = body.get("found", False)
        if not isinstance(alias, str) or (
            alias not in auth.ACTORS and alias not in ("self", "expired")
        ):
            hidden()
        if type(found) is not bool or (found and alias != "missing"):
            bad()
        async with self.lock:
            granted = await self.check(store, params, personal=alias == "self")
            if not granted:
                hidden()
            binding = "phone:" + token
            if alias == "self":
                if self.room:
                    await self.room.call(forget, binding)
                return {"boot": granted, "session": ""}
            if not self.room:
                from .http import worker

                path = self.directory / (self.owner["room"] + ".sqlite")
                self.room = open_room(path, store.clock)
                self.task = asyncio.create_task(worker(self.room))
            return await self.room.call(select_fixture, alias, found, binding, self.secret)

    async def resolve(self, store, params, handle):
        if not handle or not self.room or not await self.check(store, params):
            raise Problem(401, "ROLE_SESSION", "Тестовая роль недоступна. Вернись в свой профиль.")
        return self.room, (handle, "phone", "phone:" + params[0], *params[3:])
