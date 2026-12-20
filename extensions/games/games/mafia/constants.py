# extensions/games/games/mafia/constants.py

from __future__ import annotations

from typing import Final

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
            "Mafia is a social deduction game. The Mafia secretly eliminates townspeople at night; "
            "the Town discusses, accuses, puts suspects on trial, and votes Guilty or Not Guilty.\n\n"
            "No friends online? Use `mafia solo` to play with AI bots."
        ),
    ),
    (
        "\N{CITYSCAPE}\N{VARIATION SELECTOR-16} The Town Team",
        (
            "Town roles work together to eliminate the Mafia. The Detective investigates one player per night "
            "(up to the number of starting Mafia) and learns the result **privately**, so they must convince the Town; "
            "the Doctor saves one player each night (including themselves); "
            "extra roles like Jailer, Mayor, Lawyer, Vigilante, Informant, Grandma, Cupid, and Peeping-Tom add twists."
        ),
    ),
    (
        "\N{MAN IN BUSINESS SUIT LEVITATING}\N{VARIATION SELECTOR-16} The Mafia Team",
        (
            "Mafia members know their teammates and must reach a **unanimous** choice at night to kill; "
            "if they disagree, their turn is forfeited. The Godfather appears Town to the Detective, "
            "and the Consigliere learns a target's exact role."
        ),
    ),
    (
        "\N{CRYSTAL BALL} Neutral Roles",
        (
            "Neutrals have personal goals. The Jester wins if voted Guilty in a public trial; "
            "the Serial Killer aims to be the last non-Survivor; the Survivor wins with the ending faction."
        ),
    ),
    (
        "\N{CRESCENT MOON} The Night Phase",
        (
            "Eligible roles press **Night Action** to submit a private target. Actions resolve together: "
            "Cupid links two Lovers on Night 1, Jailer blocks a target's action, Doctor saves against attacks, "
            "Grandma counter-kills visitors, Peeping-Tom learns exact roles (risking Mafia detection), and the Detective learns whether a target appears Mafia. "
            "Nothing is announced about who did what: you only see the results of your own action."
        ),
    ),
    (
        "\N{BLACK SUN WITH RAYS}\N{VARIATION SELECTOR-16} Day, Accusation & Trial",
        (
            "At dawn, the Moderator only reports **who died**: never their role, the cause, or any save. "
            "Players work out what happened from the chat, claims and their own private results, then enter **Accusation**: accuse a suspect and get a **Second**. "
            "The accuser and accused then make their case in **Defense** before everyone votes **Guilty** or **Not Guilty**."
        ),
    ),
    (
        "\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16} Trial Voting & Acquittal",
        (
            "Everyone alive (including the accuser and accused) votes Guilty or Not Guilty. "
            "A revealed Mayor's vote counts double. If voted Not Guilty, the accused is spared and a new accusation "
            "round begins (up to the daily trial limit)."
        ),
    ),
    (
        "\N{TROPHY} Win Conditions",
        (
            "Town wins when no Mafia or Serial Killer remains. Mafia wins at parity with all other living players. "
            "The Jester wins immediately if voted Guilty in a trial."
        ),
    ),
    (
        "\N{JIGSAW PUZZLE PIECE} Practice Case",
        (
            "**Day 2.** Pip died overnight. No role or cause was announced, so all you have is the chat:\n\n"
            "> **Mina:** I'm the Detective. I checked Dex and he's clean.\n"
            "> **Kit:** Lies. *I'm* the real Detective, and Mina is Mafia.\n"
            "> **Dex:** Thanks Mina. Rook, you've been awfully quiet.\n\n"
            "Apply what you learned: how should you read this table?"
        ),
    ),
)

# One optional multiple-choice "quick check" per tutorial page: (question, options, correct option index, explanation).
TUTORIAL_CHALLENGES: Final[tuple[tuple[str, tuple[str, ...], int, str] | None, ...]] = (
    (
        "How does the Town find the Mafia?",
        ("Night kills", "Talking, accusing and voting", "Secret messages from the bot"),
        1,
        "Most Town players have no night kill. Their main weapon is discussion, accusations and Guilty votes.",
    ),
    (
        "The Mafia targets you, and you (the Doctor) save yourself. What happens?",
        ("You die anyway", "You survive the night", "The Mafia is eliminated"),
        1,
        "The Doctor may protect themselves, and a protected player survives that night's attacks.",
    ),
    (
        "Two Mafia attackers pick different targets. What happens?",
        ("The Godfather decides", "A random target dies", "The kill is forfeited"),
        2,
        "Mafia attackers must be unanimous. Any disagreement means nobody dies to the Mafia that night.",
    ),
    (
        "The Jester gets voted Guilty in a trial. What happens?",
        ("The Town wins", "The Jester wins immediately", "Nothing special"),
        1,
        "The Jester wants a public execution. Dying at night or leaving the game does not count.",
    ),
    (
        "You are the Detective and investigate the Godfather. What do you see?",
        ("Appears Mafia", "Appears not Mafia", "Their exact role"),
        1,
        "The Godfather appears Town to the Detective. Only the Consigliere and Peeping-Tom learn exact roles.",
    ),
    (
        "What does the Moderator reveal at dawn?",
        ("Only who died", "Every role and what it did", "The Mafia's target"),
        0,
        "No roles, causes or saves are announced. A quiet night could be a Doctor save, a forfeited kill, or something else.",
    ),
    (
        "The revealed Mayor and 1 other player vote Guilty, and 2 players vote Not Guilty. Result?",
        ("Acquitted", "Executed", "A tie, nothing happens"),
        1,
        "The revealed Mayor's vote counts double, so Guilty wins 3 to 2.",
    ),
    (
        "6 players are alive: 3 Mafia and 3 Town. Who wins?",
        ("Town", "Mafia", "The game continues"),
        1,
        "The Mafia wins at parity, as soon as they equal or outnumber everyone else.",
    ),
    (
        "Two players both claim to be the Detective. What is the best read?",
        ("Both can be telling the truth", "At least one is lying", "Ignore both claims"),
        1,
        "Every game has exactly one Detective, so one claim is false. Press both for details before you vote.",
    ),
)

TUTORIAL_PALETTE: Final[tuple[int, ...]] = (
    0x1ABC9C,
    0x2ECC71,
    0xE74C3C,
    0x9B59B6,
    0x2C3E91,
    0xF1C40F,
    0xE67E22,
    0xF1C40F,
    0x3498DB,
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
    "Lawyer": "\N{BRIEFCASE}",
    "Jailer": "\N{LOCK}",
    "Mayor": "\N{CLASSICAL BUILDING}\N{VARIATION SELECTOR-16}",
    "Grandma": "\N{OLDER WOMAN}",
    "Informant": "\N{EYE}\N{VARIATION SELECTOR-16}",
    "Cupid": "\N{HEART WITH ARROW}",
    "Peeping-Tom": "\N{EYES}",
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
    "Accusation": "\N{WHITE RIGHT POINTING BACKHAND INDEX}",
    "Defense": "\N{STUDIO MICROPHONE}\N{VARIATION SELECTOR-16}",
    "Voting": "\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16}",
    "Execution": "\N{SCALES}\N{VARIATION SELECTOR-16}",
    "Game Over": "\N{CHEQUERED FLAG}",
}
PHASE_COLOURS: Final[dict[str, int]] = {
    "Lobby": 0x1ABC9C,
    "Role Assignment": 0x9B59B6,
    "Night": 0x2C3E91,
    "Day Discussion": 0xF1C40F,
    "Accusation": 0xE67E22,
    "Defense": 0xD35400,
    "Voting": 0xE74C3C,
    "Execution": 0xC0392B,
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
    "mafia_attack": ("\N{PISTOL}", "Choose who the Mafia will eliminate tonight (must be unanimous)"),
    "consigliere_investigate": ("\N{SCROLL}", "Choose a player whose exact role you want to learn"),
    "investigate": ("\N{LEFT-POINTING MAGNIFYING GLASS}", "Investigate a player to privately learn whether they appear Mafia"),
    "protect": ("\N{SYRINGE}", "Choose a player to save from attacks tonight"),
    "vigilante_attack": ("\N{FACE WITH COWBOY HAT}", "Choose a player to shoot (1 use; shooting non-Mafia kills you of guilt)"),
    "bodyguard": ("\N{SHIELD}\N{VARIATION SELECTOR-16}", "Choose a player to guard - you die in their place if they are attacked"),
    "lawyer_defend": ("\N{BRIEFCASE}", "Choose a player who cannot be accused or voted out tomorrow"),
    "jail": ("\N{LOCK}", "Jail a player tonight so they cannot perform their night action (1 use)"),
    "cupid_link": ("\N{HEART WITH ARROW}", "Choose 2 living players to bind as Lovers (if one dies, the other dies of heartbreak)"),
    "peep": ("\N{EYES}", "Peek at a player to learn their exact role (peeking on Mafia or their target alerts the Mafia!)"),
    "serial_kill": ("\N{HOCHO}", "Choose a player to kill"),
}
