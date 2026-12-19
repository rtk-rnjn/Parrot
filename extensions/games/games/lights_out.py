# extensions/games/games/lights_out.py

from __future__ import annotations

import random
from functools import partial
from typing import Any, Final, Literal

import discord

from .solo_game import BLANK, CallbackButton, Outcome, SoloGame

BULB: Final[str] = "\N{ELECTRIC LIGHT BULB}"

GUIDE: Final[str] = (
    "## \N{ELECTRIC LIGHT BULB} How to play\n"
    "Turn off every light on the board.\n\n"
    "\N{LARGE GREEN SQUARE} Pressing a tile flips **itself** and its **orthogonal neighbors** (up, down, left, right).\n"
    "\N{BLACK LARGE SQUARE} Off tiles are dark; lit tiles glow with a bulb.\n\n"
    "-# Every generated board is guaranteed to be solvable."
)


class LightsOut(SoloGame):
    """Lights Out puzzle, Components V2."""

    TITLE = "Lights Out"
    ICON = BULB
    GUIDE = GUIDE

    def __init__(
        self,
        count: Literal[1, 2, 3, 4, 5] = 4,
        *,
        button_style: discord.ButtonStyle = discord.ButtonStyle.green,
    ) -> None:
        super().__init__()
        if count not in range(1, 6):
            msg = "Count must be an integer between 1 and 5"
            raise ValueError(msg)

        self.count = count
        self.button_style = button_style
        self.moves = 0
        self.tiles: list[bool] = [False] * (count**2)
        self._shuffle()

    def _neighbors(self, index: int) -> list[int]:
        row, col = divmod(index, self.count)
        around = ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1))
        return [r * self.count + c for r, c in around if 0 <= r < self.count and 0 <= c < self.count]

    def _apply_toggle(self, index: int) -> None:
        self.tiles[index] = not self.tiles[index]
        for neighbor in self._neighbors(index):
            self.tiles[neighbor] = not self.tiles[neighbor]

    def _shuffle(self) -> None:
        self.tiles = [False] * (self.count**2)
        for index in range(self.count**2):
            if random.getrandbits(1):
                self._apply_toggle(index)

        if not any(self.tiles):
            self._apply_toggle(random.randrange(self.count**2))

    @property
    def lit(self) -> int:
        return sum(self.tiles)

    def status(self) -> str:
        return f"Moves: **{self.moves}** \N{MIDDLE DOT} Lit: **{self.lit}/{self.count**2}**"

    def summary(self) -> str:
        return f"**Moves:** `{self.moves}` \N{MIDDLE DOT} **Lit:** `{self.lit}/{self.count**2}` \N{MIDDLE DOT} **Time:** `{self.elapsed_text}`"

    async def press(self, index: int, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return

            self._touch()
            self._apply_toggle(index)
            self.moves += 1
            if not any(self.tiles):
                self.outcome = Outcome.WON

            await self._push(interaction)

    def _tile(self, index: int) -> discord.ui.Button[Any]:
        done = self.outcome is not None
        handler = partial(self.press, index)
        if self.tiles[index]:
            return CallbackButton(handler, emoji=BULB, style=self.button_style, disabled=done)
        return CallbackButton(handler, label=BLANK, style=discord.ButtonStyle.gray, disabled=done)

    def body_items(self) -> list[discord.ui.Item[Any]]:
        rows: list[discord.ui.Item[Any]] = [
            discord.ui.ActionRow(*(self._tile(r * self.count + c) for c in range(self.count))) for r in range(self.count)
        ]
        if self.outcome is None:
            rows += [discord.ui.Separator(), self.controls()]
        return rows
