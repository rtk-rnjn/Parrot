# extensions/rtfm/docs/__init__.py

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from .references import PAGE_SITES, DetailInfo, Entry, detail_page
from .search import Index
from .sites import SITES
from .views import ALIASES, DETAILS, ResultsView, build_detail, build_index

if TYPE_CHECKING:
    from core import Bot

MIN_ONE_LINE_COUNT = 90
MIN_PARTS_COUNT = 2

log = logging.getLogger(__name__)


class Docs(commands.Cog, command_attrs={"hidden": True}, name="Documentation"):
    """Documentation search with in-chat details: Python libraries, MDN, C and C++, Rust, Java, SQL, git and Haskell."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.documentations_indexes: dict[str, Index] = {}
        self.__resource_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def __load_site(self, name: str, *, force: bool = False) -> Index | None:
        if not force and name in self.documentations_indexes:
            return self.documentations_indexes[name]

        async with self.__resource_locks[name]:
            if not force and name in self.documentations_indexes:
                return self.documentations_indexes[name]

            index = await build_index(self.bot.http_session, name, SITES[name])
            if index is not None:
                self.documentations_indexes[name] = index

            return self.documentations_indexes.get(name)

    async def __fetch_entry_detail(self, site: str, entry: Entry) -> DetailInfo | None:
        if entry.qualname and (SITES[site].packages or site == "python"):
            info = await asyncio.to_thread(build_detail, site, entry.qualname, entry.role)
            if info is not None:
                return info
        fetcher = DETAILS.get(entry.detail or "")
        if fetcher is not None:
            return await fetcher(self.bot.http_session, entry)
        if site in PAGE_SITES:
            return await detail_page(self.bot.http_session, entry, PAGE_SITES[site])
        return None

    @staticmethod
    def normalize(site: str, query: str) -> str:
        if site != "discord":
            return query
        query = re.sub(r"^(?:discord\.(?:ext\.)?)?(?:commands\.)?", "", query)
        lowered = query.lower()
        for messageable_attribute in dir(discord.abc.Messageable):
            if messageable_attribute[0] != "_" and messageable_attribute == lowered:
                return f"abc.Messageable.{messageable_attribute}"
        return query

    @commands.command(
        name="rtfd",
        aliases=["rtfm", "docs"],
        extras={
            "examples": [
                "rtfd discord commands.Command",
                "rtfd python asyncio TaskGroup",
            ]
        },
    )
    async def rtfd(
        self,
        ctx: commands.Context[Bot],
        site: str | None = commands.parameter(description="Which documentation to search", default=None),
        *,
        query: str | None = commands.parameter(description="What to look for", default=None),
    ) -> None:
        """Search documentation and open details in chat."""
        if site is None:
            await ctx.reply("Available docs: " + ", ".join(f"`{n}`" for n in SITES))
            return

        name = ALIASES.get(site.lower())
        if name is None:
            # Old habit: `!rtfd Client.send` means discord.py
            name, query = "discord", f"{site} {query or ''}".strip()

        if not query:
            await ctx.reply(SITES[name].url)
            return

        async with ctx.typing():
            index = await self.__load_site(name)
            if index is None:
                await ctx.reply("Bot could not load those docs right now. Try again later.")
                return
            matches = await index.search_async(self.normalize(name, query))

        if not matches:
            await ctx.reply("No match found.")
            return

        footer = f"Requested by {ctx.author} \N{MIDDLE DOT} {index.describe()}"
        view = ResultsView(
            name,
            matches,
            ctx.author.id,
            footer,
            fetch_details_callback=self.__fetch_entry_detail,
        )
        view.message = await ctx.reply(view=view)
