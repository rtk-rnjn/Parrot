# extensions/games/games/typing_test.py

from __future__ import annotations

import asyncio
import contextlib
import pathlib
import random
import time
from functools import cache
from io import BytesIO
from typing import TYPE_CHECKING, Final, NamedTuple

import discord
from discord.ext import commands
from rapidfuzz import fuzz

__lazy_modules__ = {"jishaku.functools", "PIL"}

from jishaku.functools import executor_function as executor
from PIL import Image, ImageDraw, ImageFont

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot


WIDTH: Final[int] = 820
BORDER: Final[int] = 28
PAD_X: Final[int] = 32
PAD_Y: Final[int] = 26
HEADER_H: Final[int] = 52
LINE_H: Final[int] = 44

# Flat dark theme palette
RGB = tuple[int, int, int]
BG: Final[RGB] = (18, 18, 19)
SURFACE: Final[RGB] = (28, 28, 30)
OUTLINE: Final[RGB] = (58, 58, 60)
DOT: Final[RGB] = (40, 40, 44)
MUTED: Final[RGB] = (156, 158, 163)
WHITE: Final[RGB] = (242, 244, 247)
GREEN: Final[RGB] = (83, 141, 78)

DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(*GREEN)
MEDALS: Final[tuple[str, ...]] = (
    "\N{FIRST PLACE MEDAL}",
    "\N{SECOND PLACE MEDAL}",
    "\N{THIRD PLACE MEDAL}",
)


class Result(NamedTuple):
    user: Player
    elapsed: float
    accuracy: float
    wpm: float
    cpm: float


@cache
def load_sentences() -> tuple[str, ...]:
    with (pathlib.Path("assets") / "random_sentences.txt").open(encoding="utf-8") as file:
        return tuple(line.strip() for line in file if line.strip())


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""

    for word in text.split():
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)
    return lines


class TypingControls(discord.ui.ActionRow["TypingLayout"]):
    @property
    def game(self) -> TypingTest:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="End early", emoji="\N{BLACK SQUARE FOR STOP}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.red)
    async def end_early(self, interaction: discord.Interaction, _: discord.ui.Button[TypingLayout]) -> None:
        await self.game.finish(interaction, timed_out=False)


class TypingLayout(discord.ui.LayoutView):
    def __init__(self, game: TypingTest) -> None:
        super().__init__(timeout=None)
        self.game = game
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user == self.game.host:
            return True
        await interaction.response.send_message("Only the host can end this test early.", ephemeral=True)
        return False

    def rebuild(self) -> None:
        game = self.game
        self.clear_items()

        container = discord.ui.Container(accent_colour=game.accent_color)

        if not game.finished:
            header = (
                "## \N{KEYBOARD}\N{VARIATION SELECTOR-16} Typing Test\n"
                "Type the sentence shown below as fast and accurately as you can.\n"
                f"-# Started by {game.host.display_name} \N{MIDDLE DOT} {len(game.sentence.split())} words"
            )
        elif not game.results:
            status = "\N{HOURGLASS} **Time's up!**" if game.timed_out else "\N{BLACK SQUARE FOR STOP}\N{VARIATION SELECTOR-16} **Ended early.**"
            header = f"## \N{KEYBOARD}\N{VARIATION SELECTOR-16} Typing Test\n{status} Nobody finished."
        else:
            status = "\N{HOURGLASS} **Time's up!**" if game.timed_out else "\N{CHEQUERED FLAG} **Test complete!**"
            header = f"## \N{KEYBOARD}\N{VARIATION SELECTOR-16} Typing Test\n{status}"

        container.add_item(discord.ui.TextDisplay(header))
        container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://typing.png", description="Typing test sentence")))

        if game.results:
            lines: list[str] = []
            for idx, r in enumerate(game.results):
                rank = MEDALS[idx] if idx < len(MEDALS) else f"**{idx + 1}.**"
                lines.append(
                    f"{rank} {r.user.mention} \N{MIDDLE DOT} `{r.wpm:.0f} WPM` "
                    f"\N{MIDDLE DOT} `{r.cpm:.0f} CPM` \N{MIDDLE DOT} `{r.accuracy:.1f}%` \N{MIDDLE DOT} `{r.elapsed:.2f}s`"
                )
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay("\n".join(lines)))

        if game.finished:
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(f"-# Sentence: {game.sentence}"))
        else:
            container.add_item(discord.ui.Separator())
            container.add_item(TypingControls())

        self.add_item(container)


class TypingTest:
    """Typing speed test, Components V2.

    Renders the target sentence as an image to prevent copy-pasting and
    tracks WPM, CPM, accuracy, and completion time for every participant.
    """

    host: Player
    message: discord.Message
    view: TypingLayout

    def __init__(self, sentence: str | None = None) -> None:
        self.sentence = sentence.strip() if sentence else random.choice(load_sentences())
        self.accent_color: DiscordColor = DEFAULT_ACCENT

        self.results: list[Result] = []
        self.completed: set[int] = set()
        self.finished: bool = False
        self.timed_out: bool = False

        self._lock = asyncio.Lock()
        self._done = asyncio.Event()

        self._meta_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 15)
        self._text_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 28)

    @executor
    def render_image(self) -> BytesIO:
        text_area_w = WIDTH - (BORDER + PAD_X) * 2
        with Image.new("RGB", (WIDTH, 1), BG) as tmp:
            lines = _wrap_text(ImageDraw.Draw(tmp), self.sentence, self._text_font, text_area_w)

        card_h = HEADER_H + PAD_Y * 2 + max(1, len(lines)) * LINE_H
        height = BORDER * 2 + card_h

        with Image.new("RGB", (WIDTH, height), BG) as img:
            draw = ImageDraw.Draw(img)

            card_box = (BORDER, BORDER, WIDTH - BORDER, height - BORDER)
            draw.rounded_rectangle(card_box, radius=14, fill=SURFACE, outline=OUTLINE, width=2)

            # Subtle flat dot pattern inside the text area (deters simple OCR without hurting readability)
            body_top = BORDER + HEADER_H
            for gy in range(body_top + 14, height - BORDER - 10, 18):
                for gx in range(BORDER + 18, WIDTH - BORDER - 14, 18):
                    draw.rectangle((gx, gy, gx + 1, gy + 1), fill=DOT)

            # Header bar
            header_y = BORDER + HEADER_H // 2
            draw.text((BORDER + PAD_X, header_y), "TYPE THIS SENTENCE", font=self._meta_font, anchor="lm", fill=GREEN)

            meta = f"{len(self.sentence.split())} WORDS  |  {len(self.sentence)} CHARS"
            draw.text((WIDTH - BORDER - PAD_X, header_y), meta, font=self._meta_font, anchor="rm", fill=MUTED)
            draw.line((BORDER + 16, body_top, WIDTH - BORDER - 16, body_top), fill=OUTLINE, width=2)

            # Sentence text with subtle per-word baseline jitter
            y = body_top + PAD_Y + LINE_H // 2
            space_w = draw.textlength(" ", font=self._text_font)
            for line in lines:
                x = float(BORDER + PAD_X)
                for word in line.split():
                    jitter = random.randint(-1, 1)
                    draw.text((x, y + jitter), word, font=self._text_font, anchor="lm", fill=WHITE)
                    x += draw.textlength(word, font=self._text_font) + space_w
                y += LINE_H

            buf = BytesIO()
            img.save(buf, "PNG")
        buf.seek(0)
        return buf

    async def _collect(
        self,
        ctx: commands.Context[Bot],
        *,
        start_time: float,
        required_accuracy: float,
    ) -> None:
        def check(message: discord.Message) -> bool:
            if message.channel.id != self.message.channel.id or message.author.bot:
                return False
            if message.author.id in self.completed:
                return False
            return fuzz.ratio(self.sentence, message.content.strip()) >= required_accuracy

        while not ctx.bot.is_closed() and not self.finished:
            message: discord.Message = await ctx.bot.wait_for("message", check=check)
            elapsed = max(0.01, time.perf_counter() - start_time)
            accuracy = fuzz.ratio(self.sentence, message.content.strip())
            cpm = len(self.sentence) / elapsed * 60
            wpm = cpm / 5

            async with self._lock:
                if self.finished or message.author.id in self.completed:
                    continue
                self.completed.add(message.author.id)
                self.results.append(Result(message.author, elapsed, accuracy, wpm, cpm))
                await self._push()

    async def finish(
        self,
        interaction: discord.Interaction | None = None,
        *,
        timed_out: bool = False,
    ) -> None:
        async with self._lock:
            if self.finished:
                return
            self.finished = True
            self.timed_out = timed_out
            await self._push(interaction)
            self._done.set()

    async def _push(self, interaction: discord.Interaction | None = None) -> None:
        self.view.rebuild()
        try:
            if interaction is not None:
                await interaction.response.edit_message(view=self.view)
            else:
                await self.message.edit(view=self.view)
        except discord.NotFound:
            self.finished = True
            self._done.set()
        finally:
            if self.finished:
                self.view.stop()

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        timeout: float | None = 60.0,
        accent_color: DiscordColor = DEFAULT_ACCENT,
        required_accuracy: float = 50.0,
    ) -> discord.Message:
        self.host = ctx.author
        self.accent_color = accent_color

        buf = await self.render_image()
        self.view = TypingLayout(self)
        self.message = await ctx.reply(view=self.view, file=discord.File(buf, "typing.png"))

        start_time = time.perf_counter()
        collector = asyncio.create_task(self._collect(ctx, start_time=start_time, required_accuracy=required_accuracy))
        try:
            async with asyncio.timeout(timeout):
                await self._done.wait()
        except TimeoutError:
            await self.finish(timed_out=True)
        finally:
            collector.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await collector

        return self.message
