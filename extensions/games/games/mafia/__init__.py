# extensions/games/games/mafia/__init__.py

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import re
import time
import uuid
from collections import Counter
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core.utils.views import NoticeLayout

from .ai import BotViewSnapshot, MafiaAI, build_public_snapshot, build_snapshot
from .constants import BOT_DISCUSSION_FOCI, BOT_EMOJI, BOT_NAMES, PHASE_COLOURS, PHASE_EMOJI, ROLE_EMOJI, TEAM_COLOURS, TEAM_EMOJI, WINNER_STYLES
from .engine import ROLE_DEFINITIONS, Elimination, GameConfig, GameState, MafiaEngine, Phase, PlayerState, Role, Team
from .views import MafiaStatusView, NightActionView, TutorialView, VoteView, content_layout, make_button

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)

_MAFIA_ROLES = frozenset({Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE})
_MAFIA_RESULTS = frozenset({"Mafia", "Godfather", "Consigliere"})
_RESULT_RE = re.compile(r"^(?:Detective|Consigliere) result for (?P<name>.+): (?:appears )?(?P<result>[^:]+)\.$")
_MAX_DAY_CHAT_ENTRIES = 40
_MAX_AI_NOTES_PER_BOT = 8


def known_results(game: GameState, user_id: int) -> dict[str, str]:
    """Parse a player's private investigation lines into {target name: result}."""
    results: dict[str, str] = {}
    for line in game.private_results.get(user_id, []):
        result_match = _RESULT_RE.match(line)
        if result_match:
            results[result_match["name"]] = result_match["result"]
    return results


def seeded_rng(game: GameState, *parts: object) -> random.Random:
    """Deterministic per game/night/day, but different between games and bots."""
    key = ":".join((game.game_id, str(game.night_number), str(game.day_number), *map(str, parts)))
    return random.Random(key)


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


class Mafia(commands.Cog, command_attrs={"hidden": True}):
    """In-memory Mafia games and their Discord controls."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.ai = MafiaAI(session=getattr(bot, "http_session", None))
        self.games: dict[str, GameState] = {}
        self.games_by_channel: dict[int, str] = {}
        self.views_by_game: dict[str, set[discord.ui.View | discord.ui.LayoutView]] = {}
        self.tutorial_progress: dict[tuple[str, int], set[int]] = {}
        self.completed_tutorials: set[tuple[str, int]] = set()
        self._reactive_tasks: set[asyncio.Task[None]] = set()

    async def cog_unload(self) -> None:
        tasks = list(self._reactive_tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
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
        await self.ai.close()
        self._reactive_tasks.clear()
        self.games.clear()
        self.games_by_channel.clear()
        self.views_by_game.clear()
        self.tutorial_progress.clear()
        self.completed_tutorials.clear()

    @staticmethod
    def _record_day_chat(game: GameState, speaker: str, text: str) -> None:
        cleaned = " ".join(text.split()).strip()
        if not cleaned:
            return
        if len(cleaned) > 240:  # noqa: PLR2004
            cleaned = cleaned[:237].rstrip() + "..."

        game.day_chat.append(f"{speaker}: {cleaned}")
        if len(game.day_chat) > _MAX_DAY_CHAT_ENTRIES:
            del game.day_chat[:-_MAX_DAY_CHAT_ENTRIES]

    @staticmethod
    def _record_ai_note(game: GameState, bot_id: int, note: str | None) -> None:
        if not note:
            return
        notes = game.ai_notes.setdefault(bot_id, [])
        notes.append(note)
        if len(notes) > _MAX_AI_NOTES_PER_BOT:
            del notes[:-_MAX_AI_NOTES_PER_BOT]

    def _use_ai(self, game: GameState) -> bool:
        return game.config.ai_enabled and self.ai.enabled

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:  # noqa: PLR0911
        if message.author.bot or message.guild is None:
            return
        game_id = self.games_by_channel.get(message.channel.id)
        if game_id is None:
            return
        game = self.games.get(game_id)
        if game is None or game.phase != Phase.DAY:
            return
        player = game.players.get(message.author.id)
        if player is None or not player.alive or player.is_bot:
            return
        content = message.clean_content.strip()
        if not content:
            return

        token = game.phase_token
        self._record_day_chat(game, player.name, content)
        if not self._use_ai(game):
            return
        now = time.monotonic()
        if now - game.last_ai_reply_at < game.config.ai_reply_cooldown_seconds:
            return
        living_bots = [candidate for candidate in game.alive_players if candidate.is_bot]
        if not living_bots:
            return

        game.last_ai_reply_at = now
        mentioned = [bot_player for bot_player in living_bots if bot_player.name.casefold() in content.casefold()]
        responder = mentioned[0] if mentioned else seeded_rng(game, "reply", len(game.day_chat)).choice(living_bots)
        task = asyncio.create_task(self._ai_react_to_chat(game, token, responder.user_id), name=f"mafia-ai-reply:{game.game_id}")
        self._reactive_tasks.add(task)
        task.add_done_callback(self._reactive_tasks.discard)

    async def _ai_react_to_chat(self, game: GameState, token: int, bot_id: int) -> None:
        try:
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DAY:
                    return
                speaker = game.players.get(bot_id)
                if speaker is None or not speaker.alive or not speaker.is_bot:
                    return
                snapshot = build_snapshot(game, speaker)
                focus = game.discussion_focus or "evidence"
            if snapshot is None:
                return
            focus_text = next((description for value, _, description in BOT_DISCUSSION_FOCI if value == focus), "the available clues")
            reply, note = await self.ai.generate_day_reply(snapshot, focus_text)
            if not reply:
                return
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DAY:
                    return
                self._record_ai_note(game, bot_id, note)
                self._record_day_chat(game, snapshot.bot_name, reply)
            await self.announce(game, f"{BOT_EMOJI} **{snapshot.bot_name}:** {reply}")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia AI reactive reply failed for game %s", game.game_id)

    @commands.group(name="mafia")
    async def mafia(self, ctx: commands.Context[Bot]) -> None:
        """Mafia is a social deduction game."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @mafia.command(name="create")
    async def create(self, ctx: commands.Context[Bot], max_players: commands.Range[int, 6, 15] = 12) -> None:
        """Create a Mafia lobby in this channel (host only)."""
        if ctx.guild is None:
            await self.send_notice(ctx, "Mafia games can only be created in a server channel.")
            return

        if ctx.channel.id in self.games_by_channel:
            await self.send_notice(ctx, "A Mafia game is already active in this channel.")
            return

        config = GameConfig(maximum_players=max_players)
        game = GameState(uuid.uuid4().hex, ctx.guild.id, ctx.channel.id, ctx.author.id, config)
        game.players[ctx.author.id] = PlayerState(ctx.author.id, ctx.author.display_name)
        self.games[game.game_id] = game
        self.games_by_channel[game.channel_id] = game.game_id
        try:
            message = await ctx.reply(view=self.status_view(game))
            game.status_message = ctx.channel.get_partial_message(message.id)  # pyright: ignore[reportAttributeAccessIssue]
        except discord.HTTPException:
            self._remove_game(game)
            raise
        self._schedule_phase(game)
        game.status_task = asyncio.create_task(self._status_loop(game), name=f"mafia-status:{game.game_id}")

    @mafia.command(name="solo")
    async def solo(self, ctx: commands.Context[Bot], players: commands.Range[int, 6, 15] = 6) -> None:
        """Start a solo Mafia game with bots filling the remaining seats."""
        if ctx.guild is None:
            await self.send_notice(ctx, "Solo Mafia can only be played in a server channel.")
            return
        if ctx.channel.id in self.games_by_channel:
            await self.send_notice(ctx, "A Mafia game is already active in this channel.")
            return

        config = GameConfig(maximum_players=players)
        game = GameState(uuid.uuid4().hex, ctx.guild.id, ctx.channel.id, ctx.author.id, config)
        game.players[ctx.author.id] = PlayerState(ctx.author.id, ctx.author.display_name)
        self.fill_with_bots(game, players)
        self.games[game.game_id] = game
        self.games_by_channel[game.channel_id] = game.game_id
        try:
            await self.start_game(game, ctx.author.id)
            message = await ctx.reply(view=self.status_view(game))
            game.status_message = ctx.channel.get_partial_message(message.id)  # pyright: ignore[reportAttributeAccessIssue]
        except discord.HTTPException:
            self._remove_game(game)
            raise
        game.status_task = asyncio.create_task(self._status_loop(game), name=f"mafia-status:{game.game_id}")
        await self.announce(
            game,
            "Role assignment has begun. Your role is private; use `mafia role` to reopen it.",
        )
        await self.deliver_roles(game)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        for game in tuple(self.games.values()):
            if game.guild_id != member.guild.id or member.id not in game.players:
                continue
            async with game.lock:
                if game.phase == Phase.LOBBY:
                    game.players.pop(member.id, None)
                    if member.id == game.host_id:
                        self.finish_locked(game, "Host left the server", set())
                elif game.phase != Phase.GAME_OVER:
                    MafiaEngine.remove_player(game, member.id)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self.finish_locked(game, winner, winner_ids)
            if game.phase == Phase.GAME_OVER:
                await self.present_finished(game)
            else:
                await self.announce(game, f"{member.display_name} left the server and was removed from the game.")
                await self.update_game_message(game)

    @mafia.command(name="status")
    async def status(self, ctx: commands.Context[Bot]) -> None:
        """View the current game phase and timer."""
        game = self._game_for_user(ctx) or self._game_in_channel(ctx)
        if game is None:
            await self.send_notice(ctx, "There is no active Mafia game here.")
            return
        await ctx.reply(view=self.status_view(game), ephemeral=True)

    @mafia.command(name="role")
    async def role(self, ctx: commands.Context[Bot]) -> None:
        """Privately view your role, ability, and pending results."""
        game = self._game_for_user(ctx)
        player = game.players.get(ctx.author.id) if game else None
        if game is None or player is None or player.role is None:
            await self.send_notice(ctx, "You do not have an assigned role in an active Mafia game.")
            return
        avatar_url = ctx.author.display_avatar.url
        view = self.track_view(game.game_id, self.role_view(game, player, avatar_url=avatar_url))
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
            self.track_view(game.game_id, view)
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

    def join(self, game: GameState, user: discord.User | discord.Member) -> None:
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
    def add_bot(game: GameState) -> PlayerState:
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
    def fill_with_bots(cls, game: GameState, target: int | None = None) -> None:
        target = min(target or game.config.minimum_players, game.config.maximum_players)
        while len(game.players) < target:
            cls.add_bot(game)

    async def start_game(self, game: GameState, user_id: int) -> None:
        async with game.lock:
            if user_id != game.host_id:
                msg = "Only the host can start the game."
                raise ValueError(msg)
            if game.phase != Phase.LOBBY:
                msg = "This game has already started."
                raise ValueError(msg)
            self.fill_with_bots(game)
            MafiaEngine.assign_roles(game)
            self.change_phase_locked(game, Phase.ROLE_ASSIGNMENT)

    def _schedule_phase(self, game: GameState) -> None:
        task = game.phase_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        token = game.phase_token
        game.phase_task = asyncio.create_task(self.phase_timer(game, token), name=f"mafia-phase:{game.game_id}:{token}")

    def change_phase_locked(self, game: GameState, phase: Phase) -> None:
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
            game.skip_discussion_votes.clear()
            game.last_ai_reply_at = 0.0
        game.night_passed.clear()
        game.phase = phase
        game.phase_started_at = now
        game.phase_event = asyncio.Event()
        game.phase_counts[phase] += 1
        game.phase_token += 1
        self._schedule_phase(game)
        if phase in {Phase.NIGHT, Phase.DAY, Phase.VOTING}:
            self.schedule_bot_turn(game)

    async def phase_timer(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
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
                    self.fill_with_bots(game)
                    MafiaEngine.assign_roles(game)
                    self.change_phase_locked(game, Phase.ROLE_ASSIGNMENT)
                    announcement = "The lobby timer expired. Empty seats were filled with bots; role assignment has begun."
                elif game.phase == Phase.ROLE_ASSIGNMENT:
                    self.change_phase_locked(game, Phase.NIGHT)
                    announcement = phase_context(Phase.NIGHT)
                elif game.phase == Phase.NIGHT:
                    eliminations, _ = MafiaEngine.resolve_night(game)
                    eliminated_players = eliminations
                    announcement = self._elimination_text(eliminations, "Night", reveal_roles=game.config.reveal_roles)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self.finish_locked(game, winner, winner_ids)
                    else:
                        self.change_phase_locked(game, Phase.DAY)
                        announcement += f"\n\n{phase_context(Phase.DAY)}"
                elif game.phase == Phase.DAY:
                    self.change_phase_locked(game, Phase.VOTING)
                    announcement = phase_context(Phase.VOTING)
                elif game.phase == Phase.VOTING:
                    game.pending_execution, announcement = MafiaEngine.resolve_vote(game)
                    self.change_phase_locked(game, Phase.EXECUTION)
                    announcement += "\n" + phase_context(Phase.EXECUTION)
                elif game.phase == Phase.EXECUTION:
                    elimination, result = MafiaEngine.execute_pending(game)
                    eliminated_players = [elimination] if elimination else []
                    announcement = self._elimination_text([elimination] if elimination else [], "Execution", reveal_roles=game.config.reveal_roles)
                    if result is None:
                        announcement = "No one was executed."
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self.finish_locked(game, winner, winner_ids)
                    else:
                        self.change_phase_locked(game, Phase.NIGHT)
                        announcement += f"\n\n{phase_context(Phase.NIGHT)}"
            for elimination in eliminated_players:
                await self._send_contextual_dm(
                    elimination.user_id,
                    "You have been eliminated. You can no longer vote or perform abilities; you may watch the remaining game.",
                )
            if game.phase == Phase.GAME_OVER:
                await self.present_finished(game)
            elif announcement:
                if game.phase == Phase.ROLE_ASSIGNMENT:
                    await self.deliver_roles(game)
                await self.announce(game, announcement)
                await self.update_game_message(game)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia phase task failed for game %s", game.game_id)
            async with game.lock:
                if game.phase != Phase.GAME_OVER:
                    self.finish_locked(game, "Ended due to an internal error", set())
            await self.present_finished(game)

    def finish_locked(self, game: GameState, winner: str, winner_ids: set[int]) -> None:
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
                    await self.update_game_message(game)
        except asyncio.CancelledError:
            raise
        except discord.HTTPException:
            _log.debug("Mafia status message is no longer editable for game %s", game.game_id)

    async def update_game_message(self, game: GameState) -> None:
        message = game.status_message
        if isinstance(message, (discord.Message, discord.PartialMessage)):
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await message.edit(view=self.status_view(game))

    async def cycle_log(self, interaction: discord.Interaction, game_id: str, offset: int) -> None:
        game = self.games.get(game_id)
        if game is None or not game.public_history:
            await self.send_notice(interaction, "There are no game logs to browse.")
            return
        game.log_offset = min(max(0, game.log_offset + offset), len(game.public_history) - 1)
        await interaction.response.defer()
        await self.update_game_message(game)

    async def present_finished(self, game: GameState) -> None:
        view = self.results_view(game)
        delivered = False
        channel = self.bot.get_channel(game.channel_id)

        if isinstance(game.status_message, discord.PartialMessage):
            try:
                await game.status_message.edit(view=view)
                delivered = True
            except discord.HTTPException:
                _log.debug("Could not edit status message for game %s", game.game_id)

        if not delivered and isinstance(channel, discord.abc.Messageable):
            with contextlib.suppress(discord.HTTPException):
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

    async def deliver_roles(self, game: GameState) -> None:
        for player in game.players.values():
            if player.role is None or player.is_bot:
                continue
            try:
                user = self.bot.get_user(player.user_id) or await self.bot.fetch_user(player.user_id)
                view = self.track_view(game.game_id, self.role_view(game, player, avatar_url=user.display_avatar.url))
                await user.send(view=view)
            except discord.Forbidden, discord.HTTPException:
                _log.info("Could not DM Mafia role to player %s", player.user_id)

    async def _send_contextual_dm(self, user_id: int, text: str) -> None:
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(view=NoticeLayout.warning(text, title="\N{SKULL AND CROSSBONES} Mafia Update"))

    async def announce(self, game: GameState, text: str) -> None:
        game.public_history.append(text)
        game.log_offset = 0
        channel = self.bot.get_channel(game.channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(game.channel_id)
        if isinstance(channel, discord.abc.Messageable):
            with contextlib.suppress(discord.HTTPException):
                title = f"{PHASE_EMOJI[game.phase.value]} Mafia \N{MIDDLE DOT} {game.phase.value}"
                await channel.send(
                    view=content_layout(title, text, PHASE_COLOURS[game.phase.value]),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    async def send_notice(self, ctx: commands.Context[Bot] | discord.Interaction, /, text: str) -> None:
        view = NoticeLayout.info(text)
        if isinstance(ctx, discord.Interaction):
            if ctx.response.is_done():
                await ctx.followup.send(view=view, ephemeral=True)
            else:
                await ctx.response.send_message(view=view, ephemeral=True)
        else:
            await ctx.reply(view=view, ephemeral=True)

    def track_view[ViewT: discord.ui.View | discord.ui.LayoutView](self, game_id: str, view: ViewT) -> ViewT:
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
                f"**Roster \N{MIDDLE DOT} {len(game.players)}/{game.config.maximum_players}** (minimum {game.config.minimum_players})\n"
                f"{roster}\n\n**Host:** <@{game.host_id}>\n"
                f"**Lobby closes:** {duration_text(game.phase_remaining)}"
            )
            return f"{PHASE_EMOJI[game.phase.value]} Mafia Lobby", body, PHASE_COLOURS[game.phase.value]

        title = f"{PHASE_EMOJI[game.phase.value]} Mafia \N{MIDDLE DOT} {game.phase.value}"
        if game.phase == Phase.NIGHT:
            title += f" {game.night_number}"
        elif game.phase == Phase.DAY:
            title += f" {game.day_number}"
        details = [
            phase_context(game.phase),
            f"\n**Alive:** {alive_count}/{len(game.players)}",
            f"**Phase timer:** {duration_text(game.phase_remaining)}",
            f"**Game time:** {duration_text(game.active_duration)}",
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
            details.append(f"\n**Moderator log \N{MIDDLE DOT} {log_index + 1}/{len(game.public_history)}**\n> {log}")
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
            f"**Ability \N{MIDDLE DOT} {definition.when}:** {ability}",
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
                lambda interaction: self.open_night_action(interaction, game.game_id, player.user_id),
            )
            buttons = (discord.ui.ActionRow(action_button),)
        return content_layout(
            f"{ROLE_EMOJI[player.role.value]} Your Role \N{MIDDLE DOT} {player.role.value}",
            "\n\n".join(lines),
            TEAM_COLOURS[definition.team.value],
            footer="Private role panel \N{MIDDLE DOT} use `mafia role` to reopen",
            thumbnail_url=avatar_url,
            rows=buttons,
            timeout=300,
        )

    def roles_view(self) -> discord.ui.LayoutView:
        sections = ["Public role reference \N{MIDDLE DOT} no assignments are shown."]
        for team in Team:
            entries = []
            for role, definition in ROLE_DEFINITIONS.items():
                if definition.team != team:
                    continue
                ability = definition.how if definition.ability else "No special ability."
                entries.append(f"{ROLE_EMOJI[role.value]} **{role.value}** \N{MIDDLE DOT} {definition.objective} {ability} {definition.restrictions}")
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
            line = f"{record.name} \N{MIDDLE DOT} {record.phase.value}"
            if game.config.reveal_roles and record.role is not None:
                line += f" \N{MIDDLE DOT} {ROLE_EMOJI[record.role.value]} {record.role.value}"
            history.append(line)
        history_text = "\n".join(history) or "No eliminations"
        body = (
            f"**Winner:** {game.winner or 'Unknown'}\n**Winning players:** {', '.join(winners) or 'None'}\n"
            f"**Duration:** {duration_text(game.active_duration)} \N{MIDDLE DOT} Lobby {duration_text(game.lobby_duration)}\n"
            f"**Players:** {len(game.players)} \N{MIDDLE DOT} **Days/Nights:** {game.phase_counts[Phase.DAY]}/{game.phase_counts[Phase.NIGHT]}\n"
            f"**Votes:** {game.total_votes_cast} \N{MIDDLE DOT} **Mafia eliminated:** {mafia_eliminated}/{mafia_total}\n"
            f"**Survivors:** {', '.join(survivors) or 'None'}\n\n"
            f"**Role distribution:** {role_distribution}\n\n"
            f"**Elimination history**\n{history_text}\n\n"
            f"**Phase time**\nLobby {duration_text(game.phase_durations[Phase.LOBBY])} \N{MIDDLE DOT} "
            f"Roles {duration_text(game.phase_durations[Phase.ROLE_ASSIGNMENT])} \N{MIDDLE DOT} Night {duration_text(game.phase_durations[Phase.NIGHT])}\n"
            f"Day {duration_text(game.phase_durations[Phase.DAY])} \N{MIDDLE DOT} Voting {duration_text(game.phase_durations[Phase.VOTING])} \N{MIDDLE DOT} "
            f"Execution {duration_text(game.phase_durations[Phase.EXECUTION])}"
        )
        emoji, colour = WINNER_STYLES.get(game.winner or "", ("\N{CHEQUERED FLAG}", PHASE_COLOURS[Phase.GAME_OVER.value]))
        return content_layout(f"{emoji} Mafia Game Over \N{MIDDLE DOT} {game.winner or 'No winner'}", body, colour)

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

    async def open_night_action(self, interaction: discord.Interaction, game_id: str, user_id: int) -> None:
        if interaction.user.id != user_id:
            await self.send_notice(interaction, "This private role panel belongs to another player.")
            return
        game = self.games.get(game_id)
        player = game.players.get(user_id) if game else None
        if game is None or game.phase != Phase.NIGHT or player is None or not player.alive:
            await self.send_notice(interaction, "Night actions are not currently available to you.")
            return
        if user_id in game.night_actions:
            await self.send_notice(interaction, "Your night action has already been submitted.")
            return
        ability = MafiaEngine.eligible_night_actions(game).get(user_id)
        targets = MafiaEngine.valid_targets(game, user_id)
        if ability is None or not targets:
            await self.send_notice(interaction, "You have no available night action.")
            return
        view = self.track_view(game_id, NightActionView(self, game_id, user_id, ability, targets))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def open_vote_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        voter = game.players.get(interaction.user.id) if game else None
        if game is None or game.phase != Phase.VOTING or voter is None or not voter.alive or voter.is_bot:
            await self.send_notice(interaction, "Only living human players can vote during the voting phase.")
            return
        view = self.track_view(game_id, VoteView(self, game_id, voter.user_id, game.alive_players))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def send_role_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        player = game.players.get(interaction.user.id) if game else None
        if game is None or player is None or player.role is None:
            await self.send_notice(interaction, "You do not have a role in this game.")
            return
        view = self.track_view(game_id, self.role_view(game, player, avatar_url=interaction.user.display_avatar.url))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def process_night_action(self, interaction: discord.Interaction, game_id: str, target_id: int) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                if interaction.user.id in game.night_actions:
                    msg = "You have already submitted your night action."
                    raise ValueError(msg)
                MafiaEngine.submit_night_action(game, interaction.user.id, target_id)
                self.signal_phase_if_ready(game)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        await self.send_notice(interaction, "Your action was submitted privately.")
        await self.update_game_message(game)

    async def record_player_vote(self, interaction: discord.Interaction, game_id: str, target_id: int | None) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                MafiaEngine.cast_vote(game, interaction.user.id, target_id)
                self.signal_phase_if_ready(game)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        await self.send_notice(interaction, "Your vote was recorded. You can change it until voting closes.")
        if game.config.public_voting:
            target = "Abstain" if target_id is None else f"<@{target_id}>"
            await self.announce(game, f"{interaction.user.display_name} voted for {target}.")
        await self.update_game_message(game)

    async def submit_skip_discussion(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None or game.phase != Phase.DAY:
            await self.send_notice(interaction, "Discussion is not currently open.")
            return
        player = game.players.get(interaction.user.id)
        if player is None or not player.alive or player.is_bot:
            await self.send_notice(interaction, "Only living human players can vote to skip discussion.")
            return
        async with game.lock:
            game.skip_discussion_votes.add(player.user_id)
            required = sum(candidate.alive and not candidate.is_bot for candidate in game.players.values()) // 2 + 1
            if len(game.skip_discussion_votes) >= required:
                game.phase_event.set()
        await self.send_notice(interaction, "Your skip vote was recorded.")
        await self.update_game_message(game)

    @staticmethod
    def signal_phase_if_ready(game: GameState) -> None:
        if game.phase == Phase.NIGHT:
            eligible = MafiaEngine.eligible_night_actions(game)
            if all(user_id in game.night_actions or user_id in game.night_passed for user_id in eligible):
                game.phase_event.set()
        elif game.phase == Phase.VOTING and all(player.user_id in game.votes for player in game.alive_players):
            game.phase_event.set()

    def schedule_bot_turn(self, game: GameState) -> None:
        task = game.bot_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        token = game.phase_token
        game.bot_task = asyncio.create_task(self.bot_turn(game, token), name=f"mafia-bots:{game.game_id}:{token}")

    async def bot_turn(self, game: GameState, token: int) -> None:
        try:
            await asyncio.sleep(game.config.bot_action_delay_seconds)
            if token != game.phase_token:
                return
            if game.phase == Phase.NIGHT:
                await self.bot_night_actions(game, token)
            elif game.phase == Phase.DAY:
                await self._bot_day_chatter(game, token)
            elif game.phase == Phase.VOTING:
                await self.bot_votes(game, token)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia bot turn failed for game %s", game.game_id)

    async def bot_night_actions(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
        human_mafia = [p for p in game.alive_players if not p.is_bot and p.role in _MAFIA_ROLES]
        bot_mafia = [p for p in game.alive_players if p.is_bot and p.role in _MAFIA_ROLES]
        if human_mafia and bot_mafia:
            deadline = time.monotonic() + min(game.config.bot_mafia_wait_seconds, game.config.night_seconds / 2)
            while time.monotonic() < deadline and not any(p.user_id in game.night_actions for p in human_mafia):
                if token != game.phase_token or game.phase != Phase.NIGHT:
                    return
                await asyncio.sleep(min(0.5, max(0, deadline - time.monotonic())))

        pending: list[tuple[int, str, list[PlayerState], BotViewSnapshot | None]] = []
        chosen_mafia_target: int | None = None
        teammate_name: str | None = None
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.NIGHT:
                return
            eligible = MafiaEngine.eligible_night_actions(game)
            human_mafia_targets = [
                action.target_id
                for user_id, action in game.night_actions.items()
                if not game.players[user_id].is_bot and action.ability == "mafia_attack"
            ]
            shared = Counter(human_mafia_targets).most_common(1)
            chosen_mafia_target = shared[0][0] if shared else None
            if chosen_mafia_target in game.players:
                teammate_name = game.players[chosen_mafia_target].name
            public = build_public_snapshot(game) if self._use_ai(game) else None
            for user_id, ability in eligible.items():
                player = game.players[user_id]
                if not player.is_bot or user_id in game.night_actions:
                    continue
                targets = MafiaEngine.valid_targets(game, user_id)
                snapshot = build_snapshot(game, player, public=public) if public is not None else None
                pending.append((user_id, ability, targets, snapshot))

        ai_batch = [(snapshot, ability, targets) for _, ability, targets, snapshot in pending if snapshot is not None and targets]
        ai_choices = await self.ai.choose_night_actions(ai_batch, teammate_target_name=teammate_name) if ai_batch else {}

        async with game.lock:
            if token != game.phase_token or game.phase != Phase.NIGHT:
                return
            for user_id, ability, _, _ in pending:
                player = game.players.get(user_id)
                if player is None or not player.alive or user_id in game.night_actions:
                    continue
                targets = MafiaEngine.valid_targets(game, user_id)
                if not targets:
                    game.night_passed.add(user_id)
                    continue

                valid_ids = {candidate.user_id for candidate in targets}
                decided, ai_target, note = ai_choices.get(user_id, (False, None, None))
                self._record_ai_note(game, user_id, note)

                target: PlayerState | None = None
                if decided:
                    if ai_target is not None and ai_target.user_id in valid_ids:
                        target = ai_target
                    elif ai_target is None:
                        game.night_passed.add(user_id)
                        continue
                if target is None and ability == "mafia_attack" and chosen_mafia_target in valid_ids:
                    target = next((candidate for candidate in targets if candidate.user_id == chosen_mafia_target), None)
                if target is None:
                    target = self.bot_target(game, player, targets, ability)

                if target is None:
                    game.night_passed.add(user_id)
                    continue
                if ability == "mafia_attack":
                    chosen_mafia_target = target.user_id
                MafiaEngine.submit_night_action(game, user_id, target.user_id)

            self.signal_phase_if_ready(game)

    @staticmethod
    def bot_target(  # noqa: PLR0911
        game: GameState,
        player: PlayerState,
        targets: list[PlayerState],
        ability: str | None = None,
    ) -> PlayerState | None:
        """Pick a night target. ``None`` means the bot passes tonight."""
        rng = seeded_rng(game, "target", player.user_id)
        pool = sorted(targets, key=lambda target: target.user_id)
        results = known_results(game, player.user_id)
        if player.role in _MAFIA_ROLES:
            pool = [target for target in pool if target.role not in _MAFIA_ROLES] or pool

        if ability in {"investigate", "consigliere_investigate"}:
            return rng.choice([target for target in pool if target.name not in results] or pool)
        if ability == "protect":
            if rng.random() < 0.25 and any(target.user_id == player.user_id for target in pool):  # noqa: PLR2004
                return player
            threatened = [target for target in pool if game.last_vote_counts.get(target.user_id, 0)]
            return rng.choice(threatened or pool)
        if ability == "bodyguard":
            threatened = [target for target in pool if game.last_vote_counts.get(target.user_id, 0)]
            return rng.choice(threatened or pool)
        if ability == "vigilante_attack":
            known = [target for target in pool if results.get(target.name) in _MAFIA_RESULTS]
            if known:
                return known[0]
            if game.night_number >= 3 and rng.random() < 0.25:  # noqa: PLR2004
                return rng.choice(pool)
            return None
        return rng.choice(pool)

    def bot_discussion_target(self, game: GameState, speaker: PlayerState, focus: str) -> PlayerState | None:
        targets = [
            player
            for player in game.alive_players
            if player.user_id != speaker.user_id and (speaker.role not in _MAFIA_ROLES or player.role not in _MAFIA_ROLES)
        ]
        if not targets:
            return None
        targets.sort(key=lambda player: player.user_id)

        if speaker.role not in _MAFIA_ROLES:
            results = known_results(game, speaker.user_id)
            known = [player for player in targets if results.get(player.name) in _MAFIA_RESULTS]
            if known:
                return known[0]
            cleared = {name for name, result in results.items() if result not in _MAFIA_RESULTS}
            targets = [player for player in targets if player.name not in cleared] or targets

        rng = seeded_rng(game, "discuss", focus, speaker.user_id)
        if focus == "votes":
            counts = game.last_vote_counts
            top = max((counts.get(player.user_id, 0) for player in targets), default=0)
            if top:
                return rng.choice([player for player in targets if counts.get(player.user_id, 0) == top])
        elif focus == "quiet":
            mentions = {player.user_id: sum(player.name.casefold() in entry.casefold() for entry in game.public_history) for player in targets}
            fewest = min(mentions.values())
            return rng.choice([player for player in targets if mentions[player.user_id] == fewest])
        return rng.choice(targets)

    async def _bot_day_chatter(self, game: GameState, token: int) -> None:  # noqa: PLR0912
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
        speakers = (bots[offset:] + bots[:offset])[:3]

        ai_lines: dict[int, tuple[str, str | None]] = {}
        if self._use_ai(game):
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DAY:
                    return
                public = build_public_snapshot(game)
                snapshots = [snap for speaker in speakers if (snap := build_snapshot(game, speaker, public=public)) is not None]
            if snapshots:
                generated = await self.ai.generate_day_round(snapshots, focus_text)
                ai_lines = {bot_id: (msg, note) for bot_id, msg, note in generated}

        previous_speaker: str | None = None
        previous_target: str | None = None
        for speaker in speakers:
            if token != game.phase_token or game.phase != Phase.DAY:
                return
            if speaker.user_id in ai_lines:
                ai_line, ai_note = ai_lines[speaker.user_id]
                self._record_ai_note(game, speaker.user_id, ai_note)
                self._record_day_chat(game, speaker.name, ai_line)
                await self.announce(game, f"{BOT_EMOJI} **{speaker.name}:** {ai_line}")
            else:
                target = self.bot_discussion_target(game, speaker, focus)
                target_name = target.name if target else "anyone"
                if previous_speaker is None:
                    message = f"{speaker.name}: Looking at {focus_text}, I think we should ask **{target_name}** to explain."
                else:
                    message = f"{speaker.name}: I hear {previous_speaker}, but **{target_name}** still needs to answer about {focus_text}."
                    if previous_target and previous_target != target_name:
                        message += f" I don't think {previous_target} is our only lead."
                self._record_day_chat(game, speaker.name, message.removeprefix(f"{speaker.name}: "))
                await self.announce(game, f"{BOT_EMOJI} **{message}**")
                previous_target = target_name

            previous_speaker = speaker.name
            await asyncio.sleep(game.config.bot_action_delay_seconds)
        await self.update_game_message(game)

    async def bot_votes(self, game: GameState, token: int) -> None:  # noqa: PLR0912
        pending: list[tuple[int, list[PlayerState], BotViewSnapshot | None]] = []
        public_tally: dict[str, int] = {}
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.VOTING:
                return
            if game.config.public_voting:
                counts = Counter(target for target in game.votes.values() if target is not None)
                public_tally = {game.players[uid].name: count for uid, count in counts.items() if uid in game.players}
            public = build_public_snapshot(game) if self._use_ai(game) else None
            for player in game.alive_players:
                if not player.is_bot or player.user_id in game.votes:
                    continue
                targets = [candidate for candidate in game.alive_players if candidate.user_id != player.user_id]
                if player.role in _MAFIA_ROLES:
                    targets = [candidate for candidate in targets if candidate.role not in _MAFIA_ROLES]
                snapshot = build_snapshot(game, player, public=public) if public is not None else None
                pending.append((player.user_id, targets, snapshot))

        ai_batch = [(snapshot, targets) for _, targets, snapshot in pending if snapshot is not None and targets]
        ai_votes = await self.ai.choose_votes(ai_batch, current_tally=public_tally) if ai_batch else {}

        async with game.lock:
            if token != game.phase_token or game.phase != Phase.VOTING:
                return
            for user_id, _, _ in pending:
                player = game.players.get(user_id)
                if player is None or not player.alive or user_id in game.votes:
                    continue
                targets = [candidate for candidate in game.alive_players if candidate.user_id != player.user_id]
                if player.role in _MAFIA_ROLES:
                    targets = [candidate for candidate in targets if candidate.role not in _MAFIA_ROLES]
                if not targets:
                    MafiaEngine.cast_vote(game, player.user_id, None)
                    continue

                valid_ids = {candidate.user_id for candidate in targets}
                decided, ai_target, note = ai_votes.get(user_id, (False, None, None))
                self._record_ai_note(game, user_id, note)
                if decided:
                    if ai_target is None:
                        MafiaEngine.cast_vote(game, player.user_id, None)
                        continue
                    if ai_target.user_id in valid_ids:
                        MafiaEngine.cast_vote(game, player.user_id, ai_target.user_id)
                        continue

                target = self.bot_discussion_target(game, player, game.discussion_focus or "evidence")
                results = known_results(game, player.user_id)
                informed = target is not None and results.get(target.name) in _MAFIA_RESULTS
                tally = Counter(vote for vote in game.votes.values() if vote is not None)
                if not informed and tally and seeded_rng(game, "vote", player.user_id).random() < 0.6:  # noqa: PLR2004
                    leader_id = tally.most_common(1)[0][0]
                    target = next((candidate for candidate in targets if candidate.user_id == leader_id), target)
                if target is None or target not in targets:
                    target = seeded_rng(game, "fallback", player.user_id).choice(targets)
                MafiaEngine.cast_vote(game, player.user_id, target.user_id)
            self.signal_phase_if_ready(game)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Mafia(bot))
