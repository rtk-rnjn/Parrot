# extensions/games/games/memory_game.py

from __future__ import annotations

import asyncio
import random
from functools import partial
from typing import Any, ClassVar, Final

import discord

from .solo_game import BLANK, LOSE_COLOR, CallbackButton, Outcome, SoloGame

GRID: Final[int] = 5
PAIRS: Final[int] = GRID * GRID // 2
CENTER: Final[int] = GRID * GRID // 2

GUIDE: Final[str] = (
    "## \N{PLAYING CARD BLACK JOKER} How to play\n"
    "Flip two cards at a time and find all the matching pairs.\n\n"
    "\N{LARGE BLUE SQUARE} The first card you flip stays open.\n"
    "\N{LARGE RED SQUARE} A mismatch flips back after a moment.\n"
    "\N{LARGE GREEN SQUARE} A match stays open for good.\n\n"
    "-# Clear the board in as few moves as you can."
)


class MemoryGame(SoloGame):
    """Memory card matching game, Components V2."""

    TITLE = "Memory Game"
    ICON = "\N{PLAYING CARD BLACK JOKER}"
    GUIDE = GUIDE

    DEFAULT_ITEMS: ClassVar[tuple[str, ...]] = (
        "\N{GRAPES}",
        "\N{WATERMELON}",
        "\N{TANGERINE}",
        "\N{LEMON}",
        "\N{PINEAPPLE}",
        "\N{RED APPLE}",
        "\N{PEACH}",
        "\N{STRAWBERRY}",
        "\N{CHERRIES}",
        "\N{KIWIFRUIT}",
        "\N{BANANA}",
        "\N{MANGO}",
    )

    def __init__(self, items: list[str] | None = None, *, pause_time: float = 0.7) -> None:
        super().__init__()
        pool = list(items or self.DEFAULT_ITEMS)
        if len(pool) != PAIRS:
            msg = f"Exactly {PAIRS} items are required"
            raise ValueError(msg)

        cards: list[str | None] = [*pool, *pool]
        random.shuffle(cards)
        cards.insert(CENTER, None)

        self.cards = cards
        self.pause_time = pause_time
        self.moves = 0
        self.matched: set[int] = set()
        self.first: int | None = None
        self.mismatch: tuple[int, int] | None = None
        self.busy = False

    @property
    def accent(self) -> discord.Colour | int:
        return LOSE_COLOR if self.mismatch else super().accent

    def status(self) -> str:
        return f"Moves: **{self.moves}** \N{MIDDLE DOT} Pairs: **{len(self.matched) // 2}/{PAIRS}**"

    def summary(self) -> str:
        return (
            f"**Moves:** `{self.moves}` \N{MIDDLE DOT} **Pairs:** `{len(self.matched) // 2}/{PAIRS}` \N{MIDDLE DOT} **Time:** `{self.elapsed_text}`"
        )

    async def flip(self, index: int, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return
            if self.busy or index in self.matched or index == self.first or self.cards[index] is None:
                await interaction.response.defer()
                return

            self._touch()
            if self.first is None:
                self.first = index
                await self._push(interaction)
                return

            self.moves += 1
            if self.cards[self.first] == self.cards[index]:
                self.matched |= {self.first, index}
                self.first = None
                if len(self.matched) == PAIRS * 2:
                    self.outcome = Outcome.WON
                await self._push(interaction)
                return

            self.mismatch = (self.first, index)
            self.busy = True
            await self._push(interaction)

        await asyncio.sleep(self.pause_time)
        async with self._lock:
            self.first = self.mismatch = None
            self.busy = False
            if self.outcome is None:
                await self._push()

    def _card(self, index: int) -> discord.ui.Button[Any]:
        card = self.cards[index]
        done = self.outcome is not None
        handler = partial(self.flip, index)

        if card is None:
            return CallbackButton(handler, label=BLANK, style=discord.ButtonStyle.gray, disabled=True)
        if index in self.matched:
            return CallbackButton(handler, emoji=card, style=discord.ButtonStyle.green, disabled=True)
        if self.mismatch and index in self.mismatch:
            return CallbackButton(handler, emoji=card, style=discord.ButtonStyle.red, disabled=True)
        if index == self.first:
            return CallbackButton(handler, emoji=card, style=discord.ButtonStyle.blurple, disabled=True)
        if done:
            return CallbackButton(handler, emoji=card, style=discord.ButtonStyle.gray, disabled=True)
        return CallbackButton(handler, label=BLANK, style=discord.ButtonStyle.gray)

    def body_items(self) -> list[discord.ui.Item[Any]]:
        rows: list[discord.ui.Item[Any]] = [discord.ui.ActionRow(*(self._card(r * GRID + c) for c in range(GRID))) for r in range(GRID)]
        if self.outcome is None:
            rows += [discord.ui.Separator(), self.controls()]
        return rows
