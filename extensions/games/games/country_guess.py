# extensions/games/games/country_guess.py

from __future__ import annotations

import asyncio
import contextlib
import difflib
import enum
import random
from functools import cache
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple

import discord
from discord.ext import commands

__lazy_modules__ = {"jishaku.functools", "PIL"}

from jishaku.functools import executor_function as executor
from PIL import Image, ImageFilter, ImageOps

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot


DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(83, 141, 78)
CHAT_TYPO_THRESHOLD: Final[int] = 60

GUIDE: Final[str] = (
    "## \N{EARTH GLOBE ASIA-AUSTRALIA} How to play\n"
    "Identify the country shown in the image before you run out of guesses.\n\n"
    "### Making a guess\n"
    "\N{KEYBOARD}\N{VARIATION SELECTOR-16} **Type** a country name in this channel, or press **Guess**.\n"
    "Known country names and close spellings count as guesses; unrelated chat messages are ignored.\n\n"
    "-# Press **Hint** to reveal a few letters on the board."
)


class Outcome(enum.Enum):
    WON = "\N{PARTY POPPER} **Correct!** It's **{country}** (solved in {used}/{max_guesses})."
    LOST = "\N{DIZZY FACE} **Out of guesses.** The country was **{country}**."
    GAVE_UP = "\N{BROKEN HEART} **You gave up.** The country was **{country}**."
    TIMEOUT = "\N{ALARM CLOCK} **Timed out.** The country was **{country}**."


class GuessEntry(NamedTuple):
    guess: str
    accuracy: int
    correct: bool


@cache
def load_countries(*, is_flags: bool) -> tuple[tuple[str, Path], ...]:
    folder = Path("assets") / ("country-flags" if is_flags else "country-data")
    return tuple((p.stem.strip().lower(), p) for p in folder.iterdir() if p.is_file())


@cache
def country_names(*, is_flags: bool) -> frozenset[str]:
    return frozenset(name for name, _ in load_countries(is_flags=is_flags))


class CountryGuesser:
    """Country guessing game logic and image processor."""

    country: str
    _image_path: Path

    def __init__(
        self,
        *,
        is_flags: bool = False,
        light_mode: bool = False,
        hard_mode: bool = False,
        guesses: int = 5,
        hints: int = 1,
    ) -> None:
        self.is_flags = is_flags
        self.hard_mode = hard_mode
        self.light_mode = False if is_flags else light_mode

        self.max_guesses = guesses
        self.guesses_left = guesses
        self.max_hints = hints
        self.hints_left = hints

        self._all_names = country_names(is_flags=is_flags)
        self.country, self._image_path = random.choice(load_countries(is_flags=is_flags))

        self.revealed: set[int] = set()
        self.history: list[GuessEntry] = []

    @property
    def guesses_used(self) -> int:
        return self.max_guesses - self.guesses_left

    def masked_country(self) -> str:
        parts = [" " if ch == " " else (ch.upper() if i in self.revealed else "_") for i, ch in enumerate(self.country)]
        return " ".join(parts)

    def reveal_hint(self) -> bool:
        """Reveal roughly 1/3 of the unrevealed non-space letters. Returns ``False`` if no hints remain."""
        if self.hints_left <= 0:
            return False

        unrevealed = [i for i, ch in enumerate(self.country) if ch != " " and i not in self.revealed]
        if not unrevealed:
            return False

        count = max(1, round(len(self.country.replace(" ", "")) / 3))
        self.revealed.update(random.sample(unrevealed, min(count, len(unrevealed))))
        self.hints_left -= 1
        return True

    def get_accuracy(self, guess: str) -> int:
        return round(difflib.SequenceMatcher(None, guess, self.country).ratio() * 100)

    def already_guessed(self, guess: str) -> bool:
        return any(entry.guess == guess for entry in self.history)

    def is_chat_guess(self, text: str, *, accepted_length: int | None = None) -> bool:
        if not text or "\n" in text or self.already_guessed(text):
            return False
        if accepted_length is not None and len(text) != accepted_length:
            return False
        return text in self._all_names or self.get_accuracy(text) >= CHAT_TYPO_THRESHOLD

    def parse_guess(self, guess: str) -> bool:
        """Record a guess. Returns ``True`` if it matches the country."""
        correct = guess == self.country
        acc = 100 if correct else self.get_accuracy(guess)
        self.history.append(GuessEntry(guess, acc, correct))

        if correct:
            self.revealed.update(range(len(self.country)))
            return True

        self.guesses_left = max(0, self.guesses_left - 1)
        return False

    @executor
    def render_image(self, *, reveal: bool = False) -> BytesIO:
        apply_blur = self.hard_mode and not reveal
        if not apply_blur and not self.light_mode:
            return BytesIO(self._image_path.read_bytes())

        with Image.open(self._image_path) as raw:
            img = raw.convert("RGBA")
            if apply_blur:
                img = img.filter(ImageFilter.GaussianBlur(10))
            if self.light_mode:
                r, g, b, a = img.split()
                rgb = ImageOps.invert(Image.merge("RGB", (r, g, b)))
                img = Image.merge("RGBA", (*rgb.split(), a))

            buf = BytesIO()
            img.save(buf, "PNG")
        buf.seek(0)
        return buf


class CountryInput(discord.ui.Modal, title="Guess the country"):
    def __init__(self, game: BetaCountryGuesser) -> None:
        super().__init__()
        self.game = game

        placeholder = f"{game.accepted_length}-character country name" if game.accepted_length is not None else "Country name"
        self.guess = discord.ui.TextInput(
            label="Your guess",
            placeholder=placeholder,
            style=discord.TextStyle.short,
            required=True,
            max_length=game.accepted_length,
        )
        self.add_item(self.guess)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guess = " ".join(self.guess.value.strip().lower().split())

        if not guess:
            await interaction.response.send_message("\N{CROSS MARK} Enter a country name.", ephemeral=True)
            return

        if self.game.accepted_length is not None and len(guess) != self.game.accepted_length:
            await interaction.response.send_message(
                f"\N{CROSS MARK} Your guess must be **{self.game.accepted_length}** characters long.",
                ephemeral=True,
            )
            return

        if self.game.already_guessed(guess):
            await interaction.response.send_message(
                f"\N{CROSS MARK} You already guessed **{guess.title()}**.",
                ephemeral=True,
            )
            return

        if not await self.game.submit(guess, interaction):
            await interaction.response.send_message("This game is already over.", ephemeral=True)


class CountryControls(discord.ui.ActionRow["CountryLayout"]):
    """One method per button, no label checks."""

    def __init__(self, *, hints_left: int) -> None:
        super().__init__()
        self.hint.label = f"Hint ({hints_left})"
        self.hint.disabled = hints_left <= 0

    @property
    def game(self) -> BetaCountryGuesser:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="Guess", emoji="\N{KEYBOARD}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.blurple)
    async def guess(self, interaction: discord.Interaction, _: discord.ui.Button[CountryLayout]) -> None:
        await interaction.response.send_modal(CountryInput(self.game))

    @discord.ui.button(label="Hint", emoji="\N{ELECTRIC LIGHT BULB}", style=discord.ButtonStyle.green)
    async def hint(self, interaction: discord.Interaction, _: discord.ui.Button[CountryLayout]) -> None:
        if not await self.game.use_hint(interaction):
            await interaction.response.send_message("\N{CROSS MARK} No hints left.", ephemeral=True)

    @discord.ui.button(label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray)
    async def guide(self, interaction: discord.Interaction, _: discord.ui.Button[CountryLayout]) -> None:
        await interaction.response.send_message(GUIDE, ephemeral=True)

    @discord.ui.button(label="Give up", emoji="\N{BROKEN HEART}", style=discord.ButtonStyle.red)
    async def give_up(self, interaction: discord.Interaction, _: discord.ui.Button[CountryLayout]) -> None:
        await self.game.end(Outcome.GAVE_UP, interaction, rerender=self.game.hard_mode)


class CountryLayout(discord.ui.LayoutView):
    def __init__(self, game: BetaCountryGuesser) -> None:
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

        icon = "\N{TRIANGULAR FLAG ON POST}" if game.is_flags else "\N{EARTH GLOBE ASIA-AUSTRALIA}"
        mode = "Flag" if game.is_flags else "Silhouette"
        if game.hard_mode:
            mode += " \N{MIDDLE DOT} Blurred"

        if game.outcome is None:
            header = (
                f"## {icon} Country Guesser\n"
                f"{mode} \N{MIDDLE DOT} **{game.guesses_left}/{game.max_guesses}** guesses left "
                f"\N{MIDDLE DOT} {game.player.display_name}'s game\n"
                f"`{game.masked_country()}`\n"
                "-# Type a country name in this channel, or press **Guess**."
            )
        else:
            result = game.outcome.value.format(
                country=game.country.title(),
                used=game.guesses_used,
                max_guesses=game.max_guesses,
            )
            header = f"## {icon} Country Guesser\n{result}"

        container.add_item(discord.ui.TextDisplay(header))
        container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://country.png", description="Country image")))

        if game.history:
            lines = [
                (
                    f"\N{WHITE HEAVY CHECK MARK} **{entry.guess.title()}** \N{MIDDLE DOT} `100%`"
                    if entry.correct
                    else f"\N{CROSS MARK} **{entry.guess.title()}** \N{MIDDLE DOT} `{entry.accuracy}%` close"
                )
                for entry in game.history
            ]
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay("\n".join(lines)))

        if game.outcome is None:
            container.add_item(discord.ui.Separator())
            container.add_item(CountryControls(hints_left=game.hints_left))

        self.add_item(container)


class BetaCountryGuesser(CountryGuesser):
    """Country guessing game, Components V2.

    Guess with the modal button, or type a country name in the channel.
    """

    player: Player
    message: discord.Message
    view: CountryLayout

    def __init__(
        self,
        *,
        is_flags: bool = False,
        light_mode: bool = False,
        hard_mode: bool = False,
        guesses: int = 5,
        hints: int = 1,
    ) -> None:
        super().__init__(
            is_flags=is_flags,
            light_mode=light_mode,
            hard_mode=hard_mode,
            guesses=guesses,
            hints=hints,
        )
        self.outcome: Outcome | None = None
        self.accent_color: DiscordColor = DEFAULT_ACCENT
        self.accepted_length: int | None = None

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
        ignore_diff_len: bool = False,
        idle_timeout: float = 300.0,
    ) -> discord.Message:
        self.accent_color = accent_color
        self.player = ctx.author
        self.accepted_length = len(self.country) if ignore_diff_len else None
        self._idle_timeout = idle_timeout

        buf = await self.render_image()
        self.view = CountryLayout(self)
        self.message = await ctx.reply(view=self.view, file=discord.File(buf, "country.png"))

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
            await self.end(Outcome.TIMEOUT, rerender=self.hard_mode)

    async def submit(self, guess: str, interaction: discord.Interaction | None = None) -> bool:
        """Apply a (pre-validated) guess. Returns ``False`` if the game was already over."""
        async with self._lock:
            if self.outcome is not None:
                return False

            self._touch()
            if self.parse_guess(guess):
                self.outcome = Outcome.WON
            elif self.guesses_left <= 0:
                self.outcome = Outcome.LOST

            await self._push(interaction, rerender=self.outcome is not None and self.hard_mode)
        return True

    async def use_hint(self, interaction: discord.Interaction) -> bool:
        async with self._lock:
            if self.outcome is not None or not self.reveal_hint():
                return False

            self._touch()
            await self._push(interaction, rerender=False)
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

        guess = " ".join(message.content.strip().lower().split())
        if not self.is_chat_guess(guess, accepted_length=self.accepted_length):
            return

        if await self.submit(guess):
            with contextlib.suppress(discord.HTTPException):
                await message.delete()

    async def _push(self, interaction: discord.Interaction | None = None, *, rerender: bool = False) -> None:
        kwargs: dict[str, Any] = {}
        if rerender:
            buf = await self.render_image(reveal=self.outcome is not None)
            kwargs["attachments"] = [discord.File(buf, "country.png")]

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
