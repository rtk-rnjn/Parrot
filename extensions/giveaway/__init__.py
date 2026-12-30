# extensions/giveaway/__init__.py

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import random
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal

import discord
import humanize
from bson import ObjectId
from bson.errors import InvalidId
from discord.ext import commands

from core.utils import FutureTime, HumanTime, message_url, shorten
from core.utils.database.models import GiveawayEntry as GiveawayModel

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from core import Bot

_log = logging.getLogger(__name__)

GIVEAWAY_EMOJI = "\N{PARTY POPPER}"
PARTICIPANTS_EMOJI = "\N{BUSTS IN SILHOUETTE}"
OBJECT_ID_RE = re.compile(r"\b[0-9a-f]{24}\b", re.IGNORECASE)
SNOWFLAKE_RE = re.compile(r"\d{15,21}")
NOT_FOUND = "No giveaway matches that code, message ID or message link."
NO_MENTIONS = discord.AllowedMentions.none()
DOT = " \N{MIDDLE DOT} "

LIST_LIMIT = 10
PAGE_SIZE = 15
MAX_WINNERS = 20
PRIZE_MAX = 200
MIN_DURATION = timedelta(seconds=10)
MAX_DURATION = timedelta(days=90)
MAX_RUNNING_PER_GUILD = 25
REFRESH_DELAY = 2.0
BUILDER_TIMEOUT = 600.0

GiveawayStatus = Literal["running", "ended", "cancelled"]


async def guild_has_premium(_bot: Bot, _guild_id: int) -> bool:
    # TODO
    return True


class GiveawayError(Exception):
    """A problem that is safe and useful to show to the user verbatim (never a bug)."""


def parse_object_id(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def parse_winners(text: str) -> int:
    try:
        value = int(text.strip())
    except ValueError:
        msg = f"The number of winners must be a whole number between 1 and {MAX_WINNERS}."
        raise ValueError(msg) from None
    if not 1 <= value <= MAX_WINNERS:
        msg = f"The number of winners must be between 1 and {MAX_WINNERS}."
        raise ValueError(msg)
    return value


def clean_prize(text: str) -> str:
    prize = text.strip()
    if not prize:
        msg = "The prize cannot be empty."
        raise ValueError(msg)
    if len(prize) > PRIZE_MAX:
        msg = f"The prize is too long ({len(prize)}/{PRIZE_MAX} characters)."
        raise ValueError(msg)
    return prize


def giveaway_status(giveaway: Mapping[str, Any]) -> GiveawayStatus:
    if giveaway.get("cancelled"):
        return "cancelled"
    return "ended" if giveaway["ended"] else "running"


def mention_list(user_ids: Sequence[int], *, limit: int = MAX_WINNERS) -> str:
    shown = ", ".join(f"<@{user_id}>" for user_id in user_ids[:limit])
    extra = len(user_ids) - limit
    return f"{shown} and {extra} more" if extra > 0 else shown


def render_giveaway_embed(
    giveaway: Mapping[str, Any],
    *,
    entries: int,
    role_id: int | None = None,
    preview: bool = False,
) -> discord.Embed:
    """The public giveaway embed. ``preview=True`` is used by the builder before anything is posted."""
    status = giveaway_status(giveaway)
    mode = giveaway.get("entry_mode", "reaction")
    ended = status != "running"

    if status == "cancelled":
        how, colour = "This giveaway was cancelled.", discord.Colour.red()
    elif status == "ended":
        how, colour = "This giveaway has ended.", discord.Colour.dark_grey()
    elif mode == "reaction":
        how, colour = (
            f"React with {GIVEAWAY_EMOJI} to participate!",
            discord.Colour.blurple(),
        )
    else:
        how = f"Press **{GIVEAWAY_EMOJI} Join** to participate!\n-# Changed your mind? Press it again to leave."
        colour = discord.Colour.blurple()

    when = (giveaway.get("ended_at") or giveaway["ends_at"]) if ended else giveaway["ends_at"]

    lines = [
        how,
        f"{'Ended' if ended else 'Time Remaining'}: {discord.utils.format_dt(when, 'R')}",
        f"Hosted by: <@{giveaway['host_id']}>",
        f"Entries: {entries:,}",
    ]
    if role_id is not None and not ended:
        lines.append(f"Requires: <@&{role_id}>")
    if status == "ended":
        winner_ids = giveaway.get("winner_ids") or []
        lines.append(f"Winner(s): {mention_list(winner_ids) or 'No eligible entrants.'}")
    lines.append("-# Preview \N{MIDDLE DOT} this is how members will see it" if preview else f"-# Giveaway code: {giveaway['_id']}")

    count = giveaway["winners"]
    embed = discord.Embed(
        title=shorten(giveaway["prize"], 200),
        description="\n".join(lines),
        colour=colour,
    )
    embed.set_footer(text=f"{count} winner{'' if count == 1 else 's'} | {'Ended' if ended else 'Ends'}")
    embed.timestamp = when
    return embed


def render_info_embed(giveaway: GiveawayModel, *, entries: int) -> discord.Embed:
    """The `giveaway info` embed."""
    status = giveaway_status(giveaway)
    label = {
        "running": "\N{LARGE GREEN CIRCLE} Running",
        "ended": "\N{CHEQUERED FLAG} Ended",
        "cancelled": "\N{OCTAGONAL SIGN} Cancelled",
    }[status]
    when = (giveaway.get("ended_at") or giveaway["ends_at"]) if status != "running" else giveaway["ends_at"]
    mode = giveaway.get("entry_mode", "reaction")

    embed = (
        discord.Embed(
            title=shorten(giveaway["prize"], 200),
            colour=discord.Colour.blurple(),
            url=message_url(
                giveaway["guild_id"],
                giveaway["channel_id"],
                giveaway["message_id"],
            ),
        )
        .add_field(name="Status", value=label)
        .add_field(name="Hosted by", value=f"<@{giveaway['host_id']}>")
        .add_field(name="Winners", value=str(giveaway["winners"]))
        .add_field(
            name="Ended" if status != "running" else "Ends",
            value=discord.utils.format_dt(when, "R"),
        )
        .add_field(name="Entries", value=f"{entries:,}")
        .add_field(
            name="Entry",
            value="Button" if mode == "button" else f"Reaction {GIVEAWAY_EMOJI}",
        )
        .add_field(name="Code", value=f"`{giveaway['_id']}`", inline=False)
    )
    if giveaway.get("winner_ids"):
        embed.add_field(
            name="Winner(s)",
            value=mention_list(giveaway["winner_ids"]),
            inline=False,
        )
    footer = "Reactions are recounted when it ends." if mode == "reaction" and status == "running" else "Use the code with gw end / cancel / reroll."
    return embed.set_footer(text=footer)


class OwnedView(discord.ui.View):
    message: discord.Message | None = None
    origin: discord.Interaction | None = None

    def __init__(self, owner_id: int, *, timeout: float = 180.0) -> None:
        super().__init__(timeout=timeout)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "This menu belongs to someone else. Run the command yourself to get your own.",
            ephemeral=True,
        )
        return False

    def disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True  # type: ignore[union-attr]

    async def on_timeout(self) -> None:
        self.disable_all()
        with contextlib.suppress(discord.HTTPException):
            if self.origin is not None:
                await self.origin.edit_original_response(view=self)
            elif self.message is not None:
                await self.message.edit(view=self)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        _item: discord.ui.Item[Any],
    ) -> None:
        _log.error("Giveaway UI error in %s", type(self).__name__, exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            text = "Something went wrong. Please try again."
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)


class ConfirmView(OwnedView):
    def __init__(self, owner_id: int, *, confirm_label: str) -> None:
        super().__init__(owner_id, timeout=45.0)
        self.value: bool | None = None
        self.confirm.label = confirm_label

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.value = True
        await interaction.response.edit_message(content="Working on it\N{HORIZONTAL ELLIPSIS}", view=None)
        self.stop()

    @discord.ui.button(label="Never mind", style=discord.ButtonStyle.secondary)
    async def decline(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.value = False
        await interaction.response.edit_message(content="Okay, nothing was changed.", view=None)
        self.stop()


async def ask_confirmation(interaction: discord.Interaction, text: str, *, confirm_label: str) -> bool:
    """Send an ephemeral confirmation. The caller can keep editing it with ``interaction.edit_original_response``."""
    view = ConfirmView(interaction.user.id, confirm_label=confirm_label)
    await interaction.response.send_message(text, view=view, ephemeral=True)
    view.origin = interaction
    await view.wait()
    return bool(view.value)


class JoinButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"giveaway:enter:(?P<id>[0-9a-f]{24})",
):
    def __init__(
        self,
        giveaway_id: ObjectId | str,
        *,
        entries: int = 0,
        ended: bool = False,
    ) -> None:
        self.giveaway_id = str(giveaway_id)
        super().__init__(
            discord.ui.Button(
                label=f"{'Ended' if ended else 'Join'} ({entries:,})",
                emoji=GIVEAWAY_EMOJI,
                style=discord.ButtonStyle.secondary if ended else discord.ButtonStyle.success,
                custom_id=f"giveaway:enter:{self.giveaway_id}",
                disabled=ended,
            )
        )

    @classmethod
    async def from_custom_id(
        cls,
        _interaction: discord.Interaction,
        _item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> JoinButton:
        return cls(match["id"])

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        cog: Giveaway | None = interaction.client.get_cog("Giveaway")  # type: ignore[assignment]
        if cog is None:
            await interaction.response.send_message(
                "Giveaways are temporarily unavailable. Please try again in a moment.",
                ephemeral=True,
            )
            return
        await cog.handle_join(interaction, ObjectId(self.giveaway_id))


class ParticipantsButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"giveaway:entrants:(?P<id>[0-9a-f]{24})",
):
    def __init__(self, giveaway_id: ObjectId | str) -> None:
        self.giveaway_id = str(giveaway_id)
        super().__init__(
            discord.ui.Button(
                label="Participants",
                emoji=PARTICIPANTS_EMOJI,
                style=discord.ButtonStyle.secondary,
                custom_id=f"giveaway:entrants:{self.giveaway_id}",
            )
        )

    @classmethod
    async def from_custom_id(
        cls,
        _interaction: discord.Interaction,
        _item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> ParticipantsButton:
        return cls(match["id"])

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        cog: Giveaway | None = interaction.client.get_cog("Giveaway")  # type: ignore[assignment]
        if cog is None:
            await interaction.response.send_message(
                "Giveaways are temporarily unavailable. Please try again in a moment.",
                ephemeral=True,
            )
            return
        await cog.show_participants(interaction, ObjectId(self.giveaway_id))


def entry_view(giveaway_id: ObjectId | str, *, entries: int, ended: bool = False) -> discord.ui.View:
    """The persistent view attached to a button giveaway's message."""
    view = discord.ui.View(timeout=None)
    view.add_item(JoinButton(giveaway_id, entries=entries, ended=ended))
    view.add_item(ParticipantsButton(giveaway_id))
    return view


class LeaveView(OwnedView):
    def __init__(self, cog: Giveaway, giveaway_id: ObjectId, user_id: int) -> None:
        super().__init__(user_id, timeout=60.0)
        self.cog = cog
        self.giveaway_id = giveaway_id

    async def on_timeout(self) -> None:
        with contextlib.suppress(discord.HTTPException):
            if self.origin is not None:
                await self.origin.edit_original_response(view=None)

    @discord.ui.button(
        label="Leave giveaway",
        emoji="\N{DOOR}",
        style=discord.ButtonStyle.danger,
    )
    async def leave(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        removed = await self.cog.bot.database.remove_giveaway_entrant(giveaway_id=self.giveaway_id, user_id=interaction.user.id)
        if removed:
            self.cog.request_refresh(self.giveaway_id)
            text = "You left the giveaway. You can join again any time before it ends."
        else:
            text = "Nothing to leave: you are not entered, or the giveaway already ended."
        await interaction.response.edit_message(content=text, view=None)
        self.stop()


class ParticipantsView(OwnedView):
    def __init__(self, cog: Giveaway, giveaway_id: ObjectId, prize: str, *, owner_id: int) -> None:
        super().__init__(owner_id, timeout=120.0)
        self.cog = cog
        self.giveaway_id = giveaway_id
        self.prize = prize
        self.page = 0
        self.pages = 1

    async def build(self) -> discord.Embed:
        """Fetch the current page and sync the buttons. Always call before (re)sending the view."""
        database = self.cog.bot.database
        total = await database.count_giveaway_entrants(self.giveaway_id)
        self.pages = max(1, math.ceil(total / PAGE_SIZE))
        self.page = min(self.page, self.pages - 1)
        start = self.page * PAGE_SIZE
        ids = await database.get_giveaway_entrants(self.giveaway_id, skip=start, limit=PAGE_SIZE)

        lines = [
            f"`{start + index:>3}.` <@{user_id}>" + (" \N{LEFTWARDS ARROW WITH HOOK} you" if user_id == self.owner_id else "")
            for index, user_id in enumerate(ids, 1)
        ]
        embed = discord.Embed(
            title=f"{PARTICIPANTS_EMOJI} Participants",
            description=f"**{shorten(self.prize, 80)}**\n\n" + ("\n".join(lines) if lines else "Nobody has entered yet."),
            colour=discord.Colour.blurple(),
        )
        embed.set_footer(text=f"{total:,} entr{'y' if total == 1 else 'ies'}{DOT}page {self.page + 1}/{self.pages}{DOT}in join order")

        self.first.disabled = self.previous.disabled = self.page == 0
        self.next.disabled = self.last.disabled = self.page >= self.pages - 1
        self.indicator.label = f"{self.page + 1}/{self.pages}"
        return embed

    async def _go(self, interaction: discord.Interaction, page: int) -> None:
        self.page = page
        embed = await self.build()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(
        emoji="\N{BLACK LEFT-POINTING DOUBLE TRIANGLE WITH VERTICAL BAR}",
        style=discord.ButtonStyle.secondary,
    )
    async def first(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._go(interaction, 0)

    @discord.ui.button(
        emoji="\N{BLACK LEFT-POINTING TRIANGLE}",
        style=discord.ButtonStyle.primary,
    )
    async def previous(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._go(interaction, self.page - 1)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True)
    async def indicator(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        """Display only."""

    @discord.ui.button(
        emoji="\N{BLACK RIGHT-POINTING TRIANGLE}",
        style=discord.ButtonStyle.primary,
    )
    async def next(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._go(interaction, self.page + 1)

    @discord.ui.button(
        emoji="\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE WITH VERTICAL BAR}",
        style=discord.ButtonStyle.secondary,
    )
    async def last(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._go(interaction, self.pages - 1)


class GiveawayPanel(OwnedView):
    def __init__(
        self,
        cog: Giveaway,
        giveaway: GiveawayModel,
        *,
        owner_id: int,
        can_manage: bool,
    ) -> None:
        super().__init__(owner_id, timeout=180.0)
        self.cog = cog
        self.giveaway = giveaway
        self.can_manage = can_manage

        allowed = {
            "running": (self.end_now, self.cancel),
            "ended": (self.reroll,),
            "cancelled": (),
        }[giveaway_status(giveaway)]
        for button in (self.end_now, self.cancel, self.reroll):
            if not can_manage or button not in allowed:
                self.remove_item(button)

    async def refresh(self) -> None:
        """Re-render the panel message after an action."""
        fresh = await self.cog.bot.database.get_giveaway(self.giveaway["_id"])
        if fresh is None or self.message is None:
            return
        panel = GiveawayPanel(self.cog, fresh, owner_id=self.owner_id, can_manage=self.can_manage)
        panel.message = self.message
        with contextlib.suppress(discord.HTTPException):
            await self.message.edit(
                embed=render_info_embed(fresh, entries=len(fresh["entrants"])),
                view=panel,
                allowed_mentions=NO_MENTIONS,
            )
        self.stop()

    @discord.ui.button(
        label="Participants",
        emoji=PARTICIPANTS_EMOJI,
        style=discord.ButtonStyle.secondary,
    )
    async def participants(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self.cog.show_participants(interaction, self.giveaway["_id"])

    @discord.ui.button(
        label="End now",
        emoji="\N{CHEQUERED FLAG}",
        style=discord.ButtonStyle.success,
    )
    async def end_now(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await ask_confirmation(
            interaction,
            "End this giveaway now and draw the winners?",
            confirm_label="End and draw",
        ):
            return
        assert interaction.guild is not None
        text = await self.cog.end_now(interaction.guild, self.giveaway)
        await interaction.edit_original_response(content=text, view=None)
        await self.refresh()

    @discord.ui.button(
        label="Cancel",
        emoji="\N{OCTAGONAL SIGN}",
        style=discord.ButtonStyle.danger,
    )
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await ask_confirmation(
            interaction,
            "Cancel this giveaway? **No winners will be drawn.**",
            confirm_label="Cancel giveaway",
        ):
            return
        assert interaction.guild is not None
        text = await self.cog.cancel_now(interaction.guild, self.giveaway)
        await interaction.edit_original_response(content=text, view=None)
        await self.refresh()

    @discord.ui.button(
        label="Reroll",
        emoji="\N{TWISTED RIGHTWARDS ARROWS}",
        style=discord.ButtonStyle.primary,
    )
    async def reroll(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await ask_confirmation(
            interaction,
            "Draw **1 new winner** and announce it publicly?",
            confirm_label="Reroll",
        ):
            return
        assert interaction.guild is not None
        text = await self.cog.reroll_now(interaction.guild, self.giveaway["_id"], 1)
        await interaction.edit_original_response(content=text, view=None)
        await self.refresh()


class DetailsModal(discord.ui.Modal, title="Giveaway details"):
    """Prize, duration and winners in one form. Invalid input is kept so the user can fix it instead of retyping."""

    def __init__(self, builder: GiveawayBuilder) -> None:
        super().__init__(timeout=300.0)
        self.builder = builder
        self.prize = discord.ui.TextInput(
            placeholder="e.g. Discord Nitro, a $20 gift card",
            default=builder.prize_text or None,
            max_length=PRIZE_MAX,
        )
        self.duration = discord.ui.TextInput(
            placeholder="30m, 2h, 1d, 1w, 1h30m \N{HORIZONTAL ELLIPSIS}",
            default=builder.duration_text or None,
            max_length=30,
        )
        self.winners = discord.ui.TextInput(
            placeholder=f"1 to {MAX_WINNERS}",
            default=builder.winners_text,
            max_length=2,
        )
        self.add_item(
            discord.ui.Label(
                text="Prize",
                description="What are you giving away?",
                component=self.prize,
            )
        )
        self.add_item(
            discord.ui.Label(
                text="Duration",
                description="From launch. Between 10 seconds and 90 days.",
                component=self.duration,
            )
        )
        self.add_item(discord.ui.Label(text="Winners", component=self.winners))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        problems = await self.builder.apply(
            prize=self.prize.value,
            duration=self.duration.value,
            winners=self.winners.value,
        )
        await interaction.response.edit_message(embeds=self.builder.embeds(), view=self.builder)
        if problems:
            await interaction.followup.send(
                "\n".join(f"\N{WARNING SIGN} {problem}" for problem in problems),
                ephemeral=True,
            )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        _log.error("Giveaway modal error", exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await interaction.response.send_message("Something went wrong. Please try again.", ephemeral=True)


class GiveawayBuilder(OwnedView):
    def __init__(
        self,
        cog: Giveaway,
        ctx: commands.Context[Bot],
        *,
        channel: discord.TextChannel | None,
        role_id: int | None,
    ) -> None:
        super().__init__(ctx.author.id, timeout=BUILDER_TIMEOUT)
        assert ctx.guild is not None
        self.ctx = ctx
        self.cog = cog
        self.guild = ctx.guild
        self.author = ctx.author
        self.channel = channel
        self.role_id = role_id

        self.prize: str | None = None
        self.ends_at: datetime | None = None
        self.winners = 1

        self.prize_text = ""
        self.duration_text = ""
        self.winners_text = "1"
        self._sync()

    @property
    def ready(self) -> bool:
        return self.prize is not None and self.ends_at is not None and self.channel is not None

    def _sync(self) -> None:
        self.launch.disabled = not self.ready
        if self.channel is not None:
            self.pick_channel.default_values = [
                discord.SelectDefaultValue(
                    id=self.channel.id,
                    type=discord.SelectDefaultValueType.channel,
                )
            ]

    async def apply(self, *, prize: str, duration: str, winners: str) -> list[str]:
        """Validate the modal input, store what is valid and return human-readable problems."""
        self.prize_text, self.duration_text, self.winners_text = (
            prize.strip(),
            duration.strip(),
            winners.strip() or "1",
        )
        problems: list[str] = []
        self.prize = clean_prize(self.prize_text)
        humantime = await FutureTime.convert(self.ctx, self.duration_text)
        self.ends_at = humantime.dt
        self.winners = parse_winners(self.winners_text)

        self._sync()
        return problems

    def _preview(self):
        assert self.prize is not None
        assert self.ends_at is not None
        return {
            "_id": "preview",
            "prize": self.prize,
            "winners": self.winners,
            "ends_at": self.ends_at,
            "ended": False,
            "host_id": self.author.id,
            "entry_mode": "button",
        }

    def embeds(self) -> list[discord.Embed]:
        def line(value: str | None) -> str:
            return value if value else "*not set yet*"

        setup = (
            discord.Embed(
                title=f"{GIVEAWAY_EMOJI} Giveaway builder",
                description="Press **Edit details**, check the preview, then **Launch**.\n-# Nothing is posted until you launch.",
                colour=discord.Colour.blurple(),
            )
            .add_field(name="Prize", value=line(self.prize))
            .add_field(
                name="End time",
                value=line(humanize.naturaltime(self.ends_at) if self.ends_at else None),
            )
            .add_field(name="Winners", value=str(self.winners))
            .add_field(
                name="Channel",
                value=self.channel.mention if self.channel else "*pick one below*",
            )
            .add_field(
                name="Requirement",
                value=f"<@&{self.role_id}>" if self.role_id else "Anyone can enter",
            )
        )
        embeds = [setup]
        if self.prize and self.ends_at:
            embeds.append(
                render_giveaway_embed(
                    self._preview(),
                    entries=0,
                    role_id=self.role_id,
                    preview=True,
                )
            )
        return embeds

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        placeholder="Post in a different channel\N{HORIZONTAL ELLIPSIS}",
        min_values=1,
        max_values=1,
        row=0,
    )
    async def pick_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) -> None:
        picked = self.guild.get_channel(select.values[0].id)
        if not isinstance(picked, discord.TextChannel):
            await interaction.response.send_message("I cannot use that channel.", ephemeral=True)
            return
        member = self.guild.get_member(self.author.id)
        problem = self.cog.channel_problem(picked, member)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        self.channel = picked
        self._sync()
        await interaction.response.edit_message(embeds=self.embeds(), view=self)

    @discord.ui.button(
        label="Edit details",
        emoji="\N{PENCIL}\N{VARIATION SELECTOR-16}",
        style=discord.ButtonStyle.primary,
        row=1,
    )
    async def edit_details(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.send_modal(DetailsModal(self))

    @discord.ui.button(
        label="Launch",
        emoji="\N{ROCKET}",
        style=discord.ButtonStyle.success,
        row=1,
        disabled=True,
    )
    async def launch(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not self.ready:  # defensive: the button is disabled until ready
            await interaction.response.send_message("Set the prize and duration first.", ephemeral=True)
            return
        assert self.prize is not None
        assert self.ends_at is not None
        assert self.channel is not None
        await interaction.response.defer()
        try:
            message = await self.cog.launch_giveaway(
                guild=self.guild,
                channel=self.channel,
                host=self.author,
                prize=self.prize,
                winners=self.winners,
                ends_at=self.ends_at,
            )
        except GiveawayError as exc:
            await interaction.followup.send(f"\N{WARNING SIGN} {exc}", ephemeral=True)
            return

        self.stop()
        done = discord.Embed(
            title=f"{GIVEAWAY_EMOJI} Giveaway launched",
            description=f"**{shorten(self.prize, 100)}** is live in {self.channel.mention} and ends {discord.utils.format_dt(self.ends_at, 'R')}.\n"
            "Manage it any time with `gw info` using the code in the giveaway's footer.",
            colour=discord.Colour.green(),
        )
        link = discord.ui.View()
        link.add_item(discord.ui.Button(label="Jump to giveaway", url=message.jump_url))
        await interaction.edit_original_response(embed=done, view=link)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.secondary, row=1)
    async def close(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                description="Builder closed. Nothing was posted.",
                colour=discord.Colour.dark_grey(),
            ),
            view=None,
        )


class QuickStartFlags(commands.FlagConverter, prefix="--", delimiter=" ", case_insensitive=True):
    """Flag form of `gw start`. Order does not matter; multi-word values are fine."""

    prize: str = commands.flag(aliases=["p"], description="What is being given away")
    duration: FutureTime = commands.flag(aliases=["time", "d"], description="30m, 2h, 1d, 1h30m ...")
    winners: int = commands.flag(
        aliases=["w"],
        default=1,
        description=f"How many winners (1-{MAX_WINNERS})",
    )
    channel: discord.TextChannel | None = commands.flag(aliases=["c"], default=None, description="Where to post it")


@dataclass(slots=True)
class QuickSpec:
    prize: str
    ends_at: datetime
    winners: int
    channel: discord.TextChannel | None


class Giveaway(commands.Cog):
    """Create persistent giveaways with a button or a reaction."""

    help_emoji = GIVEAWAY_EMOJI

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._tasks: set[asyncio.Task[None]] = set()
        self._refreshes: dict[ObjectId, asyncio.Task[None]] = {}
        _log.debug("Cog loaded: %s", type(self).__name__)

    async def cog_load(self) -> None:
        """Register the button handlers and reconcile running giveaways after a restart."""
        self.bot.add_dynamic_items(JoinButton, ParticipantsButton)

        collection = self.bot.database.giveaways_collection
        await collection.create_index([("guild_id", 1), ("message_id", 1)])
        await collection.create_index([("ended", 1), ("guild_id", 1)])

        now = discord.utils.utcnow()
        for giveaway in await self.bot.database.get_giveaways(ended=False, include_entrants=False):
            if giveaway["ends_at"] <= now:
                # Expired while offline: finish it (after the guild cache is ready).
                task = asyncio.create_task(self._recover_giveaway(giveaway["_id"]))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                continue

            timers = await self.bot.event_scheduler.search(
                event_name="giveaway",
                metadata_filter={"giveaway_id": str(giveaway["_id"])},
            )
            if not timers:
                await self.bot.event_scheduler.create_timer(
                    event_name="giveaway",
                    expires_at=giveaway["ends_at"],
                    metadata={"giveaway_id": str(giveaway["_id"])},
                )

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(JoinButton, ParticipantsButton)
        for task in (*self._tasks, *self._refreshes.values()):
            task.cancel()
        self._refreshes.clear()

    @staticmethod
    def channel_problem(channel: discord.TextChannel, member: discord.Member | None) -> str | None:
        """Why a giveaway cannot be posted in ``channel`` (or ``None`` if it can)."""
        me = channel.guild.me
        needed = channel.permissions_for(me)
        if not (needed.view_channel and needed.send_messages and needed.embed_links):
            return f"I need **View Channel**, **Send Messages** and **Embed Links** in {channel.mention}."
        if member is not None and not channel.permissions_for(member).send_messages:
            return f"You cannot send messages in {channel.mention}."
        return None

    async def _default_channel(self, ctx: commands.Context[Bot]) -> discord.TextChannel | None:
        """The configured giveaway channel, else the current one (if it is a normal text channel)."""
        assert ctx.guild is not None
        channel_id = await self.bot.database.get_giveaway_channel_id(ctx.guild.id)
        configured = ctx.guild.get_channel(channel_id) if channel_id else None
        if isinstance(configured, discord.TextChannel):
            return configured
        return ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None

    async def launch_giveaway(
        self,
        *,
        guild: discord.Guild,
        channel: discord.TextChannel,
        host: discord.abc.User,
        prize: str,
        winners: int,
        ends_at: Any,
    ) -> discord.Message:
        """Post, persist and schedule a button giveaway. Shared by `create` and `start`.

        Raises :class:`GiveawayError` for anything the user can fix. If anything fails halfway the
        half-created giveaway is cancelled and its message removed, so no ghosts are left behind.
        """
        database = self.bot.database
        member = guild.get_member(host.id)
        problem = self.channel_problem(channel, member)
        if problem:
            raise GiveawayError(problem)
        if await database.count_running_giveaways(guild.id) >= MAX_RUNNING_PER_GUILD:
            msg = f"This server already has {MAX_RUNNING_PER_GUILD} running giveaways. End or cancel one first."
            raise GiveawayError(msg)

        role_id = await database.get_giveaway_role_id(guild.id)
        try:
            message = await channel.send("\N{HOURGLASS WITH FLOWING SAND} Creating giveaway\N{HORIZONTAL ELLIPSIS}")
        except discord.Forbidden:
            msg = f"I cannot send messages in {channel.mention}."
            raise GiveawayError(msg) from None

        try:
            result = await database.create_giveaway(
                guild_id=guild.id,
                channel_id=channel.id,
                message_id=message.id,
                host_id=host.id,
                prize=prize,
                winners=winners,
                ends_at=ends_at,
                entry_mode="button",
            )
            giveaway_id = result.inserted_id
            giveaway = await database.get_giveaway(giveaway_id)
            if giveaway is None:
                msg = "giveaway was not saved"
                raise RuntimeError(msg)

            await message.edit(
                content=None,
                embed=render_giveaway_embed(giveaway, entries=0, role_id=role_id),
                view=entry_view(giveaway_id, entries=0),
            )
            await self.bot.event_scheduler.create_timer(
                event_name="giveaway",
                expires_at=ends_at,
                metadata={"giveaway_id": str(giveaway_id)},
            )
        except Exception:
            if giveaway_id is not None:
                await database.end_giveaway(giveaway_id, cancelled=True)
            with contextlib.suppress(discord.HTTPException):
                await message.delete()
            raise
        return message

    def request_refresh(self, giveaway_id: ObjectId) -> None:
        if giveaway_id not in self._refreshes:
            self._refreshes[giveaway_id] = asyncio.create_task(
                self._refresh_later(giveaway_id),
                name=f"giveaway-refresh:{giveaway_id}",
            )

    async def _refresh_later(self, giveaway_id: ObjectId) -> None:
        try:
            await asyncio.sleep(REFRESH_DELAY)
            self._refreshes.pop(giveaway_id, None)  # from here on, new joins schedule a fresh pass
            giveaway = await self.bot.database.get_giveaway(giveaway_id, include_entrants=False)
            if giveaway is not None:
                await self._update_message(giveaway)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            self._refreshes.pop(giveaway_id, None)
            _log.exception("Could not refresh giveaway %s", giveaway_id)

    async def _update_message(self, giveaway: GiveawayModel) -> None:
        """Re-render a *button* giveaway's own message (embed + buttons). Reaction giveaways use the host's message, so they are left alone."""
        if giveaway.get("entry_mode", "reaction") != "button":
            return
        guild = self.bot.get_guild(giveaway["guild_id"])
        channel = guild.get_channel_or_thread(giveaway["channel_id"]) if guild else None
        if not isinstance(channel, discord.abc.Messageable):
            return

        database = self.bot.database
        entries = len(giveaway["entrants"]) if "entrants" in giveaway else await database.count_giveaway_entrants(giveaway["_id"])
        role_id = await database.get_giveaway_role_id(giveaway["guild_id"])
        status = giveaway_status(giveaway)
        try:
            await discord.PartialMessage(channel=channel, id=giveaway["message_id"]).edit(
                embed=render_giveaway_embed(giveaway, entries=entries, role_id=role_id),
                view=entry_view(giveaway["_id"], entries=entries, ended=status != "running"),
            )
        except discord.HTTPException:
            _log.warning("Could not update giveaway message %s", giveaway["message_id"])

    async def handle_join(self, interaction: discord.Interaction[Bot], giveaway_id: ObjectId) -> None:
        """Join button. Not entered -> enter. Already entered -> offer a private Leave button."""
        database = self.bot.database
        giveaway = await database.get_giveaway(giveaway_id, include_entrants=False)
        if giveaway is None or giveaway["ended"] or giveaway["ends_at"] <= discord.utils.utcnow():
            await interaction.response.send_message("This giveaway has ended.", ephemeral=True)
            return

        role_id = await database.get_giveaway_role_id(giveaway["guild_id"])
        user = interaction.user
        if role_id is not None and not (isinstance(user, discord.Member) and user.get_role(role_id)):
            await interaction.response.send_message(
                f"You need the <@&{role_id}> role to enter.",
                ephemeral=True,
                allowed_mentions=NO_MENTIONS,
            )
            return

        if await database.add_giveaway_entrant(giveaway_id=giveaway_id, user_id=user.id):
            self.request_refresh(giveaway_id)
            await interaction.response.send_message(
                f"{GIVEAWAY_EMOJI} You are in. Good luck!\n-# Press Join again if you want to leave.",
                ephemeral=True,
            )
            return

        view = LeaveView(self, giveaway_id, user.id)
        await interaction.response.send_message(
            "You are already entered in this giveaway.",
            view=view,
            ephemeral=True,
        )
        view.origin = interaction

    async def show_participants(self, interaction: discord.Interaction, giveaway_id: ObjectId) -> None:
        """Participants button (also used by the info panel): a private paginated list."""
        giveaway = await self.bot.database.get_giveaway(giveaway_id, include_entrants=False)
        if giveaway is None:
            await interaction.response.send_message("That giveaway no longer exists.", ephemeral=True)
            return
        view = ParticipantsView(self, giveaway_id, giveaway["prize"], owner_id=interaction.user.id)
        embed = await view.build()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True, allowed_mentions=NO_MENTIONS)
        view.origin = interaction

    async def _is_eligible(self, guild: discord.Guild, user_id: int, role_id: int | None) -> bool:
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                return False
        if member.bot:
            return False
        return role_id is None or member.get_role(role_id) is not None

    async def _draw(
        self,
        guild: discord.Guild,
        giveaway: GiveawayModel,
        count: int,
        *,
        exclude: set[int] | None = None,
    ) -> list[int]:
        """Shuffle the entrants and take the first ``count`` who are still eligible (checked lazily, so few API calls)."""
        role_id = await self.bot.database.get_giveaway_role_id(guild.id)
        pool = [user_id for user_id in giveaway["entrants"] if user_id not in (exclude or set())]
        random.shuffle(pool)

        winners: list[int] = []
        for user_id in pool:
            if len(winners) >= count:
                break
            if await self._is_eligible(guild, user_id, role_id):
                winners.append(user_id)
        return winners

    @staticmethod
    async def _fetch_message(channel: Any, message_id: int) -> discord.Message | None:
        try:
            return await channel.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden):
            return None

    async def _sync_reaction_entrants(self, giveaway: GiveawayModel, message: discord.Message) -> None:
        reaction = next(
            (reaction for reaction in message.reactions if str(reaction.emoji) == GIVEAWAY_EMOJI),
            None,
        )
        entrants = [user.id async for user in reaction.users() if not user.bot] if reaction else []
        await self.bot.database.set_giveaway_entrants(giveaway["_id"], entrants)
        giveaway["entrants"] = entrants

    @staticmethod
    async def _announce(
        channel: Any,
        message: discord.Message | None,
        giveaway: GiveawayModel,
        winners: list[int],
        *,
        reroll: bool = False,
    ) -> None:
        """Reply to the giveaway. Only the winners can be pinged, whatever the (user supplied) prize contains."""
        prize = discord.utils.escape_mentions(giveaway["prize"])
        if winners:
            text = f"{'The giveaway was rerolled. ' if reroll else ''}Congratulations {mention_list(winners)}! You won **{prize}**!"
        else:
            text = f"The giveaway for **{prize}** ended with no eligible entrants."

        allowed = discord.AllowedMentions(
            everyone=False,
            roles=False,
            users=[discord.Object(id=user_id) for user_id in winners],
        )
        try:
            if message is not None:
                await message.reply(text, allowed_mentions=allowed, mention_author=False)
                return
        except discord.HTTPException:
            pass
        try:
            await channel.send(text, allowed_mentions=allowed)
        except discord.HTTPException:
            _log.warning("Could not announce winners of giveaway %s", giveaway["_id"])

    async def _finish_giveaway(self, giveaway: GiveawayModel) -> None:
        guild = self.bot.get_guild(giveaway["guild_id"])
        channel = guild.get_channel_or_thread(giveaway["channel_id"]) if guild else None
        if guild is None or not isinstance(channel, discord.abc.Messageable):
            _log.warning("Giveaway %s ended but its channel is gone", giveaway["_id"])
            return

        message = await self._fetch_message(channel, giveaway["message_id"])
        if giveaway.get("entry_mode", "reaction") == "reaction" and message is not None:
            await self._sync_reaction_entrants(giveaway, message)

        winners = await self._draw(guild, giveaway, giveaway["winners"])
        await self.bot.database.set_giveaway_winners(giveaway["_id"], winners)
        giveaway["winner_ids"] = winners

        await self._update_message(giveaway)
        await self._announce(channel, message, giveaway, winners)

    async def _recover_giveaway(self, giveaway_id: ObjectId) -> None:
        """Finish a giveaway whose time is up (timer fired, or it expired while the bot was offline)."""
        await self.bot.wait_until_ready()

        giveaway = await self.bot.database.end_giveaway(giveaway_id)
        if giveaway is not None:
            await self._finish_giveaway(giveaway)

    async def end_now(self, _guild: discord.Guild, giveaway: GiveawayModel) -> str:
        ended = await self.bot.database.end_giveaway(giveaway["_id"])
        if ended is None:
            return "That giveaway has already ended."

        await self.bot.event_scheduler.delete(
            event_name="giveaway",
            metadata_filter={"giveaway_id": str(giveaway["_id"])},
        )
        await self._finish_giveaway(ended)

        return "Giveaway ended. The winners have been drawn."

    async def cancel_now(self, _guild: discord.Guild, giveaway: GiveawayModel) -> str:
        cancelled = await self.bot.database.end_giveaway(giveaway["_id"], cancelled=True)
        if cancelled is None:
            return "That giveaway has already ended."

        await self.bot.event_scheduler.delete(
            event_name="giveaway",
            metadata_filter={"giveaway_id": str(giveaway["_id"])},
        )
        await self._update_message(cancelled)

        return "Giveaway cancelled. No winners were drawn."

    async def reroll_now(self, guild: discord.Guild, giveaway_id: ObjectId, count: int) -> str:
        giveaway = await self.bot.database.get_giveaway(giveaway_id)
        if giveaway is None:
            return NOT_FOUND
        if not giveaway["ended"] or giveaway.get("cancelled"):
            return "Only finished giveaways can be rerolled."

        channel = guild.get_channel_or_thread(giveaway["channel_id"])
        if not isinstance(channel, discord.abc.Messageable):
            return "I cannot find the giveaway's channel anymore."

        previous = giveaway.get("winner_ids") or []
        new = await self._draw(guild, giveaway, count, exclude=set(previous))
        if not new:
            return "There is nobody left to pick."

        giveaway["winner_ids"] = [*previous, *new]
        await self.bot.database.set_giveaway_winners(giveaway["_id"], giveaway["winner_ids"])
        await self._update_message(giveaway)
        await self._announce(
            channel,
            await self._fetch_message(channel, giveaway["message_id"]),
            giveaway,
            new,
            reroll=True,
        )
        return f"Rerolled: {mention_list(new)}"

    async def _find(
        self,
        ctx: commands.Context[Bot],
        text: str,
        *,
        include_entrants: bool = True,
    ) -> GiveawayModel | None:
        """Resolve a giveaway code, a message ID or a message link (scoped to this server)."""
        assert ctx.guild is not None
        database = self.bot.database
        giveaway = None
        regex_match = OBJECT_ID_RE.search(text)
        object_id = parse_object_id(regex_match.group().lower()) if regex_match else None
        if object_id:
            giveaway = await database.get_giveaway(object_id, include_entrants=include_entrants)
        if giveaway is None:
            numbers = SNOWFLAKE_RE.findall(text)
            if numbers:
                giveaway = await database.get_giveaway_by_message(guild_id=ctx.guild.id, message_id=int(numbers[-1]))
        return giveaway if giveaway is not None and giveaway["guild_id"] == ctx.guild.id else None

    @commands.Cog.listener("on_raw_reaction_add")
    @commands.Cog.listener("on_raw_reaction_remove")
    async def on_giveaway_reaction(self, payload: discord.RawReactionActionEvent) -> None:
        """Reaction giveaways: keep the entrant list in sync (it is recounted again when the giveaway ends)."""
        if payload.guild_id is None or str(payload.emoji) != GIVEAWAY_EMOJI:
            return
        if (self.bot.user is not None and payload.user_id == self.bot.user.id) or (payload.member is not None and payload.member.bot):
            return

        database = self.bot.database
        giveaway = await database.get_giveaway_by_message(guild_id=payload.guild_id, message_id=payload.message_id)
        if giveaway is None or giveaway.get("entry_mode", "reaction") != "reaction" or giveaway["ended"]:
            return

        if payload.event_type == "REACTION_ADD":
            await database.add_giveaway_entrant(giveaway_id=giveaway["_id"], user_id=payload.user_id)
        else:
            await database.remove_giveaway_entrant(giveaway_id=giveaway["_id"], user_id=payload.user_id)

    @commands.Cog.listener()
    async def on_giveaway_timer_complete(self, metadata: dict[str, object]) -> None:
        object_id = parse_object_id(str(metadata["giveaway_id"]))
        if object_id is not None:
            await self._recover_giveaway(object_id)

    @commands.group(name="giveaway", invoke_without_command=True, aliases=["gaw", "gw", "g"])
    @commands.guild_only()
    async def giveaway(self, ctx: commands.Context[Bot]) -> None:
        """Run giveaways in this server"""
        await ctx.send_help(ctx.command)

    @giveaway.command(name="create", aliases=["new", "builder", "setup"])
    @commands.has_guild_permissions(manage_guild=True)
    async def create_giveaway(self, ctx: commands.Context[Bot]) -> None:
        """Create a giveaway interactively.

        What happens:
          1. Bot post a builder with a live preview, visible only to you in practice (others cannot press it).
          2. Press "Edit details" and fill in the prize, the duration (30m, 2h, 1d, 1h30m) and the winners.
          3. Optionally pick another channel. Default: the giveaway channel, else this one.
          4. Press "Launch". Nothing is posted publicly until then.

        The builder closes itself after 10 minutes of inactivity.
        Prefer typing? Use "gw start".
        """
        assert ctx.guild is not None
        role_id = await self.bot.database.get_giveaway_role_id(ctx.guild.id)
        view = GiveawayBuilder(self, ctx, channel=await self._default_channel(ctx), role_id=role_id)
        view.message = await ctx.reply(embeds=view.embeds(), view=view, allowed_mentions=NO_MENTIONS)

    @giveaway.command(name="start", aliases=["quick", "s"])
    @commands.has_guild_permissions(manage_guild=True)
    async def start_giveaway(
        self,
        ctx: commands.Context[Bot],
        *,
        options: str = commands.parameter(default="", description="See the examples"),
    ) -> None:
        """Start a giveaway in one line.

        Short form:  gw start <duration> <winners> <prize>
        Flag form:   gw start --prize <text> --duration <time> [--winners <n>] [--channel #channel]

        Flags (order does not matter, values may contain spaces):
          --prize,    -p   what you are giving away             (required)
          --duration, -d   30m, 2h, 1d, 1w, 1h30m, 2 hours ...  (required)
          --winners,  -w   1 to 20                              (default 1)
          --channel,  -c   where to post it                     (default: giveaway channel, else here)

        Duration must be between 10 seconds and 90 days. Want guidance instead? Use "gw create".
        """
        assert ctx.guild is not None
        try:
            spec = await self._parse_quick_start(ctx, options)
        except (ValueError, commands.UserInputError) as exc:
            await ctx.reply(
                f"\N{WARNING SIGN} {exc}\n\n{self._quick_usage(ctx)}",
                allowed_mentions=NO_MENTIONS,
            )
            return

        channel = spec.channel or await self._default_channel(ctx)
        if channel is None:
            await ctx.reply("Run this in a text channel, or add `--channel #channel`.")
            return

        try:
            message = await self.launch_giveaway(
                guild=ctx.guild,
                channel=channel,
                host=ctx.author,
                prize=spec.prize,
                winners=spec.winners,
                ends_at=spec.ends_at,
            )
        except GiveawayError as exc:
            await ctx.reply(f"\N{WARNING SIGN} {exc}", allowed_mentions=NO_MENTIONS)
            return

        where = "" if channel.id == ctx.channel.id else f" in {channel.mention}"
        ends = discord.utils.format_dt(spec.ends_at, "R")
        await ctx.reply(
            f"Giveaway started{where}, it ends {ends}. {message.jump_url}",
            delete_after=20,
        )

    async def _parse_quick_start(self, ctx: commands.Context[Bot], text: str) -> QuickSpec:
        text = text.strip()
        if not text:
            msg = "Tell me what to give away."
            raise ValueError(msg)

        try:
            flags = await QuickStartFlags.convert(ctx, text)

            return QuickSpec(
                clean_prize(flags.prize),
                flags.duration.dt,
                parse_winners(str(flags.winners)),
                flags.channel,
            )
        except commands.FlagError as e:
            parts = text.split(maxsplit=2)
            required_number_of_args = 3
            if len(parts) < required_number_of_args:
                msg = "I need a duration, a number of winners and a prize."
                raise ValueError(msg) from e
            duration, winners, prize = parts
            humantime = await FutureTime.convert(ctx, duration)
            return QuickSpec(clean_prize(prize), humantime.dt, parse_winners(winners), None)

    @staticmethod
    def _quick_usage(ctx: commands.Context[Bot]) -> str:
        prefix = ctx.clean_prefix
        return (
            f"**Short:** `{prefix}gw start 1h 2 Discord Nitro`\n"
            f"**Flags:** `{prefix}gw start --prize Discord Nitro --duration 1h --winners 2 --channel #giveaways`\n"
            f"Not sure? `{prefix}gw create` walks you through it."
        )

    @giveaway.command(name="from_message", aliases=["message", "from-message"])
    @commands.has_guild_permissions(manage_guild=True)
    async def giveaway_from_message(
        self,
        ctx: commands.Context[Bot],
        message: discord.Message = commands.parameter(description="The message (link or ID) to turn into a giveaway"),  # noqa: B008
        duration: Annotated[HumanTime, FutureTime] = commands.parameter(description="How long it runs, no spaces, e.g. 1h, 2d, 1h30m"),  # noqa: B008
        winners: commands.Range[int, 1, 20] = commands.parameter(description="How many winners to draw (1-20)"),  # noqa: B008
    ) -> None:
        """Turn one of YOUR messages into a reaction giveaway.

        I add the party popper reaction to your message and members enter by reacting. Entries are
        recounted from the live reactions when the time is up. The message text becomes the prize.
        Use this when you want your own formatting; otherwise "gw create" / "gw start" give a nicer
        giveaway with a Join button, a live counter and leave support.
        """
        if ctx.guild is None or message.guild != ctx.guild or message.author.id != ctx.author.id:
            await ctx.reply("The message must be your own message in this server.")
            return

        if await self.bot.database.get_giveaway_by_message(guild_id=ctx.guild.id, message_id=message.id):
            await ctx.reply("That message is already a giveaway.")
            return
        if await self.bot.database.count_running_giveaways(ctx.guild.id) >= MAX_RUNNING_PER_GUILD:
            await ctx.reply(f"This server already has {MAX_RUNNING_PER_GUILD} running giveaways. End or cancel one first.")
            return

        try:
            await message.add_reaction(GIVEAWAY_EMOJI)
        except discord.HTTPException:
            await ctx.reply("I could not add the reaction to that message. I need **Add Reactions** and **Read Message History** there.")
            return

        ends_at = duration.dt
        result = await self.bot.database.create_giveaway(
            guild_id=ctx.guild.id,
            channel_id=message.channel.id,
            message_id=message.id,
            host_id=ctx.author.id,
            prize=shorten(message.content or "Giveaway", PRIZE_MAX),
            winners=winners,
            ends_at=ends_at,
            entry_mode="reaction",
        )
        await self.bot.event_scheduler.create_timer(
            event_name="giveaway",
            expires_at=ends_at,
            metadata={"giveaway_id": str(result.inserted_id)},
        )
        await ctx.reply(
            f"Your message is now a giveaway and ends {discord.utils.format_dt(ends_at, 'R')}.",
            delete_after=15,
        )

    @giveaway.command(name="end")
    @commands.has_guild_permissions(manage_guild=True)
    async def end_giveaway(
        self,
        ctx: commands.Context[Bot],
        giveaway_id: str = commands.parameter(description="Giveaway code, message ID or message link"),
    ) -> None:
        """End a giveaway right now and draw the winners.

        The giveaway message is updated, the Join button is disabled and the winners are announced.
        """
        giveaway = await self._find(ctx, giveaway_id, include_entrants=False)
        if giveaway is None or giveaway["ended"]:
            await ctx.reply(NOT_FOUND if giveaway is None else "That giveaway has already ended.")
            return
        assert ctx.guild is not None
        await ctx.reply(await self.end_now(ctx.guild, giveaway), delete_after=10)

    @giveaway.command(name="cancel")
    @commands.has_guild_permissions(manage_guild=True)
    async def cancel_giveaway(
        self,
        ctx: commands.Context[Bot],
        giveaway_id: str = commands.parameter(description="Giveaway code, message ID or message link"),
    ) -> None:
        """Cancel a giveaway without drawing winners.

        The message is marked as cancelled and the Join button is disabled. This cannot be undone.
        """
        giveaway = await self._find(ctx, giveaway_id, include_entrants=False)
        if giveaway is None or giveaway["ended"]:
            await ctx.reply(NOT_FOUND if giveaway is None else "That giveaway has already ended.")
            return
        assert ctx.guild is not None
        await ctx.reply(await self.cancel_now(ctx.guild, giveaway), delete_after=10)

    @giveaway.command(name="reroll")
    @commands.has_guild_permissions(manage_guild=True)
    async def reroll_giveaway(
        self,
        ctx: commands.Context[Bot],
        giveaway_id: str = commands.parameter(description="Giveaway code, message ID or message link"),
        count: commands.Range[int, 1, 20] = commands.parameter(default=1, description="How many new winners to pick"),  # noqa: B008
    ) -> None:
        """Pick new winners from the remaining entrants.

        Earlier winners are never picked again, and people who left the server or lost the required
        role are skipped. Only finished (not cancelled) giveaways can be rerolled.
        """
        giveaway = await self._find(ctx, giveaway_id, include_entrants=False)
        if giveaway is None:
            await ctx.reply(NOT_FOUND)
            return
        assert ctx.guild is not None
        text = await self.reroll_now(ctx.guild, giveaway["_id"], count)
        await ctx.reply(text, allowed_mentions=NO_MENTIONS, delete_after=15)

    @giveaway.command(name="list")
    async def list_giveaways(self, ctx: commands.Context[Bot]) -> None:
        """List the running giveaways of this server.

        Shows the prize (linked to the message), winners, entries, when it ends and the code.
        Soonest first, up to 10 at a time.
        """
        assert ctx.guild is not None
        giveaways = await self.bot.database.get_running_giveaway_summaries(ctx.guild.id)
        if not giveaways:
            await ctx.reply("There are no running giveaways.")
            return

        lines = [
            f"[{discord.utils.escape_markdown(shorten(item['prize'], 40))}]({message_url(item['guild_id'], item['channel_id'], item['message_id'])})\n"
            f"-# {item['winners']} winner(s){DOT}{item['entry_count']:,} entries{DOT}ends {discord.utils.format_dt(item['ends_at'], 'R')}{DOT}`{item['_id']}`"
            for item in giveaways[:LIST_LIMIT]
        ]
        embed = discord.Embed(
            title=f"{GIVEAWAY_EMOJI} Running giveaways",
            description="\n".join(lines),
            colour=discord.Colour.blurple(),
        )
        if len(giveaways) > LIST_LIMIT:
            embed.set_footer(text=f"Showing {LIST_LIMIT} of {len(giveaways)}")
        await ctx.reply(embed=embed, allowed_mentions=NO_MENTIONS)

    @giveaway.command(name="info", aliases=["check", "show"])
    async def giveaway_info(
        self,
        ctx: commands.Context[Bot],
        giveaway_id: str = commands.parameter(description="Giveaway code, message ID or message link"),
    ) -> None:
        """Show the details, status and code of a giveaway.

        Everyone gets a Participants button. Members with Manage Server also get End now / Cancel
        (while it is running) or Reroll (once it has ended), each with a confirmation step.
        """
        giveaway = await self._find(ctx, giveaway_id)
        if giveaway is None:
            await ctx.reply(NOT_FOUND)
            return

        can_manage = isinstance(ctx.author, discord.Member) and ctx.author.guild_permissions.manage_guild
        view = GiveawayPanel(self, giveaway, owner_id=ctx.author.id, can_manage=can_manage)
        view.message = await ctx.reply(
            embed=render_info_embed(giveaway, entries=len(giveaway["entrants"])),
            view=view,
            allowed_mentions=NO_MENTIONS,
        )

    @giveaway.command(name="participants", aliases=["entrants", "who"])
    async def giveaway_participants(
        self,
        ctx: commands.Context[Bot],
        giveaway_id: str = commands.parameter(description="Giveaway code, message ID or message link"),
    ) -> None:
        """Browse everyone who entered a giveaway, in join order.

        Members can also press the Participants button on the giveaway itself.
        """
        giveaway = await self._find(ctx, giveaway_id, include_entrants=False)
        if giveaway is None:
            await ctx.reply(NOT_FOUND)
            return
        view = ParticipantsView(self, giveaway["_id"], giveaway["prize"], owner_id=ctx.author.id)
        embed = await view.build()
        view.message = await ctx.reply(embed=embed, view=view, allowed_mentions=NO_MENTIONS)

    @giveaway.command(name="role")
    @commands.has_guild_permissions(manage_guild=True)
    async def set_role(
        self,
        ctx: commands.Context[Bot],
        *,
        role: discord.Role | None = commands.parameter(default=None, description="Required role, or 'none' to clear"),  # noqa: B008
    ) -> None:
        """Show or set the role members need to enter giveaways.

        The role is checked when someone joins and again when winners are drawn.
        """
        assert ctx.guild is not None
        database = self.bot.database

        if role is None:
            current = await database.get_giveaway_role_id(ctx.guild.id)
            await ctx.reply(
                f"Entering requires <@&{current}>." if current else "Anyone can enter.",
                allowed_mentions=NO_MENTIONS,
            )
            return

        role_id = None if isinstance(role, str) else role.id
        saved = await database.edit_giveaway_config(guild_id=ctx.guild.id, giveaway_role_id=role_id)
        if not saved:
            await ctx.reply("Could not save the setting.")
        elif role_id is None:
            await ctx.reply("Requirement removed. Anyone can enter.")
        else:
            await ctx.reply(
                f"Entering now requires <@&{role_id}>. It applies to every running giveaway.",
                allowed_mentions=NO_MENTIONS,
            )
            for giveaway in await database.get_giveaways(guild_id=ctx.guild.id, ended=False, include_entrants=False):
                self.request_refresh(giveaway["_id"])


async def setup(bot: Bot) -> None:
    await bot.add_cog(Giveaway(bot))
