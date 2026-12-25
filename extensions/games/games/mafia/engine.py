# extensions/games/games/mafia/engine.py

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

import discord


class Phase(StrEnum):
    LOBBY = "Lobby"
    ROLE_ASSIGNMENT = "Role Assignment"
    NIGHT = "Night"
    DAY = "Day Discussion"
    ACCUSATION = "Accusation"
    DEFENSE = "Defense"
    VOTING = "Voting"
    EXECUTION = "Execution"
    GAME_OVER = "Game Over"


class Team(StrEnum):
    TOWN = "Town"
    MAFIA = "Mafia"
    NEUTRAL = "Neutral"


class Role(StrEnum):
    MAFIA = "Mafia"
    GODFATHER = "Godfather"
    CONSIGLIERE = "Consigliere"
    VILLAGER = "Villager"
    DETECTIVE = "Detective"
    DOCTOR = "Doctor"
    VIGILANTE = "Vigilante"
    BODYGUARD = "Bodyguard"
    LAWYER = "Lawyer"
    JAILER = "Jailer"
    MAYOR = "Mayor"
    GRANDMA = "Grandma"
    INFORMANT = "Informant"
    CUPID = "Cupid"
    PEEPING_TOM = "Peeping-Tom"
    JESTER = "Jester"
    SERIAL_KILLER = "Serial Killer"
    SURVIVOR = "Survivor"


MINIMUM_PLAYER_COUNT = 6
MAXIMUM_PLAYER_COUNT = 15
MAX_PRESET_PLAYER_COUNT = 12
MAFIA_ROLES: Final[frozenset[Role]] = frozenset({Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE})


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    team: Team
    objective: str
    ability: str | None
    when: str
    how: str
    restrictions: str
    target_rule: str = "other_alive"
    cooldown_nights: int = 0
    max_uses: int | None = None


ROLE_DEFINITIONS: Final[dict[Role, RoleDefinition]] = {
    Role.MAFIA: RoleDefinition(
        Team.MAFIA,
        "Help the Mafia eliminate the Town.",
        "mafia_attack",
        "Night",
        "Submit a target; all living Mafia attackers must agree unanimously or the kill is forfeited.",
        "Cannot target a living Mafia member.",
        "non_mafia",
    ),
    Role.GODFATHER: RoleDefinition(
        Team.MAFIA,
        "Help the Mafia eliminate the Town.",
        "mafia_attack",
        "Night",
        "Submit a target; all living Mafia attackers must agree unanimously or the kill is forfeited.",
        "Cannot target a living Mafia member. Appears Town to the Detective.",
        "non_mafia",
    ),
    Role.CONSIGLIERE: RoleDefinition(
        Team.MAFIA,
        "Help the Mafia eliminate the Town.",
        "consigliere_investigate",
        "Night",
        "Learn a target's exact role privately each night.",
        "Cannot investigate yourself or a dead player.",
    ),
    Role.VILLAGER: RoleDefinition(
        Team.TOWN,
        "Find and eliminate the Mafia through discussion, trials, and voting.",
        None,
        "Day",
        "Discuss, accuse suspects, and vote Guilty or Not Guilty.",
        "Has no night action.",
    ),
    Role.DETECTIVE: RoleDefinition(
        Team.TOWN,
        "Find and eliminate the Mafia.",
        "investigate",
        "Night",
        "Investigate one player per night. You privately learn whether they appear Mafia.",
        "Cannot target yourself; the Godfather appears Town. Your results are never confirmed, so you must convince the Town.",
    ),
    Role.DOCTOR: RoleDefinition(
        Team.TOWN,
        "Keep the Town alive and help eliminate the Mafia.",
        "protect",
        "Night",
        "Save one living player from attacks tonight.",
        "May save yourself; protection does not stack.",
        "alive",
    ),
    Role.VIGILANTE: RoleDefinition(
        Team.TOWN,
        "Help the Town eliminate the Mafia.",
        "vigilante_attack",
        "Night",
        "Shoot one living player once per game.",
        "One use per game; if the victim is not Mafia, you die of guilt.",
        max_uses=1,
    ),
    Role.BODYGUARD: RoleDefinition(
        Team.TOWN,
        "Protect players and help eliminate the Mafia.",
        "bodyguard",
        "Night",
        "Guard one other player; intercepting an attack kills you instead.",
        "Cannot guard yourself.",
    ),
    Role.LAWYER: RoleDefinition(
        Team.TOWN,
        "Protect innocent players from wrongful execution.",
        "lawyer_defend",
        "Night",
        "Defend one player so they cannot be accused or voted out the following day.",
        "Cannot defend yourself.",
    ),
    Role.JAILER: RoleDefinition(
        Team.TOWN,
        "Disrupt Mafia operations and help eliminate them.",
        "jail",
        "Night",
        "Jail one player once per game, blocking their night action.",
        "One use per game; cannot jail yourself.",
        max_uses=1,
    ),
    Role.MAYOR: RoleDefinition(
        Team.TOWN,
        "Lead the Town to eliminate the Mafia.",
        None,
        "Day",
        "Reveal your role at any time to double the weight of your trial vote.",
        "Revealing makes you a prime Mafia target.",
    ),
    Role.GRANDMA: RoleDefinition(
        Team.TOWN,
        "Survive and eliminate anyone foolish enough to visit you at night.",
        None,
        "Passive",
        "Cannot be killed at night; anyone who visits you at night dies instead.",
        "Has no active night action.",
    ),
    Role.INFORMANT: RoleDefinition(
        Team.TOWN,
        "Expose the Mafia without getting yourself killed.",
        None,
        "Passive",
        "You privately know who the Mafia members are, but they do not know you.",
        "Has no night action.",
    ),
    Role.CUPID: RoleDefinition(
        Team.TOWN,
        "Bind two players in love on Night 1 and help the Town win.",
        "cupid_link",
        "Night 1",
        "Pick 2 living players to become Lovers. If one Lover dies, the other dies of a broken heart instantly.",
        "One use per game (Night 1).",
        "alive",
        max_uses=1,
    ),
    Role.PEEPING_TOM: RoleDefinition(
        Team.TOWN,
        "Uncover players' exact roles at night without getting caught by the Mafia.",
        "peep",
        "Night",
        "Peek at one player each night to learn their exact role privately.",
        "Peeking on a Mafia member or the Mafia's night target alerts the Mafia to your identity.",
    ),
    Role.JESTER: RoleDefinition(
        Team.NEUTRAL,
        "Get yourself voted Guilty in a public trial.",
        None,
        "Voting",
        "You win immediately if the Town votes you Guilty.",
        "Night deaths and leaving the game do not trigger a win.",
    ),
    Role.SERIAL_KILLER: RoleDefinition(
        Team.NEUTRAL,
        "Be the last non-Survivor player alive.",
        "serial_kill",
        "Night",
        "Attack one living player each night.",
        "Cannot target yourself.",
    ),
    Role.SURVIVOR: RoleDefinition(
        Team.NEUTRAL,
        "Survive until the game ends.",
        None,
        "Any",
        "No action is required.",
        "Wins alongside the faction that ends the game.",
    ),
}


@dataclass(slots=True)
class GameConfig:
    minimum_players: int = MINIMUM_PLAYER_COUNT
    maximum_players: int = MAXIMUM_PLAYER_COUNT
    lobby_seconds: float = 120
    role_assignment_seconds: float = 15
    night_seconds: float = 60
    discussion_seconds: float = 180
    accusation_seconds: float = 45
    defense_seconds: float = 60
    voting_seconds: float = 45
    execution_seconds: float = 10
    status_update_seconds: float = 15
    minimum_phase_seconds: float = 5
    bot_action_delay_seconds: float = 1.5
    bot_mafia_wait_seconds: float = 8
    max_trials_per_day: int = 2
    detective_direct_eliminate: bool = False
    ai_enabled: bool = True
    ai_reply_cooldown_seconds: float = 6.0
    reveal_roles: bool = False
    public_voting: bool = False

    def duration_for(self, phase: Phase) -> float:
        return {
            Phase.LOBBY: self.lobby_seconds,
            Phase.ROLE_ASSIGNMENT: self.role_assignment_seconds,
            Phase.NIGHT: self.night_seconds,
            Phase.DAY: self.discussion_seconds,
            Phase.ACCUSATION: self.accusation_seconds,
            Phase.DEFENSE: self.defense_seconds,
            Phase.VOTING: self.voting_seconds,
            Phase.EXECUTION: self.execution_seconds,
        }.get(phase, 0)


@dataclass(slots=True)
class PlayerState:
    user_id: int
    name: str
    role: Role | None = None
    alive: bool = True
    ability_uses: int = 0
    last_action_night: int = 0
    is_bot: bool = False


@dataclass(frozen=True, slots=True)
class NightAction:
    actor_id: int
    ability: str
    target_id: int
    secondary_target_id: int | None = None


@dataclass(frozen=True, slots=True)
class Elimination:
    user_id: int
    name: str
    role: Role | None
    phase: Phase
    day_number: int
    night_number: int


@dataclass(frozen=True, slots=True)
class NightOutcome:
    """Structured summary of everything that happened during the Night phase."""

    eliminations: list[Elimination]
    private_results: dict[int, list[str]]
    mafia_target_name: str | None = None
    mafia_unanimous: bool = True
    doctor_saved_name: str | None = None
    bodyguard_saves: tuple[tuple[str, str], ...] = ()
    detective_caught_name: str | None = None
    detective_missed: bool = False
    vigilante_guilt_name: str | None = None
    grandma_victims: tuple[str, ...] = ()
    lawyer_protected_name: str | None = None
    cupid_linked: bool = False
    heartbreak_victims: tuple[str, ...] = ()
    peeping_tom_spotted: bool = False


@dataclass(slots=True)
class GameState:
    game_id: str
    guild_id: int
    channel_id: int
    host_id: int
    config: GameConfig = field(default_factory=GameConfig)
    phase: Phase = Phase.LOBBY
    players: dict[int, PlayerState] = field(default_factory=dict)
    lovers: tuple[int, int] | None = None
    night_actions: dict[int, NightAction] = field(default_factory=dict)
    trial_votes: dict[int, bool] = field(default_factory=dict)
    last_vote_counts: dict[int, int] = field(default_factory=dict)
    private_results: dict[int, list[str]] = field(default_factory=dict)
    eliminations: list[Elimination] = field(default_factory=list)
    public_history: list[str] = field(default_factory=list)
    day_chat: list[str] = field(default_factory=list)
    ai_notes: dict[int, list[str]] = field(default_factory=dict)
    last_ai_reply_at: float = 0.0
    accuser_id: int | None = None
    accused_id: int | None = None
    accusation_ballots: dict[int, tuple[int, ...]] = field(default_factory=dict)
    trial_queue: list[int] = field(default_factory=list)
    trials_today: int = 0
    immune_from_vote_id: int | None = None
    revealed_mayor_id: int | None = None
    phase_durations: defaultdict[Phase, float] = field(default_factory=lambda: defaultdict(float))
    phase_counts: Counter[Phase] = field(default_factory=Counter)
    created_at: float = field(default_factory=time.monotonic)
    phase_started_at: float = field(default_factory=time.monotonic)
    phase_ends_unix: int | None = None
    overall_started_at: float | None = None
    overall_started_unix: int | None = None
    overall_ended_at: float | None = None
    phase_token: int = 0
    night_number: int = 0
    day_number: int = 0
    total_votes_cast: int = 0
    pending_execution: int | None = None
    skip_discussion_votes: set[int] = field(default_factory=set)
    winner: str | None = None
    winner_ids: set[int] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    phase_task: asyncio.Task[None] | None = None
    status_task: asyncio.Task[None] | None = None
    bot_task: asyncio.Task[None] | None = None
    phase_event: asyncio.Event = field(default_factory=asyncio.Event)
    status_message: discord.PartialMessage | None = None
    voting_message: discord.PartialMessage | None = None
    night_passed: set[int] = field(default_factory=set)

    @property
    def alive_players(self) -> list[PlayerState]:
        return [player for player in self.players.values() if player.alive]

    @property
    def active_duration(self) -> float:
        if self.overall_started_at is None:
            return 0
        end = self.overall_ended_at if self.overall_ended_at is not None else time.monotonic()
        return max(0, end - self.overall_started_at)

    @property
    def lobby_duration(self) -> float:
        elapsed = self.phase_durations[Phase.LOBBY]
        if self.phase == Phase.LOBBY:
            elapsed += max(0, time.monotonic() - self.phase_started_at)
        return elapsed

    @property
    def phase_remaining(self) -> float:
        elapsed = time.monotonic() - self.phase_started_at
        return max(0, self.config.duration_for(self.phase) - elapsed)


class MafiaEngine:
    """Pure game rules and state mutation, independent of Discord."""

    _ROLE_COUNTS: Final[dict[int, tuple[Role, ...]]] = {
        6: (Role.MAFIA, Role.DETECTIVE, Role.DOCTOR, Role.VILLAGER, Role.VILLAGER, Role.VILLAGER),
        7: (Role.MAFIA, Role.GODFATHER, Role.DETECTIVE, Role.DOCTOR, Role.VILLAGER, Role.VILLAGER, Role.VILLAGER),
        8: (Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE, Role.DETECTIVE, Role.DOCTOR, Role.LAWYER, Role.VILLAGER, Role.VILLAGER),
        9: (Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE, Role.DETECTIVE, Role.DOCTOR, Role.VIGILANTE, Role.LAWYER, Role.VILLAGER, Role.VILLAGER),
        10: (
            Role.MAFIA,
            Role.GODFATHER,
            Role.CONSIGLIERE,
            Role.DETECTIVE,
            Role.DOCTOR,
            Role.VIGILANTE,
            Role.JAILER,
            Role.JESTER,
            Role.VILLAGER,
            Role.VILLAGER,
        ),
        11: (
            Role.MAFIA,
            Role.GODFATHER,
            Role.CONSIGLIERE,
            Role.DETECTIVE,
            Role.DOCTOR,
            Role.VIGILANTE,
            Role.JAILER,
            Role.MAYOR,
            Role.CUPID,
            Role.JESTER,
            Role.VILLAGER,
        ),
        12: (
            Role.MAFIA,
            Role.GODFATHER,
            Role.CONSIGLIERE,
            Role.DETECTIVE,
            Role.DOCTOR,
            Role.VIGILANTE,
            Role.MAYOR,
            Role.GRANDMA,
            Role.INFORMANT,
            Role.CUPID,
            Role.PEEPING_TOM,
            Role.JESTER,
        ),
    }

    @classmethod
    def role_deck(cls, player_count: int) -> list[Role]:
        if not MINIMUM_PLAYER_COUNT <= player_count <= MAXIMUM_PLAYER_COUNT:
            msg = "Mafia games need between 6 and 15 players."
            raise ValueError(msg)
        if player_count <= MAX_PRESET_PLAYER_COUNT:
            return list(cls._ROLE_COUNTS[player_count])
        extras = (Role.JAILER, Role.BODYGUARD, Role.SURVIVOR)
        return [
            *cls._ROLE_COUNTS[MAX_PRESET_PLAYER_COUNT],
            *extras[: player_count - MAX_PRESET_PLAYER_COUNT],
        ]

    @classmethod
    def assign_roles(cls, game: GameState, *, rng: random.Random | None = None) -> None:
        if not game.config.minimum_players <= len(game.players) <= game.config.maximum_players:
            msg = "The lobby does not meet the player requirements."
            raise ValueError(msg)
        roles = cls.role_deck(len(game.players))
        (rng or random).shuffle(roles)
        for player, role in zip(game.players.values(), roles, strict=True):
            player.role = role

    @staticmethod
    def definition(player: PlayerState) -> RoleDefinition:
        if player.role is None:
            msg = "Player roles have not been assigned."
            raise ValueError(msg)
        return ROLE_DEFINITIONS[player.role]

    @staticmethod
    def max_uses_for(player: PlayerState) -> int | None:
        if player.role is None:
            return None
        return ROLE_DEFINITIONS[player.role].max_uses

    @classmethod
    def eligible_night_actions(cls, game: GameState) -> dict[int, str]:
        eligible: dict[int, str] = {}
        for player in game.alive_players:
            if player.role is None:
                continue
            definition = ROLE_DEFINITIONS[player.role]
            max_uses = cls.max_uses_for(player)
            if definition.ability is None or (max_uses is not None and player.ability_uses >= max_uses):
                continue
            if definition.ability == "cupid_link" and game.night_number != 1:
                continue
            if game.night_number - player.last_action_night <= definition.cooldown_nights:
                continue
            eligible[player.user_id] = definition.ability
        return eligible

    @classmethod
    def valid_targets(cls, game: GameState, actor_id: int) -> list[PlayerState]:
        actor = game.players.get(actor_id)
        if actor is None or not actor.alive or actor.role is None:
            return []
        definition = ROLE_DEFINITIONS[actor.role]
        targets = [player for player in game.alive_players if player.user_id != actor_id or definition.target_rule == "alive"]
        if definition.target_rule == "non_mafia":
            targets = [player for player in targets if player.role not in MAFIA_ROLES]
        return targets

    @classmethod
    def submit_night_action(
        cls,
        game: GameState,
        actor_id: int,
        target_id: int,
        *,
        secondary_target_id: int | None = None,
    ) -> None:
        if game.phase != Phase.NIGHT:
            msg = "Night actions are only accepted at night."
            raise ValueError(msg)
        eligible = cls.eligible_night_actions(game)
        ability = eligible.get(actor_id)
        if ability is None:
            msg = "You have no available night action."
            raise ValueError(msg)
        valid_ids = {player.user_id for player in cls.valid_targets(game, actor_id)}
        if target_id not in valid_ids:
            msg = "That player is not a valid target."
            raise ValueError(msg)
        if ability == "cupid_link":  # noqa: SIM102
            if secondary_target_id is None or secondary_target_id == target_id or secondary_target_id not in valid_ids:
                msg = "Cupid must choose 2 different living players."
                raise ValueError(msg)
        actor = game.players[actor_id]
        game.night_actions[actor_id] = NightAction(actor_id, ability, target_id, secondary_target_id)
        actor.ability_uses += 1
        actor.last_action_night = game.night_number

    @classmethod
    def resolve_night(cls, game: GameState) -> NightOutcome:  # noqa: PLR0912, PLR0915
        if game.phase != Phase.NIGHT:
            msg = "Night actions can only be resolved after the Night phase."
            raise ValueError(msg)

        raw_actions = tuple(game.night_actions.values())
        private: dict[int, list[str]] = {}
        deaths: set[int] = set()
        grandma_victims: list[str] = []

        # 1. Jailer roleblock
        jailed_ids: set[int] = set()
        for action in raw_actions:
            if action.ability == "jail" and game.players[action.actor_id].alive:
                target = game.players.get(action.target_id)
                if target is not None and target.alive:
                    jailed_ids.add(target.user_id)
                    private.setdefault(target.user_id, []).append("You were jailed last night and could not act.")

        actions = tuple(action for action in raw_actions if action.actor_id not in jailed_ids and game.players[action.actor_id].alive)

        # 2. Cupid binds two Lovers on Night 1
        cupid_linked = False
        for action in actions:
            if action.ability == "cupid_link" and action.secondary_target_id is not None:
                lover_a = game.players.get(action.target_id)
                lover_b = game.players.get(action.secondary_target_id)
                if lover_a is not None and lover_b is not None and lover_a.alive and lover_b.alive:
                    game.lovers = (lover_a.user_id, lover_b.user_id)
                    cupid_linked = True
                    private.setdefault(action.actor_id, []).append(f"You bound {lover_a.name} and {lover_b.name} as Lovers.")
                    private.setdefault(lover_a.user_id, []).append(
                        f"Cupid bound you in love with {lover_b.name}. If one of you dies, the other dies of heartbreak."
                    )
                    private.setdefault(lover_b.user_id, []).append(
                        f"Cupid bound you in love with {lover_a.name}. If one of you dies, the other dies of heartbreak."
                    )

        # 3. Grandma With a Shotgun: anyone who visits Grandma dies; Grandma cannot be killed at night
        grandma_ids = {p.user_id for p in game.alive_players if p.role == Role.GRANDMA}
        for action in actions:
            visited = {action.target_id}
            if action.secondary_target_id is not None:
                visited.add(action.secondary_target_id)
            if visited & grandma_ids and action.actor_id not in grandma_ids:
                deaths.add(action.actor_id)
                grandma_victims.append(game.players[action.actor_id].name)

        # 4. Lawyer defense (vote immunity tomorrow)
        game.immune_from_vote_id = None
        lawyer_protected_name: str | None = None
        for action in actions:
            if action.ability == "lawyer_defend":
                target = game.players.get(action.target_id)
                if target is not None and target.alive:
                    game.immune_from_vote_id = target.user_id
                    lawyer_protected_name = target.name
                    private.setdefault(action.actor_id, []).append(f"You defended {target.name}; they cannot be voted out today.")

        # 5. Mafia unanimous decision check
        living_attackers = [p for p in game.alive_players if p.role in {Role.MAFIA, Role.GODFATHER}]
        mafia_votes = [action.target_id for action in actions if action.ability == "mafia_attack"]
        # Bots lock in early and cannot change their pick, so a human attacker's choice decides.
        human_votes = [a.target_id for a in actions if a.ability == "mafia_attack" and not game.players[a.actor_id].is_bot]
        mafia_target: int | None = None
        mafia_unanimous = True
        if living_attackers:
            if len(mafia_votes) == len(living_attackers) and len(set(human_votes or mafia_votes)) == 1:
                mafia_target = (human_votes or mafia_votes)[0]
            else:
                mafia_unanimous = False

        mafia_target_name = game.players[mafia_target].name if mafia_target in game.players else None
        protected = {action.target_id for action in actions if action.ability == "protect"}
        guarded = {action.target_id: action.actor_id for action in actions if action.ability == "bodyguard"}

        # 6. Investigations (Detective, Consigliere, Peeping-Tom)
        detective_caught_name: str | None = None
        detective_missed = False
        peeping_tom_spotted = False
        for action in actions:
            target = game.players.get(action.target_id)
            if target is None or not target.alive:
                continue
            if action.ability == "investigate":
                is_mafia = target.role in {Role.MAFIA, Role.CONSIGLIERE}
                if target.role == Role.GODFATHER:
                    is_mafia = False
                if is_mafia:
                    private.setdefault(action.actor_id, []).append(f"Detective result for {target.name}: appears Mafia.")
                    if game.config.detective_direct_eliminate:
                        deaths.add(target.user_id)
                        detective_caught_name = target.name
                else:
                    detective_missed = True
                    private.setdefault(action.actor_id, []).append(f"Detective result for {target.name}: appears not Mafia.")
            elif action.ability == "consigliere_investigate":
                private.setdefault(action.actor_id, []).append(
                    f"Consigliere result for {target.name}: {target.role.value if target.role else 'unknown'}."
                )
            elif action.ability == "peep":
                peeper = game.players[action.actor_id]
                private.setdefault(action.actor_id, []).append(
                    f"Peeping-Tom result for {target.name}: {target.role.value if target.role else 'unknown'}."
                )
                if target.role in MAFIA_ROLES or target.user_id == mafia_target:
                    peeping_tom_spotted = True
                    for mafia_member in game.alive_players:
                        if mafia_member.role in MAFIA_ROLES:
                            private.setdefault(mafia_member.user_id, []).append(f"Alert: {peeper.name} (Peeping-Tom) was caught peeking tonight!")

        # 7. Resolve attacks (Mafia, Vigilante, Serial Killer)
        doctor_saved_name: str | None = None
        bodyguard_saves: list[tuple[str, str]] = []
        vigilante_guilt_name: str | None = None
        intercepted_guards: set[int] = set()
        saved_ids: set[int] = set()

        def _apply_attack(target_id: int, *, is_mafia_attack: bool = False) -> bool:
            nonlocal doctor_saved_name
            target = game.players.get(target_id)
            if target is None or not target.alive or target_id in grandma_ids:
                return False
            bodyguard_id = guarded.get(target_id)
            if bodyguard_id is not None and bodyguard_id not in intercepted_guards:
                deaths.add(bodyguard_id)
                intercepted_guards.add(bodyguard_id)
                bodyguard_saves.append((game.players[bodyguard_id].name, target.name))
                return False
            if target_id in protected:
                saved_ids.add(target_id)
                if is_mafia_attack:
                    doctor_saved_name = target.name
                return False
            deaths.add(target_id)
            return True

        if mafia_target is not None:
            _apply_attack(mafia_target, is_mafia_attack=True)

        for action in actions:
            if action.ability == "serial_kill":
                _apply_attack(action.target_id)
            elif action.ability == "vigilante_attack":
                killed = _apply_attack(action.target_id)
                target = game.players.get(action.target_id)
                if killed and target is not None and target.role not in MAFIA_ROLES:
                    deaths.add(action.actor_id)
                    vigilante_guilt_name = game.players[action.actor_id].name

        for action in actions:
            if action.ability == "protect":
                result = "your protection stopped an attack" if action.target_id in saved_ids else "your protection was not needed"
                private.setdefault(action.actor_id, []).append(f"Doctor report for {game.players[action.target_id].name}: {result}.")

        heartbreak_victims = cls._apply_heartbreak(game, deaths)
        eliminations = cls._eliminate(game, deaths, Phase.NIGHT)
        game.night_actions.clear()
        for user_id, lines in private.items():
            game.private_results.setdefault(user_id, []).extend(lines)

        return NightOutcome(
            eliminations=eliminations,
            private_results=private,
            mafia_target_name=mafia_target_name,
            mafia_unanimous=mafia_unanimous,
            doctor_saved_name=doctor_saved_name,
            bodyguard_saves=tuple(bodyguard_saves),
            detective_caught_name=detective_caught_name,
            detective_missed=detective_missed,
            vigilante_guilt_name=vigilante_guilt_name,
            grandma_victims=tuple(grandma_victims),
            lawyer_protected_name=lawyer_protected_name,
            cupid_linked=cupid_linked,
            heartbreak_victims=tuple(heartbreak_victims),
            peeping_tom_spotted=peeping_tom_spotted,
        )

    @staticmethod
    def _apply_heartbreak(game: GameState, deaths: set[int]) -> list[str]:
        """If one Lover dies, the other dies of a broken heart in the same step."""
        heartbreak: list[str] = []
        if game.lovers is None:
            return heartbreak
        lover_a, lover_b = game.lovers
        if lover_a in deaths and lover_b not in deaths and lover_b in game.players and game.players[lover_b].alive:
            deaths.add(lover_b)
            heartbreak.append(game.players[lover_b].name)
        elif lover_b in deaths and lover_a not in deaths and lover_a in game.players and game.players[lover_a].alive:
            deaths.add(lover_a)
            heartbreak.append(game.players[lover_a].name)
        return heartbreak

    @classmethod
    def valid_accuse_targets(cls, game: GameState, accuser_id: int) -> list[PlayerState]:
        return [player for player in game.alive_players if player.user_id not in (accuser_id, game.immune_from_vote_id)]

    @classmethod
    def accusations_required(cls, game: GameState, accuser_id: int) -> int:
        return min(2, len(cls.valid_accuse_targets(game, accuser_id)))

    @classmethod
    def accuse(cls, game: GameState, accuser_id: int, target_ids: list[int]) -> None:
        if game.phase != Phase.ACCUSATION:
            msg = "Accusations can only be made during the Accusation phase."
            raise ValueError(msg)
        accuser = game.players.get(accuser_id)
        if accuser is None or not accuser.alive:
            msg = "Only living players can make an accusation."
            raise ValueError(msg)
        required = cls.accusations_required(game, accuser_id)
        valid_ids = {player.user_id for player in cls.valid_accuse_targets(game, accuser_id)}
        if len(target_ids) != required or len(set(target_ids)) != required or not valid_ids.issuperset(target_ids):
            msg = f"Choose {required} different players who can be accused."
            raise ValueError(msg)
        game.accusation_ballots[accuser_id] = tuple(target_ids)

    @classmethod
    def accusation_counts(cls, game: GameState) -> Counter[int]:
        """Count how many living players named each living, unprotected suspect."""
        alive = {player.user_id for player in game.alive_players}
        return Counter(
            target_id
            for voter_id, targets in game.accusation_ballots.items()
            if voter_id in alive
            for target_id in targets
            if target_id in alive and target_id != game.immune_from_vote_id
        )

    @classmethod
    def build_trial_queue(cls, game: GameState) -> None:
        """Queue the most-named suspects for trial, breaking ties randomly."""
        counts = cls.accusation_counts(game)
        ranked = sorted(counts)
        random.Random(f"{game.game_id}:{game.day_number}").shuffle(ranked)
        ranked.sort(key=lambda user_id: counts[user_id], reverse=True)
        game.trial_queue = ranked[: game.config.max_trials_per_day]

    @classmethod
    def next_trial(cls, game: GameState) -> bool:
        """Put the next queued suspect on trial. Returns False if there is none."""
        while game.trial_queue:
            accused_id = game.trial_queue.pop(0)
            accused = game.players.get(accused_id)
            accusers = [voter_id for voter_id, targets in game.accusation_ballots.items() if accused_id in targets and game.players[voter_id].alive]
            if accused is None or not accused.alive or not accusers:
                continue
            game.accused_id = accused_id
            game.accuser_id = random.Random(f"{game.game_id}:{game.day_number}:{accused_id}").choice(accusers)
            return True
        return False

    @classmethod
    def reveal_mayor(cls, game: GameState, user_id: int) -> None:
        player = game.players.get(user_id)
        if player is None or not player.alive or player.role != Role.MAYOR:
            msg = "Only a living Mayor can reveal their role."
            raise ValueError(msg)
        if game.revealed_mayor_id == user_id:
            msg = "You have already revealed yourself as Mayor."
            raise ValueError(msg)
        game.revealed_mayor_id = user_id

    @classmethod
    def cast_trial_vote(cls, game: GameState, voter_id: int, *, guilty: bool) -> None:
        if game.phase != Phase.VOTING:
            msg = "Voting is not open."
            raise ValueError(msg)
        voter = game.players.get(voter_id)
        if voter is None or not voter.alive:
            msg = "Only living players may vote."
            raise ValueError(msg)
        if voter_id not in game.trial_votes:
            game.total_votes_cast += 1
        game.trial_votes[voter_id] = guilty

    @classmethod
    def resolve_trial_vote(cls, game: GameState) -> tuple[bool, int, int, str]:
        """Resolve Guilty vs Not Guilty votes (revealed Mayor counts as 2)."""
        if game.phase != Phase.VOTING:
            msg = "Voting can only be resolved after the Voting phase."
            raise ValueError(msg)
        accused = game.players.get(game.accused_id) if game.accused_id is not None else None
        if accused is None or not accused.alive:
            return False, 0, 0, "No accused player was on trial."

        guilty_votes = 0
        not_guilty_votes = 0
        for voter_id, is_guilty in game.trial_votes.items():
            voter = game.players.get(voter_id)
            if voter is None or not voter.alive:
                continue
            weight = 2 if voter_id == game.revealed_mayor_id else 1
            if is_guilty:
                guilty_votes += weight
            else:
                not_guilty_votes += weight

        game.last_vote_counts = {accused.user_id: guilty_votes} if guilty_votes else {}
        if guilty_votes > not_guilty_votes:
            return (
                True,
                guilty_votes,
                not_guilty_votes,
                f"**{accused.name}** was voted **Guilty** ({guilty_votes} Guilty vs {not_guilty_votes} Not Guilty).",
            )
        return (
            False,
            guilty_votes,
            not_guilty_votes,
            f"**{accused.name}** was voted **Not Guilty** ({guilty_votes} Guilty vs {not_guilty_votes} Not Guilty).",
        )

    @classmethod
    def execute_pending(cls, game: GameState) -> tuple[list[Elimination], str | None]:
        candidate = game.pending_execution
        game.pending_execution = None
        game.trial_votes.clear()
        if candidate is None or candidate not in game.players or not game.players[candidate].alive:
            return [], None
        player = game.players[candidate]
        deaths = {candidate}
        cls._apply_heartbreak(game, deaths)
        # Keep the executed player first in the list so the Moderator reports primary execution then heartbreak.
        ordered_ids = [candidate, *(uid for uid in deaths if uid != candidate)]
        eliminations = cls._eliminate_ordered(game, ordered_ids, Phase.EXECUTION)
        if player.role == Role.JESTER:
            game.winner = "Jester"
            game.winner_ids = {candidate}
        return eliminations, f"{player.name} was executed."

    @classmethod
    def check_winner(cls, game: GameState) -> tuple[str | None, set[int]]:
        alive = game.alive_players
        mafia = [player for player in alive if player.role in MAFIA_ROLES]
        serial_killers = [player for player in alive if player.role == Role.SERIAL_KILLER]
        non_survivors = [player for player in alive if player.role != Role.SURVIVOR]

        if game.winner == "Jester":
            survivors = {player.user_id for player in alive if player.role == Role.SURVIVOR}
            return game.winner, game.winner_ids | survivors
        if not mafia and not serial_killers:
            winner = "Town"
        elif mafia and len(mafia) >= len(alive) - len(mafia):
            winner = "Mafia"
        elif serial_killers and not mafia and len(non_survivors) == len(serial_killers):
            winner = "Serial Killer"
        else:
            return None, set()

        winner_ids = {
            player.user_id for player in alive if player.role is not None and ROLE_DEFINITIONS[player.role].team.value.upper() == winner.upper()
        }
        if winner == "Serial Killer":
            winner_ids.update(player.user_id for player in serial_killers)
        winner_ids.update(player.user_id for player in alive if player.role == Role.SURVIVOR)
        return winner, winner_ids

    @classmethod
    def remove_player(cls, game: GameState, user_id: int) -> list[Elimination]:
        player = game.players.get(user_id)
        if player is None or not player.alive:
            return []
        deaths = {user_id}
        cls._apply_heartbreak(game, deaths)
        eliminations = cls._eliminate(game, deaths, game.phase)
        for uid in deaths:
            game.night_actions.pop(uid, None)
            game.trial_votes.pop(uid, None)
            game.accusation_ballots.pop(uid, None)
            if game.pending_execution == uid:
                game.pending_execution = None
            if game.accused_id == uid:
                game.accused_id = None
                game.accuser_id = None
        return eliminations

    @staticmethod
    def _eliminate(game: GameState, player_ids: set[int], phase: Phase) -> list[Elimination]:
        return MafiaEngine._eliminate_ordered(game, sorted(player_ids), phase)

    @staticmethod
    def _eliminate_ordered(game: GameState, player_ids: list[int], phase: Phase) -> list[Elimination]:
        eliminations: list[Elimination] = []
        for user_id in player_ids:
            player = game.players.get(user_id)
            if player is None or not player.alive:
                continue
            player.alive = False
            elimination = Elimination(user_id, player.name, player.role, phase, game.day_number, game.night_number)
            game.eliminations.append(elimination)
            eliminations.append(elimination)
        return eliminations
