# extensions/fun/ludo.py

from __future__ import annotations

import asyncio
import contextlib
import functools
import io
import math
import random
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import discord
from discord.ext import commands

__lazy_modules__ = {"PIL"}

from PIL import Image, ImageDraw, ImageFont

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core import Bot

    from .fun import Fun

MIN_PLAYERS = 2
MAX_PLAYERS = 4
TOKENS_PER_PLAYER = 4
MAX_CONSECUTIVE_SIXES = 3  # rolling this many sixes in a row forfeits the turn

LOBBY_TIMEOUT = 300  # seconds without any lobby activity before the game is canceled
TURN_TIMEOUT = 180  # seconds a player has to act before being removed from the game

# A token's "progress" describes where it is relative to its own colour:
#   YARD (-1)      waiting in the yard, needs a 6 to come out
#   0 .. 50        on the shared 52 square track (0 is the colour's own start square)
#   51 .. 55       in the coloured home column
#   HOME (56)      finished
# The 52nd track square (the one right before the start square) is skipped, because
# tokens turn into their home column instead.
YARD = -1
LAST_TRACK_STEP = 50
HOME = 56
TRACK_LENGTH = 52
SAFE_STAR_OFFSET = 8  # the star squares are 8 squares after each start square
CELL = 84  # output cell size in pixels
GRID = 15  # 15x15 board grid
MARGIN = 36  # outer frame margin in pixels
SSAA = 2  # supersampling factor for anti-aliased rendering

S_CELL = CELL * SSAA
S_MARGIN = MARGIN * SSAA
OUT_PIXELS = CELL * GRID + MARGIN * 2
RENDER_PIXELS = OUT_PIXELS * SSAA
BOARD_FILENAME = "Ludo.png"

FRAME_BG = (28, 33, 40)
FRAME_INNER = (232, 236, 241)
BOARD_BG = (252, 253, 255)
GRID_COLOUR = (188, 196, 206)
SECTION_BORDER = (46, 54, 66)
STAR_SAFE_FILL = (148, 160, 176)
STAR_SAFE_RING = (220, 226, 234)
TEXT_DARK = (24, 28, 34)
TEXT_LIGHT = (255, 255, 255)
HIGHLIGHT_COLOUR = (255, 208, 0)
HIGHLIGHT_OUTER = (24, 28, 34)
SHADOW_RGBA = (15, 23, 42, 64)

FONT_CANDIDATES = (
    "assets/DejaVuSansMNerdFontMono-Regular.ttf",
    "assets/DejaVuSans-Bold.ttf",
    "assets/HelveticaNeuBold.ttf",
)


def _build_track() -> tuple[tuple[int, int], ...]:
    """Build the 52 (row, col) cells of the shared track, clockwise, starting at Red's start square."""
    cells: list[tuple[int, int]] = []
    cells += [(6, c) for c in range(1, 6)]
    cells += [(r, 6) for r in range(5, -1, -1)]
    cells += [(0, 7), (0, 8)]
    cells += [(r, 8) for r in range(1, 6)]
    cells += [(6, c) for c in range(9, 15)]
    cells += [(7, 14), (8, 14)]
    cells += [(8, c) for c in range(13, 8, -1)]
    cells += [(r, 8) for r in range(9, 15)]
    cells += [(14, 7), (14, 6)]
    cells += [(r, 6) for r in range(13, 8, -1)]
    cells += [(8, c) for c in range(5, -1, -1)]
    cells += [(7, 0), (6, 0)]
    return tuple(cells)


TRACK_CELLS = _build_track()
assert len(TRACK_CELLS) == TRACK_LENGTH


@dataclass(frozen=True, slots=True)
class LudoColour:
    """Static description of one of the four Ludo colours."""

    name: str
    emoji: str
    rgb: tuple[int, int, int]
    order: int
    start_index: int
    yard: tuple[int, int]
    column: tuple[tuple[int, int], ...]
    triangle: tuple[tuple[int, int], tuple[int, int]]
    entry_cell: tuple[int, int]
    entry_dir: tuple[int, int]

    @property
    def home_centre(self) -> tuple[float, float]:
        """The centre of this colour's triangle in the middle of the board, in cell units."""
        (x1, y1), (x2, y2) = self.triangle
        return (x1 + x2 + 7.5) / 3, (y1 + y2 + 7.5) / 3

    @property
    def home_axis(self) -> tuple[float, float]:
        """Unit vector along the outer edge of this colour's triangle."""
        (x1, y1), (x2, y2) = self.triangle
        length = math.hypot(x2 - x1, y2 - y1)
        return (x2 - x1) / length, (y2 - y1) / length


RED = LudoColour(
    "Red",
    "\N{LARGE RED SQUARE}",
    (220, 47, 57),
    0,
    0,
    (0, 0),
    tuple((7, c) for c in range(1, 6)),
    ((6, 6), (6, 9)),
    (7, 0),
    (1, 0),
)
GREEN = LudoColour(
    "Green",
    "\N{LARGE GREEN SQUARE}",
    (36, 168, 86),
    1,
    13,
    (0, 9),
    tuple((r, 7) for r in range(1, 6)),
    ((6, 6), (9, 6)),
    (0, 7),
    (0, 1),
)
YELLOW = LudoColour(
    "Yellow",
    "\N{LARGE YELLOW SQUARE}",
    (242, 188, 22),
    2,
    26,
    (9, 9),
    tuple((7, c) for c in range(13, 8, -1)),
    ((9, 6), (9, 9)),
    (7, 14),
    (-1, 0),
)
BLUE = LudoColour(
    "Blue",
    "\N{LARGE BLUE SQUARE}",
    (37, 108, 224),
    3,
    39,
    (9, 0),
    tuple((r, 7) for r in range(13, 8, -1)),
    ((6, 9), (9, 9)),
    (14, 7),
    (0, -1),
)

COLOURS = (RED, GREEN, YELLOW, BLUE)
SEAT_ORDER = (RED, YELLOW, GREEN, BLUE)
SAFE_TRACK_INDICES = frozenset(index for colour in COLOURS for index in (colour.start_index, colour.start_index + SAFE_STAR_OFFSET))

START_EMOJI = "\N{BALLOT BOX WITH CHECK}"
CANCEL_EMOJI = "\N{CROSS MARK}"
ROLL_EMOJI = "\N{GAME DIE}"
JOIN_EMOJI = "\N{HAPPY PERSON RAISING ONE HAND}"
COMPUTER_EMOJI = "\N{ROBOT FACE}"

TOKEN_EMOJI = [f"{n}\N{VARIATION SELECTOR-16}\N{COMBINING ENCLOSING KEYCAP}" for n in range(1, TOKENS_PER_PLAYER + 1)]
STARTUP_SCREEN_EMOJI = [JOIN_EMOJI, COMPUTER_EMOJI, START_EMOJI, CANCEL_EMOJI]
GAME_SCREEN_EMOJI = [ROLL_EMOJI, *TOKEN_EMOJI, CANCEL_EMOJI]
DICE_FACES = "\u2680\u2681\u2682\u2683\u2684\u2685"


def _key(emoji: object) -> str:
    """Normalise an emoji so it compares equal whether or not Discord adds a variation selector."""
    return str(emoji).replace("\N{VARIATION SELECTOR-16}", "")


STARTUP_KEYS = {_key(emoji) for emoji in STARTUP_SCREEN_EMOJI}
GAME_KEYS = {_key(emoji) for emoji in GAME_SCREEN_EMOJI}
TOKEN_SLOTS = {_key(emoji): slot for slot, emoji in enumerate(TOKEN_EMOJI)}
JOIN_KEY, COMPUTER_KEY, START_KEY, CANCEL_KEY, ROLL_KEY = (_key(e) for e in (JOIN_EMOJI, COMPUTER_EMOJI, START_EMOJI, CANCEL_EMOJI, ROLL_EMOJI))


def track_index(colour: LudoColour, progress: int) -> int | None:
    """Return the index in TRACK_CELLS for a token with this progress, or None if it isn't on the shared track."""
    if 0 <= progress <= LAST_TRACK_STEP:
        return (colour.start_index + progress) % TRACK_LENGTH
    return None


def token_position(colour: LudoColour, slot: int, progress: int) -> tuple[float, float]:
    """Return the (x, y) centre of a token, in cell units."""
    if progress == YARD:
        row, col = colour.yard
        return col + (2 if slot % 2 == 0 else 4), row + (2 if slot < 2 else 4)  # noqa: PLR2004
    if progress == HOME:
        centre_x, centre_y = colour.home_centre
        axis_x, axis_y = colour.home_axis
        offset = (-0.54, -0.18, 0.18, 0.54)[slot]
        return centre_x + axis_x * offset, centre_y + axis_y * offset
    if progress <= LAST_TRACK_STEP:
        row, col = TRACK_CELLS[(colour.start_index + progress) % TRACK_LENGTH]
    else:
        row, col = colour.column[progress - LAST_TRACK_STEP - 1]
    return col + 0.5, row + 0.5


@functools.cache
def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a bold TrueType font at the given size, falling back to Pillow's default font."""
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _tint(rgb: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    """Mix a colour with white."""
    return (
        round(rgb[0] + (255 - rgb[0]) * amount),
        round(rgb[1] + (255 - rgb[1]) * amount),
        round(rgb[2] + (255 - rgb[2]) * amount),
    )


def _shade(rgb: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    """Darken a colour towards black."""
    factor = 1.0 - amount
    return (round(rgb[0] * factor), round(rgb[1] * factor), round(rgb[2] * factor))


def _text_colour(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Pick dark or light text depending on the background brightness."""
    luma = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return TEXT_DARK if luma > 165 else TEXT_LIGHT  # noqa: PLR2004


def _px(cell_coord: float) -> float:
    """Convert a cell coordinate to supersampled pixel space."""
    return S_MARGIN + cell_coord * S_CELL


def _cell_box(row: int, col: int) -> tuple[float, float, float, float]:
    """Supersampled pixel bounding box of a board cell."""
    return _px(col), _px(row), _px(col + 1), _px(row + 1)


def _circle(draw: ImageDraw.ImageDraw, x: float, y: float, radius: float, **kwargs) -> None:
    """Draw a circle around (x, y) in cell units."""
    cx, cy, r = _px(x), _px(y), radius * S_CELL
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), **kwargs)


def _star_points(x: float, y: float, outer: float, inner: float) -> list[tuple[float, float]]:
    """Corner points (in supersampled pixels) of a five-pointed star centred on (x, y)."""
    cx, cy = _px(x), _px(y)
    points = []
    for i in range(10):
        radius = (outer if i % 2 == 0 else inner) * S_CELL
        angle = -math.pi / 2 + i * math.pi / 5
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    row: int,
    col: int,
    direction: tuple[int, int],
    fill: tuple[int, int, int],
) -> None:
    """Draw a flat directional arrow centred in a cell."""
    dx, dy = direction
    px, py = -dy, dx
    cx, cy = col + 0.5, row + 0.5

    def pt(along: float, perp: float) -> tuple[float, float]:
        return _px(cx + dx * along + px * perp), _px(cy + dy * along + py * perp)

    draw.polygon(
        [
            pt(0.28, 0.0),
            pt(-0.04, 0.24),
            pt(-0.04, 0.10),
            pt(-0.28, 0.10),
            pt(-0.28, -0.10),
            pt(-0.04, -0.10),
            pt(-0.04, -0.24),
        ],
        fill=fill,
    )


def _draw_centred_text(
    draw: ImageDraw.ImageDraw,
    centre: tuple[float, float],
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
) -> None:
    """Draw text centred on a pixel position."""
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(
        (centre[0] - (right - left) / 2 - left, centre[1] - (bottom - top) / 2 - top),
        text,
        font=font,
        fill=fill,
    )


@functools.cache
def _base_board() -> Image.Image:
    """Draw the empty board once at supersampled RGB resolution."""
    image = Image.new("RGB", (RENDER_PIXELS, RENDER_PIXELS), FRAME_BG)
    draw = ImageDraw.Draw(image)

    grid_w = max(2, SSAA * 2)
    border_w = max(4, SSAA * 3)

    pad = S_MARGIN // 3
    draw.rounded_rectangle(
        (pad, pad, RENDER_PIXELS - pad, RENDER_PIXELS - pad),
        radius=int(0.45 * S_CELL),
        fill=FRAME_INNER,
    )

    b0, b1 = _px(0), _px(GRID)
    draw.rectangle((b0, b0, b1, b1), fill=BOARD_BG)

    start_cells = {TRACK_CELLS[colour.start_index]: colour for colour in COLOURS}
    for cell in TRACK_CELLS:
        owner = start_cells.get(cell)
        draw.rectangle(_cell_box(*cell), fill=owner.rgb if owner else BOARD_BG, outline=GRID_COLOUR, width=grid_w)

    for colour in COLOURS:
        for cell in colour.column:
            draw.rectangle(_cell_box(*cell), fill=colour.rgb, outline=GRID_COLOUR, width=grid_w)
        row, col = colour.entry_cell
        _draw_arrow(draw, row, col, colour.entry_dir, fill=colour.rgb)

    for index in SAFE_TRACK_INDICES:
        row, col = TRACK_CELLS[index]
        if (row, col) in start_cells:
            _circle(draw, col + 0.5, row + 0.5, 0.37, fill=_shade(start_cells[(row, col)].rgb, 0.14))
            draw.polygon(_star_points(col + 0.5, row + 0.5, 0.30, 0.13), fill=TEXT_LIGHT)
        else:
            _circle(draw, col + 0.5, row + 0.5, 0.38, fill=STAR_SAFE_RING)
            draw.polygon(_star_points(col + 0.5, row + 0.5, 0.30, 0.13), fill=STAR_SAFE_FILL)

    for colour in COLOURS:
        row, col = colour.yard
        y0, x0 = _px(row), _px(col)
        y1, x1 = _px(row + 6), _px(col + 6)
        draw.rectangle((x0, y0, x1, y1), fill=colour.rgb)

        card_pad = 0.72
        sh_off = 0.08 * S_CELL
        cx0, cy0 = _px(col + card_pad), _px(row + card_pad)
        cx1, cy1 = _px(col + 6 - card_pad), _px(row + 6 - card_pad)
        card_r = int(0.55 * S_CELL)
        draw.rounded_rectangle(
            (cx0 + sh_off, cy0 + sh_off, cx1 + sh_off, cy1 + sh_off),
            radius=card_r,
            fill=_shade(colour.rgb, 0.24),
        )
        draw.rounded_rectangle(
            (cx0, cy0, cx1, cy1),
            radius=card_r,
            fill=BOARD_BG,
            outline=_shade(colour.rgb, 0.15),
            width=border_w,
        )

        pad_fill = _tint(colour.rgb, 0.80)
        pad_ring = _tint(colour.rgb, 0.45)
        for slot in range(TOKENS_PER_PLAYER):
            tx, ty = token_position(colour, slot, YARD)
            _circle(draw, tx, ty, 0.62, fill=pad_fill, outline=colour.rgb, width=border_w)
            _circle(draw, tx, ty, 0.48, outline=pad_ring, width=grid_w)

        draw.rectangle((x0, y0, x1, y1), outline=SECTION_BORDER, width=border_w)

    for colour in COLOURS:
        (x1, y1), (x2, y2) = colour.triangle
        draw.polygon(
            [(_px(x1), _px(y1)), (_px(x2), _px(y2)), (_px(7.5), _px(7.5))],
            fill=colour.rgb,
        )

    draw.line([(_px(6), _px(6)), (_px(9), _px(9))], fill=SECTION_BORDER, width=border_w)
    draw.line([(_px(9), _px(6)), (_px(6), _px(9))], fill=SECTION_BORDER, width=border_w)
    draw.rectangle((_px(6), _px(6), _px(9), _px(9)), outline=SECTION_BORDER, width=border_w)

    hub = 0.22
    draw.polygon(
        [
            (_px(7.5), _px(7.5 - hub)),
            (_px(7.5 + hub), _px(7.5)),
            (_px(7.5), _px(7.5 + hub)),
            (_px(7.5 - hub), _px(7.5)),
        ],
        fill=BOARD_BG,
        outline=SECTION_BORDER,
        width=grid_w,
    )

    draw.rectangle((b0, b0, b1, b1), outline=SECTION_BORDER, width=border_w + SSAA)
    return image


def _stack_layout(count: int, *, in_yard: bool = False) -> tuple[float, list[tuple[float, float]]]:
    """Return the token radius and offsets (cell units) for ``count`` tokens sharing a cell."""
    if count == 1:
        return (0.44 if in_yard else 0.36), [(0.0, 0.0)]
    if count == 2:  # noqa: PLR2004
        return 0.25, [(-0.20, -0.14), (0.20, 0.14)]
    radius = 0.21 if count <= 4 else 0.165  # noqa: PLR2004
    spread = 0.225 if count <= 4 else 0.26  # noqa: PLR2004
    offsets = [
        (
            spread * math.cos(-math.pi / 4 + 2 * math.pi * k / count),
            spread * math.sin(-math.pi / 4 + 2 * math.pi * k / count),
        )
        for k in range(count)
    ]
    return radius, offsets


def _draw_token(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    radius: float,
    colour: LudoColour,
    label: str,
    *,
    highlighted: bool = False,
) -> None:
    """Draw a flat-styled token with a translucent drop shadow and collar ring."""
    outline_w = max(3, int(radius * S_CELL * 0.10))
    collar_w = max(2, int(radius * S_CELL * 0.12))

    sh = radius * 0.14
    _circle(draw, x + sh, y + sh * 1.25, radius * 1.02, fill=SHADOW_RGBA)

    if highlighted:
        halo_r = radius * 1.28
        _circle(draw, x, y, halo_r, outline=HIGHLIGHT_OUTER, width=max(5, outline_w * 3))
        _circle(draw, x, y, halo_r, outline=HIGHLIGHT_COLOUR, width=max(3, outline_w * 2))

    _circle(draw, x, y, radius, fill=TEXT_LIGHT, outline=SECTION_BORDER, width=outline_w)
    inner_r = radius - (collar_w + outline_w * 0.55) / S_CELL
    _circle(draw, x, y, inner_r, fill=colour.rgb, outline=_shade(colour.rgb, 0.22), width=max(2, outline_w // 2))

    font_size = max(16, int(inner_r * S_CELL * 1.32))
    _draw_centred_text(draw, (_px(x), _px(y)), label, _load_font(font_size), _text_colour(colour.rgb))


def render_board_png(
    players: Sequence[tuple[LudoColour, Sequence[int]]],
    highlight: tuple[LudoColour, frozenset[int]] | None = None,
) -> bytes:
    """Draw the high-DPI board with every token on it and return PNG bytes."""
    image = _base_board().copy()
    draw = ImageDraw.Draw(image, "RGBA")

    stacks: dict[tuple[float, float], list[tuple[LudoColour, int, bool]]] = {}
    for colour, tokens in players:
        for slot, progress in enumerate(tokens):
            x, y = token_position(colour, slot, progress)
            if progress == HOME:
                _circle(draw, x + 0.025, y + 0.03, 0.18, fill=SHADOW_RGBA)
                _circle(draw, x, y, 0.18, fill=TEXT_LIGHT, outline=SECTION_BORDER, width=max(2, SSAA * 2))
                _draw_centred_text(
                    draw,
                    (_px(x), _px(y)),
                    str(slot + 1),
                    _load_font(max(14, int(0.22 * S_CELL))),
                    TEXT_DARK,
                )
            else:
                stacks.setdefault((x, y), []).append((colour, slot, progress == YARD))

    for (x, y), stack in stacks.items():
        in_yard = len(stack) == 1 and stack[0][2]
        radius, offsets = _stack_layout(len(stack), in_yard=in_yard)
        placed = [
            (colour, slot, x + dx, y + dy, highlight is not None and highlight[0] == colour and slot in highlight[1])
            for (colour, slot, _), (dx, dy) in zip(stack, offsets, strict=True)
        ]
        placed.sort(key=lambda item: item[4])
        for colour, slot, tx, ty, is_hl in placed:
            _draw_token(draw, tx, ty, radius, colour, str(slot + 1), highlighted=is_hl)

    final = image.resize((OUT_PIXELS, OUT_PIXELS), Image.Resampling.LANCZOS)
    stream = io.BytesIO()
    final.save(stream, format="PNG", compress_level=6)
    return stream.getvalue()


@dataclass(eq=False)
class LudoPlayer:
    """A player taking part in a game of Ludo."""

    user: discord.Member | discord.User | None
    colour: LudoColour
    tokens: list[int] = field(default_factory=lambda: [YARD] * TOKENS_PER_PLAYER)

    @property
    def name(self) -> str:
        """The display name, safe to put inside bold text."""
        if self.user is None:
            return "Computer"
        return discord.utils.escape_mentions(discord.utils.escape_markdown(self.user.display_name))

    @property
    def mention(self) -> str:
        """Return the player label used in messages."""
        return f"{COMPUTER_EMOJI} Computer" if self.user is None else self.user.mention

    @property
    def is_computer(self) -> bool:
        """Whether this player is controlled by the game."""
        return self.user is None

    @property
    def finished(self) -> bool:
        """Whether all of this player's tokens are home."""
        return all(token == HOME for token in self.tokens)


class LudoGame:
    """Ludo game Cog.

    Tokens race around the board and into the centre. Roll a 6 to bring a token out of the yard,
    land on an opponent to send them back (star and start squares are safe), and roll the exact number
    to reach home. Sixes, captures and finishing a token give another roll.
    """

    def __init__(self, cog: Fun, context: commands.Context[Bot]) -> None:
        self.cog = cog
        self.ctx = context
        self.channel = self.ctx.channel
        self.state: Literal["booting", "waiting", "playing", "finished", "error", "starting", "roll", "choose"] = "booting"
        self.started = False
        self.author = self.ctx.author
        self.players: list[LudoPlayer] = []
        self.turn = 0  # index into self.players of the player whose turn it is
        self.six_streak = 0
        self.last_roll = 0
        self.movable: list[int] = []  # token slots that can move with the last roll
        self.board_message: discord.Message | None = None
        self.events: deque[str] = deque(maxlen=5)
        self._deadline = 0.0

    async def open_game(self) -> None:
        """Create a new Ludo game.

        Listen for reactions until players have joined, and the game has been started.
        """

        def startup_event_check(reaction_: discord.Reaction, user_: discord.User | discord.Member) -> bool:
            """Make sure that this reaction is what we want to operate on."""
            return all(
                (
                    reaction_.message.id == startup.id,  # discord.Reaction is on startup message
                    _key(reaction_.emoji) in STARTUP_KEYS,  # discord.Reaction is one of the startup emotes
                    user_.id != self.ctx.bot.user.id,  # discord.Reaction was not made by the bot
                )
            )

        assert self.ctx.guild is not None, "This command can only be used in a guild."
        if not self.channel.permissions_for(self.ctx.guild.me).manage_messages:
            raise commands.BotMissingPermissions(["manage_messages"])

        self._add_player(self.author)
        banner = await asyncio.to_thread(render_board_png, [])
        await self.channel.send(
            "**Ludo**: A new game is about to start!\n"
            f"Roll a **6** to bring a token out of the yard, then race all {TOKENS_PER_PLAYER} of your tokens "
            "around the board and into the centre. Land on an opponent to send their token back to the yard "
            "(stars and start squares are safe). You need the exact roll to get home. "
            f"Sixes, captures and finishing a token give you another roll. React with {COMPUTER_EMOJI} to add a computer opponent.",
            file=discord.File(io.BytesIO(banner), filename=BOARD_FILENAME),
        )
        startup = await self.channel.send(
            f"Press {JOIN_EMOJI} to join, {COMPUTER_EMOJI} to add a computer opponent, "
            f"and {START_EMOJI} to start the game ({MIN_PLAYERS}-{MAX_PLAYERS} players). "
            "Only the game author can add the computer."
        )
        for emoji in STARTUP_SCREEN_EMOJI:
            await startup.add_reaction(emoji)

        self.state = "waiting"

        while not self.started:
            try:
                reaction, user = await self.ctx.bot.wait_for("reaction_add", timeout=LOBBY_TIMEOUT, check=startup_event_check)
            except TimeoutError:
                await self.cancel_game()
                return

            key = _key(reaction.emoji)
            if key == JOIN_KEY:
                await self.player_join(user)
            elif key == COMPUTER_KEY:
                await self.add_computer(user)
            elif key == CANCEL_KEY:
                if user == self.author or (self._is_moderator(user) and self._get_player(user) is None):
                    await self.cancel_game()
                    return
                await self.player_leave(user)
            elif key == START_KEY and await self.start_game(user):
                self.started = True
                await startup.delete(delay=0)
                await self._play()
                return

            with contextlib.suppress(discord.HTTPException):
                await startup.remove_reaction(reaction.emoji, user)

    def _free_colour(self) -> LudoColour:
        """Return the first colour nobody is using."""
        taken = {player.colour for player in self.players}
        return next(colour for colour in SEAT_ORDER if colour not in taken)

    def _add_player(self, user: discord.User | discord.Member) -> LudoPlayer:
        """Add player to game."""
        player = LudoPlayer(user=user, colour=self._free_colour())
        self.players.append(player)
        return player

    async def add_computer(self, user: discord.User | discord.Member) -> None:
        """Add a computer opponent when the game author requests one."""
        if user != self.author:
            await self.channel.send(f"{user.mention} Only the author of the game can add a computer opponent.", delete_after=10)
            return
        if self.state != "waiting":
            await self.channel.send(f"{user.mention} You cannot add a computer opponent at this time.", delete_after=10)
            return
        if any(player.is_computer for player in self.players):
            await self.channel.send("**Ludo**: A computer opponent is already in the game.", delete_after=10)
            return
        if len(self.players) >= MAX_PLAYERS:
            await self.channel.send(f"{user.mention} The game is full!", delete_after=10)
            return

        player = LudoPlayer(user=None, colour=self._free_colour())
        self.players.append(player)
        await self.channel.send(
            f"**Ludo**: A computer opponent has joined as {player.colour.emoji} **{player.colour.name}**.",
            delete_after=10,
        )

    def _get_player(self, user: discord.User | discord.Member) -> LudoPlayer | None:
        """Return the player belonging to this user, if they're in the game."""
        return next((player for player in self.players if player.user is not None and player.user.id == user.id), None)

    async def player_join(self, user: discord.User | discord.Member) -> None:
        """Handle players joining the game.

        Prevent player joining if they have already joined, if the game is full, or if the game is
        not in a waiting state.
        """
        if self._get_player(user) is not None:
            await self.channel.send(f"{user.mention} You are already in the game.", delete_after=10)
            return
        if self.state != "waiting":
            await self.channel.send(f"{user.mention} You cannot join at this time.", delete_after=10)
            return
        if len(self.players) >= MAX_PLAYERS:
            await self.channel.send(f"{user.mention} The game is full!", delete_after=10)
            return

        player = self._add_player(user)
        await self.channel.send(
            f"**Ludo**: {user.mention} has joined the game as {player.colour.emoji} **{player.colour.name}**.\n"
            f"There are now {len(self.players)} players in the game.",
            delete_after=10,
        )

    async def start_game(self, user: discord.User | discord.Member) -> bool:
        """Allow the game author to begin the game.

        Returns whether the game was started. The game cannot be started if the game isn't in a waiting
        state, or if there aren't enough players.
        """
        if user != self.author:
            await self.channel.send(f"{user.mention} Only the author of the game can start it.", delete_after=10)
            return False

        if self.state != "waiting":
            await self.channel.send(f"{user.mention} The game cannot be started at this time.", delete_after=10)
            return False

        if len(self.players) < MIN_PLAYERS:
            await self.channel.send(
                f"{user.mention} At least {MIN_PLAYERS} players are needed to start the game.",
                delete_after=10,
            )
            return False

        self.state = "starting"
        self.players.sort(key=lambda player: player.colour.order)  # turns are played clockwise
        roster = "\n".join(f"{player.colour.emoji} {player.mention}" for player in self.players)
        await self.channel.send(f"**Ludo**: The game is starting!\nPlayers (in turn order):\n{roster}")
        return True

    async def player_leave(self, user: discord.User | discord.Member, *, reason: str = "has left the game") -> bool:
        """Handle players leaving the game.

        Leaving is prevented if the user wasn't part of the game.
        If only one player is left after somebody leaves a running game, they win by default. In this case,
        a sentinel boolean is returned True to show that the game is over.
        """
        player = self._get_player(user)
        if player is None:
            await self.channel.send(f"{user.mention} You are not in the match.", delete_after=10)
            return False

        index = self.players.index(player)
        self.players.pop(index)
        await self.channel.send(f"**Ludo**: {user.mention} {reason}.", delete_after=10)

        if self.state == "waiting":
            return False

        if len(self.players) == 1:
            await self._announce_winner(self.players[0], by_default=True)
            return True

        self.events.append(f"{player.colour.emoji} **{player.name}** {reason}.")
        if index < self.turn:
            self.turn -= 1
        elif index == self.turn:
            self.turn %= len(self.players)
            self.six_streak = 0
            self._begin_roll()
        await self._refresh_board()
        return False

    async def cancel_game(self) -> None:
        """Cancel the running game."""
        await self.channel.send("**Ludo**: Game has been canceled.")
        await self._clear_reactions()
        self._destruct()

    async def _announce_winner(self, winner: LudoPlayer, *, by_default: bool = False) -> None:
        """Show the final board, announce the winner and clean up."""
        self.state = "finished"
        await self._refresh_board()
        if by_default:
            message = f"{winner.colour.emoji} {winner.mention} is the last player standing and wins the game!"
        else:
            message = f"{winner.colour.emoji} {winner.mention} has won the game!"
        await self.channel.send(f"**Ludo**: {message} :tada:")
        await self._clear_reactions()
        self._destruct()

    async def _clear_reactions(self) -> None:
        """Remove the controls from the board message."""
        if self.board_message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.board_message.clear_reactions()

    def _destruct(self) -> None:
        """Clean up the finished game object."""
        self.state = "finished"
        self.cog.active_ludo_game.pop(self.channel.id, None)

    async def _play(self) -> None:
        """Run the game until somebody wins, everybody leaves, or the game is canceled."""
        self.turn = 0
        self.six_streak = 0
        self._begin_roll()
        await self._refresh_board()

        loop = asyncio.get_running_loop()
        while self.state != "finished":
            current = self.players[self.turn]
            if current.is_computer:
                await asyncio.sleep(1)
                await self._roll(current)
                continue

            try:
                reaction, user = await self.ctx.bot.wait_for(
                    "reaction_add",
                    timeout=max(self._deadline - loop.time(), 0.1),
                    check=self._game_event_check,
                )
            except TimeoutError:
                idle = self.players[self.turn]
                if idle.user is not None:
                    await self.player_leave(idle.user, reason="took too long and has been removed from the game")
                continue

            with contextlib.suppress(discord.HTTPException):
                await reaction.message.remove_reaction(reaction.emoji, user)
            await self._handle_reaction(_key(reaction.emoji), user)

    def _choose_computer_token(self, player: LudoPlayer, roll: int, movable: list[int]) -> int:
        """Choose a legal move, preferring finishes, captures, and advancing tokens."""
        scored_moves = []
        for slot in movable:
            old = player.tokens[slot]
            new = 0 if old == YARD else old + roll
            score = new
            if new == HOME:
                score += 1000

            index = track_index(player.colour, new)
            if index is not None and index not in SAFE_TRACK_INDICES:
                captures = sum(
                    track_index(other.colour, progress) == index for other in self.players if other is not player for progress in other.tokens
                )
                score += captures * 100

            if old == YARD:
                score += 10
            scored_moves.append((score, slot))

        best_score = max(score for score, _ in scored_moves)
        return random.choice([slot for score, slot in scored_moves if score == best_score])

    def _game_event_check(self, reaction: discord.Reaction, user: discord.User | discord.Member) -> bool:
        """Make sure that this reaction is what we want to operate on."""
        return all(
            (
                self.board_message is not None,
                reaction.message.id == getattr(self.board_message, "id", None),
                _key(reaction.emoji) in GAME_KEYS,
                user.id != self.ctx.bot.user.id,
            )
        )

    async def _handle_reaction(self, key: str, user: discord.User | discord.Member) -> None:
        """React to a button press on the board message."""
        player = self._get_player(user)

        if key == CANCEL_KEY:
            if player is None:
                if self._is_moderator(user):
                    await self.cancel_game()
                return
            await self.player_leave(user)
            return

        if player is None:
            await self.channel.send(f"{user.mention} You are not in the match.", delete_after=10)
            return

        current = self.players[self.turn]
        if player is not current:
            await self.channel.send(f"{user.mention} It's not your turn.", delete_after=5)
            return

        if self.state == "roll" and key == ROLL_KEY:
            await self._roll(current)
        elif self.state == "choose" and key in TOKEN_SLOTS:
            await self._choose(current, TOKEN_SLOTS[key])

    def _begin_roll(self) -> None:
        """Wait for the current player to roll the die."""
        self.state = "roll"
        self.movable = []
        self._reset_deadline()

    def _reset_deadline(self) -> None:
        """Give the current player a fresh amount of time to act."""
        self._deadline = asyncio.get_running_loop().time() + TURN_TIMEOUT

    async def _roll(self, player: LudoPlayer) -> None:
        """Handle the player's roll."""
        roll = random.randint(1, 6)
        self.last_roll = roll
        die = DICE_FACES[roll - 1]
        who = f"{player.colour.emoji} **{player.name}**"
        self.six_streak = self.six_streak + 1 if roll == 6 else 0  # noqa: PLR2004

        if self.six_streak >= MAX_CONSECUTIVE_SIXES:
            self.events.append(f"{who} rolled {die} and that's {MAX_CONSECUTIVE_SIXES} sixes in a row, the turn is lost!")
            await self._end_turn(extra_turn=False)
            return

        movable = self._movable_tokens(player, roll)
        if not movable:
            self.events.append(f"{who} rolled {die} but has no legal move.")
            await self._end_turn(extra_turn=False)
            return

        self.movable = movable
        if player.is_computer:
            await self._move_token(player, self._choose_computer_token(player, roll, movable), roll)
            return
        if len({player.tokens[slot] for slot in movable}) == 1:
            # Every legal move is the same move (e.g. several tokens in the yard), no need to ask
            await self._move_token(player, movable[0], roll)
            return

        self.state = "choose"
        self._reset_deadline()
        await self._refresh_board()

    async def _choose(self, player: LudoPlayer, slot: int) -> None:
        """Handle the player choosing which token to move."""
        if slot not in self.movable:
            await self.channel.send(
                f"{player.mention} Token **{slot + 1}** can't move with that roll.",
                delete_after=5,
            )
            return
        await self._move_token(player, slot, self.last_roll)

    @staticmethod
    def _movable_tokens(player: LudoPlayer, roll: int) -> list[int]:
        """Return the slots of every token of the player that can legally move."""
        movable = []
        for slot, progress in enumerate(player.tokens):
            if progress == HOME:
                continue
            if progress == YARD:
                if roll == 6:  # noqa: PLR2004
                    movable.append(slot)
            elif progress + roll <= HOME:  # you need the exact roll to land on home
                movable.append(slot)
        return movable

    def _capture(self, player: LudoPlayer, progress: int) -> list[tuple[LudoPlayer, int]]:
        """Send every opponent token on the square this token landed on back to the yard."""
        index = track_index(player.colour, progress)
        if index is None or index in SAFE_TRACK_INDICES:
            return []

        captured = []
        for other in self.players:
            if other is player:
                continue
            for slot, other_progress in enumerate(other.tokens):
                if track_index(other.colour, other_progress) == index:
                    other.tokens[slot] = YARD
                    captured.append((other, slot))
        return captured

    async def _move_token(self, player: LudoPlayer, slot: int, roll: int) -> None:
        """Move one of the player's tokens and handle captures, bonus turns and winning."""
        old = player.tokens[slot]
        new = 0 if old == YARD else old + roll
        player.tokens[slot] = new
        self.movable = []

        if old == YARD:
            action = f"brought token **{slot + 1}** out of the yard"
        elif new == HOME:
            action = f"got token **{slot + 1}** home \N{CHEQUERED FLAG}"
        else:
            action = f"moved token **{slot + 1}** forward"

        captured = self._capture(player, new)
        for victim, victim_slot in captured:
            action += f", sending {victim.colour.emoji} **{victim.name}**'s token **{victim_slot + 1}** back to the yard"

        if player.finished:
            self.events.append(f"{player.colour.emoji} **{player.name}** rolled {DICE_FACES[roll - 1]} and {action}!")
            await self._announce_winner(player)
            return

        extra_turn = roll == 6 or bool(captured) or new == HOME  # noqa: PLR2004
        suffix = " Rolls again!" if extra_turn else ""
        self.events.append(f"{player.colour.emoji} **{player.name}** rolled {DICE_FACES[roll - 1]} and {action}.{suffix}")
        await self._end_turn(extra_turn=extra_turn)

    async def _end_turn(self, *, extra_turn: bool) -> None:
        """Pass the dice to the next player (or let the same player roll again) and redraw the board."""
        if not extra_turn:
            self.turn = (self.turn + 1) % len(self.players)
            self.six_streak = 0
        self._begin_roll()
        await self._refresh_board()

    async def _refresh_board(self) -> None:
        """Redraw the board and the status text, posting the board message first if it doesn't exist."""
        highlight = None
        if self.state == "choose":
            highlight = (self.players[self.turn].colour, frozenset(self.movable))
        snapshot = [(player.colour, tuple(player.tokens)) for player in self.players]
        png = await asyncio.to_thread(render_board_png, snapshot, highlight)
        content = self._status_text()

        if self.board_message is not None:
            try:
                await self.board_message.edit(
                    content=content,
                    attachments=[discord.File(io.BytesIO(png), filename=BOARD_FILENAME)],
                )
            except discord.NotFound:
                self.board_message = None  # somebody deleted the board, post a fresh one below
            else:
                return

        self.board_message = await self.channel.send(content, file=discord.File(io.BytesIO(png), filename=BOARD_FILENAME))
        for emoji in GAME_SCREEN_EMOJI:
            await self.board_message.add_reaction(emoji)

    def _status_text(self) -> str:
        """Build the text shown above the board: scores, recent events and what to do next."""
        running = self.state in {"roll", "choose"}
        lines = ["**Ludo**"]
        for index, player in enumerate(self.players):
            home = sum(token == HOME for token in player.tokens)
            yard = sum(token == YARD for token in player.tokens)
            marker = "\N{WHITE RIGHT POINTING BACKHAND INDEX}" if running and index == self.turn else "\N{WHITE SMALL SQUARE}"
            lines.append(f"{marker} {player.colour.emoji} **{player.name}**: \N{CHEQUERED FLAG} {home}/{TOKENS_PER_PLAYER} home, {yard} in yard")

        if self.events:
            lines.append("")
            lines.extend(f"> {event}" for event in self.events)

        lines.append("")
        if self.state == "roll":
            current = self.players[self.turn]
            if current.is_computer:
                lines.append(f"{current.mention} is thinking...")
            else:
                lines.append(f"{current.mention} it's your turn! React with {ROLL_EMOJI} to roll the dice.")
        elif self.state == "choose":
            current = self.players[self.turn]
            options = " ".join(TOKEN_EMOJI[slot] for slot in self.movable)
            lines.append(
                f"{current.mention} you rolled {DICE_FACES[self.last_roll - 1]} **{self.last_roll}**! "
                f"React with {options} to choose the token to move."
            )
        else:
            lines.append("**Game over!**")

        if running:
            lines.append(f"-# {CANCEL_EMOJI} leaves the game. Idle players are removed after {TURN_TIMEOUT // 60} minutes.")
        return "\n".join(lines)

    @staticmethod
    def _is_moderator(user: discord.Member | discord.User) -> bool:
        """Return True if the user is a Moderator."""
        if isinstance(user, discord.User):
            return False

        return user.guild_permissions.administrator
