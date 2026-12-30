from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING

import aiohttp
from discord.ext import commands

from core.utils import NoticeLayout

from .client import HackerNewsClient
from .utils import FEEDS, NO_MENTIONS
from .views import HackerNewsHub

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)


class HackerNews(commands.Cog):
    """Browse Hacker News with buttons, selects and modals."""

    help_emoji = "\N{NEWSPAPER}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.__client: HackerNewsClient
        _log.debug("Cog loaded: %s", self.__class__.__name__)

    async def cog_load(self) -> None:
        self.__client = HackerNewsClient(self.bot.http_session)

    @contextlib.asynccontextmanager
    async def __guard(self, ctx: commands.Context[Bot]) -> AsyncGenerator[None]:
        """Turn network failures into a friendly reply; every other error still propagates."""
        try:
            yield
        except (aiohttp.ClientError, TimeoutError):
            _log.warning("Hacker News API request failed", exc_info=True)
            await ctx.reply(
                view=NoticeLayout.error("Couldn't reach Hacker News right now. Try again in a moment."),
                allowed_mentions=NO_MENTIONS,
            )

    @commands.command(name="hackernews", aliases=["hn"], extras={"examples": ["hackernews"]})
    async def hackernews(self, ctx: commands.Context[Bot]) -> None:
        """Browse Hacker News.

        Opens the top stories. Use the menu to switch feeds, and the buttons to search,
        open an item by ID or link, or look up a user.
        """
        async with ctx.typing(), self.__guard(ctx):
            stories = await self.__client.stories("top")

            hub = HackerNewsHub(ctx.author, self.__client)
            hub.set_stories(
                f"### Hacker News \N{MIDDLE DOT} {FEEDS['top'].title}",
                stories,
                "top",
            )
            await hub.start(ctx, allowed_mentions=NO_MENTIONS)
