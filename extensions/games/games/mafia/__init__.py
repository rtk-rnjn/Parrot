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

from core.utils.paginator import PaginationLayout
from core.utils.views import NoticeLayout

from .ai import BotViewSnapshot, MafiaAI, build_public_snapshot, build_snapshot
from .constants import BOT_DISCUSSION_FOCI, BOT_EMOJI, BOT_NAMES, PHASE_COLOURS, PHASE_EMOJI, ROLE_EMOJI, TEAM_COLOURS, TEAM_EMOJI, WINNER_STYLES
from .engine import MAFIA_ROLES, ROLE_DEFINITIONS, Elimination, GameConfig, GameState, MafiaEngine, Phase, PlayerState, Role, Team
from .moderator import MafiaModerator
from .views import AccuseView, MafiaStatusView, NightActionView, TutorialView, content_layout, make_button

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)

_MAFIA_RESULTS = frozenset({"Mafia", "Godfather", "Consigliere"})
_RESULT_RE = re.compile(r"^(?:Detective|Consigliere|Peeping-Tom) result for (?P<name>.+): (?:appears )?(?P<result>[^:]+)\.$")
_MAX_DAY_CHAT_ENTRIES = 40
_MAX_AI_NOTES_PER_BOT = 8
_ROLES_PER_PAGE = 4
_AI_REPLY_PHASES = frozenset({Phase.DAY, Phase.ACCUSATION, Phase.DEFENSE})
_ADDRESSED_COOLDOWN_SECONDS = 2.5
_AMBIENT_ROUNDS = 6
_LOG_CHAR_BUDGET = 3300
_BOT_CHAT_RE = re.compile(rf"^{re.escape(BOT_EMOJI)} \*\*(?P<name>.+?):\*\*")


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
    key = ":".join((game.game_id, str(game.night_number), str(game.day_number), str(game.trials_today), *map(str, parts)))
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
        Phase.NIGHT: "It is nighttime. Eligible roles submit private actions; Mafia attackers must agree unanimously.",
        Phase.DAY: "Discuss what happened during the night. Share suspicions, defend yourself, and compare leads.",
        Phase.ACCUSATION: "Press **Accuse** to put a suspect on trial. Another living player must **Second** the accusation.",
        Phase.DEFENSE: "The accuser makes their case and the accused defends themselves in chat before the trial vote.",
        Phase.VOTING: "Vote **Guilty** or **Not Guilty** on the accused player. Everyone alive votes; a revealed Mayor counts double.",
        Phase.EXECUTION: "The verdict is being carried out. Please wait for the outcome.",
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
        if game is None or game.phase not in _AI_REPLY_PHASES:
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
        living_bots = [candidate for candidate in game.alive_players if candidate.is_bot]
        if not living_bots:
            return

        # Bots always answer when called out by name or when someone replies to one of their messages.
        addressed = [bot_player for bot_player in living_bots if re.search(rf"\b{re.escape(bot_player.name)}\b", content, re.IGNORECASE)]
        replied_to = self._replied_bot(message, living_bots)
        if replied_to is not None and replied_to not in addressed:
            addressed.insert(0, replied_to)
        now = time.monotonic()
        cooldown = _ADDRESSED_COOLDOWN_SECONDS if addressed else game.config.ai_reply_cooldown_seconds
        if now - game.last_ai_reply_at < cooldown:
            return

        game.last_ai_reply_at = now
        rng = seeded_rng(game, "reply", len(game.day_chat))
        responders = addressed[:2] or [rng.choice(living_bots)]
        others = [candidate for candidate in living_bots if candidate not in responders]
        if others and len(responders) < 2 and rng.random() < 0.4:  # noqa: PLR2004
            responders.append(rng.choice(others))
        latest = (player.name, " ".join(content.split())[:240].replace("<", "(").replace(">", ")"))
        task = asyncio.create_task(
            self._ai_react_to_chat(game, token, [responder.user_id for responder in responders], latest),
            name=f"mafia-ai-reply:{game.game_id}",
        )
        self._reactive_tasks.add(task)
        task.add_done_callback(self._reactive_tasks.discard)

    @staticmethod
    def _replied_bot(message: discord.Message, living_bots: list[PlayerState]) -> PlayerState | None:
        """Return the bot whose chat line this message is a Discord reply to, if any."""
        resolved = message.reference.resolved if message.reference is not None else None
        if not isinstance(resolved, discord.Message):
            return None
        chat_message_match = _BOT_CHAT_RE.match(resolved.content)
        if chat_message_match is None:
            return None
        return next((bot_player for bot_player in living_bots if bot_player.name == chat_message_match["name"]), None)

    async def _ai_react_to_chat(self, game: GameState, token: int, bot_ids: list[int], latest: tuple[str, str] | None) -> None:
        """Let one or two bots talk. ``latest`` is the human message to answer, or None for an unprompted follow-up."""
        try:
            snapshots: list[BotViewSnapshot] = []
            async with game.lock:
                if token != game.phase_token or game.phase not in _AI_REPLY_PHASES:
                    return
                public = build_public_snapshot(game)
                focus = game.discussion_focus or "evidence"
                for bot_id in bot_ids:
                    speaker = game.players.get(bot_id)
                    if speaker is None or not speaker.alive or not speaker.is_bot:
                        continue
                    snapshot = build_snapshot(game, speaker, public=public)
                    if snapshot is not None:
                        snapshots.append(snapshot)
            if not snapshots:
                return
            focus_text = next((description for value, _, description in BOT_DISCUSSION_FOCI if value == focus), "the available clues")
            kind = "day_reply" if latest is not None else "day_ambient"
            lines = await self.ai.generate_day_round(snapshots, focus_text, kind=kind, latest=latest)
            names = {snapshot.bot_id: snapshot.bot_name for snapshot in snapshots}
            for bot_id, reply, note in lines:
                async with game.lock:
                    if token != game.phase_token or game.phase not in _AI_REPLY_PHASES:
                        return
                    self._record_ai_note(game, bot_id, note)
                    self._record_day_chat(game, names[bot_id], reply)
                await self.send_bot_chat(game, names[bot_id], reply)
                await asyncio.sleep(game.config.bot_action_delay_seconds)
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
        game = GameState(
            uuid.uuid4().hex,
            ctx.guild.id,
            ctx.channel.id,
            ctx.author.id,
            config,
            phase_ends_unix=int(time.time() + config.lobby_seconds),
        )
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
        await self.announce_role_assignment(game)

    async def announce_role_assignment(self, game: GameState) -> None:
        await self.announce(game, MafiaModerator.role_assignment_start())

    @mafia.group(name="ai", invoke_without_command=True)
    async def ai_diagnostics(self, ctx: commands.Context[Bot]) -> None:
        """Inspect Gemini AI status, rate limits, token usage, and recent network calls."""
        ai = self.ai
        lines = [
            f"**Status:** {ai.status_badge()}",
            f"**Model:** `{ai.config.model}`",
            f"**RPM (last 60s):** {ai.rpm_used}/{ai.config.rpm_limit}",
            f"**Calls:** {ai.total_calls} total \N{MIDDLE DOT} {ai.success_calls} ok \N{MIDDLE DOT} {ai.rate_limited_calls} rate-limited \N{MIDDLE DOT} {ai.skipped_calls} skipped \N{MIDDLE DOT} {ai.error_calls} errors",
            f"**Tokens:** {ai.total_prompt_tokens:,} in / {ai.total_output_tokens:,} out",
        ]
        if ai.cooldown_remaining > 0:
            lines.append(f"**429 Cooldown:** ends <t:{int(time.time() + ai.cooldown_remaining)}:R>")
        if ai.recent_calls:
            log_lines = []
            for rec in reversed(ai.recent_calls):
                tok = f" ({rec.prompt_tokens}/{rec.output_tokens} tok)" if rec.prompt_tokens is not None else ""
                http = f" HTTP {rec.http_status}" if rec.http_status is not None else ""
                extra = f" - {rec.detail}" if rec.detail else ""
                log_lines.append(f"<t:{rec.timestamp_unix}:R> `{rec.kind}` **{rec.status}**{http} `{rec.latency_ms:.0f}ms`{tok}{extra}")
            lines.append("\n**Recent network calls**\n" + "\n".join(log_lines[:10]))
        else:
            lines.append("\n**Recent network calls**\nNo Gemini API calls made yet. Run `mafia ai ping` to test connectivity.")

        colour = 0x2ECC71 if ai.enabled and ai.cooldown_remaining == 0 else 0xE67E22
        view = content_layout(
            f"{BOT_EMOJI} Mafia AI Diagnostics",
            "\n".join(lines),
            colour,
            footer="Use `mafia ai ping` to run a live Gemini API connectivity check.",
        )
        await ctx.reply(view=view)

    @ai_diagnostics.command(name="ping")
    async def ai_ping(self, ctx: commands.Context[Bot]) -> None:
        """Send a live test request to Google's Gemini API and report latency/status."""
        record = await self.ai.ping()
        http = f"HTTP {record.http_status}" if record.http_status is not None else "no HTTP response"
        tok = f" \N{MIDDLE DOT} tokens {record.prompt_tokens}/{record.output_tokens}" if record.prompt_tokens is not None else ""
        detail = f"\n**Detail:** {record.detail}" if record.detail else ""
        text = f"**Result:** {record.status} ({http}) in `{record.latency_ms:.0f}ms`{tok}\n**Model:** `{record.model}`{detail}"
        if record.status == "OK":
            await ctx.reply(view=NoticeLayout.success(text, title="Gemini AI Ping"))
        else:
            await ctx.reply(view=NoticeLayout.warning(text, title="Gemini AI Ping"))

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
                await self.announce(game, MafiaModerator.player_left(member.display_name))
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
        if ctx.interaction is None:
            await self.send_notice(ctx, "Roles are never sent by DM. Press **My Role** on the game panel to see yours privately.")
            return
        avatar_url = ctx.author.display_avatar.url
        view = self.track_view(game.game_id, self.role_view(game, player, avatar_url=avatar_url))
        await ctx.reply(view=view, ephemeral=True)

    @mafia.command(name="guide")
    async def guide(self, ctx: commands.Context[Bot]) -> None:
        """Read the Mafia introduction and basic rules."""
        view = content_layout(
            "\N{PERFORMING ARTS} Mafia Guide",
            (
                "Mafia is a team-based social deduction game. The Mafia secretly removes players at night; "
                "the Town discusses, accuses, puts suspects on trial, and votes Guilty or Not Guilty.\n\n"
                "**Night:** eligible roles submit private actions. Mafia attackers must agree unanimously.\n"
                "**Day:** the Moderator only reports who died (never roles or causes) and players debate.\n"
                "**Accusation & Defense:** accuse a suspect, get a second, hear both sides.\n"
                "**Trial Voting:** everyone alive votes Guilty or Not Guilty. Acquittals start another accusation round.\n\n"
                "Town wins when Mafia and Serial Killer threats are gone. Mafia wins at parity. The Jester wins if voted Guilty."
            ),
            PHASE_COLOURS[Phase.DAY.value],
            footer="Play solo with `mafia solo`, or use `mafia tutorial` for a guided walkthrough.",
        )
        await ctx.reply(view=view)

    @mafia.command(name="tutorial")
    async def tutorial(self, ctx: commands.Context[Bot]) -> None:
        """Open the interactive Mafia tutorial."""
        game = self._game_for_user(ctx)
        game_key = game.game_id if game else f"guild:{ctx.guild.id}" if ctx.guild else "dm"
        key = (game_key, ctx.author.id)
        view = TutorialView(self, key, ctx.author.id)
        if game is not None:
            self.track_view(game.game_id, view)
        await ctx.reply(view=view)

    @mafia.command(name="rules")
    async def rules(self, ctx: commands.Context[Bot]) -> None:
        """View game rules and role mechanics."""
        body = (
            "**Night & Unanimity**\nAll living Mafia attackers must choose the same target or their kill is forfeited. "
            "The Doctor saves one player (including themselves). The Jailer can roleblock one player once per game.\n\n"
            "**Detective**\nThe Detective gets investigations equal to the starting Mafia count. Results are private (the Godfather appears Town), "
            "so the Detective has to convince the Town without proof.\n\n"
            "**Hard Mode**\nThe Moderator only announces who died. Roles, causes of death, saves and kills stay secret until the game ends.\n\n"
            "**Accusation, Defense & Trial**\nAfter Day discussion, any living player may accuse a suspect (unless protected that day). "
            "Another player must **Second** it to trigger Defense and a **Guilty / Not Guilty** trial vote. "
            "Everyone alive votes; a revealed Mayor counts double. Not Guilty spares the accused and opens another accusation round.\n\n"
            "**Extra Roles**\n**Vigilante** has 1 shot and dies of guilt if they shoot non-Mafia. **Grandma** cannot be killed at night and "
            "counter-kills any night visitor. **Informant** privately knows who the Mafia are. **Cupid** binds 2 Lovers on Night 1 (if one dies, "
            "the other dies of heartbreak). **Peeping-Tom** learns exact roles at night, but peeking on Mafia or their target alerts the Mafia. "
            "**Jester** wins if voted Guilty."
        )
        await ctx.reply(view=content_layout("\N{SCROLL} Mafia Rules", body, PHASE_COLOURS[Phase.VOTING.value]))

    @mafia.command(name="roles")
    async def roles(self, ctx: commands.Context[Bot]) -> None:
        """View the public role encyclopedia."""
        await self.roles_view(ctx.author).start(ctx)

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
        now_unix = time.time()
        previous_phase = game.phase
        if previous_phase != Phase.GAME_OVER:
            game.phase_durations[previous_phase] += max(0, now - game.phase_started_at)
        if phase == Phase.NIGHT:
            if previous_phase == Phase.ROLE_ASSIGNMENT:
                game.overall_started_at = now
                game.overall_started_unix = int(now_unix)
            game.night_number += 1
            game.accuser_id = None
            game.accused_id = None
            game.seconder_id = None
            game.trials_today = 0
        elif phase == Phase.DAY:
            game.day_number += 1
            game.discussion_focus = None
            game.discussion_event = asyncio.Event()
            game.skip_discussion_votes.clear()
            game.last_ai_reply_at = 0.0
            game.trials_today = 0
        elif phase == Phase.ACCUSATION:
            game.accuser_id = None
            game.accused_id = None
            game.seconder_id = None
            if previous_phase == Phase.DAY:
                game.trials_today = 0
        elif phase == Phase.DEFENSE:
            game.skip_discussion_votes.clear()
        elif phase == Phase.VOTING:
            game.trial_votes.clear()
        game.night_passed.clear()
        game.phase = phase
        game.phase_started_at = now
        duration = game.config.duration_for(phase)
        game.phase_ends_unix = int(now_unix + duration) if duration > 0 else None
        game.phase_event = asyncio.Event()
        game.phase_counts[phase] += 1
        game.phase_token += 1
        self._schedule_phase(game)
        if phase in {Phase.NIGHT, Phase.DAY, Phase.ACCUSATION, Phase.DEFENSE, Phase.VOTING}:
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
                    announcement = MafiaModerator.lobby_expired()
                elif game.phase == Phase.ROLE_ASSIGNMENT:
                    self.change_phase_locked(game, Phase.NIGHT)
                    announcement = MafiaModerator.night_start(game)
                elif game.phase == Phase.NIGHT:
                    outcome = MafiaEngine.resolve_night(game)
                    eliminated_players = outcome.eliminations
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self.finish_locked(game, winner, winner_ids)
                    else:
                        self.change_phase_locked(game, Phase.DAY)
                        announcement = MafiaModerator.dawn_report(game, outcome)
                elif game.phase == Phase.DAY:
                    self.change_phase_locked(game, Phase.ACCUSATION)
                    announcement = MafiaModerator.accusation_open(game)
                elif game.phase == Phase.ACCUSATION:
                    accused = game.players.get(game.accused_id) if game.accused_id is not None else None
                    accuser = game.players.get(game.accuser_id) if game.accuser_id is not None else None
                    seconder = game.players.get(game.seconder_id) if game.seconder_id is not None else None
                    if accused is not None and accused.alive and accuser is not None and seconder is not None:
                        self.change_phase_locked(game, Phase.DEFENSE)
                        announcement = MafiaModerator.defense_open(accuser, accused, seconder)
                    else:
                        announcement = MafiaModerator.accusation_lapsed(game)
                        self.change_phase_locked(game, Phase.NIGHT)
                        announcement += "\n\n" + MafiaModerator.night_start(game)
                elif game.phase == Phase.DEFENSE:
                    accused = game.players.get(game.accused_id) if game.accused_id is not None else None
                    if accused is not None and accused.alive:
                        self.change_phase_locked(game, Phase.VOTING)
                        announcement = MafiaModerator.voting_open(game, accused)
                    else:
                        self.change_phase_locked(game, Phase.NIGHT)
                        announcement = "The trial was cancelled.\n\n" + MafiaModerator.night_start(game)
                elif game.phase == Phase.VOTING:
                    accused = game.players.get(game.accused_id) if game.accused_id is not None else None
                    guilty, guilty_votes, not_guilty_votes, _ = MafiaEngine.resolve_trial_vote(game)
                    verdict_text = MafiaModerator.trial_verdict(
                        game,
                        accused,
                        guilty=guilty,
                        guilty_votes=guilty_votes,
                        not_guilty_votes=not_guilty_votes,
                    )
                    if guilty and game.accused_id is not None:
                        game.pending_execution = game.accused_id
                        self.change_phase_locked(game, Phase.EXECUTION)
                        announcement = verdict_text
                    else:
                        game.trials_today += 1
                        if game.trials_today < game.config.max_trials_per_day:
                            self.change_phase_locked(game, Phase.ACCUSATION)
                            announcement = MafiaModerator.accusation_open(game, after_acquittal=True, verdict_summary=verdict_text)
                        else:
                            self.change_phase_locked(game, Phase.NIGHT)
                            announcement = f"{verdict_text}\nThe daily trial limit has been reached.\n\n{MafiaModerator.night_start(game)}"
                elif game.phase == Phase.EXECUTION:
                    eliminations, _ = MafiaEngine.execute_pending(game)
                    eliminated_players = eliminations
                    exec_report = MafiaModerator.execution_report(game, eliminations)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self.finish_locked(game, winner, winner_ids)
                    else:
                        self.change_phase_locked(game, Phase.NIGHT)
                        announcement = f"{exec_report}\n\n{MafiaModerator.night_start(game)}"
            for elimination in eliminated_players:
                await self._send_contextual_dm(
                    elimination.user_id,
                    "You have been eliminated. You can no longer vote or perform abilities; you may watch the remaining game.",
                )
            if game.phase == Phase.GAME_OVER:
                await self.present_finished(game)
            elif announcement:
                if game.phase == Phase.VOTING:
                    await self._replace_voting_announcement(game, announcement)
                    await self.repost_game_message(game)
                else:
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
        game.phase_ends_unix = None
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

    async def _resolve_channel(self, channel_id: int) -> discord.abc.Messageable | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(channel_id)
        return channel if isinstance(channel, discord.abc.Messageable) else None

    async def update_game_message(self, game: GameState) -> None:
        message = game.status_message
        if isinstance(message, (discord.Message, discord.PartialMessage)):
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await message.edit(view=self.status_view(game))

    async def repost_game_message(self, game: GameState) -> None:
        """Delete the old status panel and post a fresh one at the bottom of the channel."""
        old_message = game.status_message
        if isinstance(old_message, (discord.Message, discord.PartialMessage)):
            with contextlib.suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await old_message.delete()
        channel = await self._resolve_channel(game.channel_id)
        if channel is None:
            return
        with contextlib.suppress(discord.HTTPException):
            sent = await channel.send(view=self.status_view(game))
            if hasattr(channel, "get_partial_message"):
                game.status_message = channel.get_partial_message(sent.id)  # pyright: ignore[reportAttributeAccessIssue]
            else:
                game.status_message = sent

    async def _replace_voting_announcement(self, game: GameState, text: str) -> None:
        """Delete the previous Mafia Voting embed (if any) and send a fresh one."""
        old_voting = game.voting_message
        if isinstance(old_voting, (discord.Message, discord.PartialMessage)):
            with contextlib.suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await old_voting.delete()
            game.voting_message = None

        game.public_history.append(text)
        channel = await self._resolve_channel(game.channel_id)
        if channel is None:
            return
        with contextlib.suppress(discord.HTTPException):
            title = f"{PHASE_EMOJI[game.phase.value]} Mafia \N{MIDDLE DOT} {game.phase.value}"
            sent = await channel.send(
                view=content_layout(title, text, PHASE_COLOURS[game.phase.value]),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            if hasattr(channel, "get_partial_message"):
                game.voting_message = channel.get_partial_message(sent.id)  # pyright: ignore[reportAttributeAccessIssue]

    async def send_bot_chat(self, game: GameState, speaker_name: str, text: str) -> None:
        """Send a bot Day/Defense message as plain text (no embed/container)."""
        game.public_history.append(f"{speaker_name}: {text}")
        channel = await self._resolve_channel(game.channel_id)
        if channel is None:
            return
        with contextlib.suppress(discord.HTTPException):
            await channel.send(
                f"{BOT_EMOJI} **{speaker_name}:** {text}",
                allowed_mentions=discord.AllowedMentions.none(),
            )

    async def send_log(self, interaction: discord.Interaction, game_id: str) -> None:
        """Show the public game log (newest entries that fit) in a private, ephemeral message."""
        game = self.games.get(game_id)
        if game is None or not game.public_history:
            await self.send_notice(interaction, "There are no game logs yet.")
            return
        budget = _LOG_CHAR_BUDGET
        chunks: list[str] = []
        for entry in reversed(game.public_history):
            if len(entry) > budget:
                if not chunks:
                    chunks.append(entry[: budget - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}")
                break
            chunks.append(entry)
            budget -= len(entry) + 2
        view = content_layout(
            "\N{SCROLL} Game Log",
            "\n\n".join(reversed(chunks)),
            PHASE_COLOURS[game.phase.value],
            footer=f"Oldest to newest \N{MIDDLE DOT} showing {len(chunks)}/{len(game.public_history)} entries",
            timeout=300,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    async def present_finished(self, game: GameState) -> None:
        if isinstance(game.voting_message, (discord.Message, discord.PartialMessage)):
            with contextlib.suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await game.voting_message.delete()
            game.voting_message = None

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

    async def _send_contextual_dm(self, user_id: int, text: str) -> None:
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(view=NoticeLayout.warning(text, title="\N{SKULL AND CROSSBONES} Mafia Update"))

    async def announce(self, game: GameState, text: str) -> None:
        game.public_history.append(text)
        channel = await self._resolve_channel(game.channel_id)
        if channel is not None:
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

    def status_content(self, game: GameState) -> tuple[str, str, int]:  # noqa: PLR0912
        alive_count = sum(player.alive for player in game.players.values())
        roster = "\n".join(
            f"{'\N{LARGE GREEN CIRCLE}' if player.alive else '\N{SKULL}'} {self._player_label(player)}" for player in game.players.values()
        )
        phase_timer = f"<t:{game.phase_ends_unix}:R>" if game.phase_ends_unix is not None else duration_text(game.phase_remaining)
        if game.phase == Phase.LOBBY:
            body = (
                f"**Roster \N{MIDDLE DOT} {len(game.players)}/{game.config.maximum_players}** (minimum {game.config.minimum_players})\n"
                f"{roster}\n\n**Host:** <@{game.host_id}>\n"
                f"**Lobby closes:** {phase_timer}\n"
                f"**Bot AI:** {self.ai.status_badge()}"
            )
            return f"{PHASE_EMOJI[game.phase.value]} Mafia Lobby", body, PHASE_COLOURS[game.phase.value]

        title = f"{PHASE_EMOJI[game.phase.value]} Mafia \N{MIDDLE DOT} {game.phase.value}"
        if game.phase == Phase.NIGHT:
            title += f" {game.night_number}"
        elif game.phase in {Phase.DAY, Phase.ACCUSATION, Phase.DEFENSE, Phase.VOTING}:
            title += f" (Day {game.day_number})"
        game_time = f"<t:{game.overall_started_unix}:R>" if game.overall_started_unix is not None else duration_text(game.active_duration)
        details = [
            phase_context(game.phase),
            f"\n**Alive:** {alive_count}/{len(game.players)}",
            f"**Phase timer:** {phase_timer}",
            f"**Game time:** {game_time}",
            f"**Bot AI:** {self.ai.status_badge()}",
        ]
        if game.revealed_mayor_id is not None and game.revealed_mayor_id in game.players and game.players[game.revealed_mayor_id].alive:
            details.append(f"**Revealed Mayor:** {self._player_label(game.players[game.revealed_mayor_id])} (2x trial vote)")
        if (
            game.phase in {Phase.DAY, Phase.ACCUSATION, Phase.DEFENSE, Phase.VOTING}
            and game.immune_from_vote_id is not None
            and game.immune_from_vote_id in game.players
            and game.players[game.immune_from_vote_id].alive
        ):
            details.append(f"**Protected today:** {self._player_label(game.players[game.immune_from_vote_id])}")

        if game.phase == Phase.DAY:
            humans = sum(player.alive and not player.is_bot for player in game.players.values())
            required = humans // 2 + 1
            details.append(f"**Skip discussion:** {len(game.skip_discussion_votes)}/{required} human votes")
        elif game.phase == Phase.ACCUSATION:
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            accuser = game.players.get(game.accuser_id) if game.accuser_id is not None else None
            if accused and accuser:
                details.append(f"**Pending accusation:** {self._player_label(accuser)} accused {self._player_label(accused)} (awaiting a second)")
            else:
                details.append(f"**Trial round:** {game.trials_today + 1}/{game.config.max_trials_per_day} \N{MIDDLE DOT} No accusation yet")
        elif game.phase == Phase.DEFENSE:
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            accuser = game.players.get(game.accuser_id) if game.accuser_id is not None else None
            seconder = game.players.get(game.seconder_id) if game.seconder_id is not None else None
            if accused and accuser:
                sec_text = f", seconded by {self._player_label(seconder)}" if seconder else ""
                details.append(f"**On trial:** {self._player_label(accused)} (accused by {self._player_label(accuser)}{sec_text})")
        elif game.phase == Phase.VOTING:
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            if accused:
                details.append(f"**On trial:** {self._player_label(accused)}")
            details.append(f"**Trial votes cast:** {len(game.trial_votes)}/{alive_count}")

        details.append(f"\n**Living players**\n{roster}")
        return title, "\n".join(details), PHASE_COLOURS[game.phase.value]

    def _player_label(self, player: PlayerState) -> str:
        return f"{BOT_EMOJI} **{player.name}**" if player.is_bot else f"<@{player.user_id}>"

    def role_view(self, game: GameState, player: PlayerState, *, avatar_url: str | None = None) -> discord.ui.LayoutView:
        if player.role is None:
            return content_layout("Role not assigned", "Your role is not available yet.", PHASE_COLOURS[Phase.ROLE_ASSIGNMENT.value])
        definition = ROLE_DEFINITIONS[player.role]
        ability = (
            definition.how
            if definition.ability or player.role in {Role.MAYOR, Role.GRANDMA, Role.INFORMANT}
            else "No night ability; take part in discussion, accusations, and voting."
        )
        lines = [
            f"**Team:** {TEAM_EMOJI[definition.team.value]} {definition.team.value}",
            f"**Objective:** {definition.objective}",
            f"**Ability \N{MIDDLE DOT} {definition.when}:** {ability}",
            f"**Restrictions:** {definition.restrictions}",
        ]
        max_uses = MafiaEngine.max_uses_for(game, player)
        if max_uses is not None:
            remaining = max(0, max_uses - player.ability_uses)
            lines.append(f"**Remaining uses:** {remaining}/{max_uses}")
        if definition.team == Team.MAFIA:
            teammates = [candidate for candidate in game.alive_players if candidate.user_id != player.user_id and candidate.role in MAFIA_ROLES]
            lines.append("**Mafia teammates:** " + (", ".join(self._player_label(candidate) for candidate in teammates) or "None"))
        elif player.role == Role.INFORMANT:
            known_mafia = [candidate for candidate in game.alive_players if candidate.role in MAFIA_ROLES]
            lines.append("**Known Mafia (Informant intel):** " + (", ".join(self._player_label(candidate) for candidate in known_mafia) or "None"))
        if game.lovers is not None and player.user_id in game.lovers:
            partner_id = game.lovers[1] if game.lovers[0] == player.user_id else game.lovers[0]
            partner = game.players.get(partner_id)
            if partner is not None:
                lines.append(f"**Secret Lover:** {self._player_label(partner)} (if one of you dies, the other dies of a broken heart)")
        results = game.private_results.get(player.user_id, [])
        if results:
            lines.append("**Private results**\n" + "\n".join(results[-5:]))
        row_buttons: list[discord.ui.Button] = []
        if definition.ability:
            row_buttons.append(
                make_button(
                    "Night Action",
                    "\N{CRESCENT MOON}",
                    discord.ButtonStyle.primary,
                    lambda interaction: self.open_night_action(interaction, game.game_id, player.user_id),
                )
            )
        if (
            player.role == Role.MAYOR
            and player.alive
            and game.revealed_mayor_id != player.user_id
            and game.phase not in {Phase.LOBBY, Phase.GAME_OVER}
        ):
            row_buttons.append(
                make_button(
                    "Reveal as Mayor",
                    "\N{CLASSICAL BUILDING}\N{VARIATION SELECTOR-16}",
                    discord.ButtonStyle.success,
                    lambda interaction: self.reveal_mayor_action(interaction, game.game_id),
                )
            )
        buttons = (discord.ui.ActionRow(*row_buttons),) if row_buttons else ()
        return content_layout(
            f"{ROLE_EMOJI[player.role.value]} Your Role \N{MIDDLE DOT} {player.role.value}",
            "\n\n".join(lines),
            TEAM_COLOURS[definition.team.value],
            footer="Private role panel \N{MIDDLE DOT} use `mafia role` to reopen",
            thumbnail_url=avatar_url,
            rows=buttons,
            timeout=300,
        )

    def roles_view(
        self,
        author: discord.User | discord.Member,
        *,
        hide_quit_button: bool = False,
    ) -> PaginationLayout:
        pages: list[list[discord.ui.Item]] = []
        passive_roles = {Role.MAYOR, Role.GRANDMA, Role.INFORMANT, Role.JESTER}
        for team in Team:
            entries = []
            for role, definition in ROLE_DEFINITIONS.items():
                if definition.team != team:
                    continue
                ability = definition.how if definition.ability or role in passive_roles else "No special ability."
                entries.append(
                    f"{ROLE_EMOJI[role.value]} **{role.value}** \N{MIDDLE DOT} {definition.objective}\n-# {ability} {definition.restrictions}"
                )
            chunks = list(discord.utils.as_chunks(entries, _ROLES_PER_PAGE))
            for index, chunk in enumerate(chunks, start=1):
                suffix = f" ({index}/{len(chunks)})" if len(chunks) > 1 else ""
                heading = f"### {TEAM_EMOJI[team.value]} {team.value}{suffix}"
                pages.append([discord.ui.TextDisplay(f"{heading}\n\n" + "\n\n".join(chunk))])

        view = PaginationLayout(
            author,
            header=discord.ui.TextDisplay("## \N{SCROLL} Mafia Role Encyclopedia"),
            footer=discord.ui.TextDisplay("-# Public role reference \N{MIDDLE DOT} no assignments are shown."),
            items=pages,
            hide_quit_button=hide_quit_button,
            timeout=180.0,
        )
        view.container.accent_colour = discord.Colour(PHASE_COLOURS[Phase.ROLE_ASSIGNMENT.value])
        return view

    def results_view(self, game: GameState) -> discord.ui.LayoutView:
        mafia_eliminated = sum(record.role in MAFIA_ROLES for record in game.eliminations)
        mafia_total = sum(player.role in MAFIA_ROLES for player in game.players.values())
        survivors = [self._player_label(player) for player in game.alive_players]
        winners = [self._player_label(game.players[user_id]) for user_id in sorted(game.winner_ids) if user_id in game.players]
        role_counts = Counter(player.role.value for player in game.players.values() if player.role is not None)
        role_distribution = ", ".join(f"{role} x{count}" for role, count in sorted(role_counts.items())) or "No roles assigned"
        lovers_line = ""
        if game.lovers is not None and game.lovers[0] in game.players and game.lovers[1] in game.players:
            lovers_line = (
                f"\n**Cupid's Lovers:** {self._player_label(game.players[game.lovers[0]])} "
                f"\N{HEART WITH ARROW} {self._player_label(game.players[game.lovers[1]])}"
            )
        history = []
        for record in game.eliminations:
            line = f"{record.name} \N{MIDDLE DOT} {record.phase.value}"
            if record.role is not None:
                line += f" \N{MIDDLE DOT} {ROLE_EMOJI[record.role.value]} {record.role.value}"
            history.append(line)
        history_text = "\n".join(history) or "No eliminations"
        final_roles = "\n".join(
            f"{ROLE_EMOJI[player.role.value]} {self._player_label(player)} \N{MIDDLE DOT} {player.role.value}"
            for player in game.players.values()
            if player.role is not None
        )
        body = (
            f"**Winner:** {game.winner or 'Unknown'}\n"
            f"**Ruling:** {MafiaModerator.victory_reason(game)}\n"
            f"**Winning players:** {', '.join(winners) or 'None'}\n"
            f"**Duration:** {duration_text(game.active_duration)} \N{MIDDLE DOT} Lobby {duration_text(game.lobby_duration)}\n"
            f"**Players:** {len(game.players)} \N{MIDDLE DOT} **Days/Nights:** {game.phase_counts[Phase.DAY]}/{game.phase_counts[Phase.NIGHT]}\n"
            f"**Trial votes:** {game.total_votes_cast} \N{MIDDLE DOT} **Mafia eliminated:** {mafia_eliminated}/{mafia_total}\n"
            f"**Survivors:** {', '.join(survivors) or 'None'}{lovers_line}\n\n"
            f"**Final roles**\n{final_roles}\n\n"
            f"**Role distribution:** {role_distribution}\n\n"
            f"**Elimination history**\n{history_text}\n\n"
            f"**Phase time**\nLobby {duration_text(game.phase_durations[Phase.LOBBY])} \N{MIDDLE DOT} "
            f"Roles {duration_text(game.phase_durations[Phase.ROLE_ASSIGNMENT])} \N{MIDDLE DOT} Night {duration_text(game.phase_durations[Phase.NIGHT])}\n"
            f"Day {duration_text(game.phase_durations[Phase.DAY])} \N{MIDDLE DOT} Accusation {duration_text(game.phase_durations[Phase.ACCUSATION])} \N{MIDDLE DOT} "
            f"Defense {duration_text(game.phase_durations[Phase.DEFENSE])}\n"
            f"Voting {duration_text(game.phase_durations[Phase.VOTING])} \N{MIDDLE DOT} Execution {duration_text(game.phase_durations[Phase.EXECUTION])}"
        )
        emoji, colour = WINNER_STYLES.get(game.winner or "", ("\N{CHEQUERED FLAG}", PHASE_COLOURS[Phase.GAME_OVER.value]))
        return content_layout(f"{emoji} Mafia Game Over \N{MIDDLE DOT} {game.winner or 'No winner'}", body, colour)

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
        if ability is None or not targets or (ability == "cupid_link" and len(targets) < 2):  # noqa: PLR2004
            await self.send_notice(interaction, "You have no available night action.")
            return
        view = self.track_view(game_id, NightActionView(self, game_id, user_id, ability, targets))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def open_accuse_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        player = game.players.get(interaction.user.id) if game else None
        if game is None or game.phase != Phase.ACCUSATION or player is None or not player.alive or player.is_bot:
            await self.send_notice(interaction, "Only living human players can make an accusation right now.")
            return
        if game.accused_id is not None:
            await self.send_notice(interaction, "An accusation is already on the table; second it or wait.")
            return
        targets = MafiaEngine.valid_accuse_targets(game, player.user_id)
        if not targets:
            await self.send_notice(interaction, "There are no valid players to accuse right now.")
            return
        view = self.track_view(game_id, AccuseView(self, game_id, player.user_id, targets))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def process_accusation(self, interaction: discord.Interaction, game_id: str, target_id: int) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                MafiaEngine.accuse(game, interaction.user.id, target_id)
                accuser = game.players[interaction.user.id]
                accused = game.players[target_id]
                token = game.phase_token
                has_bots = any(p.is_bot and p.alive and p.user_id not in {accuser.user_id, accused.user_id} for p in game.alive_players)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        await self.send_notice(interaction, f"You accused **{accused.name}**. Waiting for another player to second it.")
        await self.announce(game, MafiaModerator.accusation_filed(accuser, accused))
        await self.update_game_message(game)
        if has_bots:
            task = asyncio.create_task(self._bot_consider_second(game, token), name=f"mafia-bot-second:{game.game_id}")
            self._reactive_tasks.add(task)
            task.add_done_callback(self._reactive_tasks.discard)

    async def process_second_accusation(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                MafiaEngine.second_accusation(game, interaction.user.id)
                seconder = game.players[interaction.user.id]
                accused = game.players[game.accused_id] if game.accused_id is not None else None
                self.signal_phase_if_ready(game)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        if accused is not None:
            await self.send_notice(interaction, f"You seconded the accusation against **{accused.name}**.")
            await self.announce(game, MafiaModerator.accusation_seconded(seconder, accused))
        await self.update_game_message(game)

    async def submit_skip_defense(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None or game.phase != Phase.DEFENSE:
            await self.send_notice(interaction, "Defense is not currently open.")
            return
        player = game.players.get(interaction.user.id)
        if player is None or not player.alive or player.is_bot:
            await self.send_notice(interaction, "Only living human players can vote to proceed to voting.")
            return
        async with game.lock:
            game.skip_discussion_votes.add(player.user_id)
            required = sum(candidate.alive and not candidate.is_bot for candidate in game.players.values()) // 2 + 1
            if len(game.skip_discussion_votes) >= required:
                game.phase_event.set()
        await self.send_notice(interaction, "Your vote to proceed to trial voting was recorded.")
        await self.update_game_message(game)

    async def record_trial_vote(self, interaction: discord.Interaction, game_id: str, *, guilty: bool) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                MafiaEngine.cast_trial_vote(game, interaction.user.id, guilty=guilty)
                self.signal_phase_if_ready(game)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        verdict = "Guilty" if guilty else "Not Guilty"
        await self.send_notice(interaction, f"Your **{verdict}** vote was recorded. You can change it until voting closes.")
        if game.config.public_voting:
            await self.announce(game, f"**{interaction.user.display_name}** voted **{verdict}**.")
        await self.update_game_message(game)

    async def reveal_mayor_action(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None or game.phase in {Phase.LOBBY, Phase.GAME_OVER}:
            await self.send_notice(interaction, "You cannot reveal as Mayor right now.")
            return
        try:
            async with game.lock:
                MafiaEngine.reveal_mayor(game, interaction.user.id)
                mayor = game.players[interaction.user.id]
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        await self.send_notice(interaction, "You revealed yourself as the **Mayor**! Your trial vote now counts double.")
        await self.announce(game, MafiaModerator.mayor_revealed(mayor))
        await self.update_game_message(game)

    async def send_role_panel(self, interaction: discord.Interaction, game_id: str) -> None:
        game = self.games.get(game_id)
        player = game.players.get(interaction.user.id) if game else None
        if game is None or player is None or player.role is None:
            await self.send_notice(interaction, "You do not have a role in this game.")
            return
        view = self.track_view(game_id, self.role_view(game, player, avatar_url=interaction.user.display_avatar.url))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def process_night_action(
        self,
        interaction: discord.Interaction,
        game_id: str,
        target_id: int,
        *,
        secondary_target_id: int | None = None,
    ) -> None:
        game = self.games.get(game_id)
        if game is None:
            await self.send_notice(interaction, "This game has ended.")
            return
        try:
            async with game.lock:
                if interaction.user.id in game.night_actions:
                    msg = "You have already submitted your night action."
                    raise ValueError(msg)
                MafiaEngine.submit_night_action(game, interaction.user.id, target_id, secondary_target_id=secondary_target_id)
                self.signal_phase_if_ready(game)
        except ValueError as error:
            await self.send_notice(interaction, str(error))
            return
        await self.send_notice(interaction, "Your action was submitted privately.")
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
        elif game.phase == Phase.ACCUSATION:
            if game.accused_id is not None and game.seconder_id is not None:
                game.phase_event.set()
        elif game.phase == Phase.VOTING and all(player.user_id in game.trial_votes for player in game.alive_players):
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
            elif game.phase == Phase.ACCUSATION:
                await self.bot_accusation(game, token)
            elif game.phase == Phase.DEFENSE:
                await self.bot_defense_speeches(game, token)
            elif game.phase == Phase.VOTING:
                await self.bot_trial_votes(game, token)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _log.exception("Mafia bot turn failed for game %s", game.game_id)

    async def bot_night_actions(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
        human_mafia = [p for p in game.alive_players if not p.is_bot and p.role in {Role.MAFIA, Role.GODFATHER}]
        bot_mafia = [p for p in game.alive_players if p.is_bot and p.role in {Role.MAFIA, Role.GODFATHER}]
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
                if not targets or (ability == "cupid_link" and len(targets) < 2):  # noqa: PLR2004
                    game.night_passed.add(user_id)
                    continue

                valid_ids = {candidate.user_id for candidate in targets}
                decided, ai_target, ai_secondary, note = ai_choices.get(user_id, (False, None, None, None))
                self._record_ai_note(game, user_id, note)

                if ability == "cupid_link":
                    if (
                        decided
                        and ai_target is not None
                        and ai_secondary is not None
                        and ai_target.user_id in valid_ids
                        and ai_secondary.user_id in valid_ids
                        and ai_target.user_id != ai_secondary.user_id
                    ):
                        MafiaEngine.submit_night_action(game, user_id, ai_target.user_id, secondary_target_id=ai_secondary.user_id)
                    else:
                        pair = seeded_rng(game, "cupid", user_id).sample(targets, 2)
                        MafiaEngine.submit_night_action(game, user_id, pair[0].user_id, secondary_target_id=pair[1].user_id)
                    continue

                target: PlayerState | None = None
                if ability == "mafia_attack" and chosen_mafia_target in valid_ids:
                    # Enforce unanimity across Mafia attackers so bots do not accidentally forfeit.
                    target = next((candidate for candidate in targets if candidate.user_id == chosen_mafia_target), None)
                elif decided:
                    if ai_target is not None and ai_target.user_id in valid_ids:
                        target = ai_target
                    elif ai_target is None:
                        game.night_passed.add(user_id)
                        continue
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
    def bot_target(  # noqa: PLR0911, PLR0912
        game: GameState,
        player: PlayerState,
        targets: list[PlayerState],
        ability: str | None = None,
    ) -> PlayerState | None:
        """Pick a night target. ``None`` means the bot passes tonight."""
        rng = seeded_rng(game, "target", player.user_id)
        pool = sorted(targets, key=lambda target: target.user_id)
        results = known_results(game, player.user_id)
        if player.role in MAFIA_ROLES:
            pool = [target for target in pool if target.role not in MAFIA_ROLES] or pool
            # Prioritize a Peeping-Tom spotted by Mafia alert.
            for line in game.private_results.get(player.user_id, ()):
                if "Peeping-Tom" in line:
                    spotted = next((t for t in pool if t.name in line), None)
                    if spotted is not None:
                        return spotted

        if ability in {"investigate", "consigliere_investigate", "peep"}:
            return rng.choice([target for target in pool if target.name not in results] or pool)
        if ability == "protect":
            if rng.random() < 0.25 and any(target.user_id == player.user_id for target in pool):  # noqa: PLR2004
                return player
            threatened = [target for target in pool if game.last_vote_counts.get(target.user_id, 0)]
            return rng.choice(threatened or pool)
        if ability in {"bodyguard", "lawyer_defend"}:
            threatened = [target for target in pool if game.last_vote_counts.get(target.user_id, 0)]
            return rng.choice(threatened or pool)
        if ability == "jail":
            if game.night_number >= 2 and rng.random() < 0.45:  # noqa: PLR2004
                return rng.choice(pool)
            return None
        if ability == "vigilante_attack":
            known = [target for target in pool if results.get(target.name) in _MAFIA_RESULTS]
            if known:
                return known[0]
            if game.night_number >= 3 and rng.random() < 0.25:  # noqa: PLR2004
                return rng.choice(pool)
            return None
        return rng.choice(pool)

    def bot_discussion_target(self, game: GameState, speaker: PlayerState, focus: str) -> PlayerState | None:
        lover_partner_id = None
        if game.lovers is not None and speaker.user_id in game.lovers:
            lover_partner_id = game.lovers[1] if game.lovers[0] == speaker.user_id else game.lovers[0]

        targets = [
            player
            for player in game.alive_players
            if player.user_id not in {speaker.user_id, lover_partner_id} and (speaker.role not in MAFIA_ROLES or player.role not in MAFIA_ROLES)
        ]
        if not targets:
            return None
        targets.sort(key=lambda player: player.user_id)

        if speaker.role == Role.INFORMANT:
            known_mafia = [player for player in targets if player.role in MAFIA_ROLES]
            if known_mafia:
                return known_mafia[0]

        if speaker.role not in MAFIA_ROLES:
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
                await self.send_bot_chat(game, speaker.name, ai_line)
            else:
                target = self.bot_discussion_target(game, speaker, focus)
                target_name = target.name if target else "anyone"
                if previous_speaker is None:
                    message = f"Looking at {focus_text}, I think we should ask **{target_name}** to explain."
                else:
                    message = f"I hear {previous_speaker}, but **{target_name}** still needs to answer about {focus_text}."
                    if previous_target and previous_target != target_name:
                        message += f" I don't think {previous_target} is our only lead."
                self._record_day_chat(game, speaker.name, message)
                await self.send_bot_chat(game, speaker.name, message)
                previous_target = target_name

            previous_speaker = speaker.name
            await asyncio.sleep(game.config.bot_action_delay_seconds)
        await self.update_game_message(game)
        await self._bot_ambient_chatter(game, token)

    async def _bot_ambient_chatter(self, game: GameState, token: int) -> None:
        """Keep the table alive: bots keep pressing each other (and the humans) for the rest of the discussion."""
        if not self._use_ai(game):
            return
        for round_number in range(_AMBIENT_ROUNDS):
            rng = seeded_rng(game, "ambient", round_number)
            await asyncio.sleep(rng.uniform(18, 30))
            if token != game.phase_token or game.phase != Phase.DAY:
                return
            if time.monotonic() - game.last_ai_reply_at < game.config.ai_reply_cooldown_seconds:
                continue
            bots = [player for player in game.alive_players if player.is_bot]
            if not bots:
                return
            speakers = rng.sample(bots, k=min(len(bots), rng.choice((1, 2))))
            game.last_ai_reply_at = time.monotonic()
            await self._ai_react_to_chat(game, token, [speaker.user_id for speaker in speakers], None)

    async def bot_accusation(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
        """Let bots make an accusation if humans do not jump in first, then consider seconding."""
        await asyncio.sleep(min(6.0, game.config.accusation_seconds / 4))
        candidates: list[tuple[BotViewSnapshot, list[PlayerState]]] = []
        fallback_bots: list[PlayerState] = []
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.ACCUSATION:
                return
            if game.accused_id is not None:
                return
            public = build_public_snapshot(game) if self._use_ai(game) else None
            for player in game.alive_players:
                if not player.is_bot:
                    continue
                targets = MafiaEngine.valid_accuse_targets(game, player.user_id)
                if player.role in MAFIA_ROLES:
                    targets = [t for t in targets if t.role not in MAFIA_ROLES] or targets
                if game.lovers is not None and player.user_id in game.lovers:
                    partner_id = game.lovers[1] if game.lovers[0] == player.user_id else game.lovers[0]
                    targets = [t for t in targets if t.user_id != partner_id] or targets
                if not targets:
                    continue
                fallback_bots.append(player)
                if public is not None and (snap := build_snapshot(game, player, public=public)) is not None:
                    candidates.append((snap, targets))

        ai_pick = await self.ai.choose_accusation(candidates) if candidates else None

        accuser_player: PlayerState | None = None
        accused_player: PlayerState | None = None
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.ACCUSATION or game.accused_id is not None:
                return
            accuser_id: int | None = None
            target_id: int | None = None
            if ai_pick is not None:
                bot_id, ai_target, note = ai_pick
                self._record_ai_note(game, bot_id, note)
                valid_ids = {t.user_id for t in MafiaEngine.valid_accuse_targets(game, bot_id)}
                if ai_target.user_id in valid_ids:
                    accuser_id = bot_id
                    target_id = ai_target.user_id

            if accuser_id is None and fallback_bots:
                rng = seeded_rng(game, "accuse")
                accuser = rng.choice(fallback_bots)
                valid = MafiaEngine.valid_accuse_targets(game, accuser.user_id)
                preferred = self.bot_discussion_target(game, accuser, game.discussion_focus or "evidence")
                chosen = preferred if preferred in valid else (rng.choice(valid) if valid else None)
                if chosen is not None:
                    accuser_id = accuser.user_id
                    target_id = chosen.user_id

            if accuser_id is not None and target_id is not None:
                MafiaEngine.accuse(game, accuser_id, target_id)
                accuser_player = game.players[accuser_id]
                accused_player = game.players[target_id]

        if accuser_player is not None and accused_player is not None:
            await self.announce(game, MafiaModerator.accusation_filed(accuser_player, accused_player))
            await self.update_game_message(game)
            await self._bot_consider_second(game, token)

    async def _bot_consider_second(self, game: GameState, token: int) -> None:  # noqa: PLR0912
        """Let an eligible living bot second a pending accusation after a brief human window."""
        await asyncio.sleep(min(4.0, game.config.accusation_seconds / 5))
        candidates: list[BotViewSnapshot] = []
        fallback_bots: list[PlayerState] = []
        accuser_name = ""
        accused_name = ""
        accused_id: int | None = None
        accused_is_mafia = False
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.ACCUSATION:
                return
            if game.accused_id is None or game.accuser_id is None or game.seconder_id is not None:
                return
            accuser = game.players.get(game.accuser_id)
            accused = game.players.get(game.accused_id)
            if accuser is None or accused is None or not accused.alive:
                return
            accuser_name = accuser.name
            accused_name = accused.name
            accused_id = accused.user_id
            accused_is_mafia = accused.role in MAFIA_ROLES
            public = build_public_snapshot(game) if self._use_ai(game) else None
            for player in game.alive_players:
                if not player.is_bot or player.user_id in {game.accuser_id, game.accused_id}:
                    continue
                fallback_bots.append(player)
                if public is not None and (snap := build_snapshot(game, player, public=public)) is not None:
                    candidates.append(snap)

        if not fallback_bots:
            return

        ai_second = await self.ai.decide_second(candidates, accuser_name=accuser_name, accused_name=accused_name) if candidates else None

        seconder_player: PlayerState | None = None
        accused_player: PlayerState | None = None
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.ACCUSATION:
                return
            if game.accused_id is None or game.seconder_id is not None:
                return
            seconder_id: int | None = None
            if ai_second is not None:
                bot_id, note = ai_second
                self._record_ai_note(game, bot_id, note)
                if bot_id in game.players and game.players[bot_id].alive and bot_id not in {game.accuser_id, game.accused_id}:
                    seconder_id = bot_id
            if seconder_id is None:
                non_lovers = [
                    b for b in fallback_bots if not (game.lovers is not None and b.user_id in game.lovers and accused_id in game.lovers)
                ] or fallback_bots
                preferred = [b for b in non_lovers if not (accused_is_mafia and b.role in MAFIA_ROLES)] or non_lovers
                seconder_id = seeded_rng(game, "second").choice(preferred).user_id
            MafiaEngine.second_accusation(game, seconder_id)
            seconder_player = game.players[seconder_id]
            accused_player = game.players.get(game.accused_id)
            self.signal_phase_if_ready(game)

        if seconder_player is not None and accused_player is not None:
            await self.announce(game, MafiaModerator.accusation_seconded(seconder_player, accused_player))
            await self.update_game_message(game)

    async def bot_defense_speeches(self, game: GameState, token: int) -> None:
        """Deliver AI prosecution/defense statements when the accuser or accused is a bot."""
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.DEFENSE:
                return
            accuser = game.players.get(game.accuser_id) if game.accuser_id is not None else None
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            if accuser is None or accused is None:
                return
            public = build_public_snapshot(game) if self._use_ai(game) else None
            accuser_snap = build_snapshot(game, accuser, public=public) if accuser.is_bot and public is not None else None
            accused_snap = build_snapshot(game, accused, public=public) if accused.is_bot and public is not None else None
            accuser_is_bot = accuser.is_bot
            accused_is_bot = accused.is_bot
            accuser_id, accuser_name = accuser.user_id, accuser.name
            accused_id, accused_name = accused.user_id, accused.name

        if accuser_is_bot:
            speech, note = (
                await self.ai.generate_trial_speech(accuser_snap, role_in_trial="accuser", other_name=accused_name)
                if accuser_snap is not None
                else (None, None)
            )
            line = speech or f"Everything points back to **{accused_name}**. Vote Guilty before we lose another night."
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DEFENSE:
                    return
                self._record_ai_note(game, accuser_id, note)
                self._record_day_chat(game, accuser_name, line)
            await self.send_bot_chat(game, accuser_name, line)
            await asyncio.sleep(game.config.bot_action_delay_seconds)

        if accused_is_bot:
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DEFENSE:
                    return
                accused_player = game.players.get(accused_id)
                if accused_player is not None and self._use_ai(game):
                    accused_snap = build_snapshot(game, accused_player)
            speech, note = (
                await self.ai.generate_trial_speech(accused_snap, role_in_trial="accused", other_name=accuser_name)
                if accused_snap is not None
                else (None, None)
            )
            line = speech or f"**{accuser_name}** is pinning this on me with zero proof. Vote Not Guilty and look closer."
            async with game.lock:
                if token != game.phase_token or game.phase != Phase.DEFENSE:
                    return
                self._record_ai_note(game, accused_id, note)
                self._record_day_chat(game, accused_name, line)
            await self.send_bot_chat(game, accused_name, line)

        if accuser_is_bot and accused_is_bot:
            await asyncio.sleep(4.0)
            async with game.lock:
                if token == game.phase_token and game.phase == Phase.DEFENSE:
                    game.phase_event.set()

    async def bot_trial_votes(self, game: GameState, token: int) -> None:  # noqa: PLR0912
        pending: list[tuple[int, BotViewSnapshot | None]] = []
        accused_name = ""
        accuser_name = ""
        async with game.lock:
            if token != game.phase_token or game.phase != Phase.VOTING:
                return
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            accuser = game.players.get(game.accuser_id) if game.accuser_id is not None else None
            if accused is None:
                return
            accused_name = accused.name
            accuser_name = accuser.name if accuser else "someone"
            public = build_public_snapshot(game) if self._use_ai(game) else None
            for player in game.alive_players:
                if not player.is_bot or player.user_id in game.trial_votes:
                    continue
                snapshot = build_snapshot(game, player, public=public) if public is not None else None
                pending.append((player.user_id, snapshot))

        ai_batch = [snapshot for _, snapshot in pending if snapshot is not None]
        ai_votes = await self.ai.choose_trial_votes(ai_batch, accused_name=accused_name, accuser_name=accuser_name) if ai_batch else {}

        async with game.lock:
            if token != game.phase_token or game.phase != Phase.VOTING:
                return
            accused = game.players.get(game.accused_id) if game.accused_id is not None else None
            if accused is None:
                return
            for user_id, _ in pending:
                player = game.players.get(user_id)
                if player is None or not player.alive or user_id in game.trial_votes:
                    continue

                is_lover_of_accused = game.lovers is not None and player.user_id in game.lovers and accused.user_id in game.lovers
                decided, ai_guilty, note = ai_votes.get(user_id, (False, False, None))
                self._record_ai_note(game, user_id, note)
                if is_lover_of_accused:
                    guilty = False
                elif decided:
                    guilty = ai_guilty
                else:
                    results = known_results(game, player.user_id)
                    if player.user_id == accused.user_id:
                        guilty = player.role == Role.JESTER
                    elif player.user_id == game.accuser_id:
                        guilty = True
                    elif player.role in MAFIA_ROLES and accused.role in MAFIA_ROLES:
                        guilty = False
                    elif (player.role == Role.INFORMANT and accused.role in MAFIA_ROLES) or results.get(accused.name) in _MAFIA_RESULTS:
                        guilty = True
                    else:
                        guilty = seeded_rng(game, "trial_vote", player.user_id).random() < 0.55  # noqa: PLR2004

                MafiaEngine.cast_trial_vote(game, player.user_id, guilty=guilty)
            self.signal_phase_if_ready(game)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Mafia(bot))
