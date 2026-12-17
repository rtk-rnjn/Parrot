from __future__ import annotations

import asyncio
import contextlib
import enum
from typing import TYPE_CHECKING, ClassVar, Final, Literal, TypedDict

import aiohttp
import chess
import discord
from discord.ext import commands

from .utils import DiscordColor, Player

if TYPE_CHECKING:
    from core import Bot

    ChessApiResponse = TypedDict(
        "ChessApiResponse",
        {
            "text": str,
            "eval": float,
            "move": str,
            "fen": str,
            "depth": int,
            "winChance": float,
            "continuationArr": list[str],
            "mate": int | None,
            "centipawns": str,
            "san": str,
            "lan": str,
            "turn": str,
            "color": str,
            "piece": str,
            "flags": str,
            "isCapture": bool,
            "isCastling": bool,
            "isPromotion": bool,
            "from": str,
            "to": str,
            "fromNumeric": str,
            "toNumeric": str,
            "taskId": str,
            "time": int,
            "type": str,
        },
    )

CHESS_API_URL: Final[str] = "https://chess-api.com/v1"
CHESS_API_TIMEOUT: Final[aiohttp.ClientTimeout] = aiohttp.ClientTimeout(total=20)
DEFAULT_AI_DEPTH: Final[int] = 12
MIN_AI_DEPTH: Final[int] = 1
MAX_AI_DEPTH: Final[int] = 18

DEFAULT_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(83, 141, 78)
CHECK_ACCENT: Final[discord.Colour] = discord.Colour.from_rgb(186, 68, 68)

TERMINATIONS: Final[dict[chess.Termination, str]] = {
    chess.Termination.CHECKMATE: "Checkmate",
    chess.Termination.STALEMATE: "Stalemate",
    chess.Termination.INSUFFICIENT_MATERIAL: "Insufficient material",
    chess.Termination.SEVENTYFIVE_MOVES: "75-move rule",
    chess.Termination.FIVEFOLD_REPETITION: "Fivefold repetition",
    chess.Termination.FIFTY_MOVES: "50-move rule",
    chess.Termination.THREEFOLD_REPETITION: "Threefold repetition",
    chess.Termination.VARIANT_WIN: "Variant win",
    chess.Termination.VARIANT_LOSS: "Variant loss",
    chess.Termination.VARIANT_DRAW: "Variant draw",
}

PIECE_ORDER: Final[tuple[chess.PieceType, ...]] = (
    chess.QUEEN,
    chess.ROOK,
    chess.BISHOP,
    chess.KNIGHT,
    chess.PAWN,
)
START_COUNTS: Final[dict[chess.PieceType, int]] = {
    chess.QUEEN: 1,
    chess.ROOK: 2,
    chess.BISHOP: 2,
    chess.KNIGHT: 2,
    chess.PAWN: 8,
}
PIECE_VALUES: Final[dict[chess.PieceType, int]] = {
    chess.QUEEN: 9,
    chess.ROOK: 5,
    chess.BISHOP: 3,
    chess.KNIGHT: 3,
    chess.PAWN: 1,
}
PIECE_ICONS: Final[dict[tuple[bool, chess.PieceType], str]] = {
    (chess.WHITE, chess.QUEEN): "\N{WHITE CHESS QUEEN}",
    (chess.WHITE, chess.ROOK): "\N{WHITE CHESS ROOK}",
    (chess.WHITE, chess.BISHOP): "\N{WHITE CHESS BISHOP}",
    (chess.WHITE, chess.KNIGHT): "\N{WHITE CHESS KNIGHT}",
    (chess.WHITE, chess.PAWN): "\N{WHITE CHESS PAWN}",
    (chess.BLACK, chess.QUEEN): "\N{BLACK CHESS QUEEN}",
    (chess.BLACK, chess.ROOK): "\N{BLACK CHESS ROOK}",
    (chess.BLACK, chess.BISHOP): "\N{BLACK CHESS BISHOP}",
    (chess.BLACK, chess.KNIGHT): "\N{BLACK CHESS KNIGHT}",
    (chess.BLACK, chess.PAWN): "\N{BLACK CHESS PAWN}",
}

GUIDE: Final[str] = (
    "## \N{WHITE CHESS KNIGHT} How to play\n"
    "Submit legal moves in **SAN** (`e4`, `Nf3`, `O-O`, `exd5`, `e8=Q`) or **UCI** (`e2e4`, `e7e8q`).\n\n"
    "### Making a move\n"
    "\N{KEYBOARD}\N{VARIATION SELECTOR-16} **Type** your move in this channel, or press **Move**.\n"
    "You can also type `draw` to offer/accept a draw (2-player), or `resign` to forfeit.\n"
    "-# Regular chat messages that aren't legal moves are ignored."
)


class Outcome(enum.Enum):
    CHECKMATE = "Checkmate"
    DRAW = "Draw"
    DRAW_AGREED = "Draw by agreement"
    RESIGNED = "Resignation"
    TIMEOUT = "Timed out"
    API_ERROR = "Engine error"


class Chess:
    """Chess game state, move parsing, formatting, and optional Stockfish API client."""

    BASE_URL: ClassVar[str] = "http://www.fen-to-image.com/image/64/double/coords/"

    def __init__(
        self,
        *,
        white: Player,
        black: Player,
        ai_player: Player | None = None,
        ai_depth: int = DEFAULT_AI_DEPTH,
    ) -> None:
        self.white = white
        self.black = black
        self.turn: Player = self.white

        self.ai_player = ai_player
        self.ai_depth = max(MIN_AI_DEPTH, min(ai_depth, MAX_AI_DEPTH))

        self.board: chess.Board = chess.Board()
        self.san_history: list[str] = []
        self.last_move: str | None = None
        self.last_eval: str | None = None

        self.winner: Player | None = None
        self.resigned_by: Player | None = None
        self.draw_offered_by: Player | None = None
        self.termination_reason: str | None = None

    @property
    def board_url(self) -> str:
        return f"{self.BASE_URL}{self.board.board_fen()}"

    @property
    def is_vs_bot(self) -> bool:
        return self.ai_player is not None

    @property
    def is_bot_turn(self) -> bool:
        return self.ai_player is not None and self.turn == self.ai_player

    def get_color(self) -> Literal["white", "black"]:
        return "white" if self.turn == self.white else "black"

    def opponent_of(self, player: Player) -> Player:
        return self.black if player == self.white else self.white

    def parse_move(self, raw: str) -> chess.Move | None:
        """Parse a legal move in SAN (e.g. ``Nf3``, ``O-O``) or UCI (e.g. ``e2e4``, ``e7e8q``)."""
        text = raw.strip()
        if not text:
            return None

        try:
            return self.board.parse_san(text)
        except ValueError:
            pass

        uci = text.lower()
        try:
            return self.board.parse_uci(uci)
        except ValueError:
            pass

        if len(uci) == 4:  # noqa: PLR2004
            try:
                return self.board.parse_uci(f"{uci}q")
            except ValueError:
                pass

        return None

    def place_move(self, move: chess.Move) -> chess.Board:
        move_no = self.board.fullmove_number
        prefix = f"{move_no}." if self.board.turn == chess.WHITE else f"{move_no}..."
        san = self.board.san(move)
        color = self.get_color()

        self.board.push(move)
        self.san_history.append(san)
        self.last_move = f"{color}: {prefix} {san} ({move.uci()})"
        self.draw_offered_by = None
        self.turn = self.opponent_of(self.turn)
        return self.board

    async def fetch_bot_move(
        self,
        session: aiohttp.ClientSession,
        *,
        fen: str | None = None,
    ) -> tuple[chess.Move, str | None]:
        """Request Stockfish's best move from chess-api.com for ``fen``."""
        target_fen = fen or self.board.fen()
        payload = {
            "fen": target_fen,
            "depth": self.ai_depth,
            "variants": 1,
        }
        async with session.post(CHESS_API_URL, json=payload, timeout=CHESS_API_TIMEOUT) as response:
            response.raise_for_status()
            data: ChessApiResponse = await response.json()

        if data.get("type") == "error" or not data.get("move"):
            message = data.get("text") or "Stockfish API did not return a move."
            raise RuntimeError(message)

        eval_text: str | None = None
        mate = data.get("mate")
        evaluation = data.get("eval")
        if mate is not None:
            eval_text = f"M{mate}"
        elif evaluation is not None:
            eval_text = f"{float(evaluation):+.2f}"

        move = chess.Move.from_uci(data["move"])
        return move, eval_text

    def captured_summary(self) -> str:
        """Return captured pieces and material advantage for both sides."""
        counts: dict[tuple[bool, chess.PieceType], int] = {}
        for piece in self.board.piece_map().values():
            key = (piece.color, piece.piece_type)
            counts[key] = counts.get(key, 0) + 1

        white_mat = sum(counts.get((chess.WHITE, pt), 0) * val for pt, val in PIECE_VALUES.items())
        black_mat = sum(counts.get((chess.BLACK, pt), 0) * val for pt, val in PIECE_VALUES.items())
        diff = white_mat - black_mat

        white_caps = "".join(PIECE_ICONS[(chess.BLACK, pt)] * max(0, START_COUNTS[pt] - counts.get((chess.BLACK, pt), 0)) for pt in PIECE_ORDER)
        black_caps = "".join(PIECE_ICONS[(chess.WHITE, pt)] * max(0, START_COUNTS[pt] - counts.get((chess.WHITE, pt), 0)) for pt in PIECE_ORDER)

        w_adv = f" `+{diff}`" if diff > 0 else ""
        b_adv = f" `+{abs(diff)}`" if diff < 0 else ""

        lines: list[str] = []
        if white_caps or w_adv:
            lines.append(f"\N{WHITE CHESS KING} {white_caps}{w_adv}".strip())
        if black_caps or b_adv:
            lines.append(f"\N{BLACK CHESS KING} {black_caps}{b_adv}".strip())
        return " \N{MIDDLE DOT} ".join(lines)

    def format_moves(self, *, limit: int | None = 6) -> str:
        """Format SAN move history as numbered move pairs."""
        if not self.san_history:
            return ""

        pairs: list[str] = []
        for idx in range(0, len(self.san_history), 2):
            move_no = idx // 2 + 1
            white_san = self.san_history[idx]
            black_san = self.san_history[idx + 1] if idx + 1 < len(self.san_history) else ""
            pairs.append(f"{move_no}. {white_san} {black_san}".rstrip())

        if limit is not None and len(pairs) > limit:
            return "\N{HORIZONTAL ELLIPSIS} " + "  ".join(pairs[-limit:])
        return "  ".join(pairs)


class ChessInput(discord.ui.Modal, title="Make your move"):
    move_input = discord.ui.TextInput(
        label="Move (SAN or UCI)",
        placeholder="e.g. e4, Nf3, O-O, e2e4, e7e8q",
        style=discord.TextStyle.short,
        required=True,
        min_length=2,
        max_length=10,
    )

    def __init__(self, game: BetaChess) -> None:
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.game.outcome is not None:
            await interaction.response.send_message("This game is already over.", ephemeral=True)
            return

        if self.game.ai_thinking or interaction.user != self.game.turn:
            await interaction.response.send_message("It is no longer your turn.", ephemeral=True)
            return

        raw = self.move_input.value.strip()
        move = self.game.parse_move(raw)
        if move is None:
            await interaction.response.send_message(
                f"\N{CROSS MARK} Illegal or unrecognized move: `{raw}`. Use SAN (`Nf3`, `O-O`) or UCI (`e2e4`, `e7e8q`).",
                ephemeral=True,
            )
            return

        if not await self.game.submit_move(move, interaction.user, interaction):
            await interaction.response.send_message("This move could not be applied.", ephemeral=True)


class DepthInput(discord.ui.Modal, title="Set Stockfish depth"):
    def __init__(self, game: BetaChess) -> None:
        super().__init__()
        self.game = game
        self.depth_input = discord.ui.TextInput(
            label=f"Depth ({MIN_AI_DEPTH}-{MAX_AI_DEPTH})",
            placeholder=f"Enter an integer from {MIN_AI_DEPTH} to {MAX_AI_DEPTH}",
            default=str(game.ai_depth),
            style=discord.TextStyle.short,
            required=True,
            min_length=1,
            max_length=2,
        )
        self.add_item(self.depth_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.game.outcome is not None:
            await interaction.response.send_message("This game is already over.", ephemeral=True)
            return

        try:
            depth = int(self.depth_input.value.strip())
        except ValueError:
            await interaction.response.send_message("Enter a valid whole number.", ephemeral=True)
            return

        if not MIN_AI_DEPTH <= depth <= MAX_AI_DEPTH:
            await interaction.response.send_message(
                f"Depth must be between {MIN_AI_DEPTH} and {MAX_AI_DEPTH}.",
                ephemeral=True,
            )
            return

        await self.game.set_ai_depth(depth, interaction)


class ChessControls(discord.ui.ActionRow["ChessLayout"]):
    """One method per button, no label checks."""

    def __init__(self, *, draw_offered: bool, is_vs_bot: bool, ai_thinking: bool) -> None:
        super().__init__()
        if is_vs_bot:
            self.remove_item(self.draw)
            self.move.disabled = ai_thinking
            self.depth.disabled = ai_thinking
        else:
            self.remove_item(self.depth)
            if draw_offered:
                self.draw.label = "Accept draw"
                self.draw.style = discord.ButtonStyle.green

    @property
    def game(self) -> BetaChess:
        assert self.view is not None
        return self.view.game

    @discord.ui.button(label="Move", emoji="\N{KEYBOARD}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.blurple)
    async def move(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        if self.game.ai_thinking or interaction.user != self.game.turn:
            await interaction.response.send_message("It isn't your turn yet!", ephemeral=True)
            return
        await interaction.response.send_modal(ChessInput(self.game))

    @discord.ui.button(label="Offer draw", emoji="\N{HANDSHAKE}", style=discord.ButtonStyle.gray)
    async def draw(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        if not await self.game.offer_or_accept_draw(interaction.user, interaction):
            await interaction.response.send_message(
                "You already offered a draw. Waiting for your opponent to accept or play a move.",
                ephemeral=True,
            )

    @discord.ui.button(label="Depth", emoji="\N{GEAR}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.gray)
    async def depth(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        await interaction.response.send_modal(DepthInput(self.game))

    @discord.ui.button(label="FEN / PGN", emoji="\N{CLIPBOARD}", style=discord.ButtonStyle.gray)
    async def export(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        moves = self.game.format_moves(limit=None) or "No moves yet."
        await interaction.response.send_message(
            f"**FEN**\n`{self.game.board.fen()}`\n**Moves**\n```\n{moves}\n```",
            ephemeral=True,
        )

    @discord.ui.button(label="Guide", emoji="\N{WHITE QUESTION MARK ORNAMENT}", style=discord.ButtonStyle.gray)
    async def guide(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        await interaction.response.send_message(GUIDE, ephemeral=True)

    @discord.ui.button(label="Resign", emoji="\N{WAVING WHITE FLAG}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.red)
    async def resign(self, interaction: discord.Interaction, _: discord.ui.Button[ChessLayout]) -> None:
        await self.game.resign_game(interaction.user, interaction)


class ChessLayout(discord.ui.LayoutView):
    def __init__(self, game: BetaChess) -> None:
        super().__init__(timeout=None)
        self.game = game
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user in (self.game.white, self.game.black):
            return True
        await interaction.response.send_message("You aren't part of this game!", ephemeral=True)
        return False

    def rebuild(self) -> None:
        game = self.game
        self.clear_items()

        in_check = game.outcome is None and game.board.is_check()
        accent = CHECK_ACCENT if in_check else game.accent_color
        container = discord.ui.Container(accent_colour=accent)

        matchup = f"\N{WHITE CHESS KING} **{game.white.display_name}** vs \N{BLACK CHESS KING} **{game.black.display_name}**"

        if game.outcome is None:
            turn_icon = "\N{WHITE CHESS KING}" if game.turn == game.white else "\N{BLACK CHESS KING}"
            check_badge = " \N{MIDDLE DOT} \N{WARNING SIGN}\N{VARIATION SELECTOR-16} **CHECK**" if in_check else ""
            lines = [
                "## \N{WHITE CHESS KNIGHT} Chess",
                matchup,
                f"Turn: {turn_icon} {game.turn.mention} (`{game.get_color()}`) \N{MIDDLE DOT} Move `{game.board.fullmove_number}`{check_badge}",
            ]
            if game.is_vs_bot:
                engine_line = f"Engine: Stockfish (depth `{game.ai_depth}`)"
                if game.last_eval is not None:
                    engine_line += f" \N{MIDDLE DOT} Eval: `{game.last_eval}`"
                lines.append(engine_line)
            if game.ai_thinking:
                lines.append(f"\N{HOURGLASS} Stockfish (depth `{game.ai_depth}`) is thinking...")
            elif game.draw_offered_by is not None:
                lines.append(f"\N{HANDSHAKE} **{game.draw_offered_by.display_name}** offered a draw (press **Accept draw** or type `draw`).")
            lines.append("-# Type a move in SAN/UCI in this channel, or press **Move**.")
            header = "\n".join(lines)
        else:
            header = f"## \N{WHITE CHESS KNIGHT} Chess\n{matchup}\n{game.result_summary()}"

        container.add_item(discord.ui.TextDisplay(header))
        container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(game.board_url, description="Chess board")))

        footer_parts: list[str] = []
        captured = game.captured_summary()
        if captured:
            footer_parts.append(captured)
        if game.last_move:
            footer_parts.append(f"Last move: `{game.last_move}`")
        moves = game.format_moves(limit=6)
        if moves:
            footer_parts.append(f"-# {moves}")

        if footer_parts:
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay("\n".join(footer_parts)))

        if game.outcome is None:
            container.add_item(discord.ui.Separator())
            container.add_item(
                ChessControls(
                    draw_offered=game.draw_offered_by is not None,
                    is_vs_bot=game.is_vs_bot,
                    ai_thinking=game.ai_thinking,
                )
            )

        self.add_item(container)


class BetaChess(Chess):
    """Two-player or vs-Stockfish chess game, Components V2.

    Submit moves with the modal button, or type SAN/UCI moves directly in the channel.
    """

    message: discord.Message
    view: ChessLayout

    def __init__(
        self,
        *,
        white: Player,
        black: Player,
        ai_player: Player | None = None,
        ai_depth: int = DEFAULT_AI_DEPTH,
    ) -> None:
        super().__init__(white=white, black=black, ai_player=ai_player, ai_depth=ai_depth)
        self.outcome: Outcome | None = None
        self.accent_color: DiscordColor = DEFAULT_ACCENT
        self.ai_thinking: bool = False

        self._session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._idle_timeout = 300.0
        self._last_active = 0.0
        self._idle_task: asyncio.Task[None] | None = None
        self._ai_task: asyncio.Task[None] | None = None

    def result_summary(self) -> str:  # noqa: PLR0911
        if self.outcome is Outcome.RESIGNED and self.resigned_by is not None and self.winner is not None:
            score = "0-1" if self.resigned_by == self.white else "1-0"
            return (
                f"\N{WAVING WHITE FLAG}\N{VARIATION SELECTOR-16} **{self.resigned_by.display_name} resigned.** "
                f"Winner: **{self.winner.display_name}** (`{score}`)"
            )
        if self.outcome is Outcome.DRAW_AGREED:
            return "\N{HANDSHAKE} **Draw by agreement** (`1/2-1/2`)."
        if self.outcome is Outcome.TIMEOUT:
            return "\N{ALARM CLOCK} **Game timed out.**"
        if self.outcome is Outcome.API_ERROR:
            reason = self.termination_reason or "Stockfish API failed to respond."
            return f"\N{WARNING SIGN}\N{VARIATION SELECTOR-16} **{reason}**"

        board_outcome = self.board.outcome()
        if board_outcome is not None:
            reason = self.termination_reason or TERMINATIONS.get(board_outcome.termination, "Game over")
            score = board_outcome.result()
            if self.winner is not None:
                return f"\N{TROPHY} **{reason}!** Winner: **{self.winner.display_name}** (`{score}`)"
            return f"\N{HANDSHAKE} **{reason}.** Draw (`{score}`)"

        return "**Game over.**"

    async def start(
        self,
        ctx: commands.Context[Bot],
        *,
        accent_color: DiscordColor = DEFAULT_ACCENT,
        idle_timeout: float = 300.0,
    ) -> discord.Message:
        self.accent_color = accent_color
        self._idle_timeout = idle_timeout
        self._session = ctx.bot.http_session

        if self.is_bot_turn:
            self.ai_thinking = True

        self.view = ChessLayout(self)
        self.message = await ctx.reply(view=self.view)

        self._touch()
        self._idle_task = asyncio.create_task(self._watch_idle())
        if self.ai_thinking:
            self._schedule_ai_turn()

        try:
            await self._done.wait()
        finally:
            self._idle_task.cancel()
            if self._ai_task is not None:
                self._ai_task.cancel()
        return self.message

    def _touch(self) -> None:
        self._last_active = asyncio.get_running_loop().time()

    def _apply_board_outcome(self) -> None:
        board_outcome = self.board.outcome()
        if board_outcome is None:
            return
        self.termination_reason = TERMINATIONS.get(board_outcome.termination, "Game over")
        if board_outcome.winner is not None:
            self.winner = self.white if board_outcome.winner == chess.WHITE else self.black
            self.outcome = Outcome.CHECKMATE
        else:
            self.outcome = Outcome.DRAW

    def _schedule_ai_turn(self) -> None:
        self._ai_task = asyncio.create_task(self._play_ai_turn())

    async def _play_ai_turn(self) -> None:
        assert self._session is not None
        fen = self.board.fen()

        try:
            move, eval_text = await self.fetch_bot_move(self._session, fen=fen)
        except TimeoutError, aiohttp.ClientError, RuntimeError, ValueError:
            async with self._lock:
                self.ai_thinking = False
                if self.outcome is not None:
                    return
                self.termination_reason = "Stockfish API failed to respond."
                self.outcome = Outcome.API_ERROR
                await self._push()
            return

        async with self._lock:
            self.ai_thinking = False
            if self.outcome is not None or not self.is_bot_turn or self.board.fen() != fen:
                return
            if move not in self.board.legal_moves:
                self.termination_reason = "Stockfish API returned an illegal move."
                self.outcome = Outcome.API_ERROR
                await self._push()
                return

            self._touch()
            self.last_eval = eval_text
            self.place_move(move)
            self._apply_board_outcome()
            await self._push()

    async def _watch_idle(self) -> None:
        loop = asyncio.get_running_loop()
        remaining = self._last_active + self._idle_timeout - loop.time()
        while remaining > 0:
            await asyncio.sleep(remaining)
            remaining = self._last_active + self._idle_timeout - loop.time()

        with contextlib.suppress(discord.HTTPException):
            await self.end(Outcome.TIMEOUT)

    async def set_ai_depth(self, depth: int, interaction: discord.Interaction) -> None:
        async with self._lock:
            if self.outcome is not None or not self.is_vs_bot:
                return
            self._touch()
            self.ai_depth = max(MIN_AI_DEPTH, min(depth, MAX_AI_DEPTH))
            await self._push(interaction)

    async def submit_move(
        self,
        move: chess.Move,
        player: Player,
        interaction: discord.Interaction | None = None,
    ) -> bool:
        trigger_ai = False
        async with self._lock:
            if self.outcome is not None or self.ai_thinking or player != self.turn or move not in self.board.legal_moves:
                return False

            self._touch()
            self.place_move(move)
            self._apply_board_outcome()

            if self.outcome is None and self.is_bot_turn:
                self.ai_thinking = True
                trigger_ai = True

            await self._push(interaction)

        if trigger_ai:
            self._schedule_ai_turn()
        return True

    async def offer_or_accept_draw(
        self,
        player: Player,
        interaction: discord.Interaction | None = None,
    ) -> bool:
        async with self._lock:
            if self.outcome is not None or self.is_vs_bot or player not in (self.white, self.black):
                return False
            if self.draw_offered_by == player:
                return False

            self._touch()
            if self.draw_offered_by is None:
                self.draw_offered_by = player
            else:
                self.outcome = Outcome.DRAW_AGREED

            await self._push(interaction)
        return True

    async def resign_game(
        self,
        player: Player,
        interaction: discord.Interaction | None = None,
    ) -> None:
        async with self._lock:
            if self.outcome is not None or player not in (self.white, self.black):
                return
            self.ai_thinking = False
            self.resigned_by = player
            self.winner = self.opponent_of(player)
            self.outcome = Outcome.RESIGNED
            await self._push(interaction)

    async def end(
        self,
        outcome: Outcome,
        interaction: discord.Interaction | None = None,
    ) -> None:
        async with self._lock:
            if self.outcome is not None:
                return
            self.ai_thinking = False
            self.outcome = outcome
            await self._push(interaction)

    async def handle_message(self, message: discord.Message) -> None:
        """Called by the cog for every message in this game's channel."""
        if self.outcome is not None or message.author == self.ai_player or message.author not in (self.white, self.black):
            return

        content = message.content.strip()
        lower = content.lower()

        if lower == "resign":
            await self.resign_game(message.author)
            with contextlib.suppress(discord.HTTPException):
                await message.delete()
            return

        if lower == "draw":
            if await self.offer_or_accept_draw(message.author):
                with contextlib.suppress(discord.HTTPException):
                    await message.delete()
            return

        if self.ai_thinking or message.author != self.turn:
            return

        move = self.parse_move(content)
        if move is None:
            return

        if await self.submit_move(move, message.author):
            with contextlib.suppress(discord.HTTPException):
                await message.delete()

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
