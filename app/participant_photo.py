"""Short-lived, revocable access to the portrait in a staff-only participant card."""

import asyncio
import re
from dataclasses import dataclass

from aiohttp import ClientError, ClientSession, DummyCookieJar, TCPConnector

from . import talk_media
from .common import Problem, hidden


@dataclass(frozen=True, repr=False)
class Remote:
    # Resolved by people.photo from a verified Telegram account, never client input.
    url: str


def client():
    return ClientSession(
        connector=TCPConnector(limit=4),
        cookie_jar=DummyCookieJar(),
        headers={"Accept": "image/jpeg, image/png", "Accept-Encoding": "identity"},
        auto_decompress=False,
    )


async def _fetch(session, url):
    # At most one hop, to a Telegram file CDN. Never follow a generic Location.
    for hop in range(2):
        async with session.get(url, allow_redirects=False) as response:
            if not hop and response.status in (301, 302, 303, 307, 308):
                url = response.headers.get("Location", "")
                if not re.fullmatch(
                    r"https://cdn[1-9][0-9]?\.telegram-cdn\.org/file/[A-Za-z0-9_-]{1,1024}\.(?:jpg|jpeg|png)",
                    url,
                ):
                    return None
                continue
            signature = {"image/jpeg": b"\xff\xd8", "image/png": b"\x89PNG\r\n\x1a\n"}.get(
                response.content_type
            )
            if (
                response.status != 200
                or not signature
                or (response.content_length or 0) > talk_media.MAX_JPEG
            ):
                return None
            raw = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                if len(raw) + len(chunk) > talk_media.MAX_JPEG:
                    return None
                raw.extend(chunk)
            return bytes(raw) if raw.startswith(signature) else None
    return None


def _preview(raw):
    return talk_media.data_uri(talk_media.normalize(raw), preview=True)


async def retrieve(store, params, session, ref):
    from .service import execute

    if store.demo or not session:
        hidden()
    try:
        async with asyncio.timeout(4):
            raw = await _fetch(session, ref.url)
            image = await asyncio.to_thread(_preview, raw) if raw else None
    except (TimeoutError, ClientError, OSError, Problem):
        image = None
    # No lock or transaction crosses the network. The viewer can lose their role,
    # or the subject can remove the photo or update the profile before it arrives.
    if await store.snapshot(execute, *params) != ref:
        hidden()
    return {"image": image}
