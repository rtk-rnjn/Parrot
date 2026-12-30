# core/utils/image_store.py

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

import aiohttp

if TYPE_CHECKING:
    from core import Bot

_TIMEOUT = aiohttp.ClientTimeout(total=15)
HTTP_OK = 200


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


class ImageStore:
    """Two-level image cache: in-memory LRU backed by files on disk."""

    def __init__(self, bot: Bot, *, capacity: int = 256) -> None:
        self.bot = bot
        self.capacity = capacity
        self.directory = Path(".cache")
        self.directory.mkdir(parents=True, exist_ok=True)
        self._memory: OrderedDict[str, bytes] = OrderedDict()

    async def get(self, url: str | None) -> bytes | None:
        if not url:
            return None

        cached = self._memory.get(url)
        if cached is not None:
            self._memory.move_to_end(url)
            return cached

        path = self.directory / f"{hashlib.sha1(url.encode(), usedforsecurity=False).hexdigest()}.img"
        data = await asyncio.to_thread(_read, path)
        if data is None:
            data = await self._download(url)
            if data is None:
                return None
            await asyncio.to_thread(path.write_bytes, data)

        self._memory[url] = data
        if len(self._memory) > self.capacity:
            self._memory.popitem(last=False)
        return data

    async def many(self, urls: list[str | None]) -> list[bytes | None]:
        return list(await asyncio.gather(*(self.get(url) for url in urls)))

    async def _download(self, url: str) -> bytes | None:
        try:
            response = await self.bot.http_session.get(url, timeout=_TIMEOUT)
            if response.status != HTTP_OK:
                return None
            return await response.read()
        except (TimeoutError, aiohttp.ClientError):
            return None
