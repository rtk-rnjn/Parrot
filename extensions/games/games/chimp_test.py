# extensions/games/games/chimp_test.py

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import random
from functools import partial
from typing import Any, Final

import discord

from .solo_game import BLANK, LOSE_COLOR, CallbackButton, Outcome, SoloGame

GRID: Final[int] = 5

GUIDE: Final[str] = (
    "## \N{MONKEY FACE} How to play\n"
    "Memorize the positions of the numbered tiles, then press them in ascending order from **1**.\n\n"
    "\N{LARGE BLUE SQUARE} After your first press (or once the timer runs out), the remaining numbers hide.\n"
    "\N{LARGE GREEN SQUARE} Correct tiles stay revealed in green.\n"
    "\N{LARGE RED SQUARE} A wrong tile costs a life.\n\n"
    "-# Clear every number before running out of lives."
)


class ChimpTest(SoloGame):
    """Chimpanzee memory test, Components V2."""

    TITLE = "Chimp Test"
    ICON = "\N{MONKEY FACE}"
    GUIDE = GUIDE

    def __init__(
        self,
        count: int = 9,
        *,
        lives: int = 1,
        highlight_tiles: bool = True,
        initial_sleep: float | None = None,
        button_style: discord.ButtonStyle = discord.ButtonStyle.blurple,
    ) -> None:
        super().__init__()
        if count not in range(1, GRID * GRID + 1):
            msg = f"Count must be an integer between 1 and {GRID * GRID}"
            raise ValueError(msg)
        if lives < 1:
            msg = "Lives must be at least 1"
            raise ValueError(msg)
        if initial_sleep is not None and initial_sleep <= 0:
            msg = "Initial sleep must be positive"
            raise ValueError(msg)

        self.count = count
        self.max_lives = lives
        self.lives = lives
        self.highlight_tiles = highlight_tiles
        self.initial_sleep = initial_sleep
        self.button_style = button_style

        self.coordinates = random.sample(range(GRID * GRID), count)
        self.grid = [0] * (GRID * GRID)
        for num, pos in enumerate(self.coordinates, start=1):
            self.grid[pos] = num

        self.step = 0
        self.hidden = False
        self.wrong_guesses: set[int] = set()
        self.hide_at: dt.datetime | None = None

    @property
    def accent(self) -> discord.Colour | int:
        return LOSE_COLOR if self.wrong_guesses and self.outcome is None else super().accent

    async def prepare(self) -> list[discord.File]:
        if self.initial_sleep is not None:
            self.hide_at = discord.utils.utcnow() + dt.timedelta(seconds=self.initial_sleep + 1)
        return []

    async def after_start(self) -> None:
        if self.initial_sleep is None:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._done.wait(), timeout=self.initial_sleep)
        async with self._lock:
            if self.outcome is not None or self.hidden:
                return
            self._touch()
            self.hidden = True
            await self._push()

    def status(self) -> str:
        progress = f"Progress: **{self.step}/{self.count}** \N{MIDDLE DOT} Lives: **{self.lives}/{self.max_lives}**"
        if not self.hidden and self.hide_at is not None:
            return f"{progress} \N{MIDDLE DOT} Hides {discord.utils.format_dt(self.hide_at, 'R')}"
        return progress

    def summary(self) -> str:
        return (
            f"**Progress:** `{self.step}/{self.count}` \N{MIDDLE DOT} "
            f"**Lives:** `{self.lives}/{self.max_lives}` \N{MIDDLE DOT} "
            f"**Time:** `{self.elapsed_text}`"
        )

    async def pick(self, index: int, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return

            value = self.grid[index]
            if value == 0 or value <= self.step:
                await interaction.response.defer()
                return

            self._touch()
            self.hidden = True

            if index == self.coordinates[self.step]:
                self.step += 1
                self.wrong_guesses.clear()
                if self.step == self.count:
                    self.outcome = Outcome.WON
            else:
                self.lives -= 1
                self.wrong_guesses.add(index)
                if self.lives == 0:
                    self.outcome = Outcome.LOST

            await self._push(interaction)

    def _tile(self, index: int) -> discord.ui.Button[Any]:
        value = self.grid[index]
        done = self.outcome is not None
        handler = partial(self.pick, index)

        if value == 0:
            return CallbackButton(handler, label=BLANK, style=discord.ButtonStyle.gray, disabled=True)
        if value <= self.step:
            return CallbackButton(handler, label=str(value), style=discord.ButtonStyle.green, disabled=True)
        if done:
            style = (
                discord.ButtonStyle.red if index in self.wrong_guesses else (self.button_style if self.highlight_tiles else discord.ButtonStyle.gray)
            )
            return CallbackButton(handler, label=str(value), style=style, disabled=True)
        if not self.hidden:
            return CallbackButton(handler, label=str(value), style=discord.ButtonStyle.gray)

        if index in self.wrong_guesses:
            style = discord.ButtonStyle.red
        elif self.highlight_tiles:
            style = self.button_style
        else:
            style = discord.ButtonStyle.gray
        return CallbackButton(handler, label=BLANK, style=style)

    def body_items(self) -> list[discord.ui.Item[Any]]:
        rows: list[discord.ui.Item[Any]] = [discord.ui.ActionRow(*(self._tile(r * GRID + c) for c in range(GRID))) for r in range(GRID)]
        if self.outcome is None:
            rows += [discord.ui.Separator(), self.controls()]
        return rows
