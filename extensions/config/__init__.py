# extensions/config/__init__.py

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from .dashboard import ConfigDashboard

if TYPE_CHECKING:
    from core import Bot


_log = logging.getLogger(__name__)


class Config(commands.Cog, name="Server Settings", command_attrs={"hidden": True}):
    """Interactive dashboard for every server setting."""

    help_emoji = "\N{GEAR}\N{VARIATION SELECTOR-16}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        _log.debug("Cog loaded: %s", self.__class__.__name__)

    @commands.group(
        name="config",
        aliases=["settings", "configure", "configurations"],
        invoke_without_command=True,
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def config(self, ctx: commands.Context[Bot]) -> discord.Message | None:
        """Open the server settings dashboard.

        This command opens a dashboard for configuring every server setting.
        The dashboard is interactive and updates in place, so you can use the same message to change settings without cluttering the chat.
        Use the buttons and dropdowns to navigate through different sections and make changes.
        """
        if ctx.invoked_subcommand is not None:
            return None
        return await self.open_dashboard(ctx)

    @config.command(name="commands", aliases=["cmds", "command", "cmd"])
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def config_commands(self, ctx: commands.Context[Bot]) -> discord.Message:
        """Open the server commands settings dashboard.

        This command opens a dashboard for configuring every server command setting.
        """
        return await self.open_dashboard(ctx, page_key="commands")

    async def open_dashboard(self, ctx: commands.Context[Bot], *, page_key: str | None = None) -> discord.Message:
        guild = ctx.guild
        if guild is None:
            raise commands.NoPrivateMessage

        config = await self.bot.database.get_guild_settings(guild.id)
        dashboard = ConfigDashboard(ctx.author, bot=self.bot, guild=guild, config=config)
        async with ctx.typing():
            return await dashboard.start(ctx, page_key=page_key)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Config(bot))
