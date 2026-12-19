"""Computer-controlled UNO players."""

from __future__ import annotations

import random
from collections import Counter
from typing import TYPE_CHECKING, ClassVar, Literal, NamedTuple

from .cards import Card
from .enums import CardType, Color

if TYPE_CHECKING:
    from . import UNO, Hand

Difficulty = Literal["easy", "normal", "hard"]
DIFFICULTIES: tuple[Difficulty, ...] = ("easy", "normal", "hard")

BOT_NAMES: tuple[str, ...] = (
    "Beep", "Boop", "Bolt", "Chip", "Pixel", "Sparky", "Cog", "Widget", "Gizmo", "Byte",
)  # fmt: skip

_REAL_COLORS = (Color.red, Color.yellow, Color.blue, Color.green)


class _Avatar:
    def __init__(self, url: str) -> None:
        self.url = url


class BotPlayer:
    """A stand-in for a ``discord.Member`` so bots can sit in the normal turn order.

    It only implements what the game touches: ``id``, ``name``, ``mention``,
    ``display_avatar`` and ``str()``. IDs are negative so they can never collide
    with a real Discord snowflake.
    """

    def __init__(self, index: int, name: str, difficulty: Difficulty) -> None:
        self.id: int = -(index + 1)
        self.name: str = f"\N{ROBOT FACE} {name}"
        self.difficulty: Difficulty = difficulty
        self.brain: BotBrain = BotBrain(difficulty)
        self.display_avatar = _Avatar(f"https://cdn.discordapp.com/embed/avatars/{index % 5}.png")

    @property
    def mention(self) -> str:
        return f"**{self.name}**"

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"<BotPlayer name={self.name!r} difficulty={self.difficulty}>"


class BotMove(NamedTuple):
    cards: list[Card]
    color: Color | None = None
    swap_with: Hand | None = None


class BotBrain:
    FORGET_UNO_CHANCE: ClassVar = {"easy": 0.35, "normal": 0.10, "hard": 0.0}

    def __init__(self, difficulty: Difficulty) -> None:
        self.difficulty: Difficulty = difficulty

    def forgets_uno(self) -> bool:
        return random.random() < self.FORGET_UNO_CHANCE[self.difficulty]

    def choose_move(self, game: UNO, hand: Hand, *, only: Card | None = None) -> BotMove | None:
        """Pick a move, or ``None`` if there is nothing legal (so the bot must draw).

        ``only`` restricts the choice to one card, used after drawing a card.
        """
        legal = [card for card in hand.cards if (only is None or card is only) and game.play_error(hand, card) is None]
        if not legal:
            return None

        first = self._pick_card(game, hand, legal)
        cards = self._build_stack(game, hand, first)
        remaining = [card for card in hand.cards if all(card is not played for played in cards)]

        color = self._pick_color(remaining) if first.is_wild() else None
        swap_with = self._pick_swap(game, hand, first, remaining)
        return BotMove(cards, color, swap_with)

    def _pick_card(self, game: UNO, hand: Hand, legal: list[Card]) -> Card:
        if self.difficulty == "easy":
            return random.choice(legal)

        next_size = len(game.next_hand())
        counts = Counter(card.color for card in hand.cards if not card.is_wild())
        return max(legal, key=lambda card: self._score(game, hand, card, next_size, counts))

    def _score(self, game: UNO, hand: Hand, card: Card, next_size: int, counts: Counter[Color]) -> float:
        hard = self.difficulty == "hard"
        score = random.random()  # tie-breaker

        if card.is_wild():
            score -= 30 if card.type is CardType.wild else 40  # keep these for emergencies
            if next_size <= 2 or len(hand) <= 2:  # noqa: PLR2004
                score += 45
        elif card.type is CardType.number:
            score += (card.value or 0) * 0.3
            if hard and game.rule_set.seven_o and card.value == 7:  # noqa: PLR2004
                score += 8
        else:  # skip / reverse / +2
            score += 12 if next_size <= 3 else 4  # noqa: PLR2004
            if hard and next_size == 1:
                score += 40

        # Prefer cards of the colour we hold the most of, so we can keep playing it.
        score += counts.get(card.color, 0) * 2
        return score

    def _build_stack(self, game: UNO, hand: Hand, first: Card) -> list[Card]:
        if self.difficulty == "easy":
            return [first]
        if self.difficulty == "normal" and random.random() < 1 / 2:
            return [first]

        extras = [card for card in hand.cards if card is not first and game.can_stack(first, card)]
        if not extras:
            return [first]

        if self.difficulty == "hard" and first.is_wild() and len(extras) + 1 < len(hand):
            return [first]  # don't burn several Wilds unless it wins the game

        # The last card played sets the colour, so finish on our strongest colour.
        counts = Counter(card.color for card in hand.cards if not card.is_wild())
        extras.sort(key=lambda card: counts.get(card.color, 0))
        return [first, *extras]

    def _pick_color(self, remaining: list[Card]) -> Color:
        counts = Counter(card.color for card in remaining if not card.is_wild())
        if self.difficulty == "easy" or not counts:
            return random.choice(_REAL_COLORS)
        return counts.most_common(1)[0][0]

    def _pick_swap(self, game: UNO, hand: Hand, first: Card, remaining: list[Card]) -> Hand | None:
        if not (game.rule_set.seven_o and first.type is CardType.number and first.value == 7 and remaining):  # noqa: PLR2004
            return None

        others = [other for other in game.active_hands if other is not hand]
        if not others:
            return None

        if self.difficulty == "easy":
            return random.choice(others) if random.random() < 1 / 2 else None

        target = min(others, key=len)
        return target if len(target) < len(remaining) else None
