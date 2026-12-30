from __future__ import annotations

import asyncio
import datetime as dt
import time
from typing import Any

import aiohttp
import discord

from .utils import (
    ALGOLIA_URL,
    API_URL,
    FEED_TTL,
    FEEDS,
    ITEM_TTL,
    MAX_CACHE_ENTRIES,
    MAX_STORIES,
    USER_TTL,
    CommentItem,
    NewsItem,
    StoryItem,
    UserItem,
)


class HackerNewsClient:
    """A small cached client for the Hacker News Firebase API and the Algolia search API."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self._cache: dict[str, tuple[float, Any]] = {}
        self._semaphore = asyncio.Semaphore(10)

    async def _cached(
        self,
        key: str,
        ttl: float,
        url: str,
        params: dict[str, str] | None = None,
    ) -> Any:
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]

        async with self.session.get(url, params=params) as response:
            response.raise_for_status()
            data = await response.json(content_type=None, loads=discord.utils._from_json)  # noqa: SLF001

        if len(self._cache) >= MAX_CACHE_ENTRIES:
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            if len(self._cache) >= MAX_CACHE_ENTRIES:
                self._cache.clear()
        self._cache[key] = (now + ttl, data)
        return data

    async def feed(self, name: str) -> list[int]:
        url = f"{API_URL}/{FEEDS[name].endpoint}.json"
        return await self._cached(f"feed:{name}", FEED_TTL, url) or []

    async def item(self, item_id: int) -> NewsItem | StoryItem | CommentItem | None:
        return await self._cached(f"item:{item_id}", ITEM_TTL, f"{API_URL}/item/{item_id}.json")

    async def user(self, username: str) -> UserItem | None:
        return await self._cached(f"user:{username}", USER_TTL, f"{API_URL}/user/{username}.json")

    async def items(self, ids: list[int]) -> list[NewsItem]:
        """Fetch several items concurrently, in order, dropping missing, deleted and dead ones."""

        async def fetch(item_id: int) -> NewsItem | None:
            async with self._semaphore:
                return await self.item(item_id)

        results = await asyncio.gather(*(fetch(item_id) for item_id in ids))
        return [item for item in results if item and not item.get("deleted") and not item.get("dead")]

    async def stories(self, feed: str) -> list[NewsItem]:
        return await self.items((await self.feed(feed))[:MAX_STORIES])

    async def search(self, query: str, *, since: dt.datetime | None = None) -> list[NewsItem]:
        """Search stories through Algolia, returning items shaped like the Firebase ones."""
        params = {
            "query": query,
            "tags": "story",
            "hitsPerPage": str(MAX_STORIES),
        }
        if since is not None:
            params["numericFilters"] = f"created_at_i>{int(since.timestamp())}"

        key = f"search:{query.casefold()}:{params.get('numericFilters', '')}"
        data = await self._cached(key, ITEM_TTL, f"{ALGOLIA_URL}/search", params)

        results: list[NewsItem] = []
        for hit in data.get("hits", []):
            if not hit.get("title") or not hit.get("objectID"):
                continue
            item: NewsItem = {
                "id": int(hit["objectID"]),
                "type": "story",
                "title": hit["title"],
                "score": hit.get("points") or 0,
                "descendants": hit.get("num_comments") or 0,
                "time": hit["created_at_i"],
            }
            if hit.get("url"):
                item["url"] = hit["url"]
            if hit.get("author"):
                item["by"] = hit["author"]
            results.append(item)
        return results
