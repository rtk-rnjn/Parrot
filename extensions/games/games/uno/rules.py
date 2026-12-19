# extensions/games/games/uno/rules.py

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import NamedTuple


@dataclass
class RuleSet:
    stacking: bool = True
    reverse_stacking: bool = True
    skip_stacking: bool = True
    progressive: bool = True
    multiple_draw: bool = False
    no_u: bool = False
    jump_in: bool = False
    seven_o: bool = False
    force_play: bool = False
    draw_until_playable: bool = False
    penalty_uno: bool = True

    def enabled(self) -> list[str]:
        return [f.name for f in fields(self) if getattr(self, f.name)]


class RuleChoice(NamedTuple):
    name: str
    description: str = "No description provided."


RULE_CHOICES: dict[str, RuleChoice] = {
    "stacking": RuleChoice(
        "Stacking",
        "Play several identical cards at once (same number, +2, Wild or +4).",
    ),
    "reverse_stacking": RuleChoice(
        "Reverse Stacking",
        "Play several Reverse cards at once (an odd number flips the direction).",
    ),
    "skip_stacking": RuleChoice(
        "Skip Stacking",
        "Play several Skip cards at once; each one skips another player.",
    ),
    "progressive": RuleChoice(
        "Progressive",
        "Answer a draw card with another draw card; the penalty keeps growing.",
    ),
    "multiple_draw": RuleChoice(
        "Matching Draws Only",
        "With Progressive: +2 only stacks on +2 and +4 only on +4.",
    ),
    "no_u": RuleChoice(
        "No U",
        "Answer a draw card with a Reverse to bounce the penalty back at the attacker.",
    ),
    "jump_in": RuleChoice(
        "Jump In",
        "Play an identical card (same colour and number) even when it isn't your turn.",
    ),
    "seven_o": RuleChoice(
        "Seven-O",
        "Play a 7 to swap hands with someone. Play a 0 and everyone passes their hand on.",
    ),
    "force_play": RuleChoice(
        "Force Play",
        "You can't draw while you are holding a playable card.",
    ),
    "draw_until_playable": RuleChoice(
        "Draw Until Playable",
        "When you draw voluntarily, keep drawing until you get a card you can play.",
    ),
    "penalty_uno": RuleChoice(
        "UNO Penalty",
        "Players who forget to say UNO can be called out and draw 2 cards.",
    ),
}
