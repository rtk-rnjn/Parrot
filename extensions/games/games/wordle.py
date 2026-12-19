# extensions/games/games/wordle.py

from __future__ import annotations

import asyncio
import contextlib
import enum
import pathlib
import random
from collections import Counter
from functools import cache
from io import BytesIO
from typing import TYPE_CHECKING, Any, Final, NamedTuple

import discord
from discord.ext import commands

__lazy_modules__ = {"jishaku.functools", "PIL"}

from jishaku.functools import executor_function as executor
from PIL import Image, ImageDraw, ImageFont

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot


WORD_LENGTH: Final[int] = 5
MAX_GUESSES: Final[int] = 6

BORDER: Final[int] = 40
SQ: Final[int] = 100
SPACE: Final[int] = 10

KEY_W: Final[int] = 48
KEY_H: Final[int] = 58
KEY_GAP: Final[int] = 6
KB_TOP_GAP: Final[int] = 30
KEY_ROWS: Final[tuple[str, ...]] = ("qwertyuiop", "asdfghjkl", "zxcvbnm")

WIDTH: Final[int] = BORDER * 2 + SQ * WORD_LENGTH + SPACE * (WORD_LENGTH - 1)
HEIGHT: Final[int] = BORDER * 2 + SQ * MAX_GUESSES + SPACE * (MAX_GUESSES - 1) + KB_TOP_GAP + KEY_H * len(KEY_ROWS) + KEY_GAP * (len(KEY_ROWS) - 1)

# Dark theme palette (same family as the official dark mode)
RGB = tuple[int, int, int]
BG: Final[RGB] = (18, 18, 19)
EMPTY_OUTLINE: Final[RGB] = (58, 58, 60)
KEY_UNUSED: Final[RGB] = (129, 131, 132)
WHITE: Final[RGB] = (255, 255, 255)
GRAY: Final[RGB] = (58, 58, 60)
YELLOW: Final[RGB] = (181, 159, 59)
GREEN: Final[RGB] = (83, 141, 78)

DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(*GREEN)

GUIDE: Final[str] = (
    "## \N{LARGE GREEN SQUARE} How to play\n"
    f"Find the hidden **{WORD_LENGTH}-letter word** in **{MAX_GUESSES} tries**.\n\n"
    "\N{LARGE GREEN SQUARE} right letter, right spot\n"
    "\N{LARGE YELLOW SQUARE} right letter, wrong spot\n"
    "\N{BLACK LARGE SQUARE} letter isn't in the word\n\n"
    "### Making a guess\n"
    "\N{KEYBOARD}\N{VARIATION SELECTOR-16} **Type** a 5-letter word in this channel, or press **Guess**.\n"
    "Anything that isn't a valid word is ignored, so chatting is safe.\n\n"
    "-# The keyboard under the board shows what you know about each letter."
)


class State(enum.IntEnum):
    """Feedback for a single letter. Higher value = more information."""

    GRAY = 0
    YELLOW = 1
    GREEN = 2


STATE_COLOR: Final[dict[State, RGB]] = {
    State.GRAY: GRAY,
    State.YELLOW: YELLOW,
    State.GREEN: GREEN,
}
STATE_EMOJI: Final[dict[State, str]] = {
    State.GRAY: "\N{BLACK LARGE SQUARE}",
    State.YELLOW: "\N{LARGE YELLOW SQUARE}",
    State.GREEN: "\N{LARGE GREEN SQUARE}",
}


class Outcome(enum.Enum):
    WON = "\N{PARTY POPPER} **Solved in {n}/{max}!**"
    LOST = "\N{DIZZY FACE} **Out of guesses.** The word was **{word}**."
    GAVE_UP = "\N{BROKEN HEART} **You gave up.** The word was **{word}**."
    TIMEOUT = "\N{ALARM CLOCK} **Timed out.** The word was **{word}**."


class Guess(NamedTuple):
    letter: str
    state: State


@cache
def load_words() -> tuple[str, ...]:
    with (pathlib.Path("assets") / "words.txt").open(encoding="utf-8") as f:
        return tuple(f.read().splitlines())


@cache
def word_set() -> frozenset[str]:
    return frozenset(load_words())


def score(guess: str, answer: str) -> tuple[State, ...]:
    """Score ``guess`` against ``answer`` with correct duplicate-letter handling."""
    result = [State.GRAY] * len(guess)
    remaining: list[str | None] = list(answer)

    for i, (g, a) in enumerate(zip(guess, answer, strict=True)):
        if g == a:
            result[i] = State.GREEN
            remaining[i] = None

    for i, g in enumerate(guess):
        if result[i] is State.GREEN:
            continue
        if g in remaining:
            result[i] = State.YELLOW
            remaining[remaining.index(g)] = None

    return tuple(result)


class Wordle:
    """Wordle game, message-based.

    Guess a five-letter word with color-coded feedback
    for each attempt.
    """

    word: str

    def __init__(self, word: str | None = None, *, text_size: int = 55) -> None:
        self.valid_words = load_words()
        self._valid_set = word_set()

        self._font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", text_size)
        self._key_font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 28)

        self.guesses: list[list[Guess]] = []
        self.keys: dict[str, State] = {}

        if word:
            if len(word) != WORD_LENGTH:
                msg = f"Word must be of length {WORD_LENGTH}"
                raise ValueError(msg)

            if not word.isalpha():
                msg = "Word must be an alphabetical string"
                raise ValueError(msg)

            self.word = word
        else:
            self.word = random.choice(self.valid_words)

    def is_valid_guess(self, guess: str) -> bool:
        return len(guess) == WORD_LENGTH and guess.isascii() and guess in self._valid_set

    def parse_guess(self, guess: str) -> bool:
        states = score(guess, self.word)
        self.guesses.append([Guess(c, s) for c, s in zip(guess, states, strict=True)])

        for letter, state in zip(guess, states, strict=True):
            if letter not in self.keys or state > self.keys[letter]:
                self.keys[letter] = state

        return guess == self.word

    def recap(self) -> str:
        """The shareable emoji grid."""
        return "\n".join("".join(STATE_EMOJI[g.state] for g in row) for row in self.guesses)

    @executor
    def render_image(self) -> BytesIO:
        with Image.new("RGB", (WIDTH, HEIGHT), BG) as img:
            draw = ImageDraw.Draw(img)

            y = BORDER
            for row in range(MAX_GUESSES):
                guess_row = self.guesses[row] if row < len(self.guesses) else None
                x = BORDER
                for col in range(WORD_LENGTH):
                    box = (x, y, x + SQ, y + SQ)
                    if guess_row is None:
                        draw.rectangle(box, outline=EMPTY_OUTLINE, width=4)
                    else:
                        cell = guess_row[col]
                        draw.rectangle(box, fill=STATE_COLOR[cell.state])
                        draw.text(
                            (x + SQ / 2, y + SQ / 2),
                            cell.letter.upper(),
                            font=self._font,
                            anchor="mm",
                            fill=WHITE,
                        )
                    x += SQ + SPACE
                y += SQ + SPACE

            y += KB_TOP_GAP - SPACE
            for letters in KEY_ROWS:
                row_width = len(letters) * KEY_W + (len(letters) - 1) * KEY_GAP
                x = (WIDTH - row_width) // 2
                for letter in letters:
                    state = self.keys.get(letter)
                    color = KEY_UNUSED if state is None else STATE_COLOR[state]
                    draw.rounded_rectangle((x, y, x + KEY_W, y + KEY_H), radius=8, fill=color)
                    draw.text(
                        (x + KEY_W / 2, y + KEY_H / 2),
                        letter.upper(),
                        font=self._key_font,
                        anchor="mm",
                        fill=WHITE,
                    )
                    x += KEY_W + KEY_GAP
                y += KEY_H + KEY_GAP

            buf = BytesIO()
            img.save(buf, "PNG")
        buf.seek(0)
        return buf


class WordInput(discord.ui.Modal, title="Make a guess"):
    word = discord.ui.TextInput(
        label="Your guess",
        placeholder=f"{WORD_LENGTH}-letter word",
        style=discord.TextStyle.short,
        required=True,
        min_length=WORD_LENGTH,
        max_length=WORD_LENGTH,
    )

    def __init__(self, game: BetaWordle) -> None:
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guess = self.word.value.strip().lower()

        if not self.game.is_valid_guess(guess):
            await interaction.response.send_message("\N{CROSS MARK} That's not in my word list.", ephemeral=True)
            return

        if not await self.game.submit(guess, interaction):
            await interaction.response.send_message("This game is already over.", ephemeral=True)


class WordleControls(discord.ui.ActionRow["WordleLayout"]):
    """One method per button, no label checks."""

    @property
    def game(self) -> BetaWordle:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="Guess", emoji="\N{KEYBOARD}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.blurple)
    async def guess(self, interaction: discord.Interaction, _: discord.ui.Button[WordleLayout]) -> None:
        await interaction.response.send_modal(WordInput(self.game))

    @discord.ui.button(label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray)
    async def guide(self, interaction: discord.Interaction, _: discord.ui.Button[WordleLayout]) -> None:
        await interaction.response.send_message(GUIDE, ephemeral=True)

    @discord.ui.button(label="Give up", emoji="\N{BROKEN HEART}", style=discord.ButtonStyle.red)
    async def give_up(self, interaction: discord.Interaction, _: discord.ui.Button[WordleLayout]) -> None:
        await self.game.end(Outcome.GAVE_UP, interaction)


class WordleLayout(discord.ui.LayoutView):
    def __init__(self, game: BetaWordle) -> None:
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
                f"## \N{LARGE GREEN SQUARE} Wordle\n"
                f"Guess **{len(game.guesses) + 1}/{MAX_GUESSES}** · {game.player.display_name}'s game\n"
                f"-# Type a {WORD_LENGTH}-letter word in this channel, or press **Guess**."
            )
        else:
            result = game.outcome.value.format(n=len(game.guesses), max=MAX_GUESSES, word=game.word.upper())
            header = f"## \N{LARGE GREEN SQUARE} Wordle\n{result}\n\n{game.recap()}"

        container.add_item(discord.ui.TextDisplay(header))
        container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://wordle.png", description="Wordle board")))

        if game.outcome is None:
            container.add_item(discord.ui.Separator())
            container.add_item(WordleControls())

        self.add_item(container)


class BetaWordle(Wordle):
    """Wordle game, Components V2.

    Guess with the modal button, or just type a valid word in the channel.
    """

    player: Player
    message: discord.Message
    view: WordleLayout

    def __init__(self, word: str | None = None, *, text_size: int = 55) -> None:
        super().__init__(word, text_size=text_size)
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
        self.view = WordleLayout(self)
        self.message = await ctx.reply(view=self.view, file=discord.File(buf, "wordle.png"))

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
            await self.end(Outcome.TIMEOUT, rerender=False)

    async def submit(self, word: str, interaction: discord.Interaction | None = None) -> bool:
        """Apply a (pre-validated) guess. Returns ``False`` if the game was already over."""
        async with self._lock:
            if self.outcome is not None:
                return False

            self._touch()
            if self.parse_guess(word):
                self.outcome = Outcome.WON
            elif len(self.guesses) >= MAX_GUESSES:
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
            buf = await self.render_image()
            kwargs["attachments"] = [discord.File(buf, "wordle.png")]

        self.view.rebuild()
        kwargs["view"] = self.view

        try:
            if interaction is not None:
                await interaction.response.edit_message(**kwargs)
            else:
                await self.message.edit(**kwargs)
        except discord.NotFound:
            # Game message was deleted, nothing left to play on.
            if self.outcome is None:
                self.outcome = Outcome.TIMEOUT
        finally:
            if self.outcome is not None:
                self.view.stop()
                self._done.set()


class Feedback(NamedTuple):
    guess: str
    states: tuple[State, ...]


PATTERN_CHARS: Final[dict[str, State]] = {
    "g": State.GREEN,
    "2": State.GREEN,
    "\N{LARGE GREEN SQUARE}": State.GREEN,
    "y": State.YELLOW,
    "1": State.YELLOW,
    "\N{LARGE YELLOW SQUARE}": State.YELLOW,
    "x": State.GRAY,
    "0": State.GRAY,
    "-": State.GRAY,
    "\N{BLACK LARGE SQUARE}": State.GRAY,
    "\N{WHITE LARGE SQUARE}": State.GRAY,
}


class FeedbackConverter(commands.Converter[Feedback]):
    async def convert(self, _ctx: commands.Context[Bot], argument: str) -> Feedback:
        try:
            guess, _, pattern = argument.replace("=", ":", 1).partition(":")
            guess, pattern = guess.lower(), pattern.lower()
        except ValueError:
            msg = f"`{argument}` should look like `crane:xygxx` ({WORD_LENGTH} letters, then {WORD_LENGTH} colors)."
            raise commands.BadArgument(msg) from None

        if len(guess) != WORD_LENGTH or not guess.isalpha() or len(pattern) != WORD_LENGTH:
            msg = f"`{argument}` should look like `crane:xygxx` ({WORD_LENGTH} letters, then {WORD_LENGTH} colors)."
            raise commands.BadArgument(msg)

        try:
            states = tuple(PATTERN_CHARS[c] for c in pattern)
        except KeyError as exc:
            msg = f"Unknown color `{exc.args[0]}` in `{argument}`. Use `g` (green), `y` (yellow) or `x` (gray)."
            raise commands.BadArgument(msg) from None

        return Feedback(guess, states)


def solve(words: tuple[str, ...], feedback: tuple[Feedback, ...]) -> tuple[list[str], list[str]]:
    """Return ``(all matches, best next guesses)``."""
    matches = [w for w in words if all(score(f.guess, w) == f.states for f in feedback)]

    freq = Counter(ch for w in matches for ch in set(w))
    best = sorted(matches, key=lambda w: sum(freq[c] for c in set(w)), reverse=True)[:5]
    return matches, best


def build_solver_view(feedback: tuple[Feedback, ...], matches: list[str], best: list[str]) -> discord.ui.LayoutView:
    echo = "\n".join("".join(STATE_EMOJI[s] for s in f.states) + f" `{f.guess.upper()}`" for f in feedback)

    max_word_display = 30

    if not matches:
        body = "**No words match.** Double-check the colors you entered."
    elif len(matches) == 1:
        body = f"\N{DIRECT HIT} It's **{matches[0].upper()}**!"
    else:
        shown = ", ".join(f"`{w.upper()}`" for w in matches[:max_word_display])
        more = f" … +{len(matches) - max_word_display}" if len(matches) > max_word_display else ""
        body = f"**{len(matches)}** possible words\n\N{ELECTRIC LIGHT BULB} Try: {', '.join(f'**{w.upper()}**' for w in best)}\n-# {shown}{more}"

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay("## 🔎 Wordle Solver"),
            discord.ui.TextDisplay(echo),
            discord.ui.Separator(),
            discord.ui.TextDisplay(body),
            accent_colour=DEFAULT_ACCENT,
        )
    )
    return view


SOLVER_USAGE = (
    "Give me your guesses and the colors Wordle showed, e.g.\n"
    "`wordle-solver crane:xygxx slate:xxgyg`\n"
    "-# g = green · y = yellow · x = gray (you can also paste \N{LARGE GREEN SQUARE}\N{LARGE YELLOW SQUARE}\N{BLACK LARGE SQUARE})"
)
