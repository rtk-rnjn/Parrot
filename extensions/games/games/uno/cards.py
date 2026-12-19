# extensions/games/games/uno/cards.py

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .enums import CardType, Color

_SLOTS: Final = (*map(str, range(10)), "plus_2", "reverse", "skip")
_COLOR_IDS: Final = {
    "red": (
        1004449477068869713, 1004449477999992915, 1004449479430262925, 1004449481997172828, 1004449483104465057,
        1004449484639588402, 1004449485642022933, 1004449486501851246, 1004449487776911400, 1004449489580458085,
        1004449490373197855, 1004449491434344528, 1004449492243853443,
    ),
    "yellow": (
        1004449493170786384, 1004449494206779483, 1004449495083384863, 1004449496320708668, 1004449497486741566,
        1004449498703069184, 1004449499558723595, 1004449501026713742, 1004449502280818758, 1004449503765594263,
        1004449504919044136, 1004449506122793000, 1004449507523690587,
    ),
    "blue": (
        1004449508698116157, 1004449510031892631, 1004449511034343544, 1004449512179376209, 1004449512888225834,
        1004449514167472168, 1004449515480289410, 1004449516499501086, 1004449517338370160, 1004449518437281822,
        1004449519385202778, 1004449520291160135, 1004449521234890795,
    ),
    "green": (
        1004449522136653844, 1004449523046821889, 1004449524502233149, 1004449525483704410, 1004449526523891785,
        1004449527576658052, 1004449528507801600, 1004449529438949376, 1004449530386854003, 1004449531565453413,
        1004449532601454653, 1004619745322094662, 1004619620805771294,
    ),
}  # fmt: skip
_EMOJI_IDS: Final = {f"{color}_{slot}": emoji_id for color, ids in _COLOR_IDS.items() for slot, emoji_id in zip(_SLOTS, ids, strict=True)} | {
    "wild_wild": 1004620353349357597,
    "wild_plus_4": 1004620536346857502,
}
_ANIMATED: Final = {"green_reverse", "green_skip", "wild_wild", "wild_plus_4"}


@dataclass(unsafe_hash=True, kw_only=True, slots=True)
class Card:
    color: Color
    type: CardType = CardType.number
    value: int | None = None

    def __repr__(self) -> str:
        return f"<Card color={self.color.name} type={self.type.name} value={self.value}>"

    @property
    def _emoji_name(self) -> str:
        if self.is_wild():
            return f"wild_{self.type.name}"
        return f"{self.color.name}_{self.value if self.type is CardType.number else self.type.name}"

    @property
    def emoji(self) -> str:
        name = self._emoji_name
        return f"<{'a' if name in _ANIMATED else ''}:{name}:{_EMOJI_IDS[name]}>"

    @property
    def image_url(self) -> str:
        return f"https://cdn.discordapp.com/emojis/{_EMOJI_IDS[self._emoji_name]}.png?v=1"

    def is_wild(self) -> bool:
        return self.type in (CardType.wild, CardType.plus_4)

    def match(self, other: Card, /) -> bool:
        return other.color is self.color or other.is_wild() or self.stackable_with(other)

    def stackable_with(self, other: Card, /) -> bool:
        return self.type is other.type and (self.type is not CardType.number or self.value == other.value)


cards: Final = [
    card
    for color in (Color.red, Color.yellow, Color.blue, Color.green)
    for card in (
        Card(color=color, value=0),
        *(Card(color=color, value=value) for value in range(1, 10) for _ in range(2)),
        *(Card(color=color, type=type_) for type_ in (CardType.plus_2, CardType.reverse, CardType.skip) for _ in range(2)),
    )
] + [Card(color=Color.wild, type=type_) for type_ in (CardType.wild, CardType.plus_4) for _ in range(4)]


def create_deck():
    return cards.copy()
