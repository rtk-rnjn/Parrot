"""Rule definitions for the UNO game.

How the rules fit together
--------------------------
Several rules touch the same part of the game, so here is exactly what each
one means and how they combine.

Playing several cards at once ("multi-play")
    stacking          numbers (same value), +2, Wild and +4
    reverse_stacking  Reverse cards (an odd number flips the direction)
    skip_stacking     Skip cards (each one skips one more player)
    These are three independent switches. Each one only controls whether
    cards of *that kind* can be played together in a single turn.

Answering a pending draw penalty (after a +2 / +4)
    progressive       you may answer with another draw card instead of drawing
    multiple_draw     (needs progressive) only matching draw types stack:
                      +2 on +2, +4 on +4. When off, any draw card answers any
                      draw card.
    no_u              you may answer with a Reverse (it must still match the
                      colour) and the penalty bounces back to the attacker.
    With none of these on, the next player simply has to draw.

Drawing voluntarily (no penalty pending)
    force_play            you can't draw while you hold a playable card
    draw_until_playable   you keep drawing until you get a playable card
    Neither rule changes how a draw *penalty* is taken, and force_play never
    forces you to stack onto a penalty. If both are on, the card you end up
    drawing must be played.

Other
    penalty_uno   forgetting to say UNO can be called out for a 2 card penalty
    jump_in       an identical non-wild card can be played out of turn
    seven_o       7 swaps hands with a player of your choice, 0 rotates every
                  hand in the direction of play (neither triggers if the card
                  was your last one, you just win)
"""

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


# Discord limits select-option descriptions to 100 characters.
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
