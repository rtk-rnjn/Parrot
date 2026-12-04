# core/constants.py

import enum
import re
from typing import Final

import discord

__all__ = (
    "CARDS_EMOJIS_MAP",
    "CARD_BACK_EMOJI",
    "ERROR_REPLIES",
    "INVITE_RE",
    "LINKS_RE",
    "NEGATIVE_REPLIES",
    "POSITIVE_REPLIES",
    "Day",
    "Month",
)

ERROR_REPLIES: Final[list[str]] = [
    "Please don't do that.",
    "Action prohibited.",
    "Request denied.",
    "Do not repeat that action.",
    "Invalid action detected.",
    "Operation failed.",
    "Application bot.exe will be closed.",
    "Kernel Panic! *Kernel runs around in panic*",
    "Error 418. Bot is a teapot.",
    "System error.",
    "Unacceptable input detected.",
]

NEGATIVE_REPLIES: Final[list[str]] = [
    "Noooooo!!",
    "Nope.",
    "Request denied.",
    "Negative.",
    "Operation not permitted.",
    "Out of the question.",
    "Huh? No.",
    "Nah.",
    "Naw.",
    "Not likely.",
    "No way, Jos\N{LATIN SMALL LETTER E WITH ACUTE}.",
    "Not in a million years.",
    "Request cannot be fulfilled.",
    "Certainly not.",
    "NEGATORY.",
    "Nuh-uh.",
    "Not in this system.",
]

POSITIVE_REPLIES: Final[list[str]] = [
    "Yep.",
    "Absolutely!",
    "Can do!",
    "Affirmative!",
    "Yeah okay.",
    "Sure.",
    "Sure thing!",
    "Request approved.",
    "Okay.",
    "No problem.",
    "Acknowledged.",
    "Alright.",
    "Confirmed!",
    "ROGER THAT",
    "Of course!",
    "Aye aye, cap'n!",
    "Permission granted.",
]


LINKS_RE: re.Pattern[str] = re.compile(
    r"((http|https)\:\/\/)?[a-zA-Z0-9\.\/\?\:@\-_=#]+\.([a-zA-Z]){2,6}([a-zA-Z0-9\.\&\/\?\:@\-_=#])*",
    flags=re.IGNORECASE,
)

INVITE_RE: re.Pattern[str] = re.compile(
    r"(?<![\w-])(?:discord\.gg|discord(?:app)?\.com/invite|dsc\.gg|discord\.me|discord\.io|discord\.li)/[\w-]+",
    re.IGNORECASE,
)


# fmt: off
class Month(enum.IntEnum):
    JANUARY = 1
    FEBRUARY    = 2
    MARCH   = 3
    APRIL   = 4
    MAY     = 5
    JUNE    = 6
    JULY    = 7
    AUGUST  = 8
    SEPTEMBER   = 9
    OCTOBER     = 10
    NOVEMBER    = 11
    DECEMBER    = 12

    def __str__(self) -> str:
        return self.name.title()


class Day(enum.IntEnum):
    ONE     = 1
    TWO     = 2
    THREE   = 3
    FOUR    = 4
    FIVE    = 5
    SIX     = 6
    SEVEN   = 7
    EIGHT   = 8
    NINE    = 9
    TEN     = 10
    ELEVEN  = 11
    TWELVE  = 12
    THIRTHEEN   = 13
    FOURTEEN    = 14
    FIFTEEN     = 15
    SIXTEEN     = 16
    SEVENTEEN   = 17
    EIGHTEEN    = 18
    NINETEEN    = 19
    TWENTY      = 20
    TWENTY_ONE  = 21
    TWENTY_TWO  = 22
    TWENTY_THREE    = 23
    TWENTY_FOUR     = 24
    TWENTY_FIVE     = 25
    TWENTY_SIX      = 26
    TWENTY_SEVEN    = 27
    TWENTY_EIGHT    = 28
    TWENTY_NINE = 29
    THIRTY      = 30
    THIRTY_ONE  = 31

    def __str__(self) -> str:
        return self.name.replace("_", " ").title()


CARDS_EMOJIS_MAP: Final[dict[str, discord.PartialEmoji]] = {
    "0C": discord.PartialEmoji(name="0C", id=1137283528640434196),
    "0D": discord.PartialEmoji(name="0D", id=1137283545224724531),
    "0H": discord.PartialEmoji(name="0H", id=1137283484742852628),
    "0S": discord.PartialEmoji(name="0S", id=1137283517777186848),
    "2C": discord.PartialEmoji(name="2C", id=1137283494985334785),
    "2D": discord.PartialEmoji(name="2D", id=1137283504590295060),
    "2H": discord.PartialEmoji(name="2H", id=1137283540053143572),
    "2S": discord.PartialEmoji(name="2S", id=1137283532427898991),
    "3C": discord.PartialEmoji(name="3C", id=1137283515994603570),
    "3D": discord.PartialEmoji(name="3D", id=1137283482129813644),
    "3H": discord.PartialEmoji(name="3H", id=1137283535116451880),
    "3S": discord.PartialEmoji(name="3S", id=1137283559200129065),
    "4C": discord.PartialEmoji(name="4C", id=1137283487179739196),
    "4D": discord.PartialEmoji(name="4D", id=1137283542586503198),
    "4H": discord.PartialEmoji(name="4H", id=1137283578267455621),
    "4S": discord.PartialEmoji(name="4S", id=1137283530049736824),
    "5C": discord.PartialEmoji(name="5C", id=1137283523468865576),
    "5D": discord.PartialEmoji(name="5D", id=1137283556331237457),
    "5H": discord.PartialEmoji(name="5H", id=1137283462399799336),
    "5S": discord.PartialEmoji(name="5S", id=1137283554938736761),
    "6C": discord.PartialEmoji(name="6C", id=1137283450253082654),
    "6D": discord.PartialEmoji(name="6D", id=1137283477000167454),
    "6H": discord.PartialEmoji(name="6H", id=1137283489557913681),
    "6S": discord.PartialEmoji(name="6S", id=1137283464870248469),
    "7C": discord.PartialEmoji(name="7C", id=1137283575318843425),
    "7D": discord.PartialEmoji(name="7D", id=1137283474269687878),
    "7H": discord.PartialEmoji(name="7H", id=1137283510114193419),
    "7S": discord.PartialEmoji(name="7S", id=1137283478879211531),
    "8C": discord.PartialEmoji(name="8C", id=1137283459774161006),
    "8D": discord.PartialEmoji(name="8D", id=1137283566527594538),
    "8H": discord.PartialEmoji(name="8H", id=1137283507752800306),
    "8S": discord.PartialEmoji(name="8S", id=1137283521166180422),
    "9C": discord.PartialEmoji(name="9C", id=1137283565172838490),
    "9H": discord.PartialEmoji(name="9H", id=1137402224507617340),
    "9D": discord.PartialEmoji(name="9D", id=1137283471753084978),
    "9S": discord.PartialEmoji(name="9S", id=1137283569425842246),
    "AC": discord.PartialEmoji(name="AC", id=1137283549721014273),
    "AD": discord.PartialEmoji(name="AD", id=1137283537750462568),
    "AH": discord.PartialEmoji(name="AH", id=1137283453080051742),
    "AS": discord.PartialEmoji(name="AS", id=1137403003918372884),
    "JC": discord.PartialEmoji(name="JC", id=1137283581262188564),
    "JD": discord.PartialEmoji(name="JD", id=1137283526711058443),
    "JH": discord.PartialEmoji(name="JH", id=1137283562417160192),
    "JS": discord.PartialEmoji(name="JS", id=1137283468494127114),
    "KC": discord.PartialEmoji(name="KC", id=1137283513259937863),
    "KD": discord.PartialEmoji(name="KD", id=1137283573569818694),
    "KH": discord.PartialEmoji(name="KH", id=1137283456825557032),
    "KS": discord.PartialEmoji(name="KS", id=1137283552577327205),
    "QC": discord.PartialEmoji(name="QC", id=1137283502178566146),
    "QD": discord.PartialEmoji(name="QD", id=1137283498495971442),
    "QH": discord.PartialEmoji(name="QH", id=1137283548622106775),
    "QS": discord.PartialEmoji(name="QS", id=1137283492619767818),
}
CARD_BACK_EMOJI: Final[discord.PartialEmoji] = discord.PartialEmoji(name="CARD_BACK", id=1143090855910051851)

CHESS_EMOJIS = {
    "white_pawn_on_white"   : discord.PartialEmoji(name="white_pawn_on_white", id=1578113282407923782),
    "white_rook_on_white"   : discord.PartialEmoji(name="white_rook_on_white", id=1578113287080640583),
    "white_bishop_on_white" : discord.PartialEmoji(name="white_bishop_on_white", id=1578113291765686413),
    "white_queen_on_white"  : discord.PartialEmoji(name="white_queen_on_white", id=1578113296383475822),
    "white_king_on_white"   : discord.PartialEmoji(name="white_king_on_white", id=1578113300929974393),
    "white_knight_on_white" : discord.PartialEmoji(name="white_knight_on_white", id=1578113305925648396),
    "white_pawn_on_black"   : discord.PartialEmoji(name="white_pawn_on_black", id=1578113311118065715),
    "white_rook_on_black"   : discord.PartialEmoji(name="white_rook_on_black", id=1578113315685671002),
    "white_bishop_on_black" : discord.PartialEmoji(name="white_bishop_on_black", id=1578113320211320852),
    "white_queen_on_black"  : discord.PartialEmoji(name="white_queen_on_black", id=1578113324875387114),
    "white_king_on_black"   : discord.PartialEmoji(name="white_king_on_black", id=1578113329505767506),
    "white_knight_on_black" : discord.PartialEmoji(name="white_knight_on_black", id=1578113334236938350),
    "black_pawn_on_white"   : discord.PartialEmoji(name="black_pawn_on_white", id=1578113339060392096),
    "black_rook_on_white"   : discord.PartialEmoji(name="black_rook_on_white", id=1578113343959470186),
    "black_bishop_on_white" : discord.PartialEmoji(name="black_bishop_on_white", id=1578113348686585946),
    "black_queen_on_white"  : discord.PartialEmoji(name="black_queen_on_white", id=1578113353350521066),
    "black_king_on_white"   : discord.PartialEmoji(name="black_king_on_white", id=1578113359251775642),
    "black_knight_on_white" : discord.PartialEmoji(name="black_knight_on_white", id=1578113364947898369),
    "black_pawn_on_black"   : discord.PartialEmoji(name="black_pawn_on_black", id=1578113369771086046),
    "black_rook_on_black"   : discord.PartialEmoji(name="black_rook_on_black", id=1578113374234087577),
    "black_bishop_on_black" : discord.PartialEmoji(name="black_bishop_on_black", id=1578113379145351278),
    "black_queen_on_black"  : discord.PartialEmoji(name="black_queen_on_black", id=1578113384082055189),
    "black_king_on_black"   : discord.PartialEmoji(name="black_king_on_black", id=1578113388758700194),
    "black_knight_on_black" : discord.PartialEmoji(name="black_knight_on_black", id=1578113393192075364),
}
# fmt: off
