from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

import discord
from discord.ext import commands

from core.utils.views import NoticeLayout

from .constants import (
    ABILITY_TEXT,
    BOT_DISCUSSION_FOCI,
    BOT_EMOJI,
    BOT_NAMES,
    MODERATOR_STORIES,
    PHASE_COLOURS,
    PHASE_EMOJI,
    ROLE_EMOJI,
    TEAM_COLOURS,
    TEAM_EMOJI,
    TUTORIAL_PAGES,
    TUTORIAL_PALETTE,
    WINNER_STYLES,
    ModeratorStory,
)
from .engine import ROLE_DEFINITIONS, Elimination, GameConfig, GameState, MafiaEngine, Phase, PlayerState, Role, Team

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)
# ruff: noqa: SLF001
ViewT = TypeVar("ViewT", discord.ui.View, discord.ui.LayoutView)


def duration_text(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds_left = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds_left:02}"
    return f"{minutes:02}:{seconds_left:02}"


def phase_context(phase: Phase) -> str:
    return {
        Phase.LOBBY: "Join the lobby; the host can start once the minimum player count is reached.",
        Phase.ROLE_ASSIGNMENT: "Your role has been assigned privately.",
        Phase.NIGHT: "It is nighttime. Only players with an available night ability can submit a private action before the timer expires.",
        Phase.DAY: "Discuss what happened during the night. Share suspicions, defend yourself, and identify suspicious players.",
        Phase.VOTING: "Vote for the player you suspect. You can change your anonymous vote before voting closes.",
        Phase.EXECUTION: "The vote is being resolved. Please wait for the bot to announce the outcome.",
        Phase.GAME_OVER: "The game has ended.",
    }[phase]


def content_layout(
    title: str,
    body: str,
    colour: int,
    *,
    footer: str | None = None,
    thumbnail_url: str | None = None,
    rows: tuple[discord.ui.ActionRow, ...] = (),
    timeout: float | None = None,
) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=timeout)
    container = discord.ui.Container(accent_colour=discord.Colour(colour))
    text = discord.ui.TextDisplay(f"## {title}\n{body}")
    if thumbnail_url:
        container.add_item(discord.ui.Section(text, accessory=discord.ui.Thumbnail(thumbnail_url, description=title)))
    else:
        container.add_item(text)
    for row in rows:
        container.add_item(row)
    if footer:
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(f"-# {footer}"))
    view.add_item(container)
    return view


def make_button(
    label: str,
    emoji: str,
    style: discord.ButtonStyle,
    callback: Callable[..., Any],
    *,
    disabled: bool = False,
) -> discord.ui.Button:
    button = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled)
    button.callback = callback
    return button


class Mafia(commands.Cog, command_attrs={"hidden": True}):
    """In-memory Mafia games and their Discord controls."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.games: dict[str, GameState] = {}
        self.games_by_channel: dict[int, str] = {}
        self.views_by_game: dict[str, set[discord.ui.View | discord.ui.LayoutView]] = {}
        self.tutorial_progress: dict[tuple[str, int], set[int]] = {}
        self.completed_tutorials: set[tuple[str, int]] = set()

    async def cog_unload(self) -> None:
        tasks = []
        for game in self.games.values():
            for task in (game.phase_task, game.status_task, game.bot_task):
                if task is not None and not task.done():
                    task.cancel()
                    tasks.append(task)
        for views in self.views_by_game.values():
            for view in views:
                view.stop()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.games.clear()
        self.games_by_channel.clear()
        self.views_by_game.clear()
        self.tutorial_progress.clear()
        self.completed_tutorials.clear()

    @commands.hybrid_group(name="mafia")
    async def mafia(self, ctx: commands.Context[Bot]) -> None:
        """Mafia is a social deduction game."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @mafia.command(name="create")
    async def create(self, ctx: commands.Context[Bot], max_players: commands.Range[int, 6, 15] = 12) -> None:
        """Create a Mafia lobby in this channel (host only)."""
        if ctx.guild is None:
            await self._reply(ctx, "Mafia games can only be created in a server channel.")
            return

        if ctx.channel.id in self.games_by_channel:
            await self._reply(ctx, "A Mafia game is already active in this channel.")
            return

        config = GameConfig(maximum_players=max_players)
        game = GameState(uuid.uuid4().hex, ctx.guild.id, ctx.channel.id, ctx.author.id, config)
        game.players[ctx.author.id] = PlayerState(ctx.author.id, ctx.author.display_name)
        self.games[game.game_id] = game
        self.games_by_channel[game.channel_id] = game.game_id
        try:
            message = await ctx.reply(view=self.status_view(game))
            game.status_message = message
        except discord.HTTPException:
            self._remove_game(game)
            raise
        self._schedule_phase(game)
        game.status_task = asyncio.create_task(self._status_loop(game), name=f"mafia-status:{game.game_id}")

    @mafia.command(name="solo")
    async def solo(self, ctx: commands.Context[Bot], players: commands.Range[int, 6, 15] = 6) -> None:
        """Start a solo Mafia game with bots filling the remaining seats."""
        if ctx.guild is None:
            await self._reply(ctx, "Solo Mafia can only be played in a server channel.")
            return
        if ctx.channel.id in self.games_by_channel:
            await self._reply(ctx, "A Mafia game is already active in this channel.")
            return

        config = GameConfig(maximum_players=players)
        game = GameState(uuid.uuid4().hex, ctx.guild.id, ctx.channel.id, ctx.author.id, config)
        game.players[ctx.author.id] = PlayerState(ctx.author.id, ctx.author.display_name)
        self._fill_with_bots(game, players)
        self.games[game.game_id] = game
        self.games_by_channel[game.channel_id] = game.game_id
        try:
            await self._start_game(game, ctx.author.id)
            game.status_message = await ctx.reply(view=self.status_view(game))
        except discord.HTTPException:
            self._remove_game(game)
            raise
        game.status_task = asyncio.create_task(self._status_loop(game), name=f"mafia-status:{game.game_id}")
        await self._announce(
            game,
            f"Role assignment has begun. Your role is private; use `mafia role` to reopen it.\n\n{self._opening_story(game)}",
        )
        await self._deliver_roles(game)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        for game in tuple(self.games.values()):
            if game.guild_id != member.guild.id or member.id not in game.players:
                continue
            async with game.lock:
                if game.phase == Phase.LOBBY:
                    game.players.pop(member.id, None)
                    if member.id == game.host_id:
                        self._finish_locked(game, "Host left the server", set())
                elif game.phase != Phase.GAME_OVER:
                    MafiaEngine.remove_player(game, member.id)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self._finish_locked(game, winner, winner_ids)
            if game.phase == Phase.GAME_OVER:
                await self._present_finished(game)
            else:
                await self._announce(game, f"{member.display_name} left the server and was removed from the game.")
                await self._update_game_message(game)

    @mafia.command(name="status")
    async def status(self, ctx: commands.Context[Bot]) -> None:
        """View the current game phase and timer."""
        game = self._game_for_user(ctx) or self._game_in_channel(ctx)
        if game is None:
            await self._reply(ctx, "There is no active Mafia game here.")
            return
        await ctx.reply(view=self.status_view(game), ephemeral=True)

    @mafia.command(name="role")
    async def role(self, ctx: commands.Context[Bot]) -> None:
        """Privately view your role, ability, and pending results."""
        game = self._game_for_user(ctx)
        player = game.players.get(ctx.author.id) if game else None
        if game is None or player is None or player.role is None:
            await self._reply(ctx, "You do not have an assigned role in an active Mafia game.")
            return
        avatar_url = ctx.author.display_avatar.url
        view = self._track_view(game.game_id, self.role_view(game, player, avatar_url=avatar_url))
        if ctx.interaction is not None:
            await ctx.reply(view=view, ephemeral=True)
            return
        try:
            await ctx.author.send(view=view)
        except discord.Forbidden:
            await ctx.reply(
                view=NoticeLayout.warning(
                    "I couldn't DM your role panel. Use the private **My Role** button on the game panel.",
                    title="Role Panel",
                )
            )
        else:
            await ctx.reply(view=NoticeLayout.success("Your role panel was sent privately.", title="Role Panel"))

    @mafia.command(name="guide")
    async def guide(self, ctx: commands.Context[Bot]) -> None:
        """Read the Mafia introduction and basic rules."""
        view = content_layout(
            "\N{PERFORMING ARTS} Mafia Guide",
            (
                "Mafia is a team-based social deduction game. The Town tries to identify and vote out the Mafia; "
                "the Mafia secretly removes players at night. Neutral roles pursue their own goals.\n\n"
                "**Night:** eligible roles submit private actions.\n**Day:** players discuss public results.\n"
                "**Voting:** living players vote anonymously; ties cause no execution.\n\n"
                "Town wins when Mafia and Serial Killer threats are gone. Mafia wins at parity. The Jester wins if publicly executed."
            ),
            PHASE_COLOURS[Phase.DAY.value],
            footer="Play solo with `mafia solo`, or use `mafia tutorial` for a guided walkthrough.",
        )
        await ctx.reply(view=view)

    @mafia.command(name="tutorial")
    async def tutorial(self, ctx: commands.Context[Bot]) -> None:
        """Open the interactive 12-page Mafia tutorial."""
        game = self._game_for_user(ctx)
        game_key = game.game_id if game else f"guild:{ctx.guild.id}" if ctx.guild else "dm"
        key = (game_key, ctx.author.id)
        view = TutorialView(self, key, ctx.author.id)
        if game is not None:
            self._track_view(game.game_id, view)
        await ctx.reply(view=view)

    @mafia.command(name="rules")
    async def rules(self, ctx: commands.Context[Bot]) -> None:
        """View game rules and common example scenarios."""
        body = (
            "Only living players may submit actions or vote. Night actions are private and resolve together. "
            "Missing actions are skipped when the timer expires. Votes are anonymous by default and can be changed until voting closes."
        )
        body += (
            "\n\n**Protection**\nA Doctor-protected target survives an attack. A Bodyguard intercepts one and dies instead."
            "\n\n**Investigation**\nA Detective learns whether a target appears Mafia; the Godfather appears Town. A Consigliere learns the exact role."
            "\n\n**Ties and Jester**\nEqual top vote counts mean no execution. The Jester only wins when publicly executed."
            "\n\n**Victory**\nTown wins when no Mafia or Serial Killer remains. Mafia wins at parity. A Serial Killer wins as the last non-Survivor."
        )
        await ctx.reply(view=content_layout("\N{SCROLL} Mafia Rules", body, PHASE_COLOURS[Phase.VOTING.value]))

    @mafia.command(name="roles")
    async def roles(self, ctx: commands.Context[Bot]) -> None:
        """View the public role encyclopedia."""
        await ctx.reply(view=self.roles_view())

    def _join(self, game: GameState, user: discord.User | discord.Member) -> None:
        if game.phase != Phase.LOBBY:
            msg = "This game has already started."
            raise ValueError(msg)
        if user.id in game.players:
            msg = "You are already in this lobby."
            raise ValueError(msg)
        if len(game.players) >= game.config.maximum_players:
            msg = "This lobby is full."
            raise ValueError(msg)
        game.players[user.id] = PlayerState(user.id, user.display_name)

    @staticmethod
    def _add_bot(game: GameState) -> PlayerState:
        if len(game.players) >= game.config.maximum_players:
            msg = "This lobby is full."
            raise ValueError(msg)
        existing_names = {player.name for player in game.players.values()}
        name = next((candidate for candidate in BOT_NAMES if candidate not in existing_names), f"Bot {len(game.players)}")
        user_id = min((user_id for user_id in game.players if user_id < 0), default=0) - 1
        player = PlayerState(user_id, name, is_bot=True)
        game.players[user_id] = player
        return player

    @classmethod
    def _fill_with_bots(cls, game: GameState, target: int | None = None) -> None:
        target = min(target or game.config.minimum_players, game.config.maximum_players)
        while len(game.players) < target:
            cls._add_bot(game)

    async def _start_game(self, game: GameState, user_id: int) -> None:
        async with game.lock:
            if user_id != game.host_id:
                msg = "Only the host can start the game."
                raise ValueError(msg)
            if game.phase != Phase.LOBBY:
                msg = "This game has already started."
                raise ValueError(msg)
            self._fill_with_bots(game)
            self._select_story(game)
            MafiaEngine.assign_roles(game)
            self._change_phase_locked(game, Phase.ROLE_ASSIGNMENT)

    def _schedule_phase(self, game: GameState) -> None:
        task = game.phase_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        token = game.phase_token
        game.phase_task = asyncio.create_task(self._phase_timer(game, token), name=f"mafia-phase:{game.game_id}:{token}")

    @staticmethod
    def _select_story(game: GameState) -> None:
        game.story_index = (game.host_id + len(game.players)) % len(MODERATOR_STORIES)

    @staticmethod
    def _story(game: GameState) -> ModeratorStory:
        return MODERATOR_STORIES[game.story_index]

    def _opening_story(self, game: GameState) -> str:
        story = self._story(game)
        return f"**{story.title}**\n{story.opening}"

    def _change_phase_locked(self, game: GameState, phase: Phase) -> None:
        now = time.monotonic()
        if game.phase != Phase.GAME_OVER:
            game.phase_durations[game.phase] += max(0, now - game.phase_started_at)
        if phase == Phase.NIGHT:
            if game.phase == Phase.ROLE_ASSIGNMENT:
                game.overall_started_at = now
            game.night_number += 1
        elif phase == Phase.DAY:
            game.day_number += 1
            game.discussion_focus = None
            game.discussion_event = asyncio.Event()
        game.phase = phase
        game.phase_started_at = now
        game.phase_event = asyncio.Event()
        game.phase_counts[phase] += 1
        game.phase_token += 1
        self._schedule_phase(game)
        if phase in {Phase.NIGHT, Phase.DAY, Phase.VOTING}:
            self._schedule_bot_turn(game)

    async def _phase_timer(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
        try:
            phase = game.phase
            duration = game.config.duration_for(phase)
            try:
                await asyncio.wait_for(game.phase_event.wait(), timeout=duration)
                remaining_dwell = game.config.minimum_phase_seconds - (time.monotonic() - game.phase_started_at)
                if remaining_dwell > 0:
                    await asyncio.sleep(remaining_dwell)
            except TimeoutError:
                pass
            announcement: str | None = None
            eliminated_players: list[Elimination] = []
            async with game.lock:
                if token != game.phase_token or game.phase == Phase.GAME_OVER:
                    return
                if game.phase == Phase.LOBBY:
                    self._fill_with_bots(game)
                    self._select_story(game)
                    MafiaEngine.assign_roles(game)
                    self._change_phase_locked(game, Phase.ROLE_ASSIGNMENT)
                    announcement = "The lobby timer expired. Empty seats were filled with bots; role assignment has begun.\n" + self._opening_story(
                        game
                    )
                elif game.phase == Phase.ROLE_ASSIGNMENT:
                    self._change_phase_locked(game, Phase.NIGHT)
                    announcement = phase_context(Phase.NIGHT)
                elif game.phase == Phase.NIGHT:
                    eliminations, _ = MafiaEngine.resolve_night(game)
                    eliminated_players = eliminations
                    story = self._story(game)
                    announcement = f"**{story.dawn}**\n" + self._elimination_text(eliminations, "Night", reveal_roles=game.config.reveal_roles)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self._finish_locked(game, winner, winner_ids)
                    else:
                        self._change_phase_locked(game, Phase.DAY)
                        announcement += f"\n\n{story.discussion}\n{phase_context(Phase.DAY)}"
                elif game.phase == Phase.DAY:
                    self._change_phase_locked(game, Phase.VOTING)
                    announcement = f"{self._story(game).voting}\n{phase_context(Phase.VOTING)}"
                elif game.phase == Phase.VOTING:
                    game.pending_execution, announcement = MafiaEngine.resolve_vote(game)
                    self._change_phase_locked(game, Phase.EXECUTION)
                    announcement += "\n" + phase_context(Phase.EXECUTION)
                elif game.phase == Phase.EXECUTION:
                    elimination, result = MafiaEngine.execute_pending(game)
                    eliminated_players = [elimination] if elimination else []
                    announcement = self._elimination_text([elimination] if elimination else [], "Execution", reveal_roles=game.config.reveal_roles)
                    if result is None:
                        announcement = "No one was executed."
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self._finish_locked(game, winner, winner_ids)
                    else:
                        self._change_phase_locked(game, Phase.NIGHT)
                        announcement += f"\n\n{self._story(game).nightfall}\n{phase_context(Phase.NIGHT)}"
            for elimination in eliminated_players:
                await self._send_contextual_dm(
                    elimination.user_id,
                    "You have been eliminated. You can no longer vote or perform abilities; you may watch the remaining game.",
                )
            if game.phase == Phase.GAME_OVER:
                await self._present_finished(game)
            elif announcement:
                if game.phase == Phase.ROLE_ASSIGNMENT:
                    await self._deliver_roles(game)
                await self._announce(game, announcement)
                await self._update_game_message(game)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia phase task failed for game %s", game.game_id)
            async with game.lock:
                if game.phase != Phase.GAME_OVER:
                    self._finish_locked(game, "Ended due to an internal error", set())
            await self._present_finished(game)

    def _finish_locked(self, game: GameState, winner: str, winner_ids: set[int]) -> None:
        if game.phase == Phase.GAME_OVER:
            return
        now = time.monotonic()
        game.phase_durations[game.phase] += max(0, now - game.phase_started_at)
        if game.overall_started_at is not None:
            game.overall_ended_at = now
        game.winner = winner
        game.winner_ids = set(winner_ids)
        game.phase = Phase.GAME_OVER
        game.phase_started_at = now
        game.phase_token += 1
        for task in (game.phase_task, game.status_task, game.bot_task):
            if task is not None and not task.done() and task is not asyncio.current_task():
                task.cancel()

    async def _status_loop(self, game: GameState) -> None:
        try:
            while game.phase != Phase.GAME_OVER:
                await asyncio.sleep(game.config.status_update_seconds)
                if game.phase != Phase.GAME_OVER:
                    await self._update_game_message(game)
        except asyncio.CancelledError:
            raise
        except discord.HTTPException:
            _log.debug("Mafia status message is no longer editable for game %s", game.game_id)

    async def _update_game_message(self, game: GameState) -> None:
        message = game.status_message
        if isinstance(message, discord.Message):
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await message.edit(view=self.status_view(game))

    async def _cycle_log(self, interaction: discord.Interaction, game_id: str, offset: int) -> None:
        game = self.games.get(game_id)
        if game is None or not game.public_history:
            await self._reply(interaction, "There are no game logs to browse.")
            return
        game.log_offset = min(max(0, game.log_offset + offset), len(game.public_history) - 1)
        await interaction.response.defer()
        await self._update_game_message(game)

    async def _present_finished(self, game: GameState) -> None:
        channel = self.bot.get_channel(game.channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(game.channel_id)
        view = self.results_view(game)
        if isinstance(game.status_message, discord.Message):
            with contextlib.suppress(discord.HTTPException):
                await game.status_message.edit(view=view)
        elif isinstance(channel, discord.abc.Messageable):
            await channel.send(view=view)
        self._remove_game(game)

    def _remove_game(self, game: GameState) -> None:
        self.games.pop(game.game_id, None)
        self.games_by_channel.pop(game.channel_id, None)
        for view in self.views_by_game.pop(game.game_id, set()):
            view.stop()
        for key in [key for key in self.tutorial_progress if key[0] == game.game_id]:
            self.tutorial_progress.pop(key, None)
            self.completed_tutorials.discard(key)

    async def _deliver_roles(self, game: GameState) -> None:
        for player in game.players.values():
            if player.role is None or player.is_bot:
                continue
            try:
                user = self.bot.get_user(player.user_id) or await self.bot.fetch_user(player.user_id)
                view = self._track_view(game.game_id, self.role_view(game, player, avatar_url=user.display_avatar.url))
                await user.send(view=view)
            except discord.Forbidden, discord.HTTPException:
                _log.info("Could not DM Mafia role to player %s", player.user_id)

    async def _send_contextual_dm(self, user_id: int, text: str) -> None:
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(view=NoticeLayout.warning(text, title="\N{SKULL AND CROSSBONES} Mafia Update"))

    async def _announce(self, game: GameState, text: str) -> None:
        game.public_history.append(text)
        game.log_offset = 0
        channel = self.bot.get_channel(game.channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(game.channel_id)
        if isinstance(channel, discord.abc.Messageable):
            with contextlib.suppress(discord.HTTPException):
                title = f"{PHASE_EMOJI[game.phase.value]} Mafia · {game.phase.value}"
                await channel.send(
                    view=content_layout(title, text, PHASE_COLOURS[game.phase.value]),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    async def _reply(self, ctx: commands.Context[Bot] | discord.Interaction, /, text: str) -> None:
        view = NoticeLayout.info(text)
        if isinstance(ctx, discord.Interaction):
            if ctx.response.is_done():
                await ctx.followup.send(view=view, ephemeral=True)
            else:
                await ctx.response.send_message(view=view, ephemeral=True)
        else:
            await ctx.reply(view=view, ephemeral=True)

    def _track_view(self, game_id: str, view: ViewT) -> ViewT:
        if game_id in self.games:
            self.views_by_game.setdefault(game_id, set()).add(view)
        return view

    def _game_in_channel(self, interaction: discord.Interaction | commands.Context[Bot], /) -> GameState | None:
        if isinstance(interaction, discord.Interaction):
            if interaction.channel_id is None:
                return None
            game_id = self.games_by_channel.get(interaction.channel_id)
            return self.games.get(game_id) if game_id else None

        game_id = self.games_by_channel.get(interaction.channel.id)
        return self.games.get(game_id) if game_id else None

    def _game_for_user(self, interaction: discord.Interaction | commands.Context[Bot], /) -> GameState | None:
        in_channel = self._game_in_channel(interaction)

        if isinstance(interaction, discord.Interaction):
            author_id = interaction.user.id
            guild_id = interaction.guild_id
        else:
            author_id = interaction.author.id
            guild_id = interaction.guild.id if interaction.guild else None

        if in_channel is not None and author_id in in_channel.players:
            return in_channel

        if guild_id is None:
            matches = [game for game in self.games.values() if author_id in game.players]
            return matches[0] if len(matches) == 1 else None

        return next(
            (game for game in self.games.values() if game.guild_id == guild_id and author_id in game.players),
            None,
        )

    def status_view(self, game: GameState) -> discord.ui.LayoutView:
        return MafiaStatusView(self, game)

    def status_content(self, game: GameState) -> tuple[str, str, int]:
        alive_count = sum(player.alive for player in game.players.values())
        roster = "\n".join(
            f"{'\N{LARGE GREEN CIRCLE}' if player.alive else '\N{SKULL}'} {self._player_label(player)}" for player in game.players.values()
        )
        if game.phase == Phase.LOBBY:
            body = (
                f"**Roster · {len(game.players)}/{game.config.maximum_players}** (minimum {game.config.minimum_players})\n"
                f"{roster}\n\n**Host:** <@{game.host_id}>\n"
                f"**Lobby closes:** {duration_text(game.phase_remaining)}"
            )
            return f"{PHASE_EMOJI[game.phase.value]} Mafia Lobby", body, PHASE_COLOURS[game.phase.value]

        title = f"{PHASE_EMOJI[game.phase.value]} Mafia · {game.phase.value}"
        if game.phase == Phase.NIGHT:
            title += f" {game.night_number}"
        elif game.phase == Phase.DAY:
            title += f" {game.day_number}"
        details = [
            phase_context(game.phase),
            f"\n**Alive:** {alive_count}/{len(game.players)}",
            f"**Phase timer:** {duration_text(game.phase_remaining)}",
            f"**Game time:** {duration_text(game.active_duration)}",
            f"**Story:** {self._story(game).title}",
        ]
        if game.phase == Phase.NIGHT:
            eligible = set(MafiaEngine.eligible_night_actions(game)) | set(game.night_actions)
            submitted = sum(user_id in game.night_actions for user_id in eligible)
            details.append(f"**Night actions:** {submitted}/{len(eligible)}")
        elif game.phase == Phase.VOTING:
            details.append(f"**Votes submitted:** {len(game.votes)}/{alive_count}")
        elif game.phase == Phase.DAY:
            humans = sum(player.alive and not player.is_bot for player in game.players.values())
            required = humans // 2 + 1
            details.append(f"**Skip discussion:** {len(game.skip_discussion_votes)}/{required} human votes")
        if game.public_history:
            log_index = max(0, len(game.public_history) - 1 - game.log_offset)
            log = game.public_history[log_index]
            details.append(f"\n**Moderator log · {log_index + 1}/{len(game.public_history)}**\n> {log}")
        details.append(f"\n**Living players**\n{roster}")
        return title, "\n".join(details), PHASE_COLOURS[game.phase.value]

    def _player_label(self, player: PlayerState) -> str:
        return f"{BOT_EMOJI} **{player.name}**" if player.is_bot else f"<@{player.user_id}>"

    def role_view(self, game: GameState, player: PlayerState, *, avatar_url: str | None = None) -> discord.ui.LayoutView:
        if player.role is None:
            return content_layout("Role not assigned", "Your role is not available yet.", PHASE_COLOURS[Phase.ROLE_ASSIGNMENT.value])
        definition = ROLE_DEFINITIONS[player.role]
        ability = definition.how if definition.ability else "No night ability; take part in discussion and voting."
        lines = [
            f"**Team:** {TEAM_EMOJI[definition.team.value]} {definition.team.value}",
            f"**Objective:** {definition.objective}",
            f"**Ability · {definition.when}:** {ability}",
            f"**Restrictions:** {definition.restrictions}",
        ]
        if definition.team == Team.MAFIA:
            teammates = [
                candidate
                for candidate in game.alive_players
                if candidate.user_id != player.user_id and candidate.role in {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
            ]
            lines.append("**Mafia teammates:** " + (", ".join(self._player_label(candidate) for candidate in teammates) or "None"))
        results = game.private_results.get(player.user_id, [])
        if results:
            lines.append("**Private results**\n" + "\n".join(results[-5:]))
        buttons = ()
        if definition.ability:
            action_button = make_button(
                "Night Action",
                "\N{CRESCENT MOON}",
                discord.ButtonStyle.primary,
                lambda interaction: self._open_night_action(interaction, game.game_id, player.user_id),
            )
            buttons = (discord.ui.ActionRow(action_button),)
        return content_layout(
            f"{ROLE_EMOJI[player.role.value]} Your Role · {player.role.value}",
            "\n\n".join(lines),
            TEAM_COLOURS[definition.team.value],
            footer="Private role panel · use `mafia role` to reopen",
            thumbnail_url=avatar_url,
            rows=buttons,
            timeout=300,
        )

    def roles_view(self) -> discord.ui.LayoutView:
        sections = ["Public role reference · no assignments are shown."]
        for team in Team:
            entries = []
            for role, definition in ROLE_DEFINITIONS.items():
                if definition.team != team:
                    continue
                ability = definition.how if definition.ability else "No special ability."
                entries.append(f"{ROLE_EMOJI[role.value]} **{role.value}** · {definition.objective} {ability} {definition.restrictions}")
            sections.append(f"### {TEAM_EMOJI[team.value]} {team.value}\n" + "\n".join(entries))
        return content_layout("\N{SCROLL} Mafia Role Encyclopedia", "\n\n".join(sections), PHASE_COLOURS[Phase.ROLE_ASSIGNMENT.value])

    def results_view(self, game: GameState) -> discord.ui.LayoutView:
        mafia_roles = {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
        mafia_eliminated = sum(record.role in mafia_roles for record in game.eliminations)
        mafia_total = sum(player.role in mafia_roles for player in game.players.values())
        survivors = [self._player_label(player) for player in game.alive_players]
        winners = [self._player_label(game.players[user_id]) for user_id in sorted(game.winner_ids) if user_id in game.players]
        role_counts = Counter(player.role.value for player in game.players.values() if player.role is not None)
        role_distribution = ", ".join(f"{role} x{count}" for role, count in sorted(role_counts.items())) or "No roles assigned"
        history = []
        for record in game.eliminations:
            line = f"{record.name} · {record.phase.value}"
            if game.config.reveal_roles and record.role is not None:
                line += f" · {ROLE_EMOJI[record.role.value]} {record.role.value}"
            history.append(line)
        history_text = "\n".join(history) or "No eliminations"
        body = (
            f"**Winner:** {game.winner or 'Unknown'}\n**Winning players:** {', '.join(winners) or 'None'}\n"
            f"**Duration:** {duration_text(game.active_duration)} · Lobby {duration_text(game.lobby_duration)}\n"
            f"**Players:** {len(game.players)} · **Days/Nights:** {game.phase_counts[Phase.DAY]}/{game.phase_counts[Phase.NIGHT]}\n"
            f"**Votes:** {game.total_votes_cast} · **Mafia eliminated:** {mafia_eliminated}/{mafia_total}\n"
            f"**Survivors:** {', '.join(survivors) or 'None'}\n\n"
            f"**Role distribution:** {role_distribution}\n\n"
            f"**Elimination history**\n{history_text}\n\n"
            f"**Phase time**\nLobby {duration_text(game.phase_durations[Phase.LOBBY])} · "
            f"Roles {duration_text(game.phase_durations[Phase.ROLE_ASSIGNMENT])} · Night {duration_text(game.phase_durations[Phase.NIGHT])}\n"
            f"Day {duration_text(game.phase_durations[Phase.DAY])} · Voting {duration_text(game.phase_durations[Phase.VOTING])} · "
            f"Execution {duration_text(game.phase_durations[Phase.EXECUTION])}"
        )
        emoji, colour = WINNER_STYLES.get(game.winner or "", ("\N{CHEQUERED FLAG}", PHASE_COLOURS[Phase.GAME_OVER.value]))
        return content_layout(f"{emoji} Mafia Game Over · {game.winner or 'No winner'}", body, colour)

    def _elimination_text(self, eliminations: list[Elimination], phase_name: str, *, reveal_roles: bool) -> str:
        if not eliminations:
            return "No one was eliminated."
        lines = []
        for record in eliminations:
            line = f"{record.name} was eliminated during {phase_name.lower()}."
            if reveal_roles and record.role is not None:
                line += f" Their role was {record.role.value}."
            lines.append(line)
        return "\n".join(lines)

    async def _open_night_action(self, interaction: discord.Interaction, game_id: str, user_id: int) -> None:
        if interaction.user.id != user_id:
            await self._reply(interaction, "This private role panel belongs to another player.")
            return
        game = self.games.get(game_id)
        player = game.players.get(user_id) if game else None
        if game is None or game.phase != Phase.NIGHT or player is None or not player.alive:
            await self._reply(interaction, "Night actions are not currently available to you.")
            return
        if user_id in game.night_actions:
            await self._reply(interaction, "Your night action has already been submitted.")
            return
        ability = MafiaEngine.eligible_night_actions(game).get(user_id)
        targets = MafiaEngine.valid_targets(game, user_id)
        if ability is None or not targets:
            await self._reply(interaction, "You have no available night action.")
            return
        view = self._track_view(game_id, NightActionView(self, game_id, user_id, ability, targets))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def _open_vote_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        voter = game.players.get(interaction.user.id) if game else None
        if game is None or game.phase != Phase.VOTING or voter is None or not voter.alive or voter.is_bot:
            await self._reply(interaction, "Only living human players can vote during the voting phase.")
            return
        view = self._track_view(game_id, VoteView(self, game_id, voter.user_id, game.alive_players))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def _send_role_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        player = game.players.get(interaction.user.id) if game else None
        if game is None or player is None or player.role is None:
            await self._reply(interaction, "You do not have a role in this game.")
            return
        view = self._track_view(game_id, self.role_view(game, player, avatar_url=interaction.user.display_avatar.url))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def _submit_action(self, interaction: discord.Interaction, game_id: str, target_id: int) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self._reply(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                if interaction.user.id in game.night_actions:
                    msg = "You have already submitted your night action."
                    raise ValueError(msg)
                MafiaEngine.submit_night_action(game, interaction.user.id, target_id)
                self._signal_phase_if_ready(game)
        except ValueError as error:
            await self._reply(interaction, str(error))
            return
        await self._reply(interaction, "Your action was submitted privately.")
        await self._update_game_message(game)

    async def _submit_vote(self, interaction: discord.Interaction, game_id: str, target_id: int | None) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self._reply(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                MafiaEngine.cast_vote(game, interaction.user.id, target_id)
                self._signal_phase_if_ready(game)
        except ValueError as error:
            await self._reply(interaction, str(error))
            return
        await self._reply(interaction, "Your vote was recorded. You can change it until voting closes.")
        if game.config.public_voting:
            target = "Abstain" if target_id is None else f"<@{target_id}>"
            await self._announce(game, f"{interaction.user.display_name} voted for {target}.")
        await self._update_game_message(game)

    async def _submit_skip_discussion(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None or game.phase != Phase.DAY:
            await self._reply(interaction, "Discussion is not currently open.")
            return
        player = game.players.get(interaction.user.id)
        if player is None or not player.alive or player.is_bot:
            await self._reply(interaction, "Only living human players can vote to skip discussion.")
            return
        async with game.lock:
            game.skip_discussion_votes.add(player.user_id)
            required = sum(candidate.alive and not candidate.is_bot for candidate in game.players.values()) // 2 + 1
            if len(game.skip_discussion_votes) >= required:
                game.phase_event.set()
        await self._reply(interaction, "Your skip vote was recorded.")
        await self._update_game_message(game)

    @staticmethod
    def _signal_phase_if_ready(game: GameState) -> None:
        if game.phase == Phase.NIGHT:
            eligible = MafiaEngine.eligible_night_actions(game)
            if all(user_id in game.night_actions for user_id in eligible):
                game.phase_event.set()
        elif game.phase == Phase.VOTING and all(player.user_id in game.votes for player in game.alive_players):
            game.phase_event.set()

    def _schedule_bot_turn(self, game: GameState) -> None:
        task = game.bot_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        token = game.phase_token
        game.bot_task = asyncio.create_task(self._bot_turn(game, token), name=f"mafia-bots:{game.game_id}:{token}")

    async def _bot_turn(self, game: GameState, token: int) -> None:
        try:
            await asyncio.sleep(game.config.bot_action_delay_seconds)
            if token != game.phase_token:
                return
            if game.phase == Phase.NIGHT:
                await self._bot_night_actions(game, token)
            elif game.phase == Phase.DAY:
                await self._bot_day_chatter(game, token)
            elif game.phase == Phase.VOTING:
                await self._bot_votes(game, token)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia bot turn failed for game %s", game.game_id)

    async def _bot_night_actions(self, game: GameState, token: int) -> None:
        mafia_roles = {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
        human_mafia = [player for player in game.alive_players if not player.is_bot and player.role in mafia_roles]
        bot_mafia = [player for player in game.alive_players if player.is_bot and player.role in mafia_roles]
        if human_mafia and bot_mafia:
            deadline = time.monotonic() + min(game.config.bot_mafia_wait_seconds, game.config.night_seconds / 2)
            while time.monotonic() < deadline and not any(player.user_id in game.night_actions for player in human_mafia):
                if token != game.phase_token or game.phase != Phase.NIGHT:
                    return
                await asyncio.sleep(min(0.5, max(0, deadline - time.monotonic())))

        async with game.lock:
            if token != game.phase_token or game.phase != Phase.NIGHT:
                return
            eligible = MafiaEngine.eligible_night_actions(game)
            human_mafia_targets = [
                action.target_id
                for user_id, action in game.night_actions.items()
                if not game.players[user_id].is_bot and action.ability == "mafia_attack"
            ]
            shared_mafia_target = Counter(human_mafia_targets).most_common(1)
            chosen_mafia_target = shared_mafia_target[0][0] if shared_mafia_target else None
            for user_id, ability in eligible.items():
                player = game.players[user_id]
                if not player.is_bot or user_id in game.night_actions:
                    continue
                targets = MafiaEngine.valid_targets(game, user_id)
                if not targets:
                    continue
                if ability == "mafia_attack" and chosen_mafia_target is not None:
                    target_id = chosen_mafia_target
                    if all(target.user_id != target_id for target in targets):
                        target_id = self._bot_target(game, player, targets, ability).user_id
                else:
                    target_id = self._bot_target(game, player, targets, ability).user_id
                if ability == "mafia_attack":
                    chosen_mafia_target = target_id
                MafiaEngine.submit_night_action(game, user_id, target_id)
            self._signal_phase_if_ready(game)

    @staticmethod
    def _bot_target(
        game: GameState,
        player: PlayerState,
        targets: list[PlayerState],
        ability: str | None = None,
    ) -> PlayerState:
        if ability in {"investigate", "consigliere_investigate"}:
            result_prefix = "Detective result for " if ability == "investigate" else "Consigliere result for "
            investigated = {
                line.split(":", 1)[0].removeprefix(result_prefix)
                for line in game.private_results.get(player.user_id, [])
                if line.startswith(result_prefix)
            }
            return min(
                targets,
                key=lambda target: (
                    target.name in investigated,
                    -game.last_vote_counts.get(target.user_id, 0),
                    target.name.casefold(),
                ),
            )
        if player.role in {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE, Role.VIGILANTE, Role.SERIAL_KILLER}:
            return min(
                targets,
                key=lambda target: (
                    -game.last_vote_counts.get(target.user_id, 0),
                    not target.is_bot,
                    target.name.casefold(),
                ),
            )
        if player.role in {Role.DOCTOR, Role.BODYGUARD}:
            return min(
                targets,
                key=lambda target: (
                    -game.last_vote_counts.get(target.user_id, 0),
                    target.is_bot,
                    target.name.casefold(),
                ),
            )

        investigated = {
            line.split(":", 1)[0].removeprefix("Detective result for ")
            for line in game.private_results.get(player.user_id, [])
            if line.startswith("Detective result for ")
        }
        return min(
            targets,
            key=lambda target: (
                target.name in investigated,
                -game.last_vote_counts.get(target.user_id, 0),
                target.name.casefold(),
            ),
        )

    def _bot_discussion_target(
        self,
        game: GameState,
        speaker: PlayerState,
        focus: str,
    ) -> PlayerState | None:
        mafia_roles = {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
        targets = [
            player
            for player in game.alive_players
            if player.user_id != speaker.user_id and (speaker.role not in mafia_roles or player.role not in mafia_roles)
        ]
        if not targets:
            return None

        known_mafia = {
            target.name
            for line in game.private_results.get(speaker.user_id, [])
            if "appears Mafia" in line
            for target in targets
            if target.name in line
        }
        if known_mafia:
            return min(targets, key=lambda target: (target.name not in known_mafia, target.name.casefold()))
        if focus == "quiet":
            mentions = {target.user_id: sum(target.name.casefold() in entry.casefold() for entry in game.public_history) for target in targets}
            return min(targets, key=lambda target: (mentions[target.user_id], target.name.casefold()))
        if focus in {"votes", "evidence"} and any(game.last_vote_counts.get(target.user_id, 0) for target in targets):
            return min(
                targets,
                key=lambda target: (-game.last_vote_counts.get(target.user_id, 0), target.name.casefold()),
            )
        humans = [target for target in targets if not target.is_bot]
        return min(humans or targets, key=lambda target: target.name.casefold())

    async def _bot_day_chatter(self, game: GameState, token: int) -> None:
        if token != game.phase_token or game.phase != Phase.DAY:
            return
        humans = [player for player in game.alive_players if not player.is_bot]
        if len(humans) == 1:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    game.discussion_event.wait(),
                    timeout=min(20, game.config.discussion_seconds / 4),
                )
        if token != game.phase_token or game.phase != Phase.DAY:
            return
        bots = [player for player in game.alive_players if player.is_bot]
        if not bots:
            return
        focus = game.discussion_focus or "evidence"
        focus_text = next((description for value, _, description in BOT_DISCUSSION_FOCI if value == focus), "the available clues")
        offset = (game.day_number - 1) % len(bots)
        speakers = bots[offset:] + bots[:offset]
        previous_speaker: str | None = None
        previous_target: str | None = None
        for speaker in speakers[:3]:
            if token != game.phase_token or game.phase != Phase.DAY:
                return
            target = self._bot_discussion_target(game, speaker, focus)
            target_name = target.name if target else "anyone"
            if previous_speaker is None:
                message = f"{speaker.name}: Looking at {focus_text}, I think we should ask **{target_name}** to explain."
            else:
                message = f"{speaker.name}: I hear {previous_speaker}, but **{target_name}** still needs to answer about {focus_text}."
                if previous_target and previous_target != target_name:
                    message += f" I don't think {previous_target} is our only lead."
            await self._announce(game, f"{BOT_EMOJI} **{message}**")
            previous_speaker = speaker.name
            previous_target = target_name
            await asyncio.sleep(game.config.bot_action_delay_seconds)
        await self._update_game_message(game)

    async def _bot_votes(self, game: GameState, token: int) -> None:
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.VOTING:
                return
            mafia_roles = {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
            for player in game.alive_players:
                if not player.is_bot or player.user_id in game.votes:
                    continue
                targets = [candidate for candidate in game.alive_players if candidate.user_id != player.user_id]
                if player.role in mafia_roles:
                    targets = [candidate for candidate in targets if candidate.role not in mafia_roles]
                if not targets:
                    MafiaEngine.cast_vote(game, player.user_id, None)
                    continue
                target = self._bot_discussion_target(game, player, game.discussion_focus or "evidence")
                if target not in targets:
                    target = self._bot_target(game, player, targets)
                MafiaEngine.cast_vote(game, player.user_id, target.user_id)
            self._signal_phase_if_ready(game)


class MafiaStatusView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game: GameState) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game.game_id
        title, body, colour = cog.status_content(game)
        self.container = discord.ui.Container(accent_colour=discord.Colour(colour))
        self.container.add_item(discord.ui.TextDisplay(f"## {title}\n{body}"))
        if game.phase == Phase.LOBBY:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Join", "\N{HEAVY PLUS SIGN}", discord.ButtonStyle.success, self.join),
                    make_button("Leave", "\N{CROSS MARK}", discord.ButtonStyle.secondary, self.leave),
                    make_button("Add Bot", "\N{ROBOT FACE}", discord.ButtonStyle.secondary, self.add_bot),
                    make_button("Remove Bot", "\N{MINUS SIGN}", discord.ButtonStyle.secondary, self.remove_bot),
                )
            )
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Start", "\N{BLACK RIGHT-POINTING TRIANGLE}", discord.ButtonStyle.primary, self.start),
                    make_button("Cancel", "\N{WASTEBASKET}", discord.ButtonStyle.danger, self.cancel),
                    make_button("Tutorial", "\N{BOOKS}", discord.ButtonStyle.secondary, self.tutorial),
                )
            )
        elif game.phase == Phase.NIGHT:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Night Action", "\N{CRESCENT MOON}", discord.ButtonStyle.primary, self.night_action),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        elif game.phase == Phase.DAY:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Skip Discussion", "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", discord.ButtonStyle.primary, self.skip_discussion),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
            if sum(not player.is_bot for player in game.alive_players) == 1:
                self.container.add_item(discord.ui.ActionRow(DiscussionFocusSelect(self.cog, game)))
        elif game.phase == Phase.VOTING:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Cast Vote", "\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16}", discord.ButtonStyle.primary, self.vote),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        else:
            self.container.add_item(
                discord.ui.ActionRow(make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role))
            )
        if game.phase != Phase.LOBBY and game.public_history:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button(
                        "Older Log",
                        "\N{LEFTWARDS BLACK ARROW}",
                        discord.ButtonStyle.secondary,
                        self.older_log,
                        disabled=game.log_offset >= len(game.public_history) - 1,
                    ),
                    make_button(
                        "Newer Log",
                        "\N{BLACK RIGHTWARDS ARROW}",
                        discord.ButtonStyle.secondary,
                        self.newer_log,
                        disabled=game.log_offset == 0,
                    ),
                )
            )
        self.container.add_item(discord.ui.Separator())
        self.container.add_item(discord.ui.TextDisplay("-# `mafia guide` · `mafia tutorial` · `mafia roles`"))
        self.add_item(self.container)

    async def _game(self, interaction: discord.Interaction) -> GameState | None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog._reply(interaction, "This game has ended.")
        return game

    async def join(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        try:
            async with game.lock:
                self.cog._join(game, interaction.user)
        except ValueError as error:
            await self.cog._reply(interaction, str(error))
            return
        await self.cog._reply(interaction, "You joined the Mafia lobby.")
        await self.cog._update_game_message(game)

    async def leave(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            await self.cog._reply(interaction, "You can only leave before the game starts.")
            return
        async with game.lock:
            if game.phase != Phase.LOBBY:
                await self.cog._reply(interaction, "You can only leave before the game starts.")
                return
            if interaction.user.id == game.host_id:
                await self.cog._reply(interaction, "The host cannot leave; use Cancel instead.")
                return
            game.players.pop(interaction.user.id, None)
        await self.cog._reply(interaction, "You left the Mafia lobby.")
        await self.cog._update_game_message(game)

    async def add_bot(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog._reply(interaction, "Only the host can add bots.")
            return
        try:
            async with game.lock:
                if game.phase != Phase.LOBBY:
                    msg = "Bots can only be added before the game starts."
                    raise ValueError(msg)
                self.cog._add_bot(game)
        except ValueError as error:
            await self.cog._reply(interaction, str(error))
            return
        await self.cog._reply(interaction, "A bot joined the lobby.")
        await self.cog._update_game_message(game)

    async def remove_bot(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog._reply(interaction, "Only the host can remove bots.")
            return
        async with game.lock:
            if game.phase != Phase.LOBBY:
                await self.cog._reply(interaction, "Bots can only be removed before the game starts.")
                return
            bot_player = next((player for player in reversed(tuple(game.players.values())) if player.is_bot), None)
            if bot_player is None:
                await self.cog._reply(interaction, "There are no bot players to remove.")
                return
            game.players.pop(bot_player.user_id)
        await self.cog._reply(interaction, f"\N{ROBOT FACE} {bot_player.name} left the lobby.")
        await self.cog._update_game_message(game)

    async def start(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        try:
            await self.cog._start_game(game, interaction.user.id)
        except ValueError as error:
            await self.cog._reply(interaction, str(error))
            return
        await self.cog._reply(interaction, "The game is starting; your role will be sent privately.")
        await self.cog._announce(game, self.cog._opening_story(game))
        await self.cog._deliver_roles(game)
        await self.cog._update_game_message(game)

    async def cancel(self, interaction: discord.Interaction) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog._reply(interaction, "Only the host can cancel this game.")
            return
        async with game.lock:
            self.cog._finish_locked(game, "Cancelled", set())
        await self.cog._reply(interaction, "The game was cancelled.")
        await self.cog._present_finished(game)

    async def night_action(self, interaction: discord.Interaction) -> None:
        await self.cog._open_night_action(interaction, self.game_id, interaction.user.id)

    async def skip_discussion(self, interaction: discord.Interaction) -> None:
        await self.cog._submit_skip_discussion(interaction, self.game_id)

    async def vote(self, interaction: discord.Interaction) -> None:
        await self.cog._open_vote_panel(interaction, self.game_id)

    async def role(self, interaction: discord.Interaction) -> None:
        await self.cog._send_role_panel(interaction, self.game_id)

    async def tutorial(self, interaction: discord.Interaction) -> None:
        view = TutorialView(self.cog, (self.game_id, interaction.user.id), interaction.user.id)
        self.cog._track_view(self.game_id, view)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def older_log(self, interaction: discord.Interaction) -> None:
        await self.cog._cycle_log(interaction, self.game_id, 1)

    async def newer_log(self, interaction: discord.Interaction) -> None:
        await self.cog._cycle_log(interaction, self.game_id, -1)


class DiscussionFocusSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game: GameState) -> None:
        options = [
            discord.SelectOption(label=label, value=value, description=f"Ask the bots to discuss {description}.")
            for value, label, description in BOT_DISCUSSION_FOCI
        ]
        super().__init__(placeholder="Choose what the bots should discuss", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.game_id = game.game_id

    async def callback(self, interaction: discord.Interaction) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None or game.phase != Phase.DAY:
            await self.cog._reply(interaction, "The discussion has ended.")
            return
        humans = [player for player in game.alive_players if not player.is_bot]
        if len(humans) != 1 or humans[0].user_id != interaction.user.id:
            await self.cog._reply(interaction, "Only the solo human player can choose the discussion focus.")
            return
        focus = self.values[0]
        async with game.lock:
            if game.phase != Phase.DAY:
                await self.cog._reply(interaction, "The discussion has ended.")
                return
            game.discussion_focus = focus
            game.discussion_event.set()
        label = next(label for value, label, _ in BOT_DISCUSSION_FOCI if value == focus)
        await interaction.response.defer()
        await self.cog._announce(game, f"The moderator asks the town to **{label.lower()}**.")
        await self.cog._update_game_message(game)


class NightActionView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, ability: str, targets: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id
        container = discord.ui.Container(accent_colour=discord.Colour(PHASE_COLOURS[Phase.NIGHT.value]))
        container.add_item(discord.ui.TextDisplay(f"## {PHASE_EMOJI[Phase.NIGHT.value]} Night Action\n{ABILITY_TEXT[ability][1]}"))
        container.add_item(discord.ui.ActionRow(NightTargetSelect(cog, game_id, user_id, targets)))
        container.add_item(discord.ui.TextDisplay("-# Your choice is private and can only be submitted once."))
        self.add_item(container)


class NightTargetSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, targets: list[PlayerState]) -> None:
        options = [discord.SelectOption(label=player.name[:100], value=str(player.user_id)) for player in targets]
        super().__init__(placeholder="Choose a living player", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await self.cog._reply(interaction, "This private action panel belongs to another player.")
            return
        await self.cog._submit_action(interaction, self.game_id, int(self.values[0]))


class VoteView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, living: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        container = discord.ui.Container(accent_colour=discord.Colour(PHASE_COLOURS[Phase.VOTING.value]))
        container.add_item(
            discord.ui.TextDisplay(
                "## \N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16} Cast Your Vote\nYour choice is anonymous; you can change it before voting closes."
            )
        )
        container.add_item(discord.ui.ActionRow(VoteSelect(cog, game_id, user_id, living)))
        container.add_item(discord.ui.TextDisplay("-# Choose one player or abstain."))
        self.add_item(container)


class VoteSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, living: list[PlayerState]) -> None:
        options = [discord.SelectOption(label="Abstain", value="abstain")]
        options.extend(discord.SelectOption(label=player.name[:100], value=str(player.user_id)) for player in living if player.user_id != user_id)
        super().__init__(placeholder="Select a player or abstain", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await self.cog._reply(interaction, "This private vote panel belongs to another player.")
            return
        target_id = None if self.values[0] == "abstain" else int(self.values[0])
        await self.cog._submit_vote(interaction, self.game_id, target_id)


class TutorialView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, key: tuple[str, int], user_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.key = key
        self.user_id = user_id
        progress = cog.tutorial_progress.get(key, {0})
        self.index = min(max(progress, default=0), len(TUTORIAL_PAGES) - 1)
        self._record_page()
        self._render()

    def _record_page(self) -> None:
        self.cog.tutorial_progress.setdefault(self.key, set()).add(self.index)

    def _render(self) -> None:
        title, text = TUTORIAL_PAGES[self.index]
        self.clear_items()
        container = discord.ui.Container(accent_colour=discord.Colour(TUTORIAL_PALETTE[self.index]))
        container.add_item(discord.ui.TextDisplay(f"## {title}\n{text}"))
        container.add_item(discord.ui.TextDisplay(f"-# Chapter {self.index + 1}/{len(TUTORIAL_PAGES)}"))
        container.add_item(
            discord.ui.ActionRow(
                make_button("Previous", "\N{LEFTWARDS ARROW}", discord.ButtonStyle.secondary, self.previous, disabled=self.index == 0),
                make_button("Next", "\N{RIGHTWARDS ARROW}", discord.ButtonStyle.primary, self.next, disabled=self.index == len(TUTORIAL_PAGES) - 1),
                make_button("Skip", "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", discord.ButtonStyle.secondary, self.skip),
                make_button("Finish", "\N{WHITE HEAVY CHECK MARK}", discord.ButtonStyle.success, self.finish),
            )
        )
        container.add_item(
            discord.ui.ActionRow(
                make_button("View Roles", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.roles),
                make_button("View Commands", "\N{INFORMATION SOURCE}\N{VARIATION SELECTOR-16}", discord.ButtonStyle.secondary, self.commands),
            )
        )
        self.add_item(container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await self.cog._reply(interaction, "This tutorial panel belongs to another player.")
        return False

    async def _show(self, interaction: discord.Interaction) -> None:
        self._record_page()
        self._render()
        await interaction.response.edit_message(view=self)

    async def previous(self, interaction: discord.Interaction) -> None:
        self.index = max(0, self.index - 1)
        await self._show(interaction)

    async def next(self, interaction: discord.Interaction) -> None:
        self.index = min(len(TUTORIAL_PAGES) - 1, self.index + 1)
        await self._show(interaction)

    async def skip(self, interaction: discord.Interaction) -> None:
        self.cog.completed_tutorials.add(self.key)
        await interaction.response.edit_message(view=NoticeLayout.warning("Tutorial skipped.", title="Mafia Tutorial"))
        self.stop()

    async def finish(self, interaction: discord.Interaction) -> None:
        self.cog.completed_tutorials.add(self.key)
        await interaction.response.edit_message(view=NoticeLayout.success("Tutorial complete.", title="Mafia Tutorial"))
        self.stop()

    async def roles(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(view=self.cog.roles_view(), ephemeral=True)

    async def commands(self, interaction: discord.Interaction) -> None:
        command_list = "`mafia create`, `solo`, `join`, `leave`, `start`, `cancel`, `status`, `role`, `guide`, `tutorial`, `rules`, `roles`."
        await interaction.response.send_message(view=content_layout("\N{INFORMATION SOURCE} Mafia Commands", command_list, 0x3498DB), ephemeral=True)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Mafia(bot))
