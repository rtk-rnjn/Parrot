# extensions/games/games/tictactoe.py

from __future__ import annotations

import random
from functools import cache
from typing import Any, Final

import discord

from .board_game import BoardGame, Difficulty, MoveButton, Participant, ResignButton

LINES: Final[tuple[tuple[int, ...], ...]] = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)  # fmt: skip
MARKS: Final[tuple[str, str]] = ("X", "O")
BLANK: Final[str] = "\N{ZERO WIDTH SPACE}"


def _has_line(board: tuple[int, ...], player: int) -> bool:
    return any(all(board[i] == player for i in line) for line in LINES)


@cache
def _score(board: tuple[int, ...], player: int) -> int:
    """Negamax value for ``player`` to move. Positive = winning; faster wins score higher."""
    empties = [i for i, v in enumerate(board) if v == 0]
    if not empties:
        return 0

    best = -100
    for i in empties:
        after = (*board[:i], player, *board[i + 1 :])
        if _has_line(after, player):
            return len(empties)
        best = max(best, -_score(after, 3 - player))
    return best


def best_moves(board: tuple[int, ...], player: int) -> list[int]:
    scored: list[tuple[int, int]] = []
    empties = [i for i, v in enumerate(board) if v == 0]
    for i in empties:
        after = (*board[:i], player, *board[i + 1 :])
        value = len(empties) if _has_line(after, player) else -_score(after, 3 - player)
        scored.append((value, i))
    top = max(value for value, _ in scored)
    return [i for value, i in scored if value == top]


class BetaTictactoe(BoardGame):
    """Tic-Tac-Toe, button-based.

    Two players take turns placing marks on a 3x3 grid. The second player can be the bot.
    """

    TITLE = "Tic-Tac-Toe"
    ICON = "\N{CROSS MARK}"
    PIECES = ("\N{CROSS MARK}", "\N{HEAVY LARGE CIRCLE}")
    COLORS = (discord.Colour(0x5865F2), discord.Colour(0xED4245))
    STYLES = (discord.ButtonStyle.blurple, discord.ButtonStyle.red)

    def __init__(self, *, cross: Participant, circle: Participant, difficulty: Difficulty = Difficulty.NORMAL) -> None:
        super().__init__(cross, circle, difficulty=difficulty)
        self.board: list[int] = [0] * 9
        self.winning_cells: frozenset[int] = frozenset()

    def legal_moves(self) -> list[int]:
        return [i for i, v in enumerate(self.board) if v == 0]

    def place(self, move: int) -> None:
        self.board[move] = self.turn_index + 1

    def check_win(self) -> bool:
        piece = self.turn_index + 1
        for line in LINES:
            if all(self.board[i] == piece for i in line):
                self.winning_cells = frozenset(line)
                return True
        return False

    def is_full(self) -> bool:
        return 0 not in self.board

    def choose_bot_move(self) -> int:
        me = self.turn_index + 1
        board = tuple(self.board)
        moves = self.legal_moves()

        match self.difficulty:
            case Difficulty.HARD:
                return random.choice(best_moves(board, me))
            case Difficulty.NORMAL:
                # take a win, else block one, else anything
                for player in (me, 3 - me):
                    for i in moves:
                        if _has_line((*board[:i], player, *board[i + 1 :]), player):
                            return i
        return random.choice(moves)

    def board_items(self) -> list[discord.ui.Item[Any]]:
        over = self.outcome is not None
        rows: list[discord.ui.Item[Any]] = []

        for r in range(3):
            buttons: list[discord.ui.Item[Any]] = []
            for c in range(3):
                i = r * 3 + c
                piece = self.board[i]
                if piece == 0:
                    label, style = BLANK, discord.ButtonStyle.gray
                else:
                    label, style = MARKS[piece - 1], self.STYLES[piece - 1]
                if i in self.winning_cells:
                    style = discord.ButtonStyle.green

                emoji = self.PIECES[0] if label == MARKS[0] else self.PIECES[1] if label == MARKS[1] else None

                kwargs = {}
                if emoji:
                    kwargs["emoji"] = emoji
                else:
                    kwargs["label"] = label

                # patch it
                move_button = MoveButton(self, i, **kwargs, style=style, disabled=over or piece != 0)
                if move_button.disabled:

                    async def _fucking_callback(interaction: discord.Interaction) -> None:
                        await interaction.response.defer()

                    move_button.callback = _fucking_callback
                move_button.disabled = False

                buttons.append(move_button)
            rows.append(discord.ui.ActionRow(*buttons))

        if not over:
            rows.append(discord.ui.ActionRow(ResignButton(self)))
        return rows
