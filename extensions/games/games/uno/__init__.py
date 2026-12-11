from __future__ import annotations

import asyncio
import contextlib
import math
import random
from collections import defaultdict
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    NamedTuple,
    cast,
    overload,
)

import discord
from discord.ext import commands

from .cards import Card, create_deck
from .enums import CardType, Color

if TYPE_CHECKING:
    from core import Bot

MIN_PLAYERS = 2
COLORS = {
    Color.red: (255, 69, 69),
    Color.yellow: (255, 199, 69),
    Color.blue: (69, 137, 255),
    Color.green: (83, 194, 109),
    Color.wild: (13, 13, 13),
}


@dataclass
class RuleSet:
    stacking: bool = True
    progressive: bool = True
    seven_o: bool = False
    jump_in: bool = False
    no_u: bool = False


class RuleSetChoice(NamedTuple):
    name: str
    description: str = "No description provided."


class HostOnlyView(discord.ui.View):
    def __init__(self, host: discord.Member | discord.User, *, timeout: float = 360) -> None:
        super().__init__(timeout=timeout)
        self._view_owner: discord.Member | discord.User = host

    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        if interaction.user != self._view_owner:
            await interaction.response.send_message("You cannot interact with this view.", ephemeral=True)
            return False
        return True


class RuleSetPrompt(discord.ui.Select["RuleSetPromptingView"]):
    CHOICES: ClassVar[dict[str, RuleSetChoice]] = {
        "stacking": RuleSetChoice(
            "Stacking",
            "Allows the play of multiple cards that have the same value/type at once.",
        ),
        "progressive": RuleSetChoice(
            "Progressive",
            "Draw cards can be progressively stacked until one must draw.",
        ),
        "seven_o": RuleSetChoice(
            "Seven-O",
            "If you play a 7, you can swap hands. When a 0 is played, everyone passes their hands to their left.",
        ),
        "jump_in": RuleSetChoice(
            "Jump In",
            "Immediately play a card that is a duplicate of the current card, even if it isn't your turn.",
        ),
        "no_u": RuleSetChoice(
            "No U",
            "Playing a reverse card on a draw card will require the opponent to draw the cards instead.",
        ),
    }

    def __init__(self, game: UNO) -> None:
        self.game: UNO = game

        super().__init__(
            min_values=0,
            max_values=len(self.CHOICES),
            options=[
                discord.SelectOption(
                    label=v.name,
                    value=k,
                    description=v.description,
                    default=getattr(self.game.rule_set, k, False),
                )
                for k, v in self.CHOICES.items()
            ],
            placeholder="Select game rules...",
        )

    async def callback(self, interaction: discord.Interaction, /) -> None:
        values = interaction.data.get("values", []) if interaction.data is not None else []
        for value in self.CHOICES:
            setattr(self.game.rule_set, value, value in values)

        await interaction.response.defer()


class RuleSetPromptingView(HostOnlyView):
    def __init__(self, game: UNO) -> None:
        super().__init__(game.host, timeout=360)
        self.add_item(RuleSetPrompt(game))
        self.game: UNO = game

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.success, row=1)
    async def _continue(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self.game.queue_players()
        self.stop()


class PlayerQueueingView(discord.ui.View):
    OPENING_MESSAGE = 'Click the "Join" button to join this UNO game.\nStarting in 3 minutes, or if 10 players join.\nThe host can also start early.'

    def __init__(self, game: UNO) -> None:
        self.game: UNO = game
        self.players: set[discord.Member | discord.User] = game.players
        game.players.add(self.game.host)  # Just in case
        super().__init__(timeout=180)

    async def _update(self) -> None:
        self.immediate_start.disabled = len(self.players) < MIN_PLAYERS

        await self.game._send(
            self.OPENING_MESSAGE + "\n\n**Players:**\n" + "\n".join(str(player) for player in self.players),
            view=self,
        )

    @discord.ui.button(label="Join", style=discord.ButtonStyle.green)
    async def join(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user in self.players:
            await interaction.response.send_message("You are already in this game.", ephemeral=True)
            return

        self.players.add(interaction.user)
        await self._update()
        await interaction.response.send_message("You have joined this game.", ephemeral=True)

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
        await self._update()
        await interaction.response.send_message("You have left this game.", ephemeral=True)

    @discord.ui.button(label="Start!", style=discord.ButtonStyle.primary, disabled=True)
    async def immediate_start(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user != self.game.host:
            await interaction.response.send_message("Only the host can start this game.", ephemeral=True)
            return

        if len(self.players) < MIN_PLAYERS:
            await interaction.response.send_message(
                "There must be at least 2 players in order to start this game.",
                ephemeral=True,
            )
            return

        self.stop()


class WildCardSubview(discord.ui.View):
    def __init__(self, game: UNO, hand: Hand, cards: list[Card]) -> None:
        self.game: UNO = game
        self.hand: Hand = hand
        self.cards: list[Card] = cards
        super().__init__(timeout=360)

    def _update(self, color: Color) -> None:
        self.game._wild_card_color_store = color
        self.game.turn += self.game.direction
        self.game.current = self.cards[-1]

    async def handle(
        self,
        color: Color,
        button: discord.ui.Button,
        interaction: discord.Interaction,
    ) -> None:
        await interaction.response.defer()
        self._update(color)

        for card in self.cards:
            self.hand.remove(card)

        await self.game._update(f"{interaction.user.name} plays {' '.join(card.emoji for card in self.cards)}. Color is now {button.emoji}!")
        self.stop()

    @discord.ui.button(emoji="\N{LARGE RED CIRCLE}")
    async def red(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.handle(Color.red, button, interaction)

    @discord.ui.button(emoji="\N{LARGE BLUE CIRCLE}")
    async def blue(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.handle(Color.blue, button, interaction)

    @discord.ui.button(emoji="\N{LARGE ORANGE CIRCLE}")
    async def yellow(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.handle(Color.yellow, button, interaction)

    @discord.ui.button(emoji="\N{LARGE GREEN CIRCLE}")
    async def green(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.handle(Color.green, button, interaction)


class WildPlus4Subview(WildCardSubview):
    async def handle(
        self,
        color: Color,
        button: discord.ui.Button,
        interaction: discord.Interaction,
    ) -> None:
        self._update(color)

        for card in self.cards:
            self.hand.remove(card)
            self.game.draw_queue += 4

        await self.game._update(
            f"{interaction.user.name} plays {' '.join(card.emoji for card in self.cards)}. Draw {self.game.draw_queue}! Color is now {button.emoji}."
        )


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
        super().__init__(timeout=None)
        self.game: UNO = game
        self.hand: Hand = hand
        self._add_buttons()

    def _add_buttons(self) -> None:
        self.clear_items()

        for card in self.hand.cards[:25]:
            disabled = (  # TODO: Increase readability here?
                self.game.current_player != self.hand.player and not (self.game.rule_set.jump_in and self.game.current == card)
            ) or not self.game.can_play(card)

            self.add_item(CardButton(self.game, card, disabled=disabled))


class StackCardButton(discord.ui.Button["StackView"]):
    def __init__(self, card: Card) -> None:
        super().__init__(emoji=card.emoji)
        self.card: Card = card

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None

        self.view.cards.append(self.card)

        total = sum(self.card.stackable_with(card) for card in self.view.hand._cards if all(inner is not card for inner in self.view.cards))
        if total:
            term = "another card" if total == 1 else "more cards"
            view = StackView(self.view.game, self.view.hand, self.view.cards)

            await interaction.response.send_message(
                f'You can stack {term} on to your play. Click a card to stack, or "Play" to directly play without stacking further.',
                view=view,
                ephemeral=True,
            )
            await view.wait()

            self.view.cards = view.cards
            self.view.stop()
            return

        self.view.stop()


class StackDirectPlay(discord.ui.Button["StackView"]):
    def __init__(self) -> None:
        super().__init__(label="Play", style=discord.ButtonStyle.success)

    async def callback(self, interaction: discord.Interaction, /) -> None:
        assert self.view is not None
        self.view.stop()


class StackView(discord.ui.View):
    # See comment in DeckView

    def __init__(self, game: UNO, hand: Hand, cards: list[Card]) -> None:
        super().__init__(timeout=None)
        self.game: UNO = game
        self.hand: Hand = hand
        self.cards: list[Card] = cards
        self._add_buttons()

    def _get_stackable_cards(self) -> Iterable[Card]:
        target = self.cards[-1]

        yield from (card for card in self.hand._cards if all(inner is not card for inner in self.cards) and target.stackable_with(card))

    def _add_buttons(self) -> None:
        self.clear_items()

        for card in self._get_stackable_cards():
            self.add_item(StackCardButton(card))

        self.add_item(StackDirectPlay())


class ImmediatePlaySubview(discord.ui.View):
    def __init__(self, game: UNO, hand: Hand, card: Card) -> None:
        self.game: UNO = game
        self.hand: Hand = hand
        self.card: Card = card
        super().__init__(timeout=360)

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.game.play(interaction, self.hand, self.card)
        self.stop()

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.game._update(f"{interaction.user.name} drew a card.")
        self.stop()


class VoteKickConfirmationView(discord.ui.View):
    def __init__(self, game: UNO, target: discord.Member | discord.User) -> None:
        super().__init__(timeout=None)

        self.game = game
        self.target = target

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.game._vote_kicks[self.target].add(interaction.user)

        await interaction.response.send_message(
            f"{interaction.user.name} has voted to kick {self.target.name} out of this game. "
            f"({len(self.game._vote_kicks[self.target])}/{self.game.vote_kick_threshold})"
        )
        await self.game.handle_votekick(self.target)
        self.stop()

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_message("Vote-kick cancelled.", ephemeral=True)
        self.stop()


class VoteKickSelect(discord.ui.Select["VoteKickView"]):
    def __init__(self, game: UNO, user: discord.Member | discord.User) -> None:
        super().__init__(
            placeholder="Choose someone to vote-kick...",
            options=[discord.SelectOption(label=str(hand.player), value=str(hand.player.id)) for hand in game.hands if hand.player != user],
        )
        self.game: UNO = game

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        assert interaction.data is not None

        data = cast(dict[str, Any], interaction.data)
        value = int(cast(list[str], data["values"])[0])
        target_hand = discord.utils.get(self.game.hands, player__id=value)
        if target_hand is None:
            await interaction.response.send_message("This person is not in the game.", ephemeral=True)
            return
        target = target_hand.player

        if target in self.game._always_skip:
            await interaction.response.send_message("This person is not in the game.", ephemeral=True)
            return

        if target in self.game._vote_kicks[target]:
            await interaction.response.send_message("You have already vote-kicked this person.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Are you sure you would like like to vote-kick **{target}** out of this game?\nYou cannot revoke your vote.",
            view=VoteKickConfirmationView(self.game, target),
            ephemeral=True,
        )

        self.view.stop()


class VoteKickView(discord.ui.View):
    def __init__(self, game: UNO, user: discord.Member | discord.User) -> None:
        super().__init__(timeout=120)
        self.add_item(VoteKickSelect(game, user))


class GameView(discord.ui.View):
    def __init__(self, game: UNO) -> None:
        super().__init__(timeout=None)

        self._uno_lock: asyncio.Lock = asyncio.Lock()
        self.game: UNO = game

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user not in self.game.players or interaction.user in self.game._always_skip:
            await interaction.response.send_message("You cannot interact with this view.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="View cards")
    async def view_deck(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        hand = discord.utils.get(self.game.hands, player=interaction.user)
        assert hand is not None
        await interaction.response.send_message(
            content="Click on a card button to play it.",
            view=DeckView(self.game, hand),
            ephemeral=True,
        )

    @discord.ui.button(label="Draw", style=discord.ButtonStyle.green)
    async def draw(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.game.current_player != interaction.user:
            await interaction.response.send_message("It isn't your turn!", ephemeral=True)
            return

        hand = discord.utils.get(self.game.hands, player=interaction.user)

        assert hand is not None

        # All unsafe players are now safe as they haven't been caught
        self.game._uno_safe = {hand.player for hand in self.game.hands if len(hand) <= 1}

        if self.game.draw_queue > 0:
            cards = hand.draw(self.game.draw_queue)
            if isinstance(cards, Card):
                cards = [cards]

            self.game.draw_queue = 0
            await interaction.response.send_message(
                f"You drew: {' '.join(card.emoji for card in cards)}",
                ephemeral=True,
            )

            self.game.turn += self.game.direction
            await self.game._update(f"{interaction.user.name} drew {len(cards)} cards.")

        else:
            card = hand.draw()
            if self.game.current is not None and self.game.current.match(card):
                await interaction.response.send_message(
                    f"You drew a {card.emoji}. Would you like to play it?",
                    view=ImmediatePlaySubview(self.game, hand, card),
                    ephemeral=True,
                )
                return

            self.game.turn += self.game.direction
            await interaction.response.send_message(f"You drew a {card.emoji}.", ephemeral=True)
            await self.game._update(f"{interaction.user.name} drew a card.")

    @discord.ui.button(label="UNO!", style=discord.ButtonStyle.primary)
    async def uno(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        async with self._uno_lock:
            if interaction.user in self.game._uno_safe:
                await interaction.response.send_message(
                    "You are already safe from being called out!",
                    ephemeral=True,
                )
                return

            hand = discord.utils.get(self.game.hands, player=interaction.user)

            assert hand is not None

            if len(hand) != 1:
                await interaction.response.send_message(
                    'You must only have one card in order to say "UNO".',
                    ephemeral=True,
                )
                return

            self.game._uno_safe.add(interaction.user)
            await interaction.response.send_message(f"{interaction.user.name}: UNO!")

    @discord.ui.button(label="Call out", style=discord.ButtonStyle.primary)
    async def call_out(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        async with self._uno_lock:
            found = discord.utils.find(
                lambda hand: len(hand) == 1 and hand.player not in self.game._uno_safe and hand.player != interaction.user,
                self.game.hands,
            )

            if not found:
                await interaction.response.send_message("There is no one to call out.", ephemeral=True)
                return

            await interaction.response.send_message(f"{interaction.user.name} calls out UNO for {found.player.name}.")

            found.draw(2)

    @discord.ui.button(label="Vote-kick", style=discord.ButtonStyle.danger)
    async def vote_kick(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Choose the player you would like to vote-kick.",
            view=VoteKickView(self.game, interaction.user),
            ephemeral=True,
        )


class Deck:
    def __init__(self, game: UNO) -> None:
        self._internal_deck: list[Card] = []
        self.game: UNO = game
        self.reset()

    def __repr__(self) -> str:
        return f"<Deck cards={len(self)}>"

    def __len__(self) -> int:
        return len(self._internal_deck)

    def __iter__(self) -> Iterable[Card]:
        return iter(self._internal_deck)

    def shuffle(self) -> None:
        random.shuffle(self._internal_deck)

    def pop(self) -> Card:
        return self._internal_deck.pop(0)

    def reset(self) -> None:
        self._internal_deck = create_deck()


class Hand:
    def __init__(self, game: UNO, player: discord.Member | discord.User) -> None:
        self.game: UNO = game
        self.player = player
        self._cards: list[Card] = []

    def __hash__(self) -> int:
        return hash((self.player, self.game))

    def __repr__(self) -> str:
        return f"<Hand player={self.player!r} cards={len(self)}>"

    def __len__(self) -> int:
        return len(self._cards)

    def __eq__[E: Hand](self: E, other: E) -> bool:
        if isinstance(other, self.__class__):
            return other.player == self.player and other.game == self.game
        return False

    def _draw_one(self) -> Card:
        card = self.game.deck.pop()
        self._cards.append(card)
        return card

    @overload
    def draw(self, amount: Literal[1] = 1, /) -> Card: ...

    @overload
    def draw(self, amount: int = 1, /) -> list[Card]: ...

    def draw(self, amount: int = 1, /) -> list[Card] | Card:
        if amount == 1:
            return self._draw_one()

        return [self._draw_one() for _ in range(amount)]

    def remove(self, card: Card, /) -> None:
        self._cards.remove(card)

    @staticmethod
    def _card_sort_key(card: Card, /) -> tuple[int, int, int]:
        return card.color.value, card.type.value, card.value or 0

    @property
    def cards(self) -> list[Card]:
        return sorted(self._cards, key=self._card_sort_key)


class UNO:
    def __init__(
        self,
        ctx: commands.Context[Bot],
        *,
        rule_set: RuleSet | None = None,
        players: Iterable[discord.Member | discord.User] | None = None,
    ) -> None:
        self.ctx = ctx
        self.host = ctx.author

        self.rule_set: RuleSet = rule_set or RuleSet()
        self.players: set[discord.Member | discord.User] = set(players) if players else set()

        self.deck: Deck = Deck(self)
        self.hands: list[Hand] = []  # This will also determine order

        self.draw_queue: int = 0
        self.direction: int = 1

        self._turn: int = 0
        self._previous_content: str | None = None
        self._internal_view: GameView | None = None
        self._message: discord.Message | None = None
        self._wild_card_color_store: Color | None = None

        self._discard_pile: list[Card] = []
        self._uno_safe: set[discord.Member | discord.User] = set()
        self._always_skip: set[discord.Member | discord.User] = set()  # Will show as strikethrough
        self._vote_kicks: dict[discord.Member | discord.User, set[discord.Member | discord.User]] = defaultdict(set)

    def __repr__(self) -> str:
        return f"<UNO players={len(self.players)} turn={self.turn} rule_set={self.rule_set!r}>"

    @property
    def turn(self) -> int:
        return self._turn

    @turn.setter
    def turn(self, new: int) -> None:
        diff = new - self.turn

        if diff == 0:
            return

        method = int.__add__ if diff > 0 else int.__sub__

        for _ in range(abs(diff)):
            self._turn = method(self._turn, 1)

            while self.current_player in self._always_skip:  # Imagine if Python had do-while loops
                self._turn = method(self._turn, 1)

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
    def current_player(self) -> discord.Member | discord.User:
        return self.current_hand.player

    @property
    def winner(self) -> discord.Member | discord.User | None:
        hand = discord.utils.find(lambda hand: len(hand) <= 0, self.hands)
        if hand is not None:
            return hand.player
        return None

    @property
    def vote_kick_threshold(self) -> int:
        # We want more than half
        return math.ceil(len(self.hands) / 2)

    def get_hand(self, user: discord.Member, /) -> Hand | None:
        return discord.utils.get(self.hands, player=user)

    async def _send(self, content: str | None = None, **kwargs) -> discord.Message:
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

    async def _resend(self, content: str | None = None, **kwargs) -> discord.Message:
        if self._message is not None:
            await self._message.delete(delay=0)
        return await self._send(content, **kwargs)

    async def choose_rule_set(self) -> None:
        self.rule_set = RuleSet()
        content = f"{self.host.mention}, choose the game rules you would like to use."
        view = RuleSetPromptingView(self)

        await self._send(content=content, view=view)
        await view.wait()

    async def queue_players(self) -> None:
        view = PlayerQueueingView(self)
        await self._send(content=PlayerQueueingView.OPENING_MESSAGE, view=view)
        await view._update()
        await view.wait()

        self.players = view.players

    def _deal_cards(self) -> None:
        for hand in self.hands:
            hand.draw(7)

    async def _run_initial_prompts(self) -> None:
        await self.choose_rule_set()
        self.hands = [Hand(self, player) for player in self.players]
        random.shuffle(self.hands)

    def _setup(self) -> None:
        self.deck.shuffle()
        self.current = self.deck.pop()
        self._deal_cards()
        self._internal_view = GameView(self)

    async def start(self) -> None:
        await self._run_initial_prompts()
        self._setup()
        await self._send(embed=self.build_embed(), view=self._internal_view)

    def wait(self) -> Awaitable[bool]:
        assert self._internal_view is not None

        return self._internal_view.wait()

    async def _update(self, content: str | None = None, **kwargs) -> None:
        if len(self.deck) <= 1:
            self.deck._internal_deck += self._discard_pile[:-1]
            self._discard_pile = [self._discard_pile[-1]]

        winner = self.winner
        if winner is not None and self._internal_view is not None:
            content = f"\N{PARTY POPPER} {winner.name}: **UNO out!** {winner.mention} has won this game!"

            self._internal_view.stop()
            self._internal_view = None

        await self._resend(
            content,
            embed=self.build_embed(),
            view=self._internal_view,
            **kwargs,
        )

    def can_play(self, card: Card, /) -> bool:
        if self.current is None:
            msg = "Cannot check if a card can be played when there is no current card."
            raise RuntimeError(msg)

        if not self.current.match(card) and self.current.color is not Color.wild:
            return False

        if self.current.color is Color.wild and self._wild_card_color_store is not None:
            return card.color is self._wild_card_color_store or card.color is Color.wild

        return True

    def _embed_format(self, hand: Hand) -> str:
        fmt = "{}"

        if self.current_player == hand.player:
            fmt = "**{}**"
        if hand.player in self._always_skip:
            fmt = "~~{}~~"

        base = fmt.format(discord.utils.escape_markdown(hand.player.name))

        s = "s" if len(hand) != 1 else ""
        return f"{base} ({len(hand):,} card{s})"

    def build_embed(self) -> discord.Embed:
        if self.current is None:
            msg = "Cannot check if a card can be played when there is no current card."
            raise RuntimeError(msg)

        if self.current.color is not Color.wild or self._wild_card_color_store is None:
            color = COLORS[self.current.color]
        else:
            color = COLORS[self._wild_card_color_store]

        embed = discord.Embed(
            color=discord.Color.from_rgb(*color),
            timestamp=discord.utils.utcnow(),
        )

        embed.set_thumbnail(url=self.current.image_url)
        embed.description = "\n".join(map(self._embed_format, self.hands))

        embed.set_author(
            name=f"{self.current_player.name}'s turn!",
            icon_url=self.current_player.display_avatar.url,
        )

        if self.draw_queue > 0:
            content = f"Stack on or draw {self.draw_queue}" if self.rule_set.progressive else f"Draw {self.draw_queue}!"
            embed.set_footer(text=content)

        return embed

    async def _handle_stacks(self, interaction: discord.Interaction, hand: Hand, originator: Card) -> list[Card]:
        total = sum(originator.stackable_with(card) for card in hand._cards if card is not originator)
        if total:
            term = "a card" if total == 1 else "cards"
            view = StackView(self, hand, [originator])

            await interaction.response.send_message(
                f'You can stack {term} on to your play. Click a card to stack, or "Play" to directly play without stacking.',
                view=view,
                ephemeral=True,
            )

            await view.wait()
            return view.cards

        return [originator]

    async def play(self, interaction: discord.Interaction, hand: Hand, card: Card):
        if not await self._validate_play(interaction, hand, card):
            return

        # All unsafe players are now safe as they haven't been caught
        self._uno_safe = {hand.player for hand in self.hands if len(hand) <= 1}

        if self.rule_set.stacking:
            cards = await self._handle_stacks(interaction, hand, card)
        else:
            cards = [card]

        await self._dispatch_card(interaction, hand, card, cards)

        with contextlib.suppress(discord.InteractionResponded):
            await interaction.response.defer()
        return

    async def _validate_play(self, interaction: discord.Interaction, hand: Hand, card: Card) -> bool:
        valid = True
        if self.current_player != hand.player:
            if self.rule_set.jump_in and self.current == card:
                await self.handle_jump_in(hand, card)
            else:
                await interaction.response.send_message("It is not your turn.", ephemeral=True)
                valid = False
        if valid and not self.can_play(card):
            await interaction.response.send_message("You cannot play this card.", ephemeral=True)
            valid = False
        if valid and card not in hand._cards:
            await interaction.response.send_message("You have already discarded this card.", ephemeral=True)
            valid = False
        if valid and self.draw_queue > 0 and not self.rule_set.progressive:
            await interaction.response.send_message(
                "You cannot play anything, you must draw instead.",
                ephemeral=True,
            )
            valid = False
        if (
            valid
            and self.draw_queue > 0
            and self.rule_set.progressive
            and self.current is not None
            and not ((card.type is self.current.type is CardType.plus_2) or card.type is CardType.plus_4)
        ):
            await interaction.response.send_message(
                "You must stack onto the draw, or draw yourself.",
                ephemeral=True,
            )
            valid = False
        return valid

    async def _dispatch_card(
        self,
        interaction: discord.Interaction,
        hand: Hand,
        card: Card,
        cards: list[Card],
    ) -> None:
        handlers = {
            CardType.number: self.handle_play,
            CardType.reverse: self.handle_reverse_card,
            CardType.skip: self.handle_skip_card,
            CardType.plus_2: self.handle_draw_2,
        }
        handler = handlers.get(card.type)
        if handler is not None:
            await handler(cards)
            return
        if card.color is not Color.wild:
            return
        cls = WildCardSubview if card.type is CardType.wild else WildPlus4Subview
        kwargs = {
            "content": "What will the new color be?",
            "view": cls(self, hand, cards),
            "ephemeral": True,
        }
        try:
            await interaction.response.send_message(**kwargs)
        except discord.InteractionResponded, discord.NotFound:
            await interaction.followup.send(**kwargs)

    # list to take care of stacks
    async def handle_play(self, cards: list[Card]) -> None:
        for card in cards:
            self.current_hand.remove(card)

        if len(cards) == 1:
            content = f"{self.current_player.name} plays a {cards[0].emoji}."
        else:
            content = f"{self.current_player.name} plays: {' '.join(card.emoji for card in cards)}"

        self.current = cards[-1]
        self.turn += self.direction
        await self._update(content)

    async def handle_jump_in(self, hand: Hand, card: Card) -> None:
        hand.remove(card)
        content = f"{hand.player.name} jumps in with a {card.emoji}."

        self.current = card
        self.turn = self.hands.index(hand)
        await self._update(content)

    async def handle_reverse_card(self, cards: list[Card]) -> None:
        for card in cards:
            self.current_hand.remove(card)

        extra = ""
        if len(cards) % 2 == 1:
            self.direction *= -1
            extra = " Direction is now reversed."

        if len(cards) == 1:
            content = f"{self.current_player.name} plays a {cards[0].emoji}."
        else:
            content = f"{self.current_player.name} plays: {' '.join(card.emoji for card in cards)}"

        self.current = cards[-1]
        self.turn += self.direction
        await self._update(content + extra)

    async def handle_skip_card(self, cards: list[Card]) -> None:
        extra = 0

        for card in cards:
            self.current_hand.remove(card)
            extra += self.direction

        if len(cards) == 1:
            content = f"{self.current_player.name} plays a {cards[0].emoji}."
        else:
            content = f"{self.current_player.name} plays: {' '.join(card.emoji for card in cards)}"

        self.current = cards[-1]
        self.turn += self.direction + extra
        await self._update(content)

    async def handle_draw_2(self, cards: list[Card]) -> None:
        for card in cards:
            self.current_hand.remove(card)
            self.draw_queue += 2

        extra = f"Draw {self.draw_queue}!"

        if len(cards) == 1:
            content = f"{self.current_player.name} plays a {cards[0].emoji}. "
        else:
            content = f"{self.current_player.name} plays: {' '.join(card.emoji for card in cards)}. "

        self.current = cards[-1]
        self.turn += self.direction
        await self._update(content + extra)

    async def handle_leave(self, hand: Hand) -> None:
        self._always_skip.add(hand.player)

        if self.current_player == hand.player:
            self.turn += self.direction

        # Put this user's cards back in the deck,
        # but don't remove them (as they will win)
        self.deck._internal_deck += hand._cards
        await self._update(self._previous_content)

    async def handle_votekick(self, user: discord.Member | discord.User) -> None:
        if len(self._vote_kicks[user]) >= self.vote_kick_threshold:
            hand = discord.utils.get(self.hands, player=user)
            assert hand is not None

            await self.ctx.reply(f"{user.name} has been vote-kicked from the game.")
            await self.handle_leave(hand)
