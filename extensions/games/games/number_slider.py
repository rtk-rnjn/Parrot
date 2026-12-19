# extensions/games/games/number_slider.py

from __future__ import annotations

import random
from functools import partial
from typing import Any, Final, Literal

import discord

from .solo_game import BLANK, CallbackButton, Outcome, SoloGame

GUIDE: Final[str] = (
    "## \N{JIGSAW PUZZLE PIECE} How to play\n"
    "Put the tiles in ascending order, with the empty space in the last spot.\n\n"
    "\N{LEFTWARDS ARROW WITH HOOK} Press a tile **next to the empty space** to slide it in.\n"
    "\N{LARGE GREEN SQUARE} **Green** tiles are already in the right place.\n\n"
    "-# Fewer moves and a faster time make a better run."
)


class NumberSlider(SoloGame):
    """Number slider puzzle, Components V2."""

    TITLE = "Number Slider"
    ICON = "\N{JIGSAW PUZZLE PIECE}"
    GUIDE = GUIDE

    def __init__(self, count: Literal[2, 3, 4, 5] = 4) -> None:
        super().__init__()
        if count not in range(2, 6):
            msg = "Count must be an integer between 2 and 5"
            raise ValueError(msg)

        self.count = count
        self.moves = 0
        self.completed = [*range(1, count**2), 0]
        self.tiles = self.completed[:]
        self._shuffle()

    def _neighbors(self, index: int) -> list[int]:
        row, col = divmod(index, self.count)
        around = ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1))
        return [r * self.count + c for r, c in around if 0 <= r < self.count and 0 <= c < self.count]

    def _shuffle(self) -> None:
        blank, previous = self.tiles.index(0), -1
        for _ in range(self.count**6):
            target = random.choice([i for i in self._neighbors(blank) if i != previous])
            self.tiles[blank], self.tiles[target] = self.tiles[target], 0
            previous, blank = blank, target

        if self.tiles == self.completed:
            self._shuffle()

    @property
    def in_place(self) -> int:
        return sum(1 for tile, goal in zip(self.tiles, self.completed, strict=True) if tile and tile == goal)

    def status(self) -> str:
        return f"Moves: **{self.moves}** \N{MIDDLE DOT} In place: **{self.in_place}/{self.count**2 - 1}**"

    def summary(self) -> str:
        return f"**Moves:** `{self.moves}` \N{MIDDLE DOT} **Time:** `{self.elapsed_text}`\n**In place:** `{self.in_place}/{self.count**2 - 1}`"

    async def slide(self, tile: int, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return

            index, blank = self.tiles.index(tile), self.tiles.index(0)
            if index not in self._neighbors(blank):
                await interaction.response.defer()
                return

            self._touch()
            self.tiles[blank], self.tiles[index] = tile, 0
            self.moves += 1
            if self.tiles == self.completed:
                self.outcome = Outcome.WON

            await self._push(interaction)

    def body_items(self) -> list[discord.ui.Item[Any]]:
        done = self.outcome is not None
        rows: list[discord.ui.Item[Any]] = []

        for r in range(self.count):
            buttons: list[discord.ui.Button[Any]] = []
            for c in range(self.count):
                i = r * self.count + c
                tile = self.tiles[i]
                if tile == 0:
                    buttons.append(CallbackButton(partial(self.slide, tile), label=BLANK, style=discord.ButtonStyle.gray, disabled=True))
                    continue

                style = discord.ButtonStyle.green if tile == self.completed[i] else discord.ButtonStyle.gray
                buttons.append(CallbackButton(partial(self.slide, tile), label=str(tile), style=style, disabled=done))
            rows.append(discord.ui.ActionRow(*buttons))

        if not done:
            rows += [discord.ui.Separator(), self.controls()]
        return rows
