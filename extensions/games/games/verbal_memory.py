# extensions/games/games/verbal_memory.py

from __future__ import annotations

import asyncio
import contextlib
import enum
import random
from functools import cache
from typing import TYPE_CHECKING, Final, NamedTuple

import discord
from discord.ext import commands
from english_words import get_english_words_set

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot


MIN_WORD_LENGTH: Final[int] = 3
MAX_WORD_LENGTH: Final[int] = 12

DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(88, 101, 242)
CORRECT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(83, 141, 78)
WRONG_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(186, 68, 68)

GUIDE: Final[str] = (
    "## \N{BRAIN} How to play\n"
    "Words appear one at a time. Decide whether you've already seen the word in this run.\n\n"
    "\N{EYES} **Seen** \N{MIDDLE DOT} you've seen this word earlier in the game\n"
    "\N{SPARKLES} **New** \N{MIDDLE DOT} this is the first time it's appeared\n\n"
    "-# Wrong answers cost a life. Keep your streak going as long as you can."
)


class Outcome(enum.Enum):
    LOST = "\N{DIZZY FACE} **Out of lives!**"
    GAVE_UP = "\N{BROKEN HEART} **Game ended.**"
    TIMEOUT = "\N{ALARM CLOCK} **Timed out.**"
    COMPLETED = "\N{PARTY POPPER} **Word pool cleared!**"


class LastTurn(NamedTuple):
    word: str
    was_seen: bool
    correct: bool


@cache
def load_words() -> tuple[str, ...]:
    return tuple(w for w in get_english_words_set(["web2"], alpha=True, lower=True) if MIN_WORD_LENGTH <= len(w) <= MAX_WORD_LENGTH and w.isascii())


class VerbalControls(discord.ui.ActionRow["VerbalLayout"]):
    """One method per button, no label checks."""

    @property
    def game(self) -> VerbalMemory:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="Seen", emoji="\N{EYES}", style=discord.ButtonStyle.blurple)
    async def seen(self, interaction: discord.Interaction, _: discord.ui.Button[VerbalLayout]) -> None:
        await self.game.answer(claimed_seen=True, interaction=interaction)

    @discord.ui.button(label="New", emoji="\N{SPARKLES}", style=discord.ButtonStyle.green)
    async def new(self, interaction: discord.Interaction, _: discord.ui.Button[VerbalLayout]) -> None:
        await self.game.answer(claimed_seen=False, interaction=interaction)

    @discord.ui.button(label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray)
    async def guide(self, interaction: discord.Interaction, _: discord.ui.Button[VerbalLayout]) -> None:
        await interaction.response.send_message(GUIDE, ephemeral=True)

    @discord.ui.button(label="Quit", emoji="\N{BROKEN HEART}", style=discord.ButtonStyle.red)
    async def quit(self, interaction: discord.Interaction, _: discord.ui.Button[VerbalLayout]) -> None:
        await self.game.end(Outcome.GAVE_UP, interaction)


class VerbalLayout(discord.ui.LayoutView):
    def __init__(self, game: VerbalMemory) -> None:
        super().__init__(timeout=None)
        self.game = game
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user == self.game.player:
            return True
        await interaction.response.send_message("This isn't your game!", ephemeral=True)
        return False

    def _accent(self) -> DiscordColor:
        if self.game.outcome is Outcome.LOST:
            return WRONG_ACCENT
        if self.game.outcome is Outcome.COMPLETED:
            return CORRECT_ACCENT
        if self.game.last_turn is not None:
            return CORRECT_ACCENT if self.game.last_turn.correct else WRONG_ACCENT
        return self.game.accent_color

    def _feedback_line(self) -> str:
        turn = self.game.last_turn
        if turn is None:
            return "-# Have you seen this word before?"
        truth = "already seen" if turn.was_seen else "new"
        icon = "\N{WHITE HEAVY CHECK MARK}" if turn.correct else "\N{CROSS MARK}"
        return f"-# {icon} `{turn.word}` was **{truth}**"

    def rebuild(self) -> None:
        game = self.game
        self.clear_items()

        container = discord.ui.Container(accent_colour=self._accent())

        hearts = "\N{HEAVY BLACK HEART}\N{VARIATION SELECTOR-16}" * game.lives + "\N{BLACK HEART}" * (game.max_lives - game.lives)

        if game.outcome is None:
            streak_part = f" \N{MIDDLE DOT} \N{FIRE} `{game.streak}`" if game.streak >= 3 else ""  # noqa: PLR2004
            header = (
                f"### \N{BRAIN} Verbal Memory \N{MIDDLE DOT} {game.player.display_name}\n{hearts} \N{MIDDLE DOT} Score: **{game.score}**{streak_part}"
            )
            container.add_item(discord.ui.TextDisplay(header))
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(f"# `{game.word}`\n{self._feedback_line()}"))
            container.add_item(discord.ui.Separator())
            container.add_item(VerbalControls())
        else:
            accuracy = (game.score / game.attempts * 100) if game.attempts else 0.0
            summary = (
                f"## \N{BRAIN} Verbal Memory\n"
                f"{game.outcome.value}\n\n"
                f"**Score:** `{game.score}` \N{MIDDLE DOT} **Best streak:** `{game.best_streak}`\n"
                f"**Accuracy:** `{accuracy:.1f}%` (`{game.score}/{game.attempts}`) "
                f"\N{MIDDLE DOT} **Unique words:** `{len(game.seen)}`"
            )
            container.add_item(discord.ui.TextDisplay(summary))
            if game.last_turn is not None:
                container.add_item(discord.ui.Separator())
                container.add_item(discord.ui.TextDisplay(self._feedback_line()))

        self.add_item(container)


class VerbalMemory:
    """Verbal memory test, Components V2.

    Words are shown one at a time - indicate whether
    each word is new or was already seen.
    """

    player: Player
    message: discord.Message
    view: VerbalLayout

    def __init__(self, word_set: list[str] | None = None, sample_size: int | None = 300) -> None:
        if word_set is not None:
            pool = list(dict.fromkeys(w.strip().lower() for w in word_set if w.strip()))
        else:
            all_words = load_words()
            pool = random.sample(all_words, sample_size) if sample_size and sample_size < len(all_words) else list(all_words)

        if not pool:
            msg = "Word set cannot be empty"
            raise ValueError(msg)

        self._unseen: list[str] = pool
        random.shuffle(self._unseen)

        self.seen: list[str] = []
        self._seen_set: set[str] = set()
        self.weights: tuple[float, float] = (0.7, 0.3)

        self.max_lives: int = 3
        self.lives: int = 3
        self.score: int = 0
        self.attempts: int = 0
        self.streak: int = 0
        self.best_streak: int = 0

        self.last_turn: LastTurn | None = None
        self.outcome: Outcome | None = None
        self.accent_color: DiscordColor = DEFAULT_ACCENT

        self.word: str = self._unseen.pop()

        self._lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._idle_timeout = 120.0
        self._last_active = 0.0
        self._idle_task: asyncio.Task[None] | None = None

    def choose_word(self) -> str | None:
        seen_candidates = [w for w in self.seen if w != self.word]

        if self._unseen and seen_candidates:
            pick_new = random.choices((True, False), weights=self.weights, k=1)[0]
            return self._unseen.pop() if pick_new else random.choice(seen_candidates)
        if self._unseen:
            return self._unseen.pop()
        if seen_candidates:
            return random.choice(seen_candidates)
        return None

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        lives: int = 3,
        weights: tuple[float, float] = (0.7, 0.3),
        accent_color: DiscordColor = DEFAULT_ACCENT,
        idle_timeout: float = 120.0,
    ) -> discord.Message:
        self.player = ctx.author
        self.max_lives = lives
        self.lives = lives
        self.weights = weights
        self.accent_color = accent_color
        self._idle_timeout = idle_timeout

        self.view = VerbalLayout(self)
        self.message = await ctx.reply(view=self.view)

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
            await self.end(Outcome.TIMEOUT)

    async def answer(self, *, claimed_seen: bool, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None:
                await interaction.response.send_message("This game is already over.", ephemeral=True)
                return

            self._touch()
            actually_seen = self.word in self._seen_set
            correct = claimed_seen == actually_seen

            self.attempts += 1
            self.last_turn = LastTurn(self.word, actually_seen, correct)

            if not actually_seen:
                self.seen.append(self.word)
                self._seen_set.add(self.word)

            if correct:
                self.score += 1
                self.streak += 1
                self.best_streak = max(self.best_streak, self.streak)
            else:
                self.lives = max(0, self.lives - 1)
                self.streak = 0
                if self.lives <= 0:
                    self.outcome = Outcome.LOST

            if self.outcome is None:
                next_word = self.choose_word()
                if next_word is None:
                    self.outcome = Outcome.COMPLETED
                else:
                    self.word = next_word

            await self._push(interaction)

    async def end(self, outcome: Outcome, interaction: discord.Interaction | None = None) -> None:
        async with self._lock:
            if self.outcome is not None:
                return
            self.outcome = outcome
            await self._push(interaction)

    async def _push(self, interaction: discord.Interaction | None = None) -> None:
        self.view.rebuild()
        try:
            if interaction is not None:
                await interaction.response.edit_message(view=self.view)
            else:
                await self.message.edit(view=self.view)
        except discord.NotFound:
            if self.outcome is None:
                self.outcome = Outcome.TIMEOUT
        finally:
            if self.outcome is not None:
                self.view.stop()
                self._done.set()
