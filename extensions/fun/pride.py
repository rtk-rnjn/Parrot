# extensions/fun/pride.py

from __future__ import annotations

import logging
import random
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import dateutil.parser
import discord
from discord.ext import commands
from rapidfuzz import fuzz

from core import in_month
from core.constants import Month

if TYPE_CHECKING:
    from core import Bot

loads = discord.utils._from_json  # noqa: SLF001

NAMES: dict = loads((Path("assets") / "pride" / "drag_queen_names.json").read_text("utf8"))
VIDEOS: dict = loads((Path("assets") / "pride" / "anthems.json").read_text("utf8"))
FACTS: dict = loads((Path("assets") / "pride" / "facts.json").read_text("utf8"))

PRIDE_RESOURCE: dict = loads((Path("assets") / "pride" / "prideleader.json").read_text("utf8"))
MINIMUM_FUZZ_RATIO = 40

_log = logging.getLogger(__name__)


class Pride(commands.Cog, command_attrs={"hidden": True}):
    """PRIDE PRIDE PRIDE!."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot

        _log.debug("Cog loaded: %s", self.__class__.__name__)

    async def send_random_fact(self, ctx: commands.Context[Bot]) -> None:
        """Provides a fact from any previous day, or today."""
        now = discord.utils.utcnow()
        previous_years_facts = (y for x, y in FACTS.items() if int(x) < now.year)
        current_year_facts = FACTS.get(str(now.year), [])[: now.day]
        previous_facts = current_year_facts + [x for y in previous_years_facts for x in y]
        try:
            await ctx.reply(embed=self.make_embed(random.choice(previous_facts)))
        except IndexError:
            await ctx.reply("No facts available")

    async def send_select_fact(self, target: discord.abc.Messageable, _date: str | datetime) -> None:
        """Provides the fact for the specified day, if the day is today, or is in the past."""
        now = discord.utils.utcnow()
        if isinstance(_date, str):
            try:
                date = dateutil.parser.parse(_date, dayfirst=False, yearfirst=False, fuzzy=True)
            except (ValueError, OverflowError) as err:
                await target.send(f"Error parsing date: {err}")
                return
        else:
            date = _date
        if date.year < now.year or (date.year == now.year and date.day <= now.day):
            try:
                await target.send(embed=self.make_embed(FACTS[str(date.year)][date.day - 1]))
            except KeyError:
                await target.send(f"The year {date.year} is not yet supported")
                return
            except IndexError:
                await target.send(f"Day {date.day} of {date.year} is not yet support")
                return
        else:
            await target.send("The fact for the selected day is not yet available.")

    @in_month(Month.JUNE)
    @commands.command(
        name="pridefact",
        aliases=["pridefacts"],
        extras={"examples": ["pridefact", "pridefact random"]},
    )
    async def pridefact(self, ctx: commands.Context[Bot], option: str | None = None) -> None:
        """Sends a message with a pride fact of the day.

        If "random" is given as an argument, a random previous fact will be provided.
        If a date is given as an argument, and the date is in the past, the fact from that day will be provided.

        This command is only available during the month of June.
        """
        if not option:
            await self.send_select_fact(ctx, discord.utils.utcnow())
        elif option.lower().startswith("rand"):
            await self.send_random_fact(ctx)
        else:
            await self.send_select_fact(ctx, option)

    @staticmethod
    def make_embed(fact: str) -> discord.Embed:
        """Makes a nice embed for the fact to be sent."""
        return discord.Embed(colour=discord.Color.pink(), title="Pride Fact!", description=fact)

    @in_month(Month.JUNE)
    @commands.command(
        name="dragname",
        aliases=["dragqueenname", "queenme"],
        extras={"examples": ["dragname"]},
    )
    async def dragname(self, ctx: commands.Context[Bot]) -> None:
        """Sends a message with a drag queen name.

        This command is only available during the month of June.
        """
        await ctx.reply(random.choice(NAMES))

    def get_video(self, genre: str | None = None) -> dict:
        """Picks a random anthem from the list.
        If `genre` is supplied, it will pick from videos attributed with that genre.
        If none can be found, it will log this as well as provide that information to the user.
        """
        if not genre:
            return random.choice(VIDEOS)
        songs = [song for song in VIDEOS if genre.casefold() in song["genre"]]
        try:
            return random.choice(songs)
        except IndexError:
            pass
        return {}

    @in_month(Month.JUNE)
    @commands.command(
        name="prideanthem",
        aliases=["anthem", "pridesong"],
        extras={"examples": ["prideanthem", "prideanthem pop"]},
    )
    async def prideanthem(self, ctx: commands.Context[Bot], genre: str | None = None) -> None:
        """Sends a message with a video of a random pride anthem.

        If `genre` is supplied, it will select from that genre only.

        This command is only available during the month of June.
        """
        anthem = self.get_video(genre)
        if anthem:
            await ctx.reply(anthem["url"])
        else:
            await ctx.reply("Bot could not find a video.")

    def invalid_embed_generate(self, pride_leader: str) -> discord.Embed:
        """Generates Invalid Embed.

        The invalid embed contains a list of closely matched names of the invalid pride leader the user gave.
        If no closely matched names are found it would list all the available pride leader names.

        Wikipedia is a useful place to learn about pride leaders and we don't have all the pride leaders,
        so the bot would add a field containing the wikipedia command to execute.
        """
        embed = discord.Embed(color=discord.Color.red())
        pride_leader = pride_leader.title()
        valid_names = [name for name in PRIDE_RESOURCE if fuzz.ratio(pride_leader, name) >= MINIMUM_FUZZ_RATIO]

        if not valid_names:
            valid_names = ", ".join(PRIDE_RESOURCE)
            error_msg = "Sorry your input didn't match any stored names, here is a list of available names:"
        else:
            valid_names = "\n".join(valid_names)
            error_msg = "Did you mean?"

        embed.description = f"{error_msg}\n```\n{valid_names}\n```"
        embed.set_footer(text="To add more pride leaders, feel free to open a pull request!")

        return embed

    def embed_builder(self, pride_leader: dict) -> discord.Embed:
        """Generate an Embed with information about a pride leader."""
        name = next(name for name, info in PRIDE_RESOURCE.items() if info == pride_leader)

        return (
            discord.Embed(
                title=name,
                description=pride_leader["About"],
                color=discord.Color.blue(),
            )
            .add_field(name="Known for", value=pride_leader["Known for"], inline=False)
            .add_field(
                name="D.O.B and Birth place",
                value=pride_leader["Born"],
                inline=False,
            )
            .add_field(
                name="Awards and honors",
                value=pride_leader["Awards"],
                inline=False,
            )
            .add_field(
                name="For More Information",
                value=f"Do `$wiki {name}`",
                inline=False,
            )
            .set_thumbnail(url=pride_leader["url"])
        )

    @in_month(Month.JUNE)
    @commands.command(
        aliases=["pl", "prideleader"],
        extras={"examples": ["pride_leader Marsha P. Johnson"]},
    )
    async def pride_leader(self, ctx: commands.Context[Bot], *, pride_leader_name: str | None) -> None:
        """Information about a Pride Leader.

        Returns information about the specified pride leader and if there is no pride leader given, return a random pride leader.

        This command is only available during the month of June.
        """
        if not pride_leader_name:
            leader = random.choice(list(PRIDE_RESOURCE.values()))
        else:
            leader = PRIDE_RESOURCE.get(pride_leader_name.title())
            if not leader:
                embed = self.invalid_embed_generate(pride_leader_name)
                await ctx.reply(embed=embed)
                return

        embed = self.embed_builder(leader)
        await ctx.reply(embed=embed)


async def setup(bot: Bot) -> None:
    """Load the cog."""
    await bot.add_cog(Pride(bot))
