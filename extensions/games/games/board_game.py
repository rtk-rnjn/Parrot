# extensions/games/games/board_game.py

from __future__ import annotations

import abc
import asyncio
import contextlib
import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final

import discord
from discord.ext import commands

from .utils import Player

if TYPE_CHECKING:
    from core import Bot

type Participant = Player | discord.ClientUser

LOBBY_COLOR: Final[discord.Colour] = discord.Colour(0x5865F2)
NEUTRAL_COLOR: Final[discord.Colour] = discord.Colour(0x4F545C)
WIN_COLOR: Final[discord.Colour] = discord.Colour(0x57F287)
BOT_MIN_THINK_TIME: Final[float] = 0.8


class Difficulty(enum.Enum):
    EASY = "Easy"
    NORMAL = "Normal"
    HARD = "Hard"


class Outcome(enum.Enum):
    WIN = enum.auto()
    DRAW = enum.auto()
    RESIGN = enum.auto()
    TIMEOUT = enum.auto()


@dataclass(slots=True)
class Match:
    """Who the host is playing against. ``message`` is reused as the game message."""

    player: Participant
    message: discord.Message
    difficulty: Difficulty = Difficulty.NORMAL


class LobbyControls(discord.ui.ActionRow["Lobby"]):
    def __init__(self, *, allow_bot: bool) -> None:
        super().__init__()
        if not allow_bot:
            for button in (self.easy, self.normal, self.hard):
                self.remove_item(button)

    @property
    def lobby(self) -> Lobby:
        assert self.view is not None
        return self.view

    @discord.ui.button(label="Join", emoji="\N{HAPPY PERSON RAISING ONE HAND}", style=discord.ButtonStyle.green)
    async def join(self, interaction: discord.Interaction, _: discord.ui.Button[Lobby]) -> None:
        await self.lobby.join(interaction)

    @discord.ui.button(label="Easy", emoji="\N{ROBOT FACE}", style=discord.ButtonStyle.gray)
    async def easy(self, interaction: discord.Interaction, _: discord.ui.Button[Lobby]) -> None:
        await self.lobby.play_bot(interaction, Difficulty.EASY)

    @discord.ui.button(label="Normal", emoji="\N{ROBOT FACE}", style=discord.ButtonStyle.blurple)
    async def normal(self, interaction: discord.Interaction, _: discord.ui.Button[Lobby]) -> None:
        await self.lobby.play_bot(interaction, Difficulty.NORMAL)

    @discord.ui.button(label="Hard", emoji="\N{ROBOT FACE}", style=discord.ButtonStyle.red)
    async def hard(self, interaction: discord.Interaction, _: discord.ui.Button[Lobby]) -> None:
        await self.lobby.play_bot(interaction, Difficulty.HARD)


class Lobby(discord.ui.LayoutView):
    message: discord.Message

    def __init__(self, ctx: commands.Context[Bot], *, title: str, allow_bot: bool) -> None:
        super().__init__(timeout=60.0)
        self.ctx = ctx
        self.host = ctx.author
        self.result: Match | None = None

        hint = "Click **Join** to play against them."
        if allow_bot:
            hint += " The host can also pick a bot to play against."

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"## \N{VIDEO GAME} {title}\n{self.host.mention} is looking for an opponent!\n-# {hint}"),
                discord.ui.Separator(),
                LobbyControls(allow_bot=allow_bot),
                accent_colour=LOBBY_COLOR,
            )
        )

    async def join(self, interaction: discord.Interaction) -> None:
        if interaction.user == self.host:
            await interaction.response.send_message("You can't join your own game!", ephemeral=True)
            return
        await self._finish(interaction, interaction.user, Difficulty.NORMAL)

    async def play_bot(self, interaction: discord.Interaction, difficulty: Difficulty) -> None:
        if interaction.user != self.host:
            await interaction.response.send_message("Only the host can pick the bot.", ephemeral=True)
            return
        await self._finish(interaction, self.ctx.me, difficulty)

    async def _finish(self, interaction: discord.Interaction, player: Participant, difficulty: Difficulty) -> None:
        await interaction.response.defer()
        self.result = Match(player, self.message, difficulty)
        self.stop()

    async def on_timeout(self) -> None:
        self.clear_items()
        self.add_item(discord.ui.Container(discord.ui.TextDisplay("\N{HOURGLASS} Nobody joined in time."), accent_colour=NEUTRAL_COLOR))
        with contextlib.suppress(discord.HTTPException):
            await self.message.edit(view=self)


async def wait_for_opponent(ctx: commands.Context[Bot], *, title: str, allow_bot: bool = True) -> Match | None:
    """Post the lobby and wait. Returns ``None`` if nobody joined."""
    view = Lobby(ctx, title=title, allow_bot=allow_bot)
    view.message = await ctx.reply(view=view)
    await view.wait()
    return view.result


class MoveButton(discord.ui.Button["GameLayout"]):
    def __init__(self, game: BoardGame, move: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.game = game
        self.move = move

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.game.move(interaction, self.move)


class ResignButton(discord.ui.Button["GameLayout"]):
    def __init__(self, game: BoardGame) -> None:
        super().__init__(label="Resign", emoji="\N{WAVING WHITE FLAG}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.red)
        self.game = game

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.game.resign(interaction)


class GameLayout(discord.ui.LayoutView):
    def __init__(self, game: BoardGame) -> None:
        super().__init__(timeout=None)
        self.game = game
        self.rebuild()

    def rebuild(self) -> None:
        game = self.game
        self.clear_items()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(game.header()),
                discord.ui.Separator(),
                *game.board_items(),
                accent_colour=game.accent,
            )
        )


class BoardGame(abc.ABC):
    """Two-player, turn-based game with an optional bot as the second (or first) player."""

    TITLE: ClassVar[str]
    ICON: ClassVar[str]
    PIECES: ClassVar[tuple[str, str]]
    COLORS: ClassVar[tuple[discord.Colour, discord.Colour]]

    def __init__(self, first: Participant, second: Participant, *, difficulty: Difficulty = Difficulty.NORMAL) -> None:
        self.players: tuple[Participant, Participant] = (first, second)
        self.difficulty = difficulty

        self.turn_index = 0
        self.outcome: Outcome | None = None
        self.winner: Participant | None = None
        self.thinking = False

        self.message: discord.Message
        self.view: GameLayout

        self._lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._idle_timeout = 300.0
        self._last_active = 0.0
        self._idle_task: asyncio.Task[None] | None = None

    @abc.abstractmethod
    def legal_moves(self) -> list[int]: ...

    @abc.abstractmethod
    def place(self, move: int) -> None:
        """Put the current player's piece down."""

    @abc.abstractmethod
    def check_win(self) -> bool:
        """Did the move that was just placed win the game?"""

    @abc.abstractmethod
    def is_full(self) -> bool: ...

    @abc.abstractmethod
    def choose_bot_move(self) -> int:
        """Pick a move for the current player. Runs in a worker thread."""

    @abc.abstractmethod
    def board_items(self) -> list[discord.ui.Item[Any]]:
        """Everything under the header: board, controls..."""

    async def render_files(self) -> list[discord.File]:
        """Attachments for games that draw an image. Default: none."""
        return []

    @property
    def turn(self) -> Participant:
        return self.players[self.turn_index]

    @property
    def vs_bot(self) -> bool:
        return any(p.bot for p in self.players)

    @property
    def accent(self) -> discord.Colour:
        match self.outcome:
            case None:
                return self.COLORS[self.turn_index]
            case Outcome.WIN | Outcome.RESIGN:
                return WIN_COLOR
            case _:
                return NEUTRAL_COLOR

    def header(self) -> str:
        first, second = self.players
        lines = [
            f"## {self.ICON} {self.TITLE}",
            f"{self.PIECES[0]} {first.mention}  **vs**  {self.PIECES[1]} {second.mention}",
        ]

        match self.outcome:
            case None if self.thinking:
                status = f"\N{THINKING FACE} {self.turn.mention} is thinking…"
            case None:
                status = f"{self.PIECES[self.turn_index]} {self.turn.mention}'s turn"
            case Outcome.WIN:
                assert self.winner is not None
                status = f"\N{TROPHY} {self.winner.mention} wins!"
            case Outcome.RESIGN:
                assert self.winner is not None
                loser = self.players[1 - self.players.index(self.winner)]
                status = f"\N{WAVING WHITE FLAG}\N{VARIATION SELECTOR-16} {loser.mention} resigned, {self.winner.mention} wins!"
            case Outcome.DRAW:
                status = "\N{HANDSHAKE} It's a draw!"
            case Outcome.TIMEOUT:
                status = "\N{ALARM CLOCK} Timed out, nobody wins."

        lines.append(f"**{status}**")
        if self.vs_bot:
            lines.append(f"-# \N{ROBOT FACE} Bot difficulty: {self.difficulty.value}")
        return "\n".join(lines)

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        message: discord.Message | None = None,
        idle_timeout: float = 300.0,
    ) -> discord.Message:
        """Show the game and wait for it to finish.

        Pass the lobby's ``message`` to turn it into the game instead of posting a new one.
        """
        self._idle_timeout = idle_timeout
        self.thinking = self.turn.bot
        self.view = GameLayout(self)

        files = await self.render_files()
        kwargs: dict[str, Any] = {"view": self.view}
        if message is None:
            if files:
                kwargs["files"] = files
            self.message = await ctx.reply(**kwargs)
        else:
            kwargs["attachments"] = files
            self.message = await message.edit(**kwargs)

        self._touch()
        self._idle_task = asyncio.create_task(self._watch_idle())
        try:
            if self.thinking:
                await self._bot_move()
            await self._done.wait()
        finally:
            self._idle_task.cancel()
        return self.message

    def _touch(self) -> None:
        self._last_active = asyncio.get_running_loop().time()

    async def _watch_idle(self) -> None:
        loop = asyncio.get_running_loop()
        remaining = self._last_active + self._idle_timeout - loop.time()
        while remaining > 0:
            try:
                await asyncio.sleep(remaining)
            except asyncio.CancelledError:
                return
            remaining = self._last_active + self._idle_timeout - loop.time()

        with contextlib.suppress(discord.HTTPException):
            await self._end(Outcome.TIMEOUT)

    def _problem_with(self, user: discord.abc.User, move: int) -> str | None:
        if self.outcome is not None:
            return "This game is already over."
        if user not in self.players:
            return "You are not part of this game!"
        if user != self.turn:
            return "\N{ROBOT FACE} Hold on, the bot is thinking…" if self.turn.bot else "It's not your turn yet!"
        if move not in self.legal_moves():
            return "That move isn't available."
        return None

    def apply(self, move: int) -> None:
        self.place(move)
        if self.check_win():
            self.outcome = Outcome.WIN
            self.winner = self.turn
        elif self.is_full():
            self.outcome = Outcome.DRAW
        else:
            self.turn_index ^= 1

    async def move(self, interaction: discord.Interaction, move: int) -> None:
        async with self._lock:
            problem = self._problem_with(interaction.user, move)
            if problem is not None:
                await interaction.response.send_message(problem, ephemeral=True)
                return

            self._touch()
            self.apply(move)
            self.thinking = self.outcome is None and self.turn.bot
            await self._push(interaction)

        if self.thinking:
            await self._bot_move()

    async def resign(self, interaction: discord.Interaction) -> None:
        if interaction.user not in self.players:
            await interaction.response.send_message("You are not part of this game!", ephemeral=True)
            return

        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return

            quitter = self.players.index(interaction.user)
            self.winner = self.players[1 - quitter]
            self.outcome = Outcome.RESIGN
            self.thinking = False
            await self._push(interaction, rerender=False)

    async def _end(self, outcome: Outcome) -> None:
        async with self._lock:
            if self.outcome is not None:
                return
            self.outcome = outcome
            self.thinking = False
            await self._push(rerender=False)

    async def _bot_move(self) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        move = await asyncio.to_thread(self.choose_bot_move)
        delay = BOT_MIN_THINK_TIME - (loop.time() - started)
        if delay > 0:
            await asyncio.sleep(delay)

        async with self._lock:
            if self.outcome is not None:
                return
            self._touch()
            self.apply(move)
            self.thinking = False
            await self._push()

    async def _push(self, interaction: discord.Interaction | None = None, *, rerender: bool = True) -> None:
        kwargs: dict[str, Any] = {}
        files = await self.render_files()
        if rerender and files:
            kwargs["attachments"] = files

        self.view.rebuild()
        kwargs["view"] = self.view

        try:
            if interaction is not None:
                await interaction.response.edit_message(**kwargs)
            else:
                await self.message.edit(**kwargs)
        except discord.NotFound:
            if self.outcome is None:
                self.outcome = Outcome.TIMEOUT
        finally:
            if self.outcome is not None:
                self.view.stop()
                self._done.set()
