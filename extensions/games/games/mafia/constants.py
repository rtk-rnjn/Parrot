# extensions/games/games/mafia/constants.py

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class ModeratorStory:
    title: str
    opening: str
    dawn: str
    discussion: str
    voting: str
    nightfall: str


MODERATOR_STORIES: Final[tuple[ModeratorStory, ...]] = (
    ModeratorStory(
        "Fog over Greyharbor",
        "Fog rolls into Greyharbor and seals the old port. By sunrise, every familiar face is a possible stranger.",
        "The harbor bells ring through the fog. The town gathers beneath the lighthouse to count who made it back.",
        "Rain taps against the lighthouse windows. Every pause in the conversation sounds like an answer.",
        "The harbor council calls for a decision. One name must be put to the town.",
        "The lighthouse goes dark. Somewhere beyond the breakwater, a door opens.",
    ),
    ModeratorStory(
        "The Last Train from Bellweather",
        "The last train stops between stations. The doors open onto an empty platform, though nobody remembers leaving the carriage.",
        "At first light, the conductor checks every seat. One ticket is still warm, and one passenger is missing.",
        "The carriage lights flicker as the survivors compare what they heard in the night.",
        "The station clock strikes. The passengers must decide who will leave the train.",
        "The train lurches forward into the dark, carrying the unanswered questions with it.",
    ),
    ModeratorStory(
        "A Shadow in the Glasshouse",
        "A storm traps the guests inside the glasshouse. Rain blurs every window until the garden looks like a maze.",
        "The groundskeeper unlocks the doors at dawn. A trail of broken glass leads back toward the sleeping quarters.",
        "The guests circle the long table, watching reflections as carefully as one another.",
        "The caretaker places the guest book on the table. The group must choose whose name to cross out.",
        "The storm gathers again, and the glasshouse throws every shadow back at its owner.",
    ),
)

BOT_DISCUSSION_FOCI: Final[tuple[tuple[str, str, str], ...]] = (
    ("evidence", "Follow the night evidence", "the clues left by the night"),
    ("votes", "Revisit voting patterns", "the pattern of yesterday's votes"),
    ("quiet", "Question the quiet players", "who has said the least so far"),
)

BOT_NAMES: Final[tuple[str, ...]] = (
    "Mina",
    "Dex",
    "Pip",
    "Rook",
    "Nova",
    "Ash",
    "Juno",
    "Kit",
    "Moss",
    "Sol",
    "Echo",
    "Vale",
    "Clover",
    "Rune",
)
BOT_EMOJI: Final[str] = "\N{ROBOT FACE}"

TUTORIAL_PAGES: Final[tuple[tuple[str, str], ...]] = (
    (
        "\N{PERFORMING ARTS} Welcome to Mafia",
        (
            "Mafia is a social deduction game. Some players secretly belong to the Mafia; everyone else tries to discover them. "
            "Your role and private results are visible only to you.\n\n"
            "No friends online? Use `/mafia solo` and the bots will fill every other seat."
        ),
    ),
    (
        "\N{CITYSCAPE}\N{VARIATION SELECTOR-16} The Town Team",
        (
            "Town roles work together to find the Mafia. Villagers use discussion and votes; Detectives investigate, "
            "Doctors protect, and other special roles may act at night."
        ),
    ),
    (
        "\N{MAN IN BUSINESS SUIT LEVITATING}\N{VARIATION SELECTOR-16} The Mafia Team",
        (
            "Mafia players know their own team (it is listed on your role panel) and submit a shared night target. "
            "The Godfather appears Town to the Detective. The Consigliere learns a target's exact role."
        ),
    ),
    (
        "\N{CRYSTAL BALL} Neutral Roles",
        (
            "Neutrals have personal goals. The Jester wants the Town to execute them by vote; the Serial Killer aims to be "
            "the last non-Survivor; the Survivor wins with the ending faction."
        ),
    ),
    (
        "\N{FLOWER PLAYING CARDS} Role Assignment",
        (
            "When the host starts the lobby, the bot privately assigns a balanced set of roles. If DMs are closed, press "
            "**My Role** on the game panel or use `mafia role` for a private role panel. No one else can see your role there."
        ),
    ),
    (
        "\N{CRESCENT MOON} The Night Phase",
        (
            "Players with a night ability press **Night Action** and privately choose a living target before the timer ends. "
            "Actions resolve together. A Doctor may prevent an attack; a Bodyguard may intercept one and die instead. "
            "The night ends early once everybody has acted."
        ),
    ),
    (
        "\N{BLACK SUN WITH RAYS}\N{VARIATION SELECTOR-16} The Day Phase",
        (
            "The bot reports who was eliminated, according to the game's role-reveal setting. Discuss the public information, "
            "share suspicions, and defend yourself. Dead players cannot vote or act. Living players can press **Skip Discussion**; "
            "once a majority of the living humans agree, voting starts immediately."
        ),
    ),
    (
        "\N{SPEECH BALLOON} Discussion",
        (
            "Use the game channel to reason together. Private role results are yours to share or keep secret. "
            "The bot never publishes night choices or investigation results."
        ),
    ),
    (
        "\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16} Voting",
        (
            "Each living player can vote for one living player or abstain. Votes are anonymous by default and can be changed "
            "until voting closes. A tie means no one is executed."
        ),
    ),
    (
        "\N{SCALES}\N{VARIATION SELECTOR-16} Elimination",
        (
            "A night attack or public execution removes a player from play. Eliminated players cannot vote or use abilities; "
            "they can watch but should avoid sharing confidential information."
        ),
    ),
    (
        "\N{TROPHY} Win Conditions",
        (
            "Town wins when no Mafia or Serial Killer remains. Mafia wins at parity with all other living players. "
            "The Serial Killer can win as the last non-Survivor; a publicly executed Jester wins immediately."
        ),
    ),
    (
        "\N{ROBOT FACE} Playing Solo with Bots",
        (
            "Use `mafia solo [players]` to start instantly with bots in every other seat, or press **Start** in a small lobby "
            "and the host's lobby is topped up to the minimum with bots. The host can also add or remove bots with the "
            "**+ Bot** / **- Bot** buttons. Bots play every role, follow their team's goals, coordinate (Mafia bots wait for "
            "a human teammate), vote and debate one another during the day. In solo games, choose a discussion focus from "
            "the game panel to guide their deterministic responses. Browse older announcements with the panel's log buttons. "
            "Bot names carry a \N{ROBOT FACE}."
        ),
    ),
    (
        "\N{SCROLL} Important Rules",
        (
            "Only use the bot's private role/action controls for secret choices. Actions from dead players, invalid targets, "
            "and actions submitted in the wrong phase are rejected. Timers resolve missing actions as skips."
        ),
    ),
)

TUTORIAL_PALETTE: Final[tuple[int, ...]] = (
    0x1ABC9C,
    0x2ECC71,
    0xE74C3C,
    0x9B59B6,
    0x3498DB,
    0x34495E,
    0xF1C40F,
    0x1ABC9C,
    0xE67E22,
    0xE74C3C,
    0xF1C40F,
    0x00B0F4,
    0x95A5A6,
)

ROLE_EMOJI: Final[dict[str, str]] = {
    "Mafia": "\N{PISTOL}",
    "Godfather": "\N{TOP HAT}",
    "Consigliere": "\N{SCROLL}",
    "Villager": "\N{HOUSE BUILDINGS}\N{VARIATION SELECTOR-16}",
    "Detective": "\N{SLEUTH OR SPY}\N{VARIATION SELECTOR-16}",
    "Doctor": "\N{STETHOSCOPE}",
    "Vigilante": "\N{FACE WITH COWBOY HAT}",
    "Bodyguard": "\N{SHIELD}\N{VARIATION SELECTOR-16}",
    "Jester": "\N{PLAYING CARD BLACK JOKER}",
    "Serial Killer": "\N{HOCHO}",
    "Survivor": "\N{CAMPING}\N{VARIATION SELECTOR-16}",
}

TEAM_EMOJI: Final[dict[str, str]] = {
    "Town": "\N{CITYSCAPE}\N{VARIATION SELECTOR-16}",
    "Mafia": "\N{MAN IN BUSINESS SUIT LEVITATING}\N{VARIATION SELECTOR-16}",
    "Neutral": "\N{CRYSTAL BALL}",
}
TEAM_COLOURS: Final[dict[str, int]] = {"Town": 0x2ECC71, "Mafia": 0xE74C3C, "Neutral": 0x9B59B6}

PHASE_EMOJI: Final[dict[str, str]] = {
    "Lobby": "\N{PERFORMING ARTS}",
    "Role Assignment": "\N{FLOWER PLAYING CARDS}",
    "Night": "\N{CRESCENT MOON}",
    "Day Discussion": "\N{BLACK SUN WITH RAYS}\N{VARIATION SELECTOR-16}",
    "Voting": "\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16}",
    "Execution": "\N{SCALES}\N{VARIATION SELECTOR-16}",
    "Game Over": "\N{CHEQUERED FLAG}",
}
PHASE_COLOURS: Final[dict[str, int]] = {
    "Lobby": 0x1ABC9C,
    "Role Assignment": 0x9B59B6,
    "Night": 0x2C3E91,
    "Day Discussion": 0xF1C40F,
    "Voting": 0xE67E22,
    "Execution": 0xE74C3C,
    "Game Over": 0xF1C40F,
}

NOTICE_STYLES: Final[dict[str, tuple[str, int]]] = {
    "ok": ("\N{WHITE HEAVY CHECK MARK}", 0x2ECC71),
    "error": ("\N{CROSS MARK}", 0xE74C3C),
    "info": ("\N{INFORMATION SOURCE}\N{VARIATION SELECTOR-16}", 0x3498DB),
    "warn": ("\N{WARNING SIGN}\N{VARIATION SELECTOR-16}", 0xF1C40F),
}

WINNER_STYLES: Final[dict[str, tuple[str, int]]] = {
    "Town": ("\N{CITYSCAPE}\N{VARIATION SELECTOR-16}", 0x2ECC71),
    "Mafia": ("\N{MAN IN BUSINESS SUIT LEVITATING}\N{VARIATION SELECTOR-16}", 0xE74C3C),
    "Serial Killer": ("\N{HOCHO}", 0x992D22),
    "Jester": ("\N{PLAYING CARD BLACK JOKER}", 0x9B59B6),
}

ABILITY_TEXT: Final[dict[str, tuple[str, str]]] = {
    "mafia_attack": ("\N{PISTOL}", "Choose who the Mafia will eliminate tonight"),
    "consigliere_investigate": ("\N{SCROLL}", "Choose a player whose exact role you want to learn"),
    "investigate": ("\N{LEFT-POINTING MAGNIFYING GLASS}", "Choose a player to investigate"),
    "protect": ("\N{SYRINGE}", "Choose a player to protect from attacks"),
    "vigilante_attack": ("\N{FACE WITH COWBOY HAT}", "Choose a player to shoot (one use per game!)"),
    "bodyguard": ("\N{SHIELD}\N{VARIATION SELECTOR-16}", "Choose a player to guard - you die in their place if they are attacked"),
    "serial_kill": ("\N{HOCHO}", "Choose a player to kill"),
}
