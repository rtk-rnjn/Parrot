# extensions/games/games/number_memory.py

from __future__ import annotations

import asyncio
import datetime as dt
import random
import string
from io import BytesIO
from typing import Any, Final

import discord

__lazy_modules__ = {"PIL"}

from PIL import Image, ImageDraw, ImageFont

from .solo_game import CallbackButton, Outcome, SoloGame

BG: Final[tuple[int, int, int]] = (30, 31, 34)
FG: Final[tuple[int, int, int]] = (235, 235, 240)
PAD: Final[int] = 28
MIN_WIDTH: Final[int] = 280

GUIDE: Final[str] = (
    "## \N{INPUT SYMBOL FOR NUMBERS} How to play\n"
    "A number is shown for a few seconds. Memorize it, then press **Answer** and type it back.\n\n"
    "\N{UP-POINTING RED TRIANGLE} Every level adds **one digit** and a little more time to look.\n"
    "\N{CROSS MARK} One wrong answer ends the run.\n\n"
    "-# Only digits are accepted in the answer box."
)


class NumberInput(discord.ui.Modal, title="Your answer"):
    answer = discord.ui.TextInput(
        label="Number",
        style=discord.TextStyle.short,
        placeholder="Type the number you saw",
        required=True,
        min_length=1,
        max_length=100,
    )

    def __init__(self, game: NumberMemory) -> None:
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.game.submit(self.answer.value.strip(), interaction)


class NumberMemory(SoloGame):
    """Number memory test, Components V2."""

    TITLE = "Number Memory"
    ICON = "\N{INPUT SYMBOL FOR NUMBERS}"
    GUIDE = GUIDE
    IDLE_TIMEOUT = 120.0

    def __init__(self, font_size: int = 72, *, initial_pause: float = 2.0, pause_increment: float = 1.0) -> None:
        super().__init__()
        self.level = 1
        self.pause_time = initial_pause
        self.pause_increment = pause_increment
        self.number = self.generate_number()
        self.guess: str | None = None
        self.showing = True
        self.hide_at = self._hide_time()
        self._font = ImageFont.truetype("assets/ClearSans-Bold.ttf", font_size)

    def generate_number(self) -> str:
        return str(random.randint(1, 9)) + "".join(random.choices(string.digits, k=self.level - 1))

    def _hide_time(self) -> dt.datetime:
        return discord.utils.utcnow() + dt.timedelta(seconds=self.pause_time + 1)

    def _render(self) -> BytesIO:
        with Image.new("RGB", (1, 1)) as probe:
            left, top, right, bottom = ImageDraw.Draw(probe).textbbox((0, 0), self.number, font=self._font)

        width, height = int(right - left), int(bottom - top)
        size = (max(width + PAD * 2, MIN_WIDTH), height + PAD * 2)
        with Image.new("RGB", size, BG) as img:
            ImageDraw.Draw(img).text(((size[0] - width) / 2 - left, PAD - top), self.number, font=self._font, fill=FG)
            buf = BytesIO()
            img.save(buf, "PNG")
        buf.seek(0)
        return buf

    async def _file(self) -> discord.File:
        return discord.File(await asyncio.to_thread(self._render), "number.png")

    async def prepare(self) -> list[discord.File]:
        self.hide_at = self._hide_time()
        return [await self._file()]

    async def after_start(self) -> None:
        await self._hide_after_pause()

    async def _hide_after_pause(self) -> None:
        await asyncio.sleep(self.pause_time)
        async with self._lock:
            if self.outcome is not None:
                return
            self._touch()
            self.showing = False
            await self._push(files=[])

    def status(self) -> str:
        if self.showing:
            return f"Level **{self.level}** \N{MIDDLE DOT} Memorize it! Hides {discord.utils.format_dt(self.hide_at, 'R')}"
        return f"Level **{self.level}** \N{MIDDLE DOT} What was the number?"

    def summary(self) -> str:
        text = f"**Levels cleared:** `{self.level - 1}` \N{MIDDLE DOT} **Time:** `{self.elapsed_text}`"
        if self.outcome is Outcome.LOST:
            return f"{text}\n```diff\nCorrect Number:\n+ {self.number}\nYour Guess:\n- {self.guess}\n```"
        return f"{text}\n-# The number was `{self.number}`"

    async def ask(self, interaction: discord.Interaction) -> None:
        if self.showing or self.outcome is not None:
            await interaction.response.send_message("Wait until the number disappears.", ephemeral=True)
            return
        await interaction.response.send_modal(NumberInput(self))

    async def submit(self, value: str, interaction: discord.Interaction) -> None:
        if not (value.isascii() and value.isdecimal()):
            await interaction.response.send_message(f"`{value}` is not a valid number!", ephemeral=True)
            return

        async with self._lock:
            if self.outcome is not None or self.showing:
                await interaction.response.send_message("This round is already over.", ephemeral=True)
                return

            self._touch()
            if value != self.number:
                self.guess = value
                self.outcome = Outcome.LOST
                await self._push(interaction, files=[])
                return

            self.level += 1
            self.pause_time += self.pause_increment
            self.number = self.generate_number()
            self.showing = True
            self.hide_at = self._hide_time()
            await self._push(interaction, files=[await self._file()])

        await self._hide_after_pause()

    def body_items(self) -> list[discord.ui.Item[Any]]:
        if self.outcome is not None:
            return []

        items: list[discord.ui.Item[Any]] = []
        if self.showing:
            items += [discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://number.png")), discord.ui.Separator()]

        answer = CallbackButton(
            self.ask,
            label="Answer",
            emoji="\N{MEMO}",
            style=discord.ButtonStyle.blurple,
            disabled=self.showing,
        )
        items.append(self.controls(answer))
        return items
