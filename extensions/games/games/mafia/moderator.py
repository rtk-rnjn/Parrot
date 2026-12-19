# extensions/games/games/mafia/moderator.py

from __future__ import annotations

from typing import TYPE_CHECKING

from .constants import BOT_EMOJI, PHASE_EMOJI, ROLE_EMOJI
from .engine import MAFIA_ROLES, Elimination, GameState, NightOutcome, Phase, PlayerState, Role

if TYPE_CHECKING:
    from collections.abc import Sequence


class MafiaModerator:
    """Deterministic, high-signal game master for all public Mafia announcements.

    Produces structured, zero-LLM, zero-randomness rulings directly from GameState
    and engine outcomes so players always know exactly what happened and why.
    """

    @staticmethod
    def _name(player: PlayerState) -> str:
        prefix = f"{BOT_EMOJI} " if player.is_bot else ""
        return f"{prefix}**{player.name}**"

    @staticmethod
    def _role_tag(role: Role | None, *, reveal_roles: bool) -> str:
        if not reveal_roles or role is None:
            return ""
        return f" ({ROLE_EMOJI[role.value]} **{role.value}**)"

    @classmethod
    def lobby_expired(cls) -> str:
        return "Lobby timer expired. Empty seats were filled with bots, and role assignment has begun."

    @classmethod
    def role_assignment_start(cls) -> str:
        return "Roles have been dealt privately. Press **My Role** or use `mafia role` to inspect your card before Night 1 begins."

    @classmethod
    def night_start(cls, game: GameState) -> str:
        alive = len(game.alive_players)
        lines = [
            f"{PHASE_EMOJI[Phase.NIGHT.value]} **Night {game.night_number} has fallen.** ({alive} players alive)",
            "- Eligible roles: press **Night Action** to submit your private choice.",
            "- Mafia attackers must reach a **unanimous** target or their kill is forfeited.",
        ]
        if game.night_number == 1 and any(p.role == Role.CUPID and p.alive for p in game.alive_players):
            lines.append("- **Cupid** awakens on Night 1 to bind two Lovers.")
        return "\n".join(lines)

    @classmethod
    def dawn_report(cls, game: GameState, outcome: NightOutcome) -> str:  # noqa: PLR0912
        """Produce a complete, deterministic Dawn summary of Night events."""
        reveal = game.config.reveal_roles
        header = f"{PHASE_EMOJI[Phase.DAY.value]} **Dawn breaks \N{EM DASH} Day {game.day_number}**"
        events: list[str] = []

        if outcome.cupid_linked:
            events.append("\N{HEART WITH ARROW} **Cupid** bound two players in secret love.")

        if not outcome.mafia_unanimous:
            events.append("\N{WARNING SIGN}\N{VARIATION SELECTOR-16} The **Mafia** failed to reach a unanimous target and forfeited their kill.")
        elif outcome.doctor_saved_name:
            events.append(f"\N{STETHOSCOPE} The **Mafia** targeted **{outcome.doctor_saved_name}**, but the **Doctor** intervened and saved them.")

        for guard_name, protected_name in outcome.bodyguard_saves:
            events.append(f"\N{SHIELD}\N{VARIATION SELECTOR-16} **{guard_name}** (Bodyguard) intercepted an attack on **{protected_name}**.")

        if outcome.detective_caught_name:
            events.append(
                f"\N{SLEUTH OR SPY}\N{VARIATION SELECTOR-16} The **Detective** identified **{outcome.detective_caught_name}** as Mafia and eliminated them."
            )
        elif outcome.detective_missed:
            events.append("\N{SLEUTH OR SPY}\N{VARIATION SELECTOR-16} The **Detective** followed a false lead and caught no one.")

        if outcome.grandma_victims:
            visitors = ", ".join(f"**{name}**" for name in outcome.grandma_victims)
            events.append(f"\N{OLDER WOMAN} **Grandma** ambushed night visitor(s): {visitors}.")

        if outcome.vigilante_guilt_name:
            events.append(f"\N{FACE WITH COWBOY HAT} **{outcome.vigilante_guilt_name}** (Vigilante) shot a non-Mafia player and died of guilt.")

        if outcome.heartbreak_victims:
            broken = ", ".join(f"**{name}**" for name in outcome.heartbreak_victims)
            events.append(f"\N{BROKEN HEART} Heartbreak claimed: {broken}.")

        if outcome.lawyer_protected_name:
            events.append(f"\N{BRIEFCASE} The **Lawyer** granted **{outcome.lawyer_protected_name}** immunity from accusation today.")

        sections = [header]
        if events:
            sections.append("**Night Events**\n" + "\n".join(f"- {line}" for line in events))

        if outcome.eliminations:
            casualties = [f"- \N{SKULL} **{record.name}**{cls._role_tag(record.role, reveal_roles=reveal)}" for record in outcome.eliminations]
            sections.append("**Eliminated Overnight**\n" + "\n".join(casualties))
        else:
            sections.append("**Eliminated Overnight**\n- No one was eliminated last night.")

        alive_count = len(game.alive_players)
        sections.append(f"**Day Discussion is open.** ({alive_count} players remain \N{MIDDLE DOT} discuss leads or press **Skip Discussion**.)")
        return "\n\n".join(sections)

    @classmethod
    def accusation_open(
        cls,
        game: GameState,
        *,
        after_acquittal: bool = False,
        verdict_summary: str | None = None,
    ) -> str:
        trial_num = game.trials_today + 1
        max_trials = game.config.max_trials_per_day
        lines: list[str] = []
        if after_acquittal and verdict_summary:
            lines.append(verdict_summary)
            lines.append(f"**Acquittal:** The accused walks free. Opening accusation round **{trial_num}/{max_trials}**.")
        else:
            lines.append(f"**Discussion has closed.** Opening accusation round **{trial_num}/{max_trials}**.")
        lines.append("- Press **Accuse** to put a suspect on trial. Another living player must press **Second Accusation**.")
        if game.immune_from_vote_id is not None and game.immune_from_vote_id in game.players:
            immune = game.players[game.immune_from_vote_id]
            if immune.alive:
                lines.append(f"- \N{BRIEFCASE} **{immune.name}** is protected by the Lawyer and cannot be accused today.")
        return "\n".join(lines)

    @classmethod
    def accusation_filed(cls, accuser: PlayerState, accused: PlayerState) -> str:
        return (
            f"\N{WHITE RIGHT POINTING BACKHAND INDEX} {cls._name(accuser)} formally accused {cls._name(accused)}.\n"
            "Another living player must press **Second Accusation** to send them to trial."
        )

    @classmethod
    def accusation_seconded(cls, seconder: PlayerState, accused: PlayerState) -> str:
        return f"\N{RAISED HAND} {cls._name(seconder)} seconded the accusation against {cls._name(accused)}."

    @classmethod
    def accusation_lapsed(cls, game: GameState) -> str:
        return f"No accusation was seconded before the docket closed. Proceeding directly to **Night {game.night_number + 1}**."

    @classmethod
    def defense_open(cls, accuser: PlayerState, accused: PlayerState, seconder: PlayerState) -> str:
        return (
            f"\N{SCALES}\N{VARIATION SELECTOR-16} **Court is in session.**\n"
            f"- **On Trial:** {cls._name(accused)}\n"
            f"- **Accuser:** {cls._name(accuser)} (seconded by {cls._name(seconder)})\n"
            "- Make your prosecution and defense statements in chat, then press **Proceed to Vote** or wait for the timer."
        )

    @classmethod
    def voting_open(cls, game: GameState, accused: PlayerState) -> str:
        lines = [
            f"\N{BALLOT BOX WITH BALLOT}\N{VARIATION SELECTOR-16} **Trial Vote \N{EM DASH} {accused.name}**",
            "- Every living player votes **Guilty** or **Not Guilty** (including the accuser and the accused).",
            "- Majority **Guilty** executes the accused; otherwise they are acquitted.",
        ]
        if game.revealed_mayor_id is not None and game.revealed_mayor_id in game.players and game.players[game.revealed_mayor_id].alive:
            mayor = game.players[game.revealed_mayor_id]
            lines.append(f"- \N{CLASSICAL BUILDING}\N{VARIATION SELECTOR-16} Revealed Mayor **{mayor.name}** casts a **2x** weighted vote.")
        return "\n".join(lines)

    @classmethod
    def trial_verdict(
        cls,
        game: GameState,
        accused: PlayerState | None,
        *,
        guilty: bool,
        guilty_votes: int,
        not_guilty_votes: int,
    ) -> str:
        if accused is None:
            return "No accused player was on trial."
        verdict = "**GUILTY**" if guilty else "**NOT GUILTY**"
        lines = [
            f"\N{SCALES}\N{VARIATION SELECTOR-16} **Verdict for {accused.name}:** {verdict}",
            f"- **Tally:** {guilty_votes} Guilty \N{MIDDLE DOT} {not_guilty_votes} Not Guilty",
        ]
        if game.revealed_mayor_id is not None and game.revealed_mayor_id in game.trial_votes:
            mayor = game.players.get(game.revealed_mayor_id)
            if mayor and mayor.alive:
                lines.append(f"- Includes revealed Mayor **{mayor.name}**'s 2x vote.")
        return "\n".join(lines)

    @classmethod
    def execution_report(cls, game: GameState, eliminations: Sequence[Elimination]) -> str:
        if not eliminations:
            return "No one was executed."
        reveal = game.config.reveal_roles
        primary = eliminations[0]
        lines = [f"\N{SKULL} **{primary.name}**{cls._role_tag(primary.role, reveal_roles=reveal)} was executed by the Town."]
        for secondary in eliminations[1:]:
            lines.append(f"\N{BROKEN HEART} **{secondary.name}**{cls._role_tag(secondary.role, reveal_roles=reveal)} died of a broken heart!")  # noqa: PERF401
        return "\n".join(lines)

    @classmethod
    def mayor_revealed(cls, mayor: PlayerState) -> str:
        return (
            f"\N{CLASSICAL BUILDING}\N{VARIATION SELECTOR-16} {cls._name(mayor)} revealed themselves as the **Mayor**! "
            "Their trial vote now counts **double**."
        )

    @classmethod
    def player_left(cls, display_name: str) -> str:
        return f"**{display_name}** left the server and was removed from the game."

    @classmethod
    def victory_reason(cls, game: GameState) -> str:
        winner = game.winner or "No winner"
        alive = game.alive_players
        mafia_alive = sum(p.role in MAFIA_ROLES for p in alive)
        non_mafia_alive = len(alive) - mafia_alive
        if winner == "Town":
            return "All Mafia and Serial Killer threats have been eliminated."
        if winner == "Mafia":
            return f"The Mafia reached parity ({mafia_alive} Mafia vs {non_mafia_alive} remaining)."
        if winner == "Jester":
            return "The Jester tricked the Town into voting them Guilty."
        if winner == "Serial Killer":
            return "The Serial Killer is the last non-Survivor standing."
        if winner == "Cancelled":
            return "The host cancelled the lobby."
        return f"Game concluded: {winner}."
