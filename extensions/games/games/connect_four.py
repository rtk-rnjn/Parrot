# extensions/games/games/connect_four.py

from __future__ import annotations

import asyncio
import random
from io import BytesIO
from typing import Any, Final

import discord

__lazy_modules__ = {"PIL"}

from PIL import Image, ImageDraw, ImageFont

from .board_game import BoardGame, Difficulty, MoveButton, Participant, ResignButton

ROWS: Final[int] = 6
COLS: Final[int] = 7

RGB = tuple[int, int, int]

CELL: Final[int] = 96
PAD: Final[int] = 24
HEAD: Final[int] = 48  # column numbers
SCALE: Final[int] = 2  # drawn 2x, then downsampled for smooth edges

WIDTH: Final[int] = COLS * CELL + PAD * 2
HEIGHT: Final[int] = HEAD + ROWS * CELL + PAD * 2

BG: Final[RGB] = (30, 31, 34)
BOARD: Final[RGB] = (34, 76, 190)
HOLE: Final[RGB] = (18, 24, 50)
LABEL: Final[RGB] = (148, 155, 164)
LAST_RING: Final[RGB] = (255, 255, 255)
WIN_RING: Final[RGB] = (87, 242, 135)
PIECE_RGB: Final[tuple[RGB, RGB]] = ((231, 76, 60), (250, 204, 21))
CELL_EMOJI: Final[tuple[str, ...]] = ("\N{MEDIUM BLACK CIRCLE}", "\N{LARGE RED CIRCLE}", "\N{LARGE YELLOW CIRCLE}")

H: Final[int] = ROWS + 1
BOTTOM: Final[tuple[int, ...]] = tuple(1 << (c * H) for c in range(COLS))
TOP: Final[tuple[int, ...]] = tuple(1 << (c * H + ROWS - 1) for c in range(COLS))
BOARD_MASK: Final[int] = sum(((1 << ROWS) - 1) << (c * H) for c in range(COLS))
CENTER_MASK: Final[int] = ((1 << ROWS) - 1) << (COLS // 2 * H)
ORDER: Final[tuple[int, ...]] = (3, 2, 4, 1, 5, 0, 6)
DIRECTIONS: Final[tuple[int, ...]] = (1, H - 1, H, H + 1)

WIN_SCORE: Final[int] = 100_000
INF: Final[int] = 10**9
SEARCH_DEPTH: Final[dict[Difficulty, int]] = {Difficulty.NORMAL: 4, Difficulty.HARD: 8}


def _wins(bb: int) -> bool:
    for d in DIRECTIONS:
        m = bb & (bb >> d)
        if m & (m >> 2 * d):
            return True
    return False


def _evaluate(pos: int, mask: int) -> int:
    """Static score for the player whose stones are ``pos`` (who is to move)."""
    opp = pos ^ mask
    empty = ~mask & BOARD_MASK
    score = 3 * ((pos & CENTER_MASK).bit_count() - (opp & CENTER_MASK).bit_count())

    for d in DIRECTIONS:
        for bb, sign in ((pos, 1), (opp, -1)):
            two = bb & (bb >> d)
            three = two & (bb >> 2 * d)
            open_threes = (((three << 3 * d) | (three >> d)) & empty).bit_count()
            score += sign * (two.bit_count() + 8 * open_threes)
    return score


def _search(pos: int, mask: int, depth: int, alpha: int, beta: int) -> int:
    moves = [c for c in ORDER if not mask & TOP[c]]
    if not moves:
        return 0  # board full

    for c in moves:  # can we win right now?
        if _wins(pos | ((mask + BOTTOM[c]) & ~mask)):
            return WIN_SCORE + depth  # sooner is better
    if depth == 0:
        return _evaluate(pos, mask)

    opp = pos ^ mask
    for c in moves:
        score = -_search(opp, mask | (mask + BOTTOM[c]), depth - 1, -beta, -alpha)
        if score >= beta:
            return score
        alpha = max(alpha, score)
    return alpha


def pick_move(pos: int, mask: int, difficulty: Difficulty) -> int:
    moves = [c for c in ORDER if not mask & TOP[c]]
    opp = pos ^ mask

    for c in moves:  # take a win
        if _wins(pos | ((mask + BOTTOM[c]) & ~mask)):
            return c

    if difficulty is Difficulty.EASY:
        return random.choice(moves)

    for c in moves:  # stop a win
        if _wins(opp | ((mask + BOTTOM[c]) & ~mask)):
            return c

    depth = SEARCH_DEPTH[difficulty]
    scored = [(-_search(opp, mask | (mask + BOTTOM[c]), depth - 1, -INF, INF), c) for c in moves]
    best = max(score for score, _ in scored)
    return random.choice([c for score, c in scored if score == best])


class BetaConnectFour(BoardGame):
    """Connect Four, button-based.

    Two players drop pieces into columns, trying to connect four in a row
    in any direction. The second player can be the bot.
    """

    TITLE = "Connect Four"
    ICON = "\N{LARGE RED CIRCLE}"
    PIECES = ("\N{LARGE RED CIRCLE}", "\N{LARGE YELLOW CIRCLE}")
    COLORS = (discord.Colour(0xE74C3C), discord.Colour(0xF1C40F))

    def __init__(self, *, red: Participant, blue: Participant, difficulty: Difficulty = Difficulty.NORMAL) -> None:
        # ``blue`` is kept for API compatibility, the second colour is yellow now.
        super().__init__(red, blue, difficulty=difficulty)
        self.board: list[list[int]] = [[0] * COLS for _ in range(ROWS)]  # row 0 is the top
        self.last_move: tuple[int, int] | None = None
        self.winning_cells: frozenset[tuple[int, int]] = frozenset()

    def legal_moves(self) -> list[int]:
        return [c for c in range(COLS) if self.board[0][c] == 0]

    def place(self, move: int) -> None:
        for r in range(ROWS - 1, -1, -1):
            if self.board[r][move] == 0:
                self.board[r][move] = self.turn_index + 1
                self.last_move = (r, move)
                return

    def check_win(self) -> bool:
        assert self.last_move is not None
        r0, c0 = self.last_move
        piece = self.board[r0][c0]

        required_length = 4

        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            line = [(r0, c0)]
            for sign in (1, -1):
                r, c = r0 + sign * dr, c0 + sign * dc
                while 0 <= r < ROWS and 0 <= c < COLS and self.board[r][c] == piece:
                    line.append((r, c))
                    r, c = r + sign * dr, c + sign * dc
            if len(line) >= required_length:
                self.winning_cells = frozenset(line)
                return True
        return False

    def is_full(self) -> bool:
        return all(self.board[0])

    def choose_bot_move(self) -> int:
        me = self.turn_index + 1
        pos = mask = 0
        for r in range(ROWS):
            for c in range(COLS):
                piece = self.board[r][c]
                if piece == 0:
                    continue
                bit = 1 << (c * H + (ROWS - 1 - r))
                mask |= bit
                if piece == me:
                    pos |= bit
        return pick_move(pos, mask, self.difficulty)

    def board_text(self) -> str:
        return "\n".join("".join(CELL_EMOJI[v] for v in row) for row in self.board)

    def board_items(self) -> list[discord.ui.Item[Any]]:
        items: list[discord.ui.Item[Any]] = [
            discord.ui.MediaGallery(
                discord.MediaGalleryItem("attachment://connect4.png", description=self.board_text()),
            )
        ]

        if self.outcome is None:
            full = {c for c in range(COLS) if self.board[0][c] != 0}
            columns = [
                MoveButton(
                    self,
                    c,
                    label=str(c + 1),
                    emoji="\N{DOWNWARDS BLACK ARROW}\N{VARIATION SELECTOR-16}",
                    style=discord.ButtonStyle.blurple,
                    disabled=c in full,
                )
                for c in range(COLS)
            ]
            items.append(discord.ui.Separator())
            items.append(discord.ui.ActionRow(*columns[:4]))
            items.append(discord.ui.ActionRow(*columns[4:], ResignButton(self)))
        return items

    async def render_files(self) -> list[discord.File]:
        buf = await asyncio.to_thread(self._render)
        return [discord.File(buf, "connect4.png")]

    def _render(self) -> BytesIO:
        s = SCALE
        radius = (CELL / 2 - 9) * s
        font = ImageFont.truetype("assets/HelveticaNeuBold.ttf", 28 * s)
        ox, oy = PAD, PAD + HEAD

        with Image.new("RGB", (WIDTH * s, HEIGHT * s), BG) as img:
            draw = ImageDraw.Draw(img)

            for c in range(COLS):
                draw.text(((ox + c * CELL + CELL / 2) * s, (PAD + HEAD / 2) * s), str(c + 1), font=font, anchor="mm", fill=LABEL)

            draw.rounded_rectangle(
                ((ox - 10) * s, (oy - 10) * s, (ox + COLS * CELL + 10) * s, (oy + ROWS * CELL + 10) * s),
                radius=28 * s,
                fill=BOARD,
            )

            for r in range(ROWS):
                for c in range(COLS):
                    cx = (ox + c * CELL + CELL / 2) * s
                    cy = (oy + r * CELL + CELL / 2) * s
                    box = (cx - radius, cy - radius, cx + radius, cy + radius)

                    piece = self.board[r][c]
                    if piece == 0:
                        draw.ellipse(box, fill=HOLE)
                        continue

                    color = PIECE_RGB[piece - 1]
                    draw.ellipse(box, fill=color)
                    inner = radius * 0.62
                    draw.ellipse(
                        (cx - inner, cy - inner, cx + inner, cy + inner),
                        outline=tuple(int(v * 0.82) for v in color),
                        width=4 * s,
                    )

                    if (r, c) in self.winning_cells:
                        draw.ellipse(box, outline=WIN_RING, width=8 * s)
                    elif (r, c) == self.last_move:
                        draw.ellipse(box, outline=LAST_RING, width=5 * s)

            with img.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS) as small:
                buf = BytesIO()
                small.save(buf, "PNG")
        buf.seek(0)
        return buf
