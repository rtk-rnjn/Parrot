# extensions/games/games/uno/__init__.py

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple

import discord
from discord.ext import commands

from .bots import BOT_NAMES, DIFFICULTIES, BotPlayer, Difficulty
from .cards import Card, create_deck
from .enums import CardType, Color
from .rules import RULE_CHOICES, RuleSet

if TYPE_CHECKING:
    from core import Bot

log = logging.getLogger(__name__)

Player = discord.Member | discord.User | BotPlayer

MIN_PLAYERS = 2
MAX_PLAYERS = 10
MAX_BOTS = 5
MAX_VOLUNTARY_DRAWS = 40
BOT_DELAY: tuple[float, float] = (1.5, 3.0)

_TWO_PLAYER_COUNT = 2
_SWAP_HAND_VALUE = 7

COLORS = {
    Color.red: (255, 69, 69),
    Color.yellow: (255, 199, 69),
    Color.blue: (69, 137, 255),
    Color.green: (83, 194, 109),
    Color.wild: (13, 13, 13),
}
COLOR_EMOJI = {
    Color.red: "\N{LARGE RED CIRCLE}",
    Color.blue: "\N{LARGE BLUE CIRCLE}",
    Color.yellow: "\N{LARGE ORANGE CIRCLE}",
    Color.green: "\N{LARGE GREEN CIRCLE}",
}
DRAW_AMOUNT = {CardType.plus_2: 2, CardType.plus_4: 4}


def _selected_values(interaction: discord.Interaction) -> list[str]:
    data: Any = interaction.data or {}
    return list(data.get("values", []))


def _emojis(cards: Iterable[Card]) -> str:
    return " ".join(card.emoji for card in cards)


def _cards(amount: int) -> str:
    return f"{amount} card{'s' if amount != 1 else ''}"


def _is_seven(card: Card) -> bool:
    return card.type is CardType.number and card.value == 7  # noqa: PLR2004


async def _reply(interaction: discord.Interaction, content: str) -> None:
    """Send an ephemeral message, whether or not the interaction was already answered."""
    if interaction.response.is_done():
        await interaction.followup.send(content, ephemeral=True)
    else:
        await interaction.response.send_message(content, ephemeral=True)


async def _prompt(interaction: discord.Interaction, content: str, view: discord.ui.View) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(content, view=view, ephemeral=True)
    else:
        await interaction.response.send_message(content, view=view, ephemeral=True)


class HostOnlyView(discord.ui.View):
    def __init__(self, host: Player, *, timeout: float = 360) -> None:
        super().__init__(timeout=timeout)
        self._view_owner: Player = host

    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        if interaction.user != self._view_owner:
            await interaction.response.send_message("You cannot interact with this view.", ephemeral=True)
            return False
        return True


class RuleSetPrompt(discord.ui.Select["RuleSetPromptingView"]):
    def __init__(self, game: UNO) -> None:
        super().__init__(
            min_values=0,
            max_values=len(RULE_CHOICES),
            options=[
                discord.SelectOption(
                    label=choice.name,
                    value=key,
                    description=choice.description,
                    default=getattr(game.rule_set, key, False),
                )
                for key, choice in RULE_CHOICES.items()
            ],
            placeholder="Select game rules...",
            row=0,
        )
        self.game: UNO = game

    async def callback(self, interaction: discord.Interaction, /) -> None:
        chosen = set(_selected_values(interaction))
        for key in RULE_CHOICES:
            setattr(self.game.rule_set, key, key in chosen)

        await interaction.response.defer()


class BotCountSelect(discord.ui.Select["RuleSetPromptingView"]):
    def __init__(self, game: UNO) -> None:
        super().__init__(
            placeholder="Add computer players...",
            options=[
                discord.SelectOption(
                    label="No computer players" if amount == 0 else f"{amount} computer player{'s' if amount != 1 else ''}",
                    value=str(amount),
                    default=amount == game.bot_count,
                )
                for amount in range(MAX_BOTS + 1)
            ],
            row=1,
        )
        self.game: UNO = game

    async def callback(self, interaction: discord.Interaction, /) -> None:
        self.game.bot_count = int(_selected_values(interaction)[0])
        await interaction.response.defer()


class BotDifficultySelect(discord.ui.Select["RuleSetPromptingView"]):
    DESCRIPTIONS: ClassVar[dict[str, str]] = {
        "easy": "Plays at random and often forgets to say UNO.",
        "normal": "Plays sensibly and sometimes forgets to say UNO.",
        "hard": "Plays to win and never forgets to say UNO.",
    }

    def __init__(self, game: UNO) -> None:
        super().__init__(
            placeholder="Computer difficulty...",
            options=[
                discord.SelectOption(
                    label=difficulty.title(),
                    value=difficulty,
                    description=self.DESCRIPTIONS[difficulty],
                    default=difficulty == game.bot_difficulty,
                )
                for difficulty in DIFFICULTIES
            ],
            row=2,
        )
        self.game: UNO = game

    async def callback(self, interaction: discord.Interaction, /) -> None:
        self.game.bot_difficulty = _selected_values(interaction)[0]  # type: ignore[assignment]
        await interaction.response.defer()


class RuleSetPromptingView(HostOnlyView):
    def __init__(self, game: UNO) -> None:
        super().__init__(game.host, timeout=360)
        self.game: UNO = game
        self.confirmed: bool = False
        self.add_item(RuleSetPrompt(game))
        self.add_item(BotCountSelect(game))
        self.add_item(BotDifficultySelect(game))

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.success, row=3)
    async def _continue(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.confirmed = True
        self.stop()


class PlayerQueueingView(discord.ui.View):
    def __init__(self, game: UNO) -> None:
        super().__init__(timeout=180)
        self.game: UNO = game
        self.players: set[Player] = game.players
        game.players.add(game.host)  # Just in case

    @property
    def seats_taken(self) -> int:
        return len(self.players) + self.game.bot_count

    def render(self) -> str:
        lines = [
            'Click the "Join" button to join this UNO game.',
            f"Starting in 3 minutes, or when all {MAX_PLAYERS} seats are taken.",
            "The host can also start early.",
            "",
            "**Players:**",
            *(str(player) for player in self.players),
        ]
        if self.game.bot_count:
            lines.append(f"\N{ROBOT FACE} +{self.game.bot_count} computer player(s) ({self.game.bot_difficulty})")
        return "\n".join(lines)

    async def update(self) -> None:
        self.immediate_start.disabled = self.seats_taken < MIN_PLAYERS
        self.join.disabled = self.seats_taken >= MAX_PLAYERS

        await self.game.send(self.render(), view=self)

    @discord.ui.button(label="Join", style=discord.ButtonStyle.green)
    async def join(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user in self.players:
            await interaction.response.send_message("You are already in this game.", ephemeral=True)
            return

        if self.seats_taken >= MAX_PLAYERS:
            await interaction.response.send_message("This game is full.", ephemeral=True)
            return

        self.players.add(interaction.user)
        await self.update()
        await interaction.response.send_message("You have joined this game.", ephemeral=True)

        if self.seats_taken >= MAX_PLAYERS:
            self.stop()

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.red)
    async def leave(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user not in self.players:
            await interaction.response.send_message("You are not in this game.", ephemeral=True)
            return

        if interaction.user == self.game.host:
            await interaction.response.send_message(
                "You cannot leave this game as you are the host.",
                ephemeral=True,
            )
            return

        self.players.remove(interaction.user)
        await self.update()
        await interaction.response.send_message("You have left this game.", ephemeral=True)

    @discord.ui.button(label="Start!", style=discord.ButtonStyle.primary, disabled=True)
    async def immediate_start(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user != self.game.host:
            await interaction.response.send_message("Only the host can start this game.", ephemeral=True)
            return

        if self.seats_taken < MIN_PLAYERS:
            await interaction.response.send_message(
                "There must be at least 2 players (computer players count) in order to start this game.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        self.stop()


class ColorView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=120)
        self.color: Color | None = None

    async def _choose(self, interaction: discord.Interaction, color: Color) -> None:
        self.color = color
        await interaction.response.edit_message(content=f"Color chosen: {COLOR_EMOJI[color]}", view=None)
        self.stop()

    @discord.ui.button(emoji=COLOR_EMOJI[Color.red])
    async def red(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._choose(interaction, Color.red)

    @discord.ui.button(emoji=COLOR_EMOJI[Color.blue])
    async def blue(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._choose(interaction, Color.blue)

    @discord.ui.button(emoji=COLOR_EMOJI[Color.yellow])
    async def yellow(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._choose(interaction, Color.yellow)

    @discord.ui.button(emoji=COLOR_EMOJI[Color.green])
    async def green(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._choose(interaction, Color.green)


class SwapTargetSelect(discord.ui.Select["SwapTargetView"]):
    def __init__(self, hands: list[Hand]) -> None:
        super().__init__(
            placeholder="Choose who to swap hands with...",
            options=[
                discord.SelectOption(label=f"{hand.player.name} ({_cards(len(hand))})"[:100], value=str(index)) for index, hand in enumerate(hands)
            ],
            row=0,
        )
        self.hands: list[Hand] = hands

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None

        target = self.hands[int(_selected_values(interaction)[0])]
        self.view.target = target
        self.view.decided = True
        await interaction.response.edit_message(content=f"You will swap hands with **{target.player.name}**.", view=None)
        self.view.stop()


class SwapTargetView(discord.ui.View):
    def __init__(self, hands: list[Hand]) -> None:
        super().__init__(timeout=120)
        self.target: Hand | None = None
        self.decided: bool = False
        self.add_item(SwapTargetSelect(hands))

    @discord.ui.button(label="Keep my hand", style=discord.ButtonStyle.secondary, row=1)
    async def keep(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.decided = True
        await interaction.response.edit_message(content="You kept your hand.", view=None)
        self.stop()


class StackCardButton(discord.ui.Button["StackView"]):
    def __init__(self, card: Card) -> None:
        super().__init__(emoji=card.emoji)
        self.card: Card = card

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None
        view = self.view

        view.cards.append(self.card)
        if view.candidates():
            view.rebuild()
            await interaction.response.edit_message(content=view.message(), view=view)
            return

        view.confirmed = True
        await interaction.response.edit_message(content=view.message(done=True), view=None)
        view.stop()


class StackPlayButton(discord.ui.Button["StackView"]):
    def __init__(self) -> None:
        super().__init__(label="Play", style=discord.ButtonStyle.success)

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None
        view = self.view

        view.confirmed = True
        await interaction.response.edit_message(content=view.message(done=True), view=None)
        view.stop()


class StackView(discord.ui.View):
    """Lets a player build a multi-card play. The last card chosen ends up on top."""

    def __init__(self, game: UNO, hand: Hand, first: Card) -> None:
        super().__init__(timeout=120)
        self.game: UNO = game
        self.hand: Hand = hand
        self.cards: list[Card] = [first]
        self.confirmed: bool = False
        self.rebuild()

    def candidates(self) -> list[Card]:
        last = self.cards[-1]
        return [card for card in self.hand.cards if all(card is not chosen for chosen in self.cards) and self.game.can_stack(last, card)]

    def rebuild(self) -> None:
        self.clear_items()
        for card in self.candidates()[:24]:
            self.add_item(StackCardButton(card))
        self.add_item(StackPlayButton())

    def message(self, *, done: bool = False) -> str:
        chosen = _emojis(self.cards)
        if done:
            return f"Playing {chosen}"
        return f"Playing {chosen}\nClick a card to stack it on top (the last card you pick sets the colour), or **Play** to go."


class ImmediatePlaySubview(discord.ui.View):
    """Shown after drawing a card that can be played."""

    def __init__(self, game: UNO, hand: Hand, card: Card, *, allow_pass: bool = True) -> None:
        super().__init__(timeout=360)
        self.game: UNO = game
        self.hand: Hand = hand
        self.card: Card = card
        self.turn_id: int = game.turn_id
        if not allow_pass:
            self.remove_item(self.no)

    async def _stale(self, interaction: discord.Interaction) -> bool:
        if self.game.turn_id != self.turn_id:
            await interaction.response.send_message("That moment has passed.", ephemeral=True)
            self.stop()
            return True
        return False

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if await self._stale(interaction):
            return

        await self.game.play(interaction, self.hand, self.card)
        self.stop()

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if await self._stale(interaction):
            return

        await interaction.response.edit_message(content="You passed.", view=None)
        self.stop()
        self.game.advance()
        await self.game.update(f"{interaction.user.name} drew a card.")


class CardButton(discord.ui.Button["DeckView"]):
    def __init__(self, game: UNO, card: Card, *, disabled: bool = True) -> None:
        super().__init__(emoji=card.emoji, disabled=disabled)
        self.game: UNO = game
        self.card: Card = card

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None

        await self.game.play(interaction, self.view.hand, self.card)


class DeckView(discord.ui.View):
    # This will be sent ephemerally, so
    # user checks won't be needed

    def __init__(self, game: UNO, hand: Hand) -> None:
        super().__init__(timeout=900)
        self.game: UNO = game
        self.hand: Hand = hand
        self.hidden: int = 0
        self._add_buttons()

    def _add_buttons(self) -> None:
        self.clear_items()

        cards = self.hand.cards
        playable = [card for card in cards if self.game.play_error(self.hand, card) is None]
        playable_ids = {id(card) for card in playable}

        # Discord only allows 25 buttons, so make sure playable cards are never the ones that get cut.
        ordered = playable + [card for card in cards if id(card) not in playable_ids]
        for card in ordered[:25]:
            self.add_item(CardButton(self.game, card, disabled=id(card) not in playable_ids))

        self.hidden = max(0, len(ordered) - 25)

    def message(self) -> str:
        if self.hidden:
            return f"Click on a card button to play it. Showing 25 of {len(self.hand)} cards (playable cards first)."
        return "Click on a card button to play it."


class VoteKickConfirmationView(discord.ui.View):
    def __init__(self, game: UNO, target: Player) -> None:
        super().__init__(timeout=None)

        self.game = game
        self.target = target

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.game.vote_kicks[self.target].add(interaction.user)

        await interaction.response.send_message(
            f"{interaction.user.name} has voted to kick {self.target.name} out of this game. "
            f"({len(self.game.vote_kicks[self.target])}/{self.game.vote_kick_threshold})"
        )
        await self.game.handle_votekick(self.target)
        self.stop()

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_message("Vote-kick cancelled.", ephemeral=True)
        self.stop()


class VoteKickSelect(discord.ui.Select["VoteKickView"]):
    def __init__(self, game: UNO, choices: list[Hand]) -> None:
        super().__init__(
            placeholder="Choose someone to vote-kick...",
            options=[discord.SelectOption(label=str(hand.player)[:100], value=str(hand.player.id)) for hand in choices],
        )
        self.game: UNO = game

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None

        value = int(_selected_values(interaction)[0])
        target_hand = next((hand for hand in self.game.active_hands if hand.player.id == value), None)
        if target_hand is None:
            await interaction.response.send_message("This person is not in the game.", ephemeral=True)
            return
        target = target_hand.player

        if interaction.user in self.game.vote_kicks[target]:
            await interaction.response.send_message("You have already vote-kicked this person.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Are you sure you would like like to vote-kick **{target}** out of this game?\nYou cannot revoke your vote.",
            view=VoteKickConfirmationView(self.game, target),
            ephemeral=True,
        )

        self.view.stop()


class VoteKickView(discord.ui.View):
    def __init__(self, game: UNO, choices: list[Hand]) -> None:
        super().__init__(timeout=120)
        self.add_item(VoteKickSelect(game, choices))


class GameView(discord.ui.View):
    def __init__(self, game: UNO) -> None:
        super().__init__(timeout=None)

        self._uno_lock: asyncio.Lock = asyncio.Lock()
        self.game: UNO = game
        self.call_out.disabled = not game.rule_set.penalty_uno

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user not in self.game.players or interaction.user in self.game.always_skip:
            await interaction.response.send_message("You cannot interact with this view.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="View cards")
    async def view_deck(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        hand = self.game.get_hand(interaction.user)
        assert hand is not None

        view = DeckView(self.game, hand)
        await interaction.response.send_message(content=view.message(), view=view, ephemeral=True)

    @discord.ui.button(label="Draw", style=discord.ButtonStyle.green)
    async def draw(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.game.current_player != interaction.user:
            await interaction.response.send_message("It isn't your turn!", ephemeral=True)
            return

        hand = self.game.get_hand(interaction.user)
        assert hand is not None

        await self.game.human_draw(interaction, hand)

    @discord.ui.button(label="UNO!", style=discord.ButtonStyle.primary)
    async def uno(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        async with self._uno_lock:
            if interaction.user in self.game.uno_safe:
                await interaction.response.send_message(
                    "You are already safe from being called out!",
                    ephemeral=True,
                )
                return

            hand = self.game.get_hand(interaction.user)

            assert hand is not None

            if len(hand) != 1:
                await interaction.response.send_message(
                    'You must only have one card in order to say "UNO".',
                    ephemeral=True,
                )
                return

            self.game.uno_safe.add(interaction.user)
            await interaction.response.send_message(f"{interaction.user.name}: UNO!")

    @discord.ui.button(label="Call out", style=discord.ButtonStyle.primary)
    async def call_out(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not self.game.rule_set.penalty_uno:
            await interaction.response.send_message("Call-outs are turned off in this game.", ephemeral=True)
            return

        async with self._uno_lock:
            found = discord.utils.find(
                lambda hand: len(hand) == 1 and hand.player not in self.game.uno_safe and hand.player != interaction.user,
                self.game.active_hands,
            )

            if not found:
                await interaction.response.send_message("There is no one to call out.", ephemeral=True)
                return

            found.draw(2)
            await interaction.response.send_message(f"{interaction.user.name} calls out UNO for {found.player.name}, who draws 2 cards.")

        await self.game.refresh()

    @discord.ui.button(label="Vote-kick", style=discord.ButtonStyle.danger)
    async def vote_kick(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        choices = [hand for hand in self.game.human_hands if hand.player != interaction.user]
        if not choices:
            await interaction.response.send_message("There is no one you can vote-kick.", ephemeral=True)
            return

        await interaction.response.send_message(
            "Choose the player you would like to vote-kick.",
            view=VoteKickView(self.game, choices),
            ephemeral=True,
        )


class Deck:
    __slots__ = ("game", "internal_deck")

    def __init__(self, game: UNO) -> None:
        self.internal_deck: list[Card] = []
        self.game: UNO = game
        self.reset()

    def __repr__(self) -> str:
        return f"<Deck cards={len(self)}>"

    def __len__(self) -> int:
        return len(self.internal_deck)

    def __iter__(self) -> Iterator[Card]:
        return iter(self.internal_deck)

    def shuffle(self) -> None:
        random.shuffle(self.internal_deck)

    def pop(self) -> Card | None:
        """Take the top card, reshuffling the discard pile in when the deck runs dry."""
        if not self.internal_deck:
            self.game.recycle_discards()
        if not self.internal_deck:
            return None  # every card is in somebody's hand
        return self.internal_deck.pop(0)

    def reset(self) -> None:
        self.internal_deck = create_deck()


class Hand:
    def __init__(self, game: UNO, player: Player) -> None:
        self.game: UNO = game
        self.player: Player = player
        self._cards: list[Card] = []

    def __repr__(self) -> str:
        return f"<Hand player={self.player!r} cards={len(self)}>"

    def __len__(self) -> int:
        return len(self._cards)

    def has(self, card: Card, /) -> bool:
        return any(owned is card for owned in self._cards)

    def draw(self, amount: int = 1, /) -> list[Card]:
        """Draw up to ``amount`` cards (fewer if every card in the game is already in a hand)."""
        drawn: list[Card] = []
        for _ in range(amount):
            card = self.game.deck.pop()
            if card is None:
                break
            self._cards.append(card)
            drawn.append(card)
        return drawn

    def remove(self, card: Card, /) -> None:
        for index, owned in enumerate(self._cards):
            if owned is card:
                del self._cards[index]
                return
        msg = "card is not in this hand"
        raise ValueError(msg)

    def take_all(self) -> list[Card]:
        cards, self._cards = self._cards, []
        return cards

    def give(self, cards: Iterable[Card], /) -> None:
        self._cards.extend(cards)

    def swap_with(self, other: Hand, /) -> None:
        self._cards, other._cards = other._cards, self._cards

    @staticmethod
    def _card_sort_key(card: Card, /) -> tuple[int, int, int]:
        return card.color.value, card.type.value, card.value or 0

    @property
    def cards(self) -> list[Card]:
        return sorted(self._cards, key=self._card_sort_key)


class DrawOutcome(NamedTuple):
    cards: list[Card]
    playable: Card | None  # a freshly drawn card that may be played immediately
    penalty: bool  # True when this was a +2 / +4 penalty


class UNO:
    def __init__(
        self,
        ctx: commands.Context[Bot],
        *,
        rule_set: RuleSet | None = None,
        players: Iterable[Player] | None = None,
        bots: int = 0,
        bot_difficulty: Difficulty = "normal",
    ) -> None:
        self.ctx = ctx
        self.host = ctx.author

        self.rule_set: RuleSet = rule_set or RuleSet()
        self.players: set[Player] = set(players) if players else set()  # humans only
        self.bot_count: int = max(0, min(bots, MAX_BOTS))
        self.bot_difficulty: Difficulty = bot_difficulty
        self.bots: list[BotPlayer] = []

        self.deck: Deck = Deck(self)
        self.hands: list[Hand] = []  # This will also determine order

        self.draw_queue: int = 0
        self.draw_type: CardType | None = None  # type of the draw card that started the pending penalty
        self.direction: int = 1

        self._turn: int = 0
        self.turn_id: int = 0  # bumps every time the turn changes; used to spot stale prompts
        self._pending_draw: tuple[int, Card] | None = None  # (turn_id, card) drawn but not yet played/passed
        self._previous_content: str | None = None
        self._internal_view: GameView | None = None
        self._message: discord.Message | None = None
        self._send_lock: asyncio.Lock = asyncio.Lock()
        self._bot_task: asyncio.Task[None] | None = None
        self.wild_card_color_store: Color | None = None

        self._discard_pile: list[Card] = []
        self.uno_safe: set[Player] = set()
        self.always_skip: set[Player] = set()  # Will show as strikethrough
        self.vote_kicks: dict[Player, set[Player]] = defaultdict(set)

    def __repr__(self) -> str:
        return f"<UNO players={len(self.hands) or len(self.players)} turn={self.turn} rule_set={self.rule_set!r}>"

    @property
    def turn(self) -> int:
        return self._turn

    def advance(self, steps: int = 1) -> None:
        """Move the turn on by ``steps`` active players in the current direction."""
        if self.active_hands:
            for _ in range(steps):
                self._turn += self.direction
                while self.current_player in self.always_skip:
                    self._turn += self.direction

        self.turn_id += 1
        self._pending_draw = None

    @property
    def current(self) -> Card | None:
        try:
            return self._discard_pile[-1]
        except IndexError:
            return None  # For readability

    @current.setter
    def current(self, new: Card) -> None:
        self._discard_pile.append(new)

    @property
    def current_hand(self) -> Hand:
        return self.hands[self.turn % len(self.hands)]

    @property
    def current_player(self) -> Player:
        return self.current_hand.player

    @property
    def active_hands(self) -> list[Hand]:
        return [hand for hand in self.hands if hand.player not in self.always_skip]

    @property
    def human_hands(self) -> list[Hand]:
        return [hand for hand in self.active_hands if not isinstance(hand.player, BotPlayer)]

    def next_hand(self) -> Hand:
        """The hand that will play after the current one (without changing anything)."""
        index = self._turn
        for _ in range(len(self.hands)):
            index += self.direction
            hand = self.hands[index % len(self.hands)]
            if hand.player not in self.always_skip:
                return hand
        return self.current_hand

    @property
    def winner(self) -> Player | None:
        active = self.active_hands
        for hand in active:
            if len(hand) <= 0:
                return hand.player
        if len(active) == 1:  # everyone else was kicked
            return active[0].player
        return None

    @property
    def vote_kick_threshold(self) -> int:
        # We want more than half of the humans still in the game (bots don't vote)
        return len(self.human_hands) // 2 + 1

    def get_hand(self, user: Player, /) -> Hand | None:
        return discord.utils.get(self.hands, player=user)

    def recycle_discards(self) -> None:
        """Shuffle everything under the top discard back into the deck."""
        if len(self._discard_pile) <= 1:
            return

        top = self._discard_pile.pop()
        self.deck.internal_deck.extend(self._discard_pile)
        self._discard_pile = [top]
        self.deck.shuffle()

    def _reset_uno_safe(self) -> None:
        # All unsafe players are now safe as they haven't been caught
        self.uno_safe = {hand.player for hand in self.hands if len(hand) <= 1}

    async def _send(self, content: str | None = None, **kwargs: Any) -> discord.Message:
        self._previous_content = content

        async def fallback() -> discord.Message:
            self._message = res = await self.ctx.reply(content, **kwargs)
            return res

        if self._message is None:
            return await fallback()

        try:
            await self._message.edit(content=content, **kwargs)
        except discord.NotFound:
            return await fallback()

        return self._message

    async def send(self, content: str | None = None, **kwargs: Any) -> discord.Message:
        async with self._send_lock:
            return await self._send(content, **kwargs)

    async def _resend(self, content: str | None = None, **kwargs: Any) -> discord.Message:
        """Delete the old game message and post a fresh one so it always sits at the bottom."""
        async with self._send_lock:
            if self._message is not None:
                with contextlib.suppress(discord.HTTPException):
                    await self._message.delete()
                self._message = None
            return await self._send(content, **kwargs)

    async def choose_rule_set(self) -> bool:
        content = f"{self.host.mention}, choose the game rules you would like to use."
        view = RuleSetPromptingView(self)

        await self.send(content=content, view=view)
        await view.wait()
        return view.confirmed

    async def queue_players(self) -> None:
        view = PlayerQueueingView(self)
        await view.update()
        await view.wait()

        self.players = view.players

    def _build_hands(self) -> None:
        names = random.sample(BOT_NAMES, self.bot_count)
        self.bots = [BotPlayer(index, name, self.bot_difficulty) for index, name in enumerate(names)]
        self.hands = [Hand(self, player) for player in (*self.players, *self.bots)]
        random.shuffle(self.hands)

    def _deal_cards(self) -> None:
        for hand in self.hands:
            hand.draw(7)

    def _setup(self) -> None:
        self.deck.shuffle()

        # The first card is always a plain number so nobody starts with an effect to resolve.
        while True:
            card = self.deck.pop()
            assert card is not None
            if card.type is CardType.number:
                break
            self.deck.internal_deck.append(card)

        self.current = card
        self._deal_cards()
        self._internal_view = GameView(self)

    async def start(self) -> bool:
        """Run the lobby and start the game. Returns ``False`` if the game was cancelled."""
        if not await self.choose_rule_set():
            await self.send("The game setup timed out.", view=None)
            return False

        await self.queue_players()
        if len(self.players) + self.bot_count < MIN_PLAYERS:
            await self.send("Not enough players joined, so this game was cancelled.", view=None)
            return False

        self._build_hands()
        self._setup()
        await self.send(content=None, embed=self.build_embed(), view=self._internal_view)
        self._maybe_schedule_bot()
        return True

    async def wait(self) -> bool:
        view = self._internal_view
        if view is None:  # cancelled or already finished
            return True

        return await view.wait()

    def _finish(self) -> None:
        view, self._internal_view = self._internal_view, None
        if view is not None:
            view.stop()

        task = self._bot_task
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def update(self, content: str | None = None, **kwargs: Any) -> None:
        winner = self.winner
        if winner is not None and self._internal_view is not None:
            content = f"\N{PARTY POPPER} {winner.name}: **UNO out!** {winner.mention} has won this game!"
            self._finish()

        await self._resend(
            content,
            embed=self.build_embed(),
            view=self._internal_view,
            **kwargs,
        )
        self._maybe_schedule_bot()

    async def refresh(self) -> None:
        await self.update(self._previous_content)

    async def _end(self, content: str) -> None:
        self._finish()
        await self._resend(content, embed=self.build_embed(), view=None)

    def can_play(self, card: Card, /) -> bool:
        """Does ``card`` match the top of the discard pile (colour, value or chosen wild colour)?"""
        if self.current is None:
            msg = "Cannot check if a card can be played when there is no current card."
            raise RuntimeError(msg)

        if self.current.color is not Color.wild:
            return self.current.match(card)

        if self.wild_card_color_store is not None:
            return card.color is self.wild_card_color_store or card.color is Color.wild

        return True

    def _multi_enabled(self, card: Card) -> bool:
        match card.type:
            case CardType.reverse:
                return self.rule_set.reverse_stacking
            case CardType.skip:
                return self.rule_set.skip_stacking
            case _:
                return self.rule_set.stacking

    def can_stack(self, previous: Card, other: Card, /) -> bool:
        """Can ``other`` be played in the same turn as ``previous``?"""
        return self._multi_enabled(previous) and previous.stackable_with(other)

    def _can_jump_in(self, card: Card) -> bool:
        return self.rule_set.jump_in and not card.is_wild() and self.current is not None and self.current == card

    def _answers_penalty(self, card: Card) -> bool:
        """Is ``card`` allowed as a response to a pending +2 / +4?"""
        rules = self.rule_set
        if rules.progressive and card.type in DRAW_AMOUNT:
            return not rules.multiple_draw or card.type is self.draw_type
        return rules.no_u and card.type is CardType.reverse

    def _penalty_error(self) -> str:
        rules = self.rule_set
        options = []
        if rules.progressive:
            options.append("stack another draw card of the same type" if rules.multiple_draw else "stack another draw card")
        if rules.no_u:
            options.append("play a matching Reverse")
        if not options:
            return "You cannot play anything, you must draw instead."
        return f"You must {' or '.join(options)}, or draw the cards yourself."

    def play_error(self, hand: Hand, card: Card, /) -> str | None:
        """Why ``hand`` can't play ``card`` right now, or ``None`` if it can."""
        if not hand.has(card):
            return "You have already discarded this card."
        if hand.player in self.always_skip:
            return "You are no longer in this game."
        if hand.player != self.current_player and not self._can_jump_in(card):
            return "It is not your turn."
        if not self.can_play(card):
            return "You cannot play this card."
        if self.draw_queue > 0 and not self._answers_penalty(card):
            return self._penalty_error()
        return None

    def playable_cards(self, hand: Hand) -> list[Card]:
        return [card for card in hand.cards if self.play_error(hand, card) is None]

    def draw_cards(self, hand: Hand) -> DrawOutcome:
        """Take a draw penalty or draw voluntarily, honouring the draw rules."""
        if self.draw_queue > 0:
            cards = hand.draw(self.draw_queue)
            self.draw_queue = 0
            self.draw_type = None
            return DrawOutcome(cards, None, penalty=True)

        drawn: list[Card] = []
        limit = MAX_VOLUNTARY_DRAWS if self.rule_set.draw_until_playable else 1
        while len(drawn) < limit:
            got = hand.draw(1)
            if not got:
                break
            drawn.extend(got)
            if self.can_play(got[0]):
                return DrawOutcome(drawn, got[0], penalty=False)

        return DrawOutcome(drawn, None, penalty=False)

    async def human_draw(self, interaction: discord.Interaction, hand: Hand) -> None:
        if self._pending_draw is not None and self._pending_draw[0] == self.turn_id:
            card = self._pending_draw[1]
            if hand.has(card) and self.play_error(hand, card) is None:
                await interaction.response.send_message(
                    f"You already drew this turn. Would you like to play {card.emoji}?",
                    view=ImmediatePlaySubview(self, hand, card, allow_pass=not self.rule_set.force_play),
                    ephemeral=True,
                )
                return

            await interaction.response.send_message("That card can't be played any more, so your turn ends.", ephemeral=True)
            self.advance()
            await self.update(f"{interaction.user.name} drew a card.")
            return

        if self.rule_set.force_play and self.draw_queue == 0 and self.playable_cards(hand):
            await interaction.response.send_message(
                "**Force Play** is on: you have a card you can play, so you can't draw.",
                ephemeral=True,
            )
            return

        self._reset_uno_safe()
        outcome = self.draw_cards(hand)
        drawn = _emojis(outcome.cards) or "nothing (there are no cards left to draw)"

        if outcome.playable is not None:
            self._pending_draw = (self.turn_id, outcome.playable)
            await interaction.response.send_message(
                f"You drew: {drawn}. Would you like to play {outcome.playable.emoji}?",
                view=ImmediatePlaySubview(self, hand, outcome.playable, allow_pass=not self.rule_set.force_play),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(f"You drew: {drawn}", ephemeral=True)
        self.advance()
        await self.update(f"{interaction.user.name} drew {_cards(len(outcome.cards))}.")

    async def play(self, interaction: discord.Interaction, hand: Hand, card: Card) -> None:
        """Handle a human playing ``card``: validate, ask follow-up questions, then apply."""
        if (error := self.play_error(hand, card)) is not None:
            await _reply(interaction, error)
            return

        turn_id = self.turn_id
        cards = [card]

        if self._multi_enabled(card):
            stack_view = StackView(self, hand, card)
            if stack_view.candidates():
                await _prompt(interaction, stack_view.message(), stack_view)
                await stack_view.wait()
                if not stack_view.confirmed:
                    await _reply(interaction, "Play cancelled.")
                    return
                cards = stack_view.cards

        color: Color | None = None
        if card.is_wild():
            color_view = ColorView()
            await _prompt(interaction, "What will the new color be?", color_view)
            await color_view.wait()
            if color_view.color is None:
                await _reply(interaction, "Play cancelled.")
                return
            color = color_view.color

        swap_with: Hand | None = None
        if self.rule_set.seven_o and _is_seven(card) and len(hand) > len(cards):
            others = [other for other in self.active_hands if other is not hand]
            if others:
                swap_view = SwapTargetView(others)
                await _prompt(interaction, "Who will you swap hands with?", swap_view)
                await swap_view.wait()
                if not swap_view.decided:
                    await _reply(interaction, "Play cancelled.")
                    return
                swap_with = swap_view.target

        # The game may have moved on while they were choosing.
        if turn_id != self.turn_id or self.play_error(hand, card) is not None or not all(hand.has(c) for c in cards):
            await _reply(interaction, "The game moved on while you were choosing, so that play was cancelled.")
            return

        self._reset_uno_safe()
        await self.apply_play(hand, cards, color=color, swap_with=swap_with)

        if not interaction.response.is_done():
            await interaction.response.defer()

    def __apply_wild_color(self, card: Card, color: Color | None, notes: list[str]) -> None:
        if card.is_wild():
            assert color is not None
            self.wild_card_color_store = color
            notes.append(f"Color is now {COLOR_EMOJI[color]}!")
        else:
            self.wild_card_color_store = None

    def __apply_reverse(self, amount: int, notes: list[str]) -> int:
        if self.draw_queue > 0:
            notes.append("**No U!** The penalty bounces back.")

        if amount % 2 == 0:
            return 0

        self.direction *= -1
        notes.append("Direction is now reversed.")
        # With two players a Reverse acts like a Skip (unless it is bouncing a penalty).
        if len(self.active_hands) == _TWO_PLAYER_COUNT and self.draw_queue == 0:
            return 1
        return 0

    def __apply_seven_o(
        self,
        hand: Hand,
        cards: list[Card],
        swap_with: Hand | None,
        notes: list[str],
    ) -> None:
        value = cards[0].value
        if value == _SWAP_HAND_VALUE and swap_with is not None and swap_with is not hand and swap_with.player not in self.always_skip:
            hand.swap_with(swap_with)
            notes.append(f"{hand.player.name} swaps hands with {swap_with.player.name}!")
        elif value == 0:
            for _ in range(len(cards)):
                self._rotate_hands()
            notes.append("Everyone passes their hand along!")

    def __apply_card_effect(
        self,
        hand: Hand,
        cards: list[Card],
        swap_with: Hand | None,
        notes: list[str],
    ) -> int:
        first = cards[0]
        amount = len(cards)

        if first.type in DRAW_AMOUNT:
            self.draw_queue += DRAW_AMOUNT[first.type] * amount
            self.draw_type = first.type
            notes.append(f"Draw {self.draw_queue}!")
            return 0

        if first.type is CardType.reverse:
            return self.__apply_reverse(amount, notes)

        if first.type is CardType.skip:
            notes.append("Skipped!")
            return amount

        if self.rule_set.seven_o and len(hand) > 0 and first.type is CardType.number:
            self.__apply_seven_o(hand, cards, swap_with, notes)

        return 0

    async def apply_play(
        self,
        hand: Hand,
        cards: list[Card],
        *,
        color: Color | None = None,
        swap_with: Hand | None = None,
        say_uno: bool = False,
    ) -> None:
        """Apply a fully-decided play. Used by both humans and bots; no Discord interaction needed."""
        player = hand.player
        jumped_in = player != self.current_player

        for card in cards:
            hand.remove(card)
            self.current = card

        if jumped_in:
            self._turn = self.hands.index(hand)

        notes: list[str] = []
        played = _emojis(cards)
        content = f"{player.name} jumps in with {played}." if jumped_in else f"{player.name} plays {played}."

        self.__apply_wild_color(cards[0], color, notes)
        steps = 1 + self.__apply_card_effect(hand, cards, swap_with, notes)

        if say_uno and len(hand) == 1:
            self.uno_safe.add(player)
            notes.append("**UNO!**")

        self.advance(steps)
        await self.update(" ".join([content, *notes]))

    def _rotate_hands(self) -> None:
        """Seven-O: every hand moves one seat in the direction of play."""
        active = self.active_hands
        pools = [hand.take_all() for hand in active]
        for index, hand in enumerate(active):
            hand.give(pools[(index - self.direction) % len(active)])

    def _maybe_schedule_bot(self) -> None:
        if self._internal_view is None or not isinstance(self.current_player, BotPlayer):
            return
        if self._bot_task is not None and not self._bot_task.done():
            return  # the running loop will pick up the next bot turn itself

        self._bot_task = asyncio.create_task(self._bot_loop())

    async def _bot_loop(self) -> None:
        while self._internal_view is not None and isinstance(self.current_player, BotPlayer):
            await asyncio.sleep(random.uniform(*BOT_DELAY))

            # Things can change while the bot is "thinking" (a vote-kick, a jump-in...)
            if self._internal_view is None or not isinstance(self.current_player, BotPlayer):
                break

            try:
                await self._bot_turn(self.current_hand)
            except discord.HTTPException:
                log.exception("Failed to update the UNO board after a bot move")
            except Exception:
                log.exception("A UNO bot crashed; ending the game")
                with contextlib.suppress(discord.HTTPException):
                    await self._end("A computer player ran into an error, so this game has ended.")
                break

    async def _bot_turn(self, hand: Hand) -> None:
        bot = hand.player
        assert isinstance(bot, BotPlayer)

        self._reset_uno_safe()
        move = bot.brain.choose_move(self, hand)

        if move is None:
            outcome = self.draw_cards(hand)
            if outcome.playable is not None:
                move = bot.brain.choose_move(self, hand, only=outcome.playable)

            if move is None:
                self.advance()
                await self.update(f"{bot.name} drew {_cards(len(outcome.cards))}.")
                return

        say_uno = len(hand) - len(move.cards) == 1 and not bot.brain.forgets_uno()
        await self.apply_play(hand, move.cards, color=move.color, swap_with=move.swap_with, say_uno=say_uno)

    def _embed_format(self, hand: Hand) -> str:
        fmt = "{}"

        if self.current_player == hand.player:
            fmt = "**{}**"
        if hand.player in self.always_skip:
            fmt = "~~{}~~"

        base = fmt.format(discord.utils.escape_markdown(hand.player.name))

        return f"{base} ({_cards(len(hand))})"

    def build_embed(self) -> discord.Embed:
        if self.current is None:
            msg = "Cannot build the board when there is no current card."
            raise RuntimeError(msg)

        if self.current.color is not Color.wild or self.wild_card_color_store is None:
            color = COLORS[self.current.color]
        else:
            color = COLORS[self.wild_card_color_store]

        embed = discord.Embed(
            color=discord.Color.from_rgb(*color), timestamp=discord.utils.utcnow(), description="\n".join(map(self._embed_format, self.hands))
        )
        embed.set_thumbnail(url=self.current.image_url)
        embed.set_author(
            name=f"{self.current_player.name}'s turn!",
            icon_url=self.current_player.display_avatar.url,
        )

        footer = []
        if self.draw_queue > 0:
            footer.append(f"Stack on or draw {self.draw_queue}" if self.rule_set.progressive else f"Draw {self.draw_queue}!")

        arrow = (
            "\N{CLOCKWISE DOWNWARDS AND UPWARDS OPEN CIRCLE ARROWS}"
            if self.direction == 1
            else "\N{ANTICLOCKWISE DOWNWARDS AND UPWARDS OPEN CIRCLE ARROWS}"
        )
        rules = ", ".join(RULE_CHOICES[name].name for name in self.rule_set.enabled()) or "none"
        footer.append(f"{arrow} Rules: {rules}")
        embed.set_footer(text="\n".join(footer))

        return embed

    async def handle_leave(self, hand: Hand) -> None:
        was_current = self.current_player == hand.player

        self.always_skip.add(hand.player)
        self.uno_safe.discard(hand.player)

        # Put this user's cards back in the deck
        self.deck.internal_deck += hand.take_all()
        self.deck.shuffle()

        if not self.human_hands:
            await self._end("All human players have left, so this game has ended.")
            return

        if was_current:
            self.draw_queue = 0  # the penalty was meant for the player who just left
            self.draw_type = None
            self.advance()

        await self.update(self._previous_content)

    async def handle_votekick(self, user: Player) -> None:
        if user in self.always_skip:
            return

        if len(self.vote_kicks[user]) >= self.vote_kick_threshold:
            hand = self.get_hand(user)
            assert hand is not None

            await self.ctx.reply(f"{user.name} has been vote-kicked from the game.")
            await self.handle_leave(hand)
