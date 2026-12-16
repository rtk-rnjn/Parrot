from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import Counter
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from .engine import (
    ROLE_DEFINITIONS,
    Elimination,
    GameConfig,
    GameState,
    MafiaEngine,
    Phase,
    PlayerState,
    Role,
    Team,
)

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)
# ruff: noqa: SLF001

TUTORIAL_PAGES = (
    (
        "Welcome to Mafia",
        "Mafia is a social deduction game. Some players secretly belong to the Mafia; everyone else tries to discover them. Your role and private results are visible only to you.",
    ),
    (
        "The Town Team",
        "Town roles work together to find the Mafia. Villagers use discussion and votes; Detectives investigate, Doctors protect, and other special roles may act at night.",
    ),
    (
        "The Mafia Team",
        "Mafia players know their own team and submit a shared night target. The Godfather appears Town to the Detective. The Consigliere learns a target's exact role.",
    ),
    (
        "Neutral Roles",
        "Neutrals have personal goals. The Jester wants the Town to execute them by vote; the Serial Killer aims to be the last non-Survivor; the Survivor wins with the ending faction.",
    ),
    (
        "Role Assignment",
        "When the host starts a full lobby, the bot privately assigns a balanced set of roles. If DMs are closed, use /mafia role for a private role panel. No one else can see your role there.",
    ),
    (
        "The Night Phase",
        "Players with a night ability can privately choose a living target before the timer ends. Actions resolve together. A Doctor may prevent an attack; a Bodyguard may intercept one and die instead.",
    ),
    (
        "The Day Phase",
        "The bot reports who was eliminated, according to the game's role-reveal setting. Discuss the public information, share suspicions, and defend yourself. Dead players cannot vote or act.",
    ),
    (
        "Discussion",
        "Use the game channel to reason together. Private role results are yours to share or keep secret. The bot never publishes night choices or investigation results.",
    ),
    (
        "Voting",
        "Each living player can vote for one living player or abstain. Votes are anonymous by default and can be changed until voting closes. A tie means no one is executed.",
    ),
    (
        "Elimination",
        "A night attack or public execution removes a player from play. Eliminated players cannot vote or use abilities; they can watch but should avoid sharing confidential information.",
    ),
    (
        "Win Conditions",
        "Town wins when no Mafia or Serial Killer remains. Mafia wins at parity with all other living players. The Serial Killer can win as the last non-Survivor; a publicly executed Jester wins immediately.",
    ),
    (
        "Important Rules",
        "Only use the bot's private role/action controls for secret choices. Actions from dead players, invalid targets, and actions submitted in the wrong phase are rejected. Timers resolve missing actions as skips.",
    ),
)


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
        Phase.ROLE_ASSIGNMENT: "Your role has been assigned privately. Check your DM or use /mafia role for your private role panel.",
        Phase.NIGHT: "It is nighttime. Only players with an available night ability can submit a private action before the timer expires.",
        Phase.DAY: "Discuss what happened during the night. Share suspicions, defend yourself, and identify suspicious players.",
        Phase.VOTING: "Vote for the player you suspect. You can change your anonymous vote before voting closes.",
        Phase.EXECUTION: "The vote is being resolved. Please wait for the bot to announce the outcome.",
        Phase.GAME_OVER: "The game has ended.",
    }[phase]


class MafiaCog(commands.Cog):
    """In-memory Mafia games and their Discord controls."""

    mafia = app_commands.Group(name="mafia", description="Play Mafia, view rules, and learn the roles.")

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.games: dict[str, GameState] = {}
        self.games_by_channel: dict[int, str] = {}
        self.views_by_game: dict[str, set[discord.ui.View]] = {}
        self.tutorial_progress: dict[tuple[str, int], set[int]] = {}
        self.completed_tutorials: set[tuple[str, int]] = set()

    async def cog_unload(self) -> None:
        tasks = []
        for game in self.games.values():
            for task in (game.phase_task, game.status_task):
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

    @mafia.command(name="create", description="Create a Mafia lobby in this channel.")
    @app_commands.guild_only()
    async def create(self, interaction: discord.Interaction, max_players: app_commands.Range[int, 6, 15] = 12) -> None:
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message("Mafia games can only be created in a server channel.", ephemeral=True)
            return
        if interaction.channel.id in self.games_by_channel:
            await interaction.response.send_message("A Mafia game is already active in this channel.", ephemeral=True)
            return

        config = GameConfig(maximum_players=max_players)
        game = GameState(uuid.uuid4().hex, interaction.guild.id, interaction.channel.id, interaction.user.id, config)
        game.players[interaction.user.id] = PlayerState(interaction.user.id, interaction.user.display_name)
        self.games[game.game_id] = game
        self.games_by_channel[game.channel_id] = game.game_id
        try:
            await interaction.response.send_message(embed=self.status_embed(game), view=LobbyView(self, game.game_id))
            game.status_message = await interaction.original_response()
        except discord.HTTPException:
            self._remove_game(game)
            raise
        self._schedule_phase(game)
        game.status_task = asyncio.create_task(self._status_loop(game), name=f"mafia-status:{game.game_id}")

    @mafia.command(name="join", description="Join the Mafia lobby in this channel.")
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction) -> None:
        game = self._game_in_channel(interaction)
        if game is None:
            await self._reply(interaction, "There is no Mafia lobby in this channel.")
            return
        try:
            async with game.lock:
                self._join(game, interaction.user)
        except ValueError as error:
            await self._reply(interaction, str(error))
            return
        await self._reply(interaction, "You joined the Mafia lobby.")
        await self._update_game_message(game)

    @mafia.command(name="leave", description="Leave a Mafia lobby or leave the active game.")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        game = self._game_for_user(interaction)
        if game is None:
            await self._reply(interaction, "You are not in an active Mafia game.")
            return
        eliminated = None
        if game.phase == Phase.LOBBY:
            async with game.lock:
                if interaction.user.id == game.host_id:
                    await self._reply(interaction, "The host cannot leave; use /mafia cancel instead.")
                    return
                game.players.pop(interaction.user.id, None)
        else:
            async with game.lock:
                eliminated = MafiaEngine.remove_player(game, interaction.user.id)
                winner, winner_ids = MafiaEngine.check_winner(game)
                if winner:
                    self._finish_locked(game, winner, winner_ids)
        await self._reply(interaction, "You left the Mafia game.")
        if game.phase == Phase.GAME_OVER:
            await self._present_finished(game)
        else:
            if eliminated is not None:
                await self._send_contextual_dm(interaction.user.id, "You left the game and are no longer able to vote or use abilities.")
            await self._update_game_message(game)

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

    @mafia.command(name="start", description="Start the lobby (host only).")
    @app_commands.guild_only()
    async def start(self, interaction: discord.Interaction) -> None:
        game = self._game_in_channel(interaction)
        if game is None:
            await self._reply(interaction, "There is no Mafia lobby in this channel.")
            return
        try:
            await self._start_game(game, interaction.user.id)
        except ValueError as error:
            await self._reply(interaction, str(error))
            return
        await self._reply(interaction, "The game is starting. Roles are being delivered privately.")
        await self._announce(game, "Role assignment has begun. Use /mafia role for your private role panel.")
        await self._deliver_roles(game)
        await self._update_game_message(game)

    @mafia.command(name="cancel", description="Cancel the game (host only).")
    @app_commands.guild_only()
    async def cancel(self, interaction: discord.Interaction) -> None:
        game = self._game_in_channel(interaction)
        if game is None:
            await self._reply(interaction, "There is no active Mafia game in this channel.")
            return
        if interaction.user.id != game.host_id:
            await self._reply(interaction, "Only the host can cancel this game.")
            return
        async with game.lock:
            self._finish_locked(game, "Cancelled", set())
        await self._reply(interaction, "The game was cancelled.")
        await self._present_finished(game)

    @mafia.command(name="status", description="View the current game phase and timer.")
    @app_commands.guild_only()
    async def status(self, interaction: discord.Interaction) -> None:
        game = self._game_for_user(interaction) or self._game_in_channel(interaction)
        if game is None:
            await self._reply(interaction, "There is no active Mafia game here.")
            return
        await interaction.response.send_message(embed=self.status_embed(game), ephemeral=True)

    @mafia.command(name="role", description="Privately view your role, ability, and pending results.")
    @app_commands.guild_only()
    async def role(self, interaction: discord.Interaction) -> None:
        game = self._game_for_user(interaction)
        player = game.players.get(interaction.user.id) if game else None
        if game is None or player is None or player.role is None:
            await self._reply(interaction, "You do not have an assigned role in an active Mafia game.")
            return
        embed = self.role_embed(player)
        results = game.private_results.get(player.user_id, [])
        if results:
            embed.add_field(name="Private Results", value="\n".join(results[-5:]), inline=False)
        view = self._track_view(game.game_id, PlayerPanelView(self, game.game_id, player.user_id))
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @mafia.command(name="guide", description="Read the Mafia introduction and basic rules.")
    @app_commands.guild_only()
    async def guide(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="Mafia Guide",
            description=(
                "Mafia is a team-based social deduction game. The Town tries to identify and vote out the Mafia; "
                "the Mafia secretly removes players at night. Neutral roles pursue their own goals.\n\n"
                "**Night:** eligible roles submit private actions.\n"
                "**Day:** the bot reports public eliminations and players discuss.\n"
                "**Voting:** living players vote anonymously; ties cause no execution.\n\n"
                "Town wins when Mafia and Serial Killer threats are gone. Mafia wins at parity. The Jester wins if publicly executed."
            ),
            color=discord.Color.teal(),
        )
        embed.add_field(name="Learn interactively", value="Use `/mafia tutorial` for a 12-page walkthrough.", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @mafia.command(name="tutorial", description="Open the interactive 12-page Mafia tutorial.")
    @app_commands.guild_only()
    async def tutorial(self, interaction: discord.Interaction) -> None:
        game = self._game_for_user(interaction)
        game_key = game.game_id if game else f"guild:{interaction.guild_id or 'none'}"
        key = (game_key, interaction.user.id)
        view = TutorialView(self, key, interaction.user.id)
        if game is not None:
            self._track_view(game.game_id, view)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    @mafia.command(name="rules", description="View game rules and common example scenarios.")
    @app_commands.guild_only()
    async def rules(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(title="Mafia Rules", color=discord.Color.teal())
        embed.description = (
            "Only living players may submit actions or vote. Night actions are private and resolve together. "
            "Missing actions are skipped when the timer expires. Votes are anonymous by default and can be changed until voting closes."
        )
        embed.add_field(
            name="Protection",
            value="If Mafia targets a Doctor-protected player, that player survives. A Bodyguard instead intercepts an attack and dies in the protected player's place.",
            inline=False,
        )
        embed.add_field(
            name="Investigation",
            value="A Detective learns whether a target appears Mafia; the Godfather appears Town. A Consigliere learns the exact role.",
            inline=False,
        )
        embed.add_field(
            name="Ties and Jester",
            value="Equal top vote counts mean nobody is executed. A Jester wins only when eliminated through a public vote, not by a night attack or departure.",
            inline=False,
        )
        embed.add_field(
            name="Faction victory",
            value="Town wins when no Mafia or Serial Killer remains. Mafia wins at parity with all other living players. The Serial Killer wins as the only remaining non-Survivor.",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @mafia.command(name="roles", description="View the public role encyclopedia.")
    @app_commands.guild_only()
    async def roles(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(embed=self.roles_embed(), ephemeral=True)

    @mafia.command(name="help", description="Show Mafia commands and contextual help.")
    @app_commands.guild_only()
    async def help(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="Mafia Commands",
            description=(
                "`/mafia create` Create a lobby\n`/mafia join` or `/mafia leave` Manage participation\n"
                "`/mafia start` or `/mafia cancel` Host controls\n`/mafia status` View phase and timer\n"
                "`/mafia role` Open your private role panel\n`/mafia guide`, `/mafia tutorial`, `/mafia rules`, `/mafia roles` Learn the game"
            ),
            color=discord.Color.teal(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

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

    async def _start_game(self, game: GameState, user_id: int) -> None:
        async with game.lock:
            if user_id != game.host_id:
                msg = "Only the host can start the game."
                raise ValueError(msg)
            if game.phase != Phase.LOBBY:
                msg = "This game has already started."
                raise ValueError(msg)
            if len(game.players) < game.config.minimum_players:
                msg = f"At least {game.config.minimum_players} players are required to start."
                raise ValueError(msg)
            MafiaEngine.assign_roles(game)
            self._change_phase_locked(game, Phase.ROLE_ASSIGNMENT)

    def _schedule_phase(self, game: GameState) -> None:
        task = game.phase_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        token = game.phase_token
        game.phase_task = asyncio.create_task(self._phase_timer(game, token), name=f"mafia-phase:{game.game_id}:{token}")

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
        game.phase = phase
        game.phase_started_at = now
        game.phase_counts[phase] += 1
        game.phase_token += 1
        self._schedule_phase(game)

    async def _phase_timer(self, game: GameState, token: int) -> None:  # noqa: PLR0912, PLR0915
        try:
            await asyncio.sleep(game.config.duration_for(game.phase))
            announcement: str | None = None
            eliminated_players: list[Elimination] = []
            async with game.lock:
                if token != game.phase_token or game.phase == Phase.GAME_OVER:
                    return
                if game.phase == Phase.LOBBY:
                    if len(game.players) >= game.config.minimum_players:
                        MafiaEngine.assign_roles(game)
                        self._change_phase_locked(game, Phase.ROLE_ASSIGNMENT)
                        announcement = "The lobby timer expired with enough players. Role assignment has begun."
                    else:
                        self._finish_locked(game, "Lobby expired", set())
                elif game.phase == Phase.ROLE_ASSIGNMENT:
                    self._change_phase_locked(game, Phase.NIGHT)
                    announcement = phase_context(Phase.NIGHT)
                elif game.phase == Phase.NIGHT:
                    eliminations, _ = MafiaEngine.resolve_night(game)
                    eliminated_players = eliminations
                    announcement = self._elimination_text(eliminations, "Night", reveal_roles=game.config.reveal_roles)
                    winner, winner_ids = MafiaEngine.check_winner(game)
                    if winner:
                        self._finish_locked(game, winner, winner_ids)
                    else:
                        self._change_phase_locked(game, Phase.DAY)
                        announcement += "\n" + phase_context(Phase.DAY)
                elif game.phase == Phase.DAY:
                    self._change_phase_locked(game, Phase.VOTING)
                    announcement = phase_context(Phase.VOTING)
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
                        announcement += "\n" + phase_context(Phase.NIGHT)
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
        for task in (game.phase_task, game.status_task):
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
                await message.edit(embed=self.status_embed(game), view=self.phase_view(game))

    async def _present_finished(self, game: GameState) -> None:
        channel = self.bot.get_channel(game.channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(game.channel_id)
        embed = self.results_embed(game)
        if isinstance(game.status_message, discord.Message):
            with contextlib.suppress(discord.HTTPException):
                await game.status_message.edit(embed=embed, view=None)
        elif isinstance(channel, discord.abc.Messageable):
            await channel.send(embed=embed)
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
            if player.role is None:
                continue
            try:
                user = self.bot.get_user(player.user_id) or await self.bot.fetch_user(player.user_id)
                view = self._track_view(game.game_id, PlayerPanelView(self, game.game_id, player.user_id))
                await user.send(embed=self.role_embed(player), view=view)
            except discord.Forbidden, discord.HTTPException:
                _log.info("Could not DM Mafia role to player %s; /mafia role is the private fallback.", player.user_id)

    async def _send_contextual_dm(self, user_id: int, text: str) -> None:
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(text)

    async def _announce(self, game: GameState, text: str) -> None:
        channel = self.bot.get_channel(game.channel_id)
        if channel is None:
            with contextlib.suppress(discord.HTTPException):
                channel = await self.bot.fetch_channel(game.channel_id)
        if isinstance(channel, discord.abc.Messageable):
            with contextlib.suppress(discord.HTTPException):
                await channel.send(text, allowed_mentions=discord.AllowedMentions.none())

    async def _reply(self, interaction: discord.Interaction, text: str) -> None:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)

    def _track_view(self, game_id: str, view: discord.ui.View) -> discord.ui.View:
        if game_id in self.games:
            self.views_by_game.setdefault(game_id, set()).add(view)
        return view

    def _game_in_channel(self, interaction: discord.Interaction) -> GameState | None:
        if interaction.channel_id is None:
            return None
        game_id = self.games_by_channel.get(interaction.channel_id)
        return self.games.get(game_id) if game_id else None

    def _game_for_user(self, interaction: discord.Interaction) -> GameState | None:
        in_channel = self._game_in_channel(interaction)
        if in_channel is not None and interaction.user.id in in_channel.players:
            return in_channel
        return next(
            (game for game in self.games.values() if game.guild_id == interaction.guild_id and interaction.user.id in game.players),
            None,
        )

    def status_embed(self, game: GameState) -> discord.Embed:
        alive_count = sum(player.alive for player in game.players.values())
        if game.phase == Phase.LOBBY:
            participant_lines = [f"<@{player.user_id}>" for player in game.players.values()]
            participant_text = "\n".join(participant_lines) or "No players yet"
            embed = discord.Embed(title="MAFIA LOBBY", description=participant_text, color=discord.Color.teal())
            embed.add_field(name="Players", value=f"{len(game.players)}/{game.config.maximum_players} (minimum {game.config.minimum_players})")
            embed.add_field(name="Lobby closes in", value=duration_text(game.phase_remaining))
            embed.add_field(name="Host", value=f"<@{game.host_id}>")
            embed.set_footer(text="Host can start once the minimum is reached. Use /mafia tutorial to learn.")
            return embed

        title = f"MAFIA GAME | {game.phase.value.upper()}"
        if game.phase == Phase.NIGHT:
            title += f" {game.night_number}"
        elif game.phase == Phase.DAY:
            title += f" {game.day_number}"
        embed = discord.Embed(title=title, description=phase_context(game.phase), color=discord.Color.dark_teal())
        embed.add_field(name="Players Alive", value=f"{alive_count}/{len(game.players)}", inline=True)
        embed.add_field(name="Phase Time Remaining", value=duration_text(game.phase_remaining), inline=True)
        embed.add_field(name="Total Game Duration", value=duration_text(game.active_duration), inline=True)
        if game.phase == Phase.NIGHT:
            eligible = set(MafiaEngine.eligible_night_actions(game)) | set(game.night_actions)
            submitted = sum(user_id in game.night_actions for user_id in eligible)
            embed.add_field(name="Night Actions Submitted", value=f"{submitted}/{len(eligible)}", inline=True)
        elif game.phase == Phase.VOTING:
            embed.add_field(name="Votes Submitted", value=f"{len(game.votes)}/{alive_count}", inline=True)
        embed.set_footer(text="Use /mafia role for your private role panel. Dead players cannot act or vote.")
        return embed

    def phase_view(self, game: GameState) -> discord.ui.View | None:
        if game.phase == Phase.LOBBY:
            return LobbyView(self, game.game_id)
        if game.phase == Phase.NIGHT:
            return NightPanelView(self, game.game_id)
        if game.phase == Phase.VOTING:
            return VotePanelView(self, game.game_id)
        return None

    def role_embed(self, player: PlayerState) -> discord.Embed:
        if player.role is None:
            return discord.Embed(title="Role not assigned")
        definition = ROLE_DEFINITIONS[player.role]
        embed = discord.Embed(title=f"Your Role: {player.role.value}", color=discord.Color.teal())
        embed.add_field(name="Team", value=definition.team.value, inline=True)
        embed.add_field(name="Objective", value=definition.objective, inline=False)
        embed.add_field(
            name="Ability", value=definition.how if definition.ability else "No night ability; take part in discussion and voting.", inline=False
        )
        embed.add_field(name="When", value=definition.when, inline=True)
        embed.add_field(name="Restrictions", value=definition.restrictions, inline=False)
        embed.set_footer(text="This panel is private. Do not share it unless you choose to reveal your role.")
        return embed

    def roles_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Mafia Role Encyclopedia", description="Public role reference. This does not reveal who has each role.", color=discord.Color.teal()
        )
        for team in Team:
            entries = []
            for role, definition in ROLE_DEFINITIONS.items():
                if definition.team != team:
                    continue
                ability = definition.how if definition.ability else "No special ability."
                entries.append(f"**{role.value}**: {definition.objective} {ability} {definition.restrictions}")
            embed.add_field(name=f"{team.value} Roles", value="\n".join(entries), inline=False)
        return embed

    def results_embed(self, game: GameState) -> discord.Embed:
        title = "MAFIA GAME OVER"
        embed = discord.Embed(title=title, color=discord.Color.gold())
        winners = ", ".join(f"<@{user_id}>" for user_id in sorted(game.winner_ids)) or "None"
        embed.add_field(name="Winner", value=game.winner or "Unknown", inline=True)
        embed.add_field(name="Winning Players", value=winners, inline=True)
        embed.add_field(name="Game Duration", value=duration_text(game.active_duration), inline=True)
        embed.add_field(name="Lobby Duration", value=duration_text(game.lobby_duration), inline=True)
        embed.add_field(name="Players", value=str(len(game.players)), inline=True)
        embed.add_field(name="Days / Nights", value=f"{game.phase_counts[Phase.DAY]} / {game.phase_counts[Phase.NIGHT]}", inline=True)
        embed.add_field(name="Votes Cast", value=str(game.total_votes_cast), inline=True)
        mafia_roles = {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}
        mafia_eliminated = sum(record.role in mafia_roles for record in game.eliminations)
        mafia_total = sum(player.role in mafia_roles for player in game.players.values())
        survivors = [f"<@{player.user_id}>" for player in game.alive_players]
        embed.add_field(name="Mafia Eliminated", value=f"{mafia_eliminated}/{mafia_total}", inline=True)
        embed.add_field(name="Survivors", value="\n".join(survivors) or "None", inline=False)

        role_counts = Counter(player.role.value for player in game.players.values() if player.role is not None)
        role_distribution = ", ".join(f"{role}: {count}" for role, count in sorted(role_counts.items())) or "No roles assigned"
        embed.add_field(name="Role Distribution", value=role_distribution[:1024], inline=False)
        history = []
        for record in game.eliminations:
            line = f"{record.name} ({record.phase.value})"
            if game.config.reveal_roles and record.role is not None:
                line += f" - {record.role.value}"
            history.append(line)
        embed.add_field(name="Elimination History", value="\n".join(history)[-1024:] or "No eliminations", inline=False)
        embed.add_field(
            name="Phase Time",
            value=(
                f"Lobby {duration_text(game.phase_durations[Phase.LOBBY])} | "
                f"Role assignment {duration_text(game.phase_durations[Phase.ROLE_ASSIGNMENT])}\n"
                f"Night {duration_text(game.phase_durations[Phase.NIGHT])} | "
                f"Day / discussion {duration_text(game.phase_durations[Phase.DAY])} | "
                f"Voting {duration_text(game.phase_durations[Phase.VOTING])} | "
                f"Execution {duration_text(game.phase_durations[Phase.EXECUTION])}"
            ),
            inline=False,
        )
        return embed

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
        except ValueError as error:
            await self._reply(interaction, str(error))
            return
        await self._reply(interaction, "Your vote was recorded. You can change it until voting closes.")
        if game.config.public_voting:
            target = "Abstain" if target_id is None else f"<@{target_id}>"
            await self._announce(game, f"{interaction.user.display_name} voted for {target}.")
        await self._update_game_message(game)


class LobbyView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game_id

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success)
    async def join_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog._reply(interaction, "This lobby has closed.")
            return
        try:
            async with game.lock:
                self.cog._join(game, interaction.user)
        except ValueError as error:
            await self.cog._reply(interaction, str(error))
            return
        await self.cog._reply(interaction, "You joined the Mafia lobby.")
        await self.cog._update_game_message(game)

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary)
    async def leave_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None or game.phase != Phase.LOBBY:
            await self.cog._reply(interaction, "This lobby has closed.")
            return
        if interaction.user.id == game.host_id:
            await self.cog._reply(interaction, "The host cannot leave; use Cancel instead.")
            return
        async with game.lock:
            game.players.pop(interaction.user.id, None)
        await self.cog._reply(interaction, "You left the Mafia lobby.")
        await self.cog._update_game_message(game)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.primary)
    async def start_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog._reply(interaction, "This lobby has closed.")
            return
        try:
            await self.cog._start_game(game, interaction.user.id)
        except ValueError as error:
            await self.cog._reply(interaction, str(error))
            return
        await self.cog._reply(interaction, "The game is starting; your role will be sent privately.")
        await self.cog._announce(game, "Role assignment has begun. Use /mafia role if your DMs are closed.")
        await self.cog._deliver_roles(game)
        await self.cog._update_game_message(game)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger)
    async def cancel_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog._reply(interaction, "This game has already closed.")
            return
        if interaction.user.id != game.host_id:
            await self.cog._reply(interaction, "Only the host can cancel this game.")
            return
        async with game.lock:
            self.cog._finish_locked(game, "Cancelled", set())
        await self.cog._reply(interaction, "The game was cancelled.")
        await self.cog._present_finished(game)


class NightPanelView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game_id

    @discord.ui.button(label="Open Private Night Action", style=discord.ButtonStyle.primary)
    async def action_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog._reply(interaction, "This game has ended.")
            return
        try:
            player = game.players[interaction.user.id]
            ability = MafiaEngine.eligible_night_actions(game).get(player.user_id)
            if not player.alive or player.role is None or ability is None:
                msg = "You have no available night action."
                raise ValueError(msg)
            if player.user_id in game.night_actions:
                msg = "Your night action has already been submitted."
                raise ValueError(msg)
        except (KeyError, ValueError) as error:
            await self.cog._reply(interaction, str(error) or "You are not a player in this game.")
            return
        targets = MafiaEngine.valid_targets(game, player.user_id)
        view = self.cog._track_view(game.game_id, NightActionView(self.cog, game.game_id, player.user_id, targets))
        await interaction.response.send_message(
            f"Choose a target for your **{ability.replace('_', ' ')}** action. This choice is private.",
            view=view,
            ephemeral=True,
        )


class NightActionView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str, user_id: int, targets: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id
        self.add_item(NightTargetSelect(cog, game_id, user_id, targets))


class NightTargetSelect(discord.ui.Select):
    def __init__(self, cog: MafiaCog, game_id: str, user_id: int, targets: list[PlayerState]) -> None:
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


class PlayerPanelView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str, user_id: int) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id

    @discord.ui.button(label="Night Action", style=discord.ButtonStyle.primary)
    async def action_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id:
            await self.cog._reply(interaction, "This private role panel belongs to another player.")
            return
        game = self.cog.games.get(self.game_id)
        if game is None or game.phase != Phase.NIGHT:
            await self.cog._reply(interaction, "Night actions are not currently open.")
            return
        player = game.players.get(self.user_id)
        if player is None or not player.alive or player.role is None:
            await self.cog._reply(interaction, "You cannot act in this game.")
            return
        if self.user_id in game.night_actions:
            await self.cog._reply(interaction, "Your night action has already been submitted.")
            return
        if self.user_id not in MafiaEngine.eligible_night_actions(game):
            await self.cog._reply(interaction, "You have no available night action.")
            return
        await interaction.response.send_message(
            "Choose a target. Your action is private.",
            view=self.cog._track_view(
                self.game_id,
                NightActionView(self.cog, self.game_id, self.user_id, MafiaEngine.valid_targets(game, self.user_id)),
            ),
            ephemeral=True,
        )


class VotePanelView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game_id

    @discord.ui.button(label="Vote", style=discord.ButtonStyle.primary)
    async def vote_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None or game.phase != Phase.VOTING:
            await self.cog._reply(interaction, "Voting is closed.")
            return
        voter = game.players.get(interaction.user.id)
        if voter is None or not voter.alive:
            await self.cog._reply(interaction, "Only living players can vote.")
            return
        view = self.cog._track_view(game.game_id, VoteView(self.cog, game.game_id, voter.user_id, game.alive_players))
        await interaction.response.send_message("Choose your vote. It is anonymous by default.", view=view, ephemeral=True)


class VoteView(discord.ui.View):
    def __init__(self, cog: MafiaCog, game_id: str, user_id: int, living: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.add_item(VoteSelect(cog, game_id, user_id, living))


class VoteSelect(discord.ui.Select):
    def __init__(self, cog: MafiaCog, game_id: str, user_id: int, living: list[PlayerState]) -> None:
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


class TutorialView(discord.ui.View):
    def __init__(self, cog: MafiaCog, key: tuple[str, int], user_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.key = key
        self.user_id = user_id
        progress = cog.tutorial_progress.get(key, {0})
        self.index = min(max(progress, default=0), len(TUTORIAL_PAGES) - 1)
        self._record_page()

    def _record_page(self) -> None:
        self.cog.tutorial_progress.setdefault(self.key, set()).add(self.index)

    def embed(self) -> discord.Embed:
        title, text = TUTORIAL_PAGES[self.index]
        embed = discord.Embed(title=title, description=text, color=discord.Color.teal())
        embed.set_footer(text=f"Chapter {self.index + 1}/{len(TUTORIAL_PAGES)}")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await self.cog._reply(interaction, "This tutorial panel belongs to another player.")
        return False

    async def _show(self, interaction: discord.Interaction) -> None:
        self._record_page()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.index = max(0, self.index - 1)
        await self._show(interaction)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary)
    async def next_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.index = min(len(TUTORIAL_PAGES) - 1, self.index + 1)
        await self._show(interaction)

    @discord.ui.button(label="Skip Tutorial", style=discord.ButtonStyle.secondary)
    async def skip_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.cog.completed_tutorials.add(self.key)
        await interaction.response.edit_message(content="Tutorial skipped. Reopen it any time with /mafia tutorial.", embed=None, view=None)

    @discord.ui.button(label="Finish", style=discord.ButtonStyle.success)
    async def finish_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.cog.completed_tutorials.add(self.key)
        await interaction.response.edit_message(content="Tutorial complete. Use /mafia tutorial to reopen it.", embed=None, view=None)

    @discord.ui.button(label="View Roles", style=discord.ButtonStyle.secondary)
    async def roles_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.send_message(embed=self.cog.roles_embed(), ephemeral=True)

    @discord.ui.button(label="View Commands", style=discord.ButtonStyle.secondary)
    async def commands_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        embed = discord.Embed(
            title="Mafia Commands",
            description="`/mafia create`, `join`, `leave`, `start`, `cancel`, `status`, `role`, `guide`, `tutorial`, `rules`, `roles`, and `help`.",
            color=discord.Color.teal(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: Bot) -> None:
    await bot.add_cog(MafiaCog(bot))
