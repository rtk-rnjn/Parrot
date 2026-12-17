from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Annotated

import discord
from discord.ext import commands

from core.utils.views import NoticeLayout

from .games import (
    UNO,
    Akinator,
    BattleShip,
    Blackjack,
    Bluff,
    Boggle,
    Chess,
    ChimpTest,
    ConnectFour,
    CountryGuesser,
    Hangman,
    Hearts,
    LightsOut,
    MemoryGame,
    NumberMemory,
    NumberSlider,
    Poker,
    ReactionTest,
    RockPaperScissors,
    SokobanGameView,
    TeenPatti,
    Tictactoe,
    Twenty48,
    TypingTest,
    VerbalMemory,
    Wordle,
)
from .games.card_core import CardGame, Lobby
from .games.foggle import Foggle
from .games.mafia import Mafia
from .games.wordle import MAX_GUESSES, SOLVER_USAGE, Feedback, FeedbackConverter, build_solver_view, load_words, solve

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)


class JoinGameView(discord.ui.View):
    message: discord.Message

    def __init__(self, ctx: commands.Context[Bot], *, allow_bot: bool = False) -> None:
        super().__init__(timeout=60.0)
        self.ctx = ctx
        self.player: discord.Member | discord.User | None = None

        if not allow_bot:
            self.remove_item(self.play_bot_button)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

        if hasattr(self, "message"):
            await self.message.edit(content="No one joined the game in time.", view=self)

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    @discord.ui.button(label="Join", style=discord.ButtonStyle.green)
    async def join_button(self, interaction: discord.Interaction[Bot], button: discord.ui.Button) -> None:
        if interaction.user == self.ctx.author:
            await interaction.response.send_message("You cannot join your own game!", ephemeral=True)
            return

        self.player = interaction.user
        self._disable_all()
        button.label = "Joined"
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Play vs Bot", style=discord.ButtonStyle.blurple)
    async def play_bot_button(self, interaction: discord.Interaction[Bot], button: discord.ui.Button) -> None:
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("Only the game host can start against the bot.", ephemeral=True)
            return

        assert self.ctx.guild is not None
        self.player = self.ctx.guild.me
        self._disable_all()
        button.label = "Playing vs Bot"
        await interaction.response.edit_message(view=self)
        self.stop()


class WordleSolverFlag(commands.FlagConverter, delimiter=" ", prefix="--", case_insensitive=True):
    gray: str | None = commands.flag(
        description="Gray letters (not in the word)",
    )
    yellow: str | None = commands.flag(description="Yellow letters (in the word but in the wrong position)")
    green: str | None = commands.flag(description="Green letters (in the word and in the correct position)")


class Games(commands.Cog):
    """Minigames to play alone or with friends: board games, and all."""

    help_emoji = "\N{VIDEO GAME}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot

        self.uno_games: dict[int, UNO] = {}
        self.card_tables: dict[int, type[CardGame]] = {}
        self.wordle_games: dict[int, Wordle] = {}
        self.hangman_games: dict[int, Hangman] = {}
        self.country_guesser_games: dict[int, CountryGuesser] = {}
        self.chess_games: dict[int, Chess] = {}

        _log.debug("Cog loaded: %s", self.__class__.__name__)

    async def wait_for_player(
        self,
        ctx: commands.Context[Bot],
        *,
        allow_bot: bool = False,
    ) -> discord.Member | discord.User:
        """Wait for a player to join the game."""
        view = JoinGameView(ctx, allow_bot=allow_bot)
        prompt = "Waiting for a player to join... Click **Join** to play."
        if allow_bot:
            prompt += " The host can also click **Play vs Bot**."

        message = await ctx.reply(prompt, view=view)
        view.message = message

        timed_out = await view.wait()
        if view.player is None or timed_out:
            msg = "No player joined the game."
            raise TimeoutError(msg)

        return view.player

    async def card_table(self, ctx: commands.Context[Bot], game_cls: type[CardGame]) -> None:
        """Open a lobby for ``game_cls``; empty seats become bots when the host starts. One table per channel."""
        running = self.card_tables.get(ctx.channel.id)
        if running is not None:
            await ctx.reply(view=NoticeLayout.warning(f"A game of **{running.title}** is already running in this channel."))
            return

        self.card_tables[ctx.channel.id] = game_cls
        try:
            table = await Lobby(ctx, game_cls).run()
            if table is not None:
                seats, message = table
                await game_cls(ctx, seats, message).run()
        finally:
            self.card_tables.pop(ctx.channel.id, None)

    @commands.command(name="akinator", aliases=["aki"])
    async def akinator(self, ctx: commands.Context[Bot]) -> None:
        """Think of a person, character, or object and answer Akinator's questions until it guesses."""
        await Akinator().start(ctx)

    @commands.command(name="battleship")
    async def battleship(self, ctx: commands.Context[Bot]) -> None:
        """Play two-player Battleship: place your fleet and fire at coordinates to sink the opponent's ships."""
        opponent = await self.wait_for_player(ctx)
        await BattleShip(ctx.author, opponent).start(ctx)

    @commands.command(name="boggle")
    async def boggle(self, ctx: commands.Context[Bot]) -> None:
        """Find as many connected words as possible in the letter grid before the timer ends."""
        await Boggle().start(ctx)

    @commands.command(name="chimp_test", aliases=["ct", "chimp", "chimptest", "chimp-test"])
    async def chimp_test(self, ctx: commands.Context[Bot]) -> None:
        """Memorize the numbered tiles, then select them in ascending order after they are hidden."""
        await ChimpTest().start(ctx)

    @commands.command(name="chess")
    async def chess(
        self,
        ctx: commands.Context[Bot],
        depth: Annotated[int | None, commands.Range[int, 1, 18]] = commands.parameter(
            description="Play against Stockfish at this depth (1-18). Omit to play another user.",
            default=None,
        ),
    ) -> None:
        """Play Chess against another user or Stockfish."""
        if TYPE_CHECKING:
            assert ctx.guild is not None

        if ctx.channel.id in self.chess_games:
            await ctx.reply("A Chess game is already running in this channel.")
            return

        if depth is not None:
            assert ctx.bot.user is not None
            game = Chess(
                white=ctx.author,
                black=ctx.guild.me,
                ai_player=ctx.guild.me,
                ai_depth=depth,
            )
        else:
            opponent = await self.wait_for_player(ctx, allow_bot=True)
            is_bot = opponent == ctx.bot.user
            game = Chess(
                white=ctx.author,
                black=opponent,
                ai_player=opponent if is_bot else None,
            )

        self.chess_games[ctx.channel.id] = game
        try:
            await game.start(ctx)
        finally:
            self.chess_games.pop(ctx.channel.id, None)

    @commands.command(name="connect_four", aliases=["connect4", "connect-four", "c4"])
    async def connect_four(self, ctx: commands.Context[Bot]) -> None:
        """Play Connect Four: drop pieces and connect four horizontally, vertically, or diagonally."""
        opponent = await self.wait_for_player(ctx)
        await ConnectFour(red=ctx.author, blue=opponent).start(ctx)

    @commands.command(
        name="country_guesser",
        aliases=["countryguesser", "country-guesser", "flag_guesser", "flagguesser", "flag-guesser"],
    )
    async def country_guesser(self, ctx: commands.Context[Bot]) -> None:
        """Identify the country from the clues and submit your answer before the round ends."""
        if ctx.channel.id in self.country_guesser_games:
            await ctx.reply("A Country Guesser game is already running in this channel.")
            return

        is_flags = ctx.invoked_with.lower().startswith("flag") if ctx.invoked_with else False

        game = CountryGuesser(is_flags=is_flags)
        self.country_guesser_games[ctx.channel.id] = game
        try:
            await game.start(ctx)
        finally:
            self.country_guesser_games.pop(ctx.channel.id, None)

    @commands.command(name="hangman", aliases=["hm"])
    async def hangman(self, ctx: commands.Context[Bot]) -> None:
        """Guess letters to reveal the hidden word before you run out of attempts."""
        if ctx.channel.id in self.hangman_games:
            await ctx.reply("A Hangman game is already running in this channel.")
            return

        game = Hangman()
        self.hangman_games[ctx.channel.id] = game
        try:
            await game.start(ctx)
        finally:
            self.hangman_games.pop(ctx.channel.id, None)

    @commands.command(name="lights_out", aliases=["lo", "lightout", "lightsout"])
    async def lights_out(self, ctx: commands.Context[Bot]) -> None:
        """Turn off every light; pressing a tile changes it and its neighbours."""
        await LightsOut().start(ctx)

    @commands.command(name="memory_game", aliases=["mg", "memorygame", "memory-game"])
    async def memory_game(self, ctx: commands.Context[Bot]) -> None:
        """Reveal two tiles at a time and find all matching pairs."""
        await MemoryGame().start(ctx)

    @commands.command(name="number_memory", aliases=["nm", "numbermemory", "number-memory"])
    async def number_memory(self, ctx: commands.Context[Bot]) -> None:
        """Memorize the displayed number and enter it after it disappears; the challenge grows each round."""
        await NumberMemory().start(ctx)

    @commands.command(name="number_slider", aliases=["numberslider", "number-slider"])
    async def number_slider(self, ctx: commands.Context[Bot]) -> None:
        """Arrange the numbered tiles into order by sliding them through the empty space."""
        await NumberSlider().start(ctx)

    @commands.command(
        name="rock_paper_scissors",
        aliases=["rps", "rockpaperscissors", "rock-paper-scissors"],
    )
    async def rock_paper_scissors(self, ctx: commands.Context[Bot]) -> None:
        """Choose rock, paper, or scissors against the bot: rock beats scissors, scissors beats paper, and paper beats rock."""
        await RockPaperScissors().start(ctx)

    @commands.command(name="tictactoe", aliases=["ttt", "tic-tac-toe", "tic_tac_toe"])
    async def tictactoe(self, ctx: commands.Context[Bot]) -> None:
        """Play two-player Tic-Tac-Toe and get three marks in a row to win."""
        opponent = await self.wait_for_player(ctx)
        await Tictactoe(cross=ctx.author, circle=opponent).start(ctx)

    @commands.command(name="twenty_48", aliases=["2048", "twenty48", "twenty-48"])
    async def twenty_48(self, ctx: commands.Context[Bot]) -> None:
        """Slide equal numbered tiles together to merge them and build toward 2048."""
        await Twenty48().start(ctx)

    @commands.command(name="verbal_memory", aliases=["vm", "verbalmemory", "verbal-memory"])
    async def verbal_memory(self, ctx: commands.Context[Bot]) -> None:
        """Decide whether each displayed word is new or has appeared before; mistakes cost a life."""
        await VerbalMemory().start(ctx)

    @commands.command(aliases=["wdl"])
    async def wordle(self, ctx: commands.Context[Bot]) -> None:
        """Play Wordle. Type your guesses in the channel or use the buttons."""
        if ctx.channel.id in self.wordle_games:
            await ctx.reply("A Wordle game is already running in this channel.")
            return

        game = Wordle()
        self.wordle_games[ctx.channel.id] = game
        try:
            await game.start(ctx)
        finally:
            self.wordle_games.pop(ctx.channel.id, None)

    @commands.command(
        name="wordle-solver",
        aliases=["wordlesolver", "wdlsolver"],
        hidden=True,
        extras={"examples": ["wordle-solver crane:xygxx slate:xxgyg"]},
    )
    async def wordle_solver(
        self,
        ctx: commands.Context[Bot],
        *guesses: Annotated[Feedback, FeedbackConverter],
    ) -> None:
        """Narrow down the answer from your previous guesses and their colors."""
        if not guesses:
            await ctx.reply(SOLVER_USAGE)
            return

        if len(guesses) > MAX_GUESSES:
            await ctx.reply(f"Wordle only has {MAX_GUESSES} guesses.")
            return

        matches, best = await asyncio.to_thread(solve, load_words(), guesses)
        await ctx.reply(view=build_solver_view(guesses, matches, best))

    @commands.command(name="typing_test", aliases=["typingtest", "typing-test"])
    async def typing_test(self, ctx: commands.Context[Bot]) -> None:
        """Type the displayed passage quickly and accurately to receive a speed and accuracy result."""
        await TypingTest().start(ctx)

    @commands.command(name="reaction_test", aliases=["reactiontest", "reaction-test"])
    async def reaction_test(self, ctx: commands.Context[Bot]) -> None:
        """Test your reaction time by clicking the button as quickly as possible after it appears."""
        await ReactionTest().start(ctx)

    @commands.command(name="blackjack", aliases=["bj", "black-jack", "black_jack"])
    async def blackjack(self, ctx: commands.Context[Bot]) -> None:
        """Play Blackjack against the dealer.

        Goal: get as close to 21 as possible without going over. Number cards
        are worth their number, face cards are worth 10, and an Ace is worth
        1 or 11. Use Hit, Stand, Double, Split, Insurance, or Surrender.
        The dealer stands on 17. A natural Blackjack pays 3:2 in the game
        result display.
        """
        await Blackjack().start(ctx)

    @commands.command("uno", aliases=["unogame"])
    @commands.max_concurrency(1, commands.BucketType.channel)
    async def play_uno(self, ctx: commands.Context) -> None:
        """Play multiplayer UNO by matching colour or value and using action and wild cards; empty your hand first."""
        if ctx.channel.id in self.uno_games:
            raise commands.MaxConcurrencyReached(1, commands.BucketType.channel)

        game = UNO(ctx)
        self.uno_games[ctx.channel.id] = game

        await game.start()
        await game.wait()

        with contextlib.suppress(KeyError):
            del self.uno_games[ctx.channel.id]

    @commands.command(name="teen_patti", aliases=["teenpatti", "tp", "3patti", "teen-patti"])
    async def teen_patti(self, ctx: commands.Context[Bot]) -> None:
        """Play Teen Patti: three cards each, bet blind or seen, and show down for the pot.

        Press **Join Game** to sit at the table; empty seats are filled with bots when the host starts.
        Trail beats pure sequence, sequence, colour, pair and high card.
        """
        await self.card_table(ctx, TeenPatti)

    @commands.command(
        name="poker",
        aliases=["holdem", "texas", "texas-holdem", "texas_holdem"],
    )
    async def poker(self, ctx: commands.Context[Bot]) -> None:
        """Play Texas Hold'em: two private cards, five on the board, and four rounds of betting.

        Press **Join Game** to sit at the table; empty seats are filled with bots when the host starts.
        Check, call, raise or fold, with side pots when someone goes all-in.
        """
        await self.card_table(ctx, Poker)

    @commands.command(name="hearts")
    async def hearts(self, ctx: commands.Context[Bot]) -> None:
        """Play Hearts: pass three cards, follow suit, and avoid hearts and the Queen of Spades.

        Four players; press **Join Game** to sit at the table and bots fill the rest when the host starts.
        Take all the points to shoot the moon. Lowest score wins once someone reaches 50.
        """
        await self.card_table(ctx, Hearts)

    @commands.command(name="bluff", aliases=["idoubtit", "i-doubt-it"])
    async def bluff(self, ctx: commands.Context[Bot]) -> None:
        """Play Bluff: put cards face down, claim a rank, and call out anyone you think is lying.

        Press **Join Game** to sit at the table; empty seats are filled with bots when the host starts.
        A wrong call means you pick up the pile. First to empty their hand wins.
        """
        await self.card_table(ctx, Bluff)

    @commands.command(name="sokoban", aliases=["sk", "soko", "sokobangame", "sokoban-game"])
    async def sokoban(
        self,
        ctx: commands.Context[Bot],
        level: int | None = commands.parameter(default=1, description="The level to play"),
    ) -> None:
        """Push boxes onto the target locations in the warehouse maze; you can only push, not pull."""
        await SokobanGameView().start(ctx, level=level)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return

        wordle_game = self.wordle_games.get(message.channel.id)
        if wordle_game is not None:
            await wordle_game.handle_message(message)

        hangman_game = self.hangman_games.get(message.channel.id)
        if hangman_game is not None:
            await hangman_game.handle_message(message)

        country_guesser_game = self.country_guesser_games.get(message.channel.id)
        if country_guesser_game is not None:
            await country_guesser_game.handle_message(message)

        chess_game = self.chess_games.get(message.channel.id)
        if chess_game is not None:
            await chess_game.handle_message(message)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Games(bot))
    await bot.add_cog(Foggle(bot))
    await bot.add_cog(Mafia(bot))
