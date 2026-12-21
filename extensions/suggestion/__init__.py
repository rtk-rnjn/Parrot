# extensions/suggestion/__init__.py

from __future__ import annotations

import contextlib
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final, cast

import discord
from discord.ext import commands

from core.utils import DisabledButtonView

if TYPE_CHECKING:
    from core import Bot

    class GuildContext(commands.Context[Bot]):
        guild: discord.Guild
        author: discord.Member

    SuggestionChannel = discord.TextChannel | discord.VoiceChannel | discord.StageChannel | discord.ForumChannel


UPVOTE: Final = "\N{UPWARDS BLACK ARROW}"
DOWNVOTE: Final = "\N{DOWNWARDS BLACK ARROW}"
VOTE_EMOJIS: Final = (UPVOTE, DOWNVOTE)
DISCUSS_EMOJI: Final = "\N{SPEECH BALLOON}"
DISCUSS_CUSTOM_ID: Final = "suggestion:discuss"
FOOTER_PREFIX: Final = "Author ID: "

MIN_COOLDOWN: Final = 30
MAX_REMARK: Final = 512
TITLE_LIMIT: Final = 90
SNOWFLAKE_LENGTHS: Final = range(17, 21)
THREAD_ALREADY_EXISTS: Final = 160004

SHORT_TTL: Final = 5
MEDIUM_TTL: Final = 10
LONG_TTL: Final = 15

COLOR_DEFAULT: Final = 0xADD8E6
COLOR_INVALID: Final = 0xFFFFE0
COLOR_ABUSE: Final = 0xFFA500
COLOR_INCOMPLETE: Final = 0xFFFFFF
COLOR_DECLINED: Final = 0xFF0000
COLOR_APPROVED: Final = 0x90EE90
COLOR_DUPLICATE: Final = 0xDDD6D5

CHAT_CHANNELS: Final = (
    discord.TextChannel,
    discord.VoiceChannel,
    discord.StageChannel,
)
SUPPORTED_CHANNELS: Final = (*CHAT_CHANNELS, discord.ForumChannel)
REQUIRED_PERMISSIONS: Final = (
    "view_channel",
    "send_messages",
    "embed_links",
    "add_reactions",
    "read_message_history",
)
MOD_PERMISSIONS: Final = {
    "manage_channels": True,
    "manage_threads": True,
    "manage_messages": True,
}
PENDING_TAGS: Final = frozenset({"pending", "open", "new", "suggestion"})


@dataclass(frozen=True, slots=True)
class FlagSpec:
    label: str
    emoji: str
    color: int
    aliases: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return (self.label.casefold(), *self.aliases)


FLAGS: Final = (
    FlagSpec(
        "Invalid",
        "\N{WARNING SIGN}\N{VARIATION SELECTOR-16}",
        COLOR_INVALID,
        ("notvalid", "notvalidated"),
    ),
    FlagSpec(
        "Abuse",
        "\N{DOUBLE EXCLAMATION MARK}\N{VARIATION SELECTOR-16}",
        COLOR_ABUSE,
        ("spam",),
    ),
    FlagSpec(
        "Incomplete",
        "\N{WHITE QUESTION MARK ORNAMENT}",
        COLOR_INCOMPLETE,
        ("needinfo", "moreinfo", "what"),
    ),
    FlagSpec(
        "Declined",
        "\N{CROSS MARK}",
        COLOR_DECLINED,
        ("decline", "deny", "reject"),
    ),
    FlagSpec(
        "Approved",
        "\N{WHITE HEAVY CHECK MARK}",
        COLOR_APPROVED,
        ("approve", "ok", "accept", "alright"),
    ),
    FlagSpec(
        "Duplicate",
        "\N{HEAVY EXCLAMATION MARK SYMBOL}",
        COLOR_DUPLICATE,
        ("copy", "same"),
    ),
)
FLAG_LOOKUP: Final = {name: spec for spec in FLAGS for name in spec.names}
STATUS_TAGS: Final = frozenset(spec.label.casefold() for spec in FLAGS) | PENDING_TAGS


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z]", "", value.casefold())


def _author_id(embed: discord.Embed) -> int | None:
    footer_id_match = re.search(r"(\d+)$", embed.footer.text or "")
    return int(footer_id_match[1]) if footer_id_match else None


def _title(text: str | None, fallback: str, limit: int = TITLE_LIMIT) -> str:
    flat = " ".join((text or "").split())
    if not flat:
        return fallback
    return flat if len(flat) <= limit else f"{flat[: limit - 1]}…"


def _pending_tags(forum: discord.ForumChannel) -> list[discord.ForumTag]:
    tag = discord.utils.find(lambda t: t.name.casefold() in PENDING_TAGS, forum.available_tags)
    if tag is None and forum.flags.require_tag:
        tag = discord.utils.find(lambda t: not t.moderated, forum.available_tags)
    return [tag] if tag else []


class SuggestionID(commands.Converter[int]):
    async def convert(self, _ctx: commands.Context, argument: str) -> int:
        if not (argument.isdecimal() and len(argument) in SNOWFLAKE_LENGTHS):
            msg = "Invalid suggestion ID."
            raise commands.BadArgument(msg)
        return int(argument)


class SuggestionFlag(commands.Converter[FlagSpec]):
    async def convert(self, _ctx: commands.Context, argument: str) -> FlagSpec:
        try:
            return FLAG_LOOKUP[_normalize(argument)]
        except KeyError:
            valid = ", ".join(spec.label for spec in FLAGS)
            msg = f"Unknown flag `{argument}`. Valid flags: {valid}."
            raise commands.BadArgument(msg) from None


if TYPE_CHECKING:
    FlagArg = FlagSpec
    IdArg = int
else:
    FlagArg = SuggestionFlag
    IdArg = SuggestionID


class DiscussView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @staticmethod
    def thread_link(thread: discord.Thread) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        view.add_item(
            discord.ui.Button(
                label="Open discussion",
                emoji=DISCUSS_EMOJI,
                url=thread.jump_url,
            )
        )
        return view

    @discord.ui.button(
        label="Discuss",
        emoji=DISCUSS_EMOJI,
        style=discord.ButtonStyle.secondary,
        custom_id=DISCUSS_CUSTOM_ID,
    )
    async def discuss(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        message = interaction.message
        if message is None or interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        thread = message.thread
        if thread is None:
            name = _title(
                message.embeds[0].description if message.embeds else None,
                "Suggestion discussion",
            )
            try:
                thread = await message.create_thread(name=name)
            except discord.Forbidden:
                await interaction.followup.send("I can't open threads in this channel.", ephemeral=True)
                return
            except discord.HTTPException as exc:
                if exc.code != THREAD_ALREADY_EXISTS:
                    raise
                fetched = await interaction.guild.fetch_channel(message.id)
                if not isinstance(fetched, discord.Thread):
                    raise
                thread = fetched

        with contextlib.suppress(discord.HTTPException):
            await message.edit(view=self.thread_link(thread))
        await interaction.followup.send(f"Discussion: {thread.mention}", ephemeral=True)


class Suggestion(commands.Cog, command_attrs={"hidden": True}):
    """Community suggestions kept entirely in Discord: embeds, reactions, threads and forum tags."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._view = DiscussView()
        self._cooldowns: dict[int, commands.CooldownMapping] = {}

    async def cog_load(self) -> None:
        self.bot.add_view(self._view)

    async def cog_unload(self) -> None:
        self._view.stop()

    async def cog_check(self, ctx: commands.Context[Bot]) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage
        return True

    async def _configured_channel(self, guild: discord.Guild) -> SuggestionChannel | None:
        channel_id = await self.bot.database.get_suggestion_channel_id(guild_id=guild.id)
        if channel_id is None:
            return None
        channel = guild.get_channel(channel_id)
        return channel if isinstance(channel, SUPPORTED_CHANNELS) else None

    async def _channel_for(self, ctx: GuildContext) -> SuggestionChannel | None:
        channel = await self._configured_channel(ctx.guild)
        if channel is None:
            await ctx.reply("The suggestion channel is not set, was deleted, or has an unsupported type.")
            return None

        permissions = channel.permissions_for(ctx.guild.me)
        missing = [name for name in REQUIRED_PERMISSIONS if not getattr(permissions, name)]
        if missing:
            names = ", ".join(f"`{name.replace('_', ' ')}`" for name in missing)
            await ctx.reply(f"I'm missing permissions in {channel.mention}: {names}")
            return None
        return channel

    @staticmethod
    def _cooldown_for(channel: SuggestionChannel) -> int:
        return max(MIN_COOLDOWN, getattr(channel, "slowmode_delay", 0) or 0)

    def _bucket_for(self, message: discord.Message, channel: SuggestionChannel) -> commands.Cooldown | None:
        rate = self._cooldown_for(channel)
        mapping = self._cooldowns.get(rate)
        if mapping is None:
            mapping = self._cooldowns[rate] = commands.CooldownMapping.from_cooldown(1, rate, commands.BucketType.member)
        return mapping.get_bucket(message)

    @staticmethod
    def _usage(ctx: commands.Context[Bot], command: commands.Command, args: str = "") -> str:
        return f"`{ctx.clean_prefix}{command.qualified_name} {args}`".replace(" `", "`")

    @staticmethod
    def _is_suggestion(message: discord.Message, me_id: int) -> bool:
        return message.author.id == me_id and bool(message.embeds) and _author_id(message.embeds[0]) is not None

    async def _dm(
        self,
        user: discord.User | discord.Member,
        guild: discord.Guild,
        content: str,
    ) -> bool:
        try:
            await user.send(
                content,
                view=DisabledButtonView(author=user, display_text=guild.name),
            )
        except discord.HTTPException:
            return False
        return True

    async def _post(
        self,
        channel: SuggestionChannel,
        *,
        embed: discord.Embed,
        file: discord.File,
        title: str,
    ) -> discord.Message:
        if isinstance(channel, discord.ForumChannel):
            created = await channel.create_thread(
                name=title,
                embed=embed,
                file=file,
                applied_tags=_pending_tags(channel) or discord.utils.MISSING,
            )
            return created.message

        can_discuss = isinstance(channel, discord.TextChannel) and channel.permissions_for(channel.guild.me).create_public_threads
        return await channel.send(
            embed=embed,
            file=file,
            view=DiscussView() if can_discuss else discord.utils.MISSING,
        )

    async def _submit(self, ctx: GuildContext, content: str) -> None:
        channel = await self._channel_for(ctx)
        if channel is None:
            return

        bucket = self._bucket_for(ctx.message, channel)
        if bucket is None:
            await ctx.reply(
                "I can't determine the cooldown for this channel.",
                delete_after=SHORT_TTL,
            )
            return

        retry_after = bucket.get_retry_after()
        if retry_after and not ctx.author.guild_permissions.manage_messages:
            await ctx.reply(
                f"You're on cooldown. Try again in {math.ceil(retry_after)}s.",
                delete_after=SHORT_TTL,
            )
            return

        attachment = None
        if channel.permissions_for(ctx.guild.me).attach_files:
            attachment = next(
                (a for a in ctx.message.attachments if (a.content_type or "").startswith("image/")),
                None,
            )
        file = await attachment.to_file() if attachment else discord.utils.MISSING

        if not content and file is discord.utils.MISSING:
            await ctx.reply(
                "Add some text or an image to your suggestion.",
                delete_after=SHORT_TTL,
            )
            return

        embed = (
            discord.Embed(
                description=content or None,
                timestamp=ctx.message.created_at,
                color=COLOR_DEFAULT,
            )
            .set_author(name=str(ctx.author), icon_url=ctx.author.display_avatar.url)
            .set_footer(
                text=f"{FOOTER_PREFIX}{ctx.author.id}",
                icon_url=getattr(ctx.guild.icon, "url", ctx.author.display_avatar.url),
            )
        )
        if file is not discord.utils.MISSING:
            embed.set_image(url=f"attachment://{file.filename}")

        title = _title(content, f"Suggestion by {ctx.author.display_name}")
        message = await self._post(channel, embed=embed, file=file, title=title)

        for emoji in VOTE_EMOJIS:
            await message.add_reaction(emoji)

        bucket.update_rate_limit()

        with contextlib.suppress(discord.HTTPException):
            await ctx.message.delete()

        notified = await self._dm(
            ctx.author,
            ctx.guild,
            f"{ctx.author.mention} your suggestion has been posted.\n> {message.jump_url}",
        )
        if not notified:
            await ctx.reply(
                f"{ctx.author.mention} your suggestion has been posted: {message.jump_url}",
                delete_after=LONG_TTL,
            )

    async def _fetch_suggestion(
        self,
        ctx: GuildContext,
        channel: SuggestionChannel,
        message_id: int,
    ) -> discord.Message | None:
        try:
            if isinstance(channel, discord.ForumChannel):
                thread = channel.get_thread(message_id) or await ctx.guild.fetch_channel(message_id)
                if not isinstance(thread, discord.Thread) or thread.parent_id != channel.id:
                    return None
                message = await thread.fetch_message(thread.id)
            else:
                message = await channel.fetch_message(message_id)
        except discord.HTTPException:
            return None
        return message if self._is_suggestion(message, ctx.me.id) else None

    async def _target_for(self, ctx: GuildContext, suggestion_id: int | None) -> discord.Message | None:
        channel = await self._channel_for(ctx)
        if channel is None:
            return None

        candidates: list[int] = []
        if suggestion_id is not None:
            candidates.append(suggestion_id)
        else:
            reference = ctx.message.reference
            if reference and reference.message_id:
                candidates.append(reference.message_id)
            if isinstance(ctx.channel, discord.Thread) and ctx.channel.parent_id == channel.id:
                candidates.append(ctx.channel.id)

        for candidate in candidates:
            message = await self._fetch_suggestion(ctx, channel, candidate)
            if message is not None:
                return message

        await ctx.reply(
            "Couldn't find that suggestion. Reply to it, run this inside its thread, or pass its ID.",
            delete_after=MEDIUM_TTL,
        )
        return None

    @staticmethod
    async def _edit(message: discord.Message, **kwargs) -> None:
        if isinstance(message.channel, discord.Thread) and message.channel.archived:
            await message.channel.edit(archived=False)
        await message.edit(**kwargs)

    @staticmethod
    async def _sync_forum_tags(message: discord.Message, flag: FlagSpec | None) -> None:
        thread = message.channel
        if not isinstance(thread, discord.Thread) or not isinstance(thread.parent, discord.ForumChannel):
            return

        forum = thread.parent
        if flag is None:
            wanted = _pending_tags(forum)
        else:
            tag = discord.utils.find(
                lambda t: t.name.casefold() == flag.label.casefold(),
                forum.available_tags,
            )
            wanted = [tag] if tag else []

        kept = [t for t in thread.applied_tags if t.name.casefold() not in STATUS_TAGS]
        tags = [*kept, *wanted]
        if tags != thread.applied_tags:
            with contextlib.suppress(discord.HTTPException):
                await thread.edit(applied_tags=tags)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.channel, CHAT_CHANNELS):
            return

        channel_id = await self.bot.database.get_suggestion_channel_id(guild_id=message.guild.id)
        if message.channel.id != channel_id:
            return

        ctx = cast("GuildContext", await self.bot.get_context(message))
        if ctx.valid:
            return

        content = await commands.clean_content().convert(ctx, message.content)
        if not content and not message.attachments:
            return
        await self._submit(ctx, content)

    @commands.command(name="suggest")
    async def suggest(self, ctx: GuildContext, *, text: Annotated[str, commands.clean_content]) -> None:
        """Post a suggestion for the community to vote on."""
        await self._submit(ctx, text)

    @commands.group(name="suggestion", invoke_without_command=True)
    async def suggestion(self, ctx: GuildContext) -> None:
        """Everything about the suggestion system."""
        await ctx.invoke(self.suggestion_guide)

    @suggestion.command(name="guide")
    async def suggestion_guide(self, ctx: GuildContext) -> None:
        """How the suggestion system works."""
        channel = await self._configured_channel(ctx.guild)
        if channel is None:
            await ctx.reply("Suggestions are not set up in this server.")
            return

        submit_cmd = self._usage(ctx, self.suggest, "<idea>")
        if isinstance(channel, discord.ForumChannel):
            submit = f"Run {submit_cmd} anywhere and I'll open a post in {channel.mention} for you."
            discuss = "Reply inside the post to discuss it."
        else:
            submit = f"Type your idea in {channel.mention} or run {submit_cmd} anywhere."
            discuss = (
                "Press **Discuss** under a suggestion to open its thread (one per suggestion)."
                if isinstance(channel, discord.TextChannel)
                else "Threads aren't available in this channel type, so discuss in the channel chat."
            )

        embed = discord.Embed(title="How suggestions work", color=COLOR_DEFAULT)
        embed.add_field(
            name="Submit",
            value=f"{submit}\nAttach one image to include it. One suggestion every {self._cooldown_for(channel)}s.",
            inline=False,
        )
        embed.add_field(
            name="Vote & discuss",
            value=f"React with {UPVOTE} or {DOWNVOTE} to vote. {discuss}\nYou'll get a DM when staff update your suggestion.",
            inline=False,
        )

        if ctx.author.guild_permissions.is_superset(discord.Permissions(**MOD_PERMISSIONS)):
            flags = " · ".join(f"{spec.emoji} **{spec.label}**" + (f" ({', '.join(spec.aliases)})" if spec.aliases else "") for spec in FLAGS)
            embed.add_field(
                name="Moderation",
                value=(
                    f"{self._usage(ctx, self.suggestion_flag, '<flag> [id] [remark]')}\n"
                    f"{self._usage(ctx, self.suggestion_clear, '[id]')} resets status, remark and extra reactions.\n"
                    "Reply to a suggestion, or run either command inside its thread, to skip the ID.\n"
                    f"{flags}\n"
                    "On forums, a tag named like the flag (e.g. Approved) is applied automatically."
                ),
                inline=False,
            )

        await ctx.reply(embed=embed)

    @suggestion.command(name="flag", hidden=True)
    @commands.has_guild_permissions(**MOD_PERMISSIONS)
    async def suggestion_flag(
        self,
        ctx: GuildContext,
        flag: FlagArg,
        suggestion_id: IdArg | None = None,
        *,
        remark: str = "",
    ) -> None:
        """Flag a suggestion with a status and an optional remark."""
        message = await self._target_for(ctx, suggestion_id)
        if message is None:
            return

        remark = remark.strip()[:MAX_REMARK]
        embed = message.embeds[0].copy()
        embed.color = flag.color
        embed.clear_fields()
        if remark:
            embed.add_field(name="Remark", value=remark, inline=False)

        await self._edit(message, content=f"{flag.emoji} {flag.label}", embed=embed)
        await self._sync_forum_tags(message, flag)

        author_id = _author_id(embed)
        if author_id is not None:
            member = await self.bot.get_or_fetch_member(ctx.guild, author_id)
            if member is not None:
                await self._dm(
                    member,
                    ctx.guild,
                    f"{member.mention} your suggestion was updated: **{flag.label}** {flag.emoji}\n"
                    f"By: {ctx.author} (`{ctx.author.id}`)\n"
                    f"Remark: {remark or 'No remark was given'}\n"
                    f"> {message.jump_url}",
                )

        await ctx.reply("Done.", delete_after=SHORT_TTL)

    @suggestion.command(name="clear", hidden=True)
    @commands.has_guild_permissions(**MOD_PERMISSIONS)
    async def suggestion_clear(self, ctx: GuildContext, suggestion_id: IdArg | None = None) -> None:
        """Reset a suggestion's status, remark and extra reactions."""
        message = await self._target_for(ctx, suggestion_id)
        if message is None:
            return

        embed = message.embeds[0].copy()
        embed.clear_fields()
        embed.color = COLOR_DEFAULT

        await self._edit(message, content=None, embed=embed)
        await self._sync_forum_tags(message, None)

        for reaction in message.reactions:
            if str(reaction.emoji) not in VOTE_EMOJIS:
                await message.clear_reaction(reaction.emoji)

        await ctx.reply("Done.", delete_after=SHORT_TTL)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Suggestion(bot))
