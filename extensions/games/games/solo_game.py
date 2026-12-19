# extensions/games/games/solo_game.py

from __future__ import annotations

import abc
import asyncio
import contextlib
import enum
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, ClassVar, Final

import discord
from discord.ext import commands

from .board_game import NEUTRAL_COLOR, WIN_COLOR
from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot

BLANK: Final[str] = "\N{ZERO WIDTH SPACE}"
DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(88, 101, 242)
LOSE_COLOR: Final[discord.Colour] = discord.Colour.from_rgb(186, 68, 68)


class Outcome(enum.Enum):
    WON = "\N{PARTY POPPER} **You won!**"
    LOST = "\N{DIZZY FACE} **You lost!**"
    GAVE_UP = "\N{BROKEN HEART} **You gave up.**"
    TIMEOUT = "\N{ALARM CLOCK} **Timed out.**"


class CallbackButton(discord.ui.Button["SoloLayout"]):
    def __init__(self, handler: Callable[[discord.Interaction], Awaitable[None]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.handler = handler

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.handler(interaction)


class SoloLayout(discord.ui.LayoutView):
    def __init__(self, game: SoloGame) -> None:
        super().__init__(timeout=None)
        self.game = game
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user == self.game.player:
            return True
        await interaction.response.send_message("This isn't your game!", ephemeral=True)
        return False

    def rebuild(self) -> None:
        game = self.game
        self.clear_items()

        children: list[discord.ui.Item[Any]] = [discord.ui.TextDisplay(game.header())]
        body = game.body_items()
        if body:
            children += [discord.ui.Separator(), *body]

        self.add_item(discord.ui.Container(*children, accent_colour=game.accent))


class SoloGame(abc.ABC):
    TITLE: ClassVar[str]
    ICON: ClassVar[str]
    GUIDE: ClassVar[str]
    IDLE_TIMEOUT: ClassVar[float] = 300.0

    player: Player
    message: discord.Message
    view: SoloLayout

    def __init__(self) -> None:
        self.outcome: Outcome | None = None
        self.accent_color: DiscordColor = DEFAULT_ACCENT
        self.started_at = 0.0
        self.finished_at: float | None = None

        self._lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._idle_timeout = self.IDLE_TIMEOUT
        self._last_active = 0.0
        self._idle_task: asyncio.Task[None] | None = None

    @abc.abstractmethod
    def status(self) -> str: ...

    @abc.abstractmethod
    def summary(self) -> str: ...

    @abc.abstractmethod
    def body_items(self) -> list[discord.ui.Item[Any]]: ...

    async def prepare(self) -> list[discord.File]:
        return []

    async def after_start(self) -> None:
        return

    @property
    def accent(self) -> discord.Colour | int:
        match self.outcome:
            case None:
                return self.accent_color
            case Outcome.WON:
                return WIN_COLOR
            case Outcome.LOST:
                return LOSE_COLOR
            case _:
                return NEUTRAL_COLOR

    @property
    def elapsed_text(self) -> str:
        minutes, seconds = divmod(int((self.finished_at or time.monotonic()) - self.started_at), 60)
        return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"

    def header(self) -> str:
        title = f"### {self.ICON} {self.TITLE} \N{MIDDLE DOT} {self.player.display_name}"
        if self.outcome is None:
            return f"{title}\n{self.status()}"
        return f"{title}\n{self.outcome.value}\n\n{self.summary()}"

    def controls(self, *extra: discord.ui.Button[Any]) -> discord.ui.ActionRow[Any]:
        return discord.ui.ActionRow(
            *extra,
            CallbackButton(self.show_guide, label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray),
            CallbackButton(self.give_up, label="Give up", emoji="\N{BROKEN HEART}", style=discord.ButtonStyle.red),
        )

    async def show_guide(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(self.GUIDE, ephemeral=True)

    async def give_up(self, interaction: discord.Interaction) -> None:
        await self.end(Outcome.GAVE_UP, interaction)

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        accent_color: DiscordColor = DEFAULT_ACCENT,
        idle_timeout: float | None = None,
    ) -> discord.Message:
        self.player = ctx.author
        self.accent_color = accent_color
        if idle_timeout is not None:
            self._idle_timeout = idle_timeout

        files = await self.prepare()
        self.view = SoloLayout(self)

        self.message = await ctx.reply(view=self.view, files=files)

        self.started_at = time.monotonic()
        self._touch()
        self._idle_task = asyncio.create_task(self._watch_idle())
        try:
            await self.after_start()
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
            await asyncio.sleep(remaining)
            remaining = self._last_active + self._idle_timeout - loop.time()

        with contextlib.suppress(discord.HTTPException):
            await self.end(Outcome.TIMEOUT)

    async def end(self, outcome: Outcome, interaction: discord.Interaction | None = None) -> None:
        async with self._lock:
            if self.outcome is not None:
                if interaction is not None:
                    await interaction.response.send_message("This game is already over.", ephemeral=True)
                return
            self.outcome = outcome
            await self._push(interaction, files=[])

    async def _push(self, interaction: discord.Interaction | None = None, *, files: list[discord.File] | None = None) -> None:
        if self.outcome is not None and self.finished_at is None:
            self.finished_at = time.monotonic()

        kwargs: dict[str, Any] = {}
        if files is not None:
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
