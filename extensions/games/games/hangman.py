# extensions/games/games/hangman.py

from __future__ import annotations

import asyncio
import contextlib
import enum
import random
import string
from functools import cache
from io import BytesIO
from typing import TYPE_CHECKING, Any, Final

import discord
from discord.ext import commands
from english_words import get_english_words_set

__lazy_modules__ = {"jishaku.functools", "PIL"}

from jishaku.functools import executor_function as executor
from PIL import Image, ImageDraw, ImageFont

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot


MAX_WRONG: Final[int] = 8
MIN_WORD_LENGTH: Final[int] = 4
MAX_WORD_LENGTH: Final[int] = 10

WIDTH: Final[int] = 640
HEIGHT: Final[int] = 564
BORDER: Final[int] = 32

KEY_W: Final[int] = 50
KEY_H: Final[int] = 54
KEY_GAP: Final[int] = 6
KEY_ROW_GAP: Final[int] = 8
KEY_ROWS: Final[tuple[str, ...]] = ("qwertyuiop", "asdfghjkl", "zxcvbnm")

# Flat dark theme palette (same family as Wordle)
RGB = tuple[int, int, int]
BG: Final[RGB] = (18, 18, 19)
SURFACE: Final[RGB] = (28, 28, 30)
OUTLINE: Final[RGB] = (58, 58, 60)
KEY_UNUSED: Final[RGB] = (129, 131, 132)
MUTED: Final[RGB] = (156, 158, 163)
WHITE: Final[RGB] = (255, 255, 255)
GREEN: Final[RGB] = (83, 141, 78)
YELLOW: Final[RGB] = (181, 159, 59)
RED: Final[RGB] = (186, 68, 68)
GALLOWS: Final[RGB] = (138, 141, 148)
BODY: Final[RGB] = (232, 234, 237)

DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(*GREEN)

GUIDE: Final[str] = (
    "## \N{MEMO} How to play\n"
    f"Reveal the hidden word before making **{MAX_WRONG} wrong guesses**.\n\n"
    "\N{LARGE GREEN SQUARE} letter is in the word\n"
    "\N{LARGE RED SQUARE} letter isn't in the word\n\n"
    "### Making a guess\n"
    "\N{KEYBOARD}\N{VARIATION SELECTOR-16} **Type** a single letter or the full word in this channel, or press **Guess**.\n"
    "Anything that isn't an unguessed letter or a valid word of the right length is ignored, so chatting is safe.\n\n"
    "-# The keyboard under the board tracks every letter you've tried."
)


class KeyState(enum.IntEnum):
    WRONG = 0
    CORRECT = 1


KEY_COLOR: Final[dict[KeyState, RGB]] = {
    KeyState.WRONG: RED,
    KeyState.CORRECT: GREEN,
}


class Outcome(enum.Enum):
    WON = "\N{PARTY POPPER} **Solved!** The word was **{word}** ({wrong}/{max_wrong} wrong)."
    LOST = "\N{DIZZY FACE} **Out of lives.** The word was **{word}**."
    GAVE_UP = "\N{BROKEN HEART} **You gave up.** The word was **{word}**."
    TIMEOUT = "\N{ALARM CLOCK} **Timed out.** The word was **{word}**."


@cache
def load_words() -> frozenset[str]:
    return frozenset(w for w in get_english_words_set(["web2"], alpha=True, lower=True) if len(w) > 1 and w.isascii())


@cache
def playable_words() -> tuple[str, ...]:
    return tuple(w for w in load_words() if MIN_WORD_LENGTH <= len(w) <= MAX_WORD_LENGTH)


class Hangman:
    """Hangman game logic and board renderer."""

    word: str

    def __init__(self, word: str | None = None) -> None:
        self._valid_set = load_words()

        if word is not None:
            cleaned = word.strip().lower()
            if len(cleaned) < 2 or not (cleaned.isascii() and cleaned.isalpha()):  # noqa: PLR2004
                msg = "Word must be an ASCII alphabetical string of at least 2 letters"
                raise ValueError(msg)
            self.word = cleaned
        else:
            self.word = random.choice(playable_words())

        self.keys: dict[str, KeyState] = {}
        self.wrong_letters: list[str] = []
        self.wrong_guesses: int = 0

        self._label_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 15)
        self._stat_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 20)
        self._key_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 24)

    @property
    def lives_left(self) -> int:
        return max(0, MAX_WRONG - self.wrong_guesses)

    @property
    def is_won(self) -> bool:
        return all(self.keys.get(ch) is KeyState.CORRECT for ch in self.word)

    @property
    def is_lost(self) -> bool:
        return self.wrong_guesses >= MAX_WRONG

    def is_valid_guess(self, guess: str) -> bool:
        if not (guess.isascii() and guess.isalpha()):
            return False
        if len(guess) == 1:
            return guess in string.ascii_lowercase and guess not in self.keys
        if len(guess) == len(self.word):
            return guess == self.word or guess in self._valid_set
        return False

    def parse_guess(self, guess: str) -> bool:
        """Apply a validated guess. Returns ``True`` if the word is now solved."""
        if len(guess) == 1:
            if guess in self.word:
                self.keys[guess] = KeyState.CORRECT
            else:
                self.keys[guess] = KeyState.WRONG
                self.wrong_letters.append(guess)
                self.wrong_guesses += 1
            return self.is_won

        if guess == self.word:
            for ch in self.word:
                self.keys[ch] = KeyState.CORRECT
            return True

        self.wrong_guesses += 1
        return False

    def _draw_gallows(self, draw: ImageDraw.ImageDraw, *, failed: bool) -> None:
        stage = self.wrong_guesses
        body_color = RED if failed else BODY

        # Base and upright post (always visible)
        draw.line((74, 220, 214, 220), fill=GALLOWS, width=8)
        draw.line((114, 220, 114, 48), fill=GALLOWS, width=8)

        if stage >= 1:
            draw.line((110, 48, 208, 48), fill=GALLOWS, width=8)
            draw.line((114, 78, 144, 48), fill=GALLOWS, width=6)
        if stage >= 2:  # noqa: PLR2004
            draw.line((204, 52, 204, 78), fill=YELLOW, width=5)
        if stage >= 3:  # noqa: PLR2004
            draw.ellipse((186, 78, 222, 114), outline=body_color, width=5)
        if stage >= 4:  # noqa: PLR2004
            draw.line((204, 114, 204, 162), fill=body_color, width=5)
        if stage >= 5:  # noqa: PLR2004
            draw.line((204, 126, 178, 148), fill=body_color, width=5)
        if stage >= 6:  # noqa: PLR2004
            draw.line((204, 126, 230, 148), fill=body_color, width=5)
        if stage >= 7:  # noqa: PLR2004
            draw.line((204, 162, 182, 196), fill=body_color, width=5)
        if stage >= 8:  # noqa: PLR2004
            draw.line((204, 162, 226, 196), fill=body_color, width=5)
            # X eyes on game over
            for ex in (197, 211):
                draw.line((ex - 3, 90, ex + 3, 96), fill=RED, width=2)
                draw.line((ex + 3, 90, ex - 3, 96), fill=RED, width=2)

    def _draw_status(self, draw: ImageDraw.ImageDraw) -> None:
        x0 = 300
        draw.text((x0, 50), "LIVES", font=self._label_font, fill=MUTED)

        pip_color = GREEN if self.lives_left > 4 else (YELLOW if self.lives_left > 1 else RED)  # noqa: PLR2004
        pip_w, pip_h, pip_gap = 28, 18, 6
        for i in range(MAX_WRONG):
            px = x0 + i * (pip_w + pip_gap)
            fill = pip_color if i < self.lives_left else OUTLINE
            draw.rounded_rectangle((px, 76, px + pip_w, 76 + pip_h), radius=4, fill=fill)

        draw.text((x0, 108), f"{self.lives_left} / {MAX_WRONG} remaining", font=self._stat_font, fill=WHITE)

        draw.text((x0, 152), "WRONG LETTERS", font=self._label_font, fill=MUTED)
        missed = " ".join(ch.upper() for ch in self.wrong_letters) if self.wrong_letters else "NONE"
        draw.text((x0, 178), missed, font=self._stat_font, fill=RED if self.wrong_letters else MUTED)

    def _draw_word(self, draw: ImageDraw.ImageDraw, *, reveal_all: bool) -> None:
        n = len(self.word)
        usable_w = WIDTH - BORDER * 2
        gap = 8 if n <= 10 else 6  # noqa: PLR2004
        tile_w = min(58, (usable_w - gap * (n - 1)) // n)
        tile_h = min(66, int(tile_w * 1.15))
        word_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", max(18, int(tile_w * 0.62)))

        total_w = n * tile_w + (n - 1) * gap
        x = (WIDTH - total_w) // 2
        y = 266 + (68 - tile_h) // 2
        solved = self.is_won

        for ch in self.word:
            guessed = self.keys.get(ch) is KeyState.CORRECT
            box = (x, y, x + tile_w, y + tile_h)

            if solved:
                draw.rounded_rectangle(box, radius=8, fill=GREEN)
                draw.text((x + tile_w / 2, y + tile_h / 2), ch.upper(), font=word_font, anchor="mm", fill=WHITE)
            elif guessed:
                draw.rounded_rectangle(box, radius=8, fill=SURFACE, outline=GREEN, width=3)
                draw.text((x + tile_w / 2, y + tile_h / 2), ch.upper(), font=word_font, anchor="mm", fill=WHITE)
            elif reveal_all:
                draw.rounded_rectangle(box, radius=8, fill=RED)
                draw.text((x + tile_w / 2, y + tile_h / 2), ch.upper(), font=word_font, anchor="mm", fill=WHITE)
            else:
                draw.rounded_rectangle(box, radius=8, fill=SURFACE, outline=OUTLINE, width=2)
                pad = max(8, tile_w // 5)
                draw.line((x + pad, y + tile_h - 12, x + tile_w - pad, y + tile_h - 12), fill=OUTLINE, width=3)

            x += tile_w + gap

    def _draw_keyboard(self, draw: ImageDraw.ImageDraw) -> None:
        y = 362
        for letters in KEY_ROWS:
            row_w = len(letters) * KEY_W + (len(letters) - 1) * KEY_GAP
            x = (WIDTH - row_w) // 2
            for letter in letters:
                state = self.keys.get(letter)
                color = KEY_UNUSED if state is None else KEY_COLOR[state]
                draw.rounded_rectangle((x, y, x + KEY_W, y + KEY_H), radius=8, fill=color)
                draw.text(
                    (x + KEY_W / 2, y + KEY_H / 2),
                    letter.upper(),
                    font=self._key_font,
                    anchor="mm",
                    fill=WHITE,
                )
                x += KEY_W + KEY_GAP
            y += KEY_H + KEY_ROW_GAP

    @executor
    def render_image(self, *, reveal_all: bool = False) -> BytesIO:
        with Image.new("RGB", (WIDTH, HEIGHT), BG) as img:
            draw = ImageDraw.Draw(img)

            # Top card: gallows + status
            draw.rounded_rectangle((BORDER, 24, WIDTH - BORDER, 242), radius=14, fill=SURFACE, outline=OUTLINE, width=2)
            draw.line((276, 44, 276, 222), fill=OUTLINE, width=2)

            self._draw_gallows(draw, failed=reveal_all and not self.is_won)
            self._draw_status(draw)
            self._draw_word(draw, reveal_all=reveal_all)
            self._draw_keyboard(draw)

            buf = BytesIO()
            img.save(buf, "PNG")
        buf.seek(0)
        return buf


class HangmanInput(discord.ui.Modal, title="Make a guess"):
    def __init__(self, game: BetaHangman) -> None:
        super().__init__()
        self.game = game

        self.guess = discord.ui.TextInput(
            label="Letter or full word",
            placeholder=f"1 letter or {len(game.word)}-letter word",
            style=discord.TextStyle.short,
            required=True,
            min_length=1,
            max_length=len(game.word),
        )
        self.add_item(self.guess)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guess = self.guess.value.strip().lower()
        word_len = len(self.game.word)

        if not (guess.isascii() and guess.isalpha()):
            await interaction.response.send_message("\N{CROSS MARK} Use ASCII letters only.", ephemeral=True)
            return

        if len(guess) == 1:
            if guess in self.game.keys:
                await interaction.response.send_message(
                    f"\N{CROSS MARK} You already guessed **{guess.upper()}**.",
                    ephemeral=True,
                )
                return
        elif len(guess) != word_len:
            await interaction.response.send_message(
                f"\N{CROSS MARK} Enter a single letter or a **{word_len}-letter** word.",
                ephemeral=True,
            )
            return
        elif not self.game.is_valid_guess(guess):
            await interaction.response.send_message("\N{CROSS MARK} That's not in my word list.", ephemeral=True)
            return

        if not await self.game.submit(guess, interaction):
            await interaction.response.send_message("This game is already over.", ephemeral=True)


class HangmanControls(discord.ui.ActionRow["HangmanLayout"]):
    """One method per button, no label checks."""

    @property
    def game(self) -> BetaHangman:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="Guess", emoji="\N{KEYBOARD}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.blurple)
    async def guess(self, interaction: discord.Interaction, _: discord.ui.Button[HangmanLayout]) -> None:
        await interaction.response.send_modal(HangmanInput(self.game))

    @discord.ui.button(label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray)
    async def guide(self, interaction: discord.Interaction, _: discord.ui.Button[HangmanLayout]) -> None:
        await interaction.response.send_message(GUIDE, ephemeral=True)

    @discord.ui.button(label="Give up", emoji="\N{BROKEN HEART}", style=discord.ButtonStyle.red)
    async def give_up(self, interaction: discord.Interaction, _: discord.ui.Button[HangmanLayout]) -> None:
        await self.game.end(Outcome.GAVE_UP, interaction, rerender=True)


class HangmanLayout(discord.ui.LayoutView):
    def __init__(self, game: BetaHangman) -> None:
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

        container = discord.ui.Container(accent_colour=game.accent_color)

        if game.outcome is None:
            header = (
                f"## \N{MEMO} Hangman\n"
                f"**{len(game.word)} letters** \N{MIDDLE DOT} **{game.lives_left}/{MAX_WRONG} lives** "
                f"\N{MIDDLE DOT} {game.player.display_name}'s game\n"
                "-# Type a letter or the full word in this channel, or press **Guess**."
            )
        else:
            result = game.outcome.value.format(
                word=game.word.upper(),
                wrong=game.wrong_guesses,
                max_wrong=MAX_WRONG,
            )
            header = f"## \N{MEMO} Hangman\n{result}"

        container.add_item(discord.ui.TextDisplay(header))
        container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://hangman.png", description="Hangman board")))

        if game.outcome is None:
            container.add_item(discord.ui.Separator())
            container.add_item(HangmanControls())

        self.add_item(container)


class BetaHangman(Hangman):
    """Hangman game, Components V2.

    Guess with the modal button, or type a letter or full word in the channel.
    """

    player: Player
    message: discord.Message
    view: HangmanLayout

    def __init__(self, word: str | None = None) -> None:
        super().__init__(word)
        self.outcome: Outcome | None = None
        self.accent_color: DiscordColor = DEFAULT_ACCENT

        self._lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._idle_timeout = 300.0
        self._last_active = 0.0
        self._idle_task: asyncio.Task[None] | None = None

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        accent_color: DiscordColor = DEFAULT_ACCENT,
        idle_timeout: float = 300.0,
    ) -> discord.Message:
        self.accent_color = accent_color
        self.player = ctx.author
        self._idle_timeout = idle_timeout

        buf = await self.render_image()
        self.view = HangmanLayout(self)
        self.message = await ctx.reply(view=self.view, file=discord.File(buf, "hangman.png"))

        self._touch()
        self._idle_task = asyncio.create_task(self._watch_idle())
        try:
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
            await self.end(Outcome.TIMEOUT, rerender=True)

    async def submit(self, guess: str, interaction: discord.Interaction | None = None) -> bool:
        """Apply a (pre-validated) guess. Returns ``False`` if the game was already over."""
        async with self._lock:
            if self.outcome is not None:
                return False

            self._touch()
            if self.parse_guess(guess):
                self.outcome = Outcome.WON
            elif self.is_lost:
                self.outcome = Outcome.LOST

            await self._push(interaction)
        return True

    async def end(
        self,
        outcome: Outcome,
        interaction: discord.Interaction | None = None,
        *,
        rerender: bool = False,
    ) -> None:
        async with self._lock:
            if self.outcome is not None:
                return
            self.outcome = outcome
            await self._push(interaction, rerender=rerender)

    async def handle_message(self, message: discord.Message) -> None:
        """Called by the cog for every message in this game's channel."""
        if message.author != self.player or self.outcome is not None:
            return

        guess = message.content.strip().lower()
        if not self.is_valid_guess(guess):
            return

        if await self.submit(guess):
            with contextlib.suppress(discord.HTTPException):
                await message.delete()

    async def _push(self, interaction: discord.Interaction | None = None, *, rerender: bool = True) -> None:
        kwargs: dict[str, Any] = {}
        if rerender:
            buf = await self.render_image(reveal_all=self.outcome is not None)
            kwargs["attachments"] = [discord.File(buf, "hangman.png")]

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
