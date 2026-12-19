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
    JESTER = "Jester"
    SERIAL_KILLER = "Serial Killer"
    SURVIVOR = "Survivor"


MINIMUM_PLAYER_COUNT = 6
MAXIMUM_PLAYER_COUNT = 15
MAX_PRESET_PLAYER_COUNT = 12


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
        "Submit a target; Mafia choices are resolved by plurality.",
        "Cannot target a living Mafia member.",
        "non_mafia",
    ),
    Role.GODFATHER: RoleDefinition(
        Team.MAFIA,
        "Help the Mafia eliminate the Town.",
        "mafia_attack",
        "Night",
        "Submit a target; Mafia choices are resolved by plurality.",
        "Cannot target a living Mafia member. Appears Town to the Detective.",
        "non_mafia",
    ),
    Role.CONSIGLIERE: RoleDefinition(
        Team.MAFIA,
        "Help the Mafia eliminate the Town.",
        "consigliere_investigate",
        "Night",
        "Learn the target's exact role privately.",
        "Cannot investigate yourself or a dead player.",
    ),
    Role.VILLAGER: RoleDefinition(
        Team.TOWN,
        "Find and eliminate the Mafia through discussion and voting.",
        None,
        "Day",
        "Discuss and vote to execute a player.",
        "Has no night action.",
    ),
    Role.DETECTIVE: RoleDefinition(
        Team.TOWN,
        "Find and eliminate the Mafia through discussion and voting.",
        "investigate",
        "Night",
        "Learn privately whether the target appears to be Mafia.",
        "Cannot investigate yourself; the Godfather appears Town.",
    ),
    Role.DOCTOR: RoleDefinition(
        Team.TOWN,
        "Keep the Town alive and help eliminate the Mafia.",
        "protect",
        "Night",
        "Protect one living player from attacks.",
        "May protect yourself; protection does not stack.",
        "alive",
    ),
    Role.VIGILANTE: RoleDefinition(
        Team.TOWN,
        "Help the Town eliminate the Mafia.",
        "vigilante_attack",
        "Night",
        "Attack one living player.",
        "One use per game; an attack on Town can harm the Town.",
        max_uses=1,
    ),
    Role.BODYGUARD: RoleDefinition(
        Team.TOWN,
        "Protect players and help the Town eliminate the Mafia.",
        "bodyguard",
        "Night",
        "Guard one other player; intercepting an attack kills you instead.",
        "Cannot guard yourself.",
    ),
    Role.JESTER: RoleDefinition(
        Team.NEUTRAL,
        "Get yourself eliminated by a public vote.",
        None,
        "Voting",
        "You win if the Town executes you by vote.",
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
        Team.NEUTRAL, "Survive until the game ends.", None, "Any", "No action is required.", "Wins alongside the faction that ends the game."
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
    voting_seconds: float = 45
    execution_seconds: float = 10
    status_update_seconds: float = 15
    minimum_phase_seconds: float = 5
    bot_action_delay_seconds: float = 1.5
    bot_mafia_wait_seconds: float = 8
    ai_enabled: bool = True
    ai_reply_cooldown_seconds: float = 12.0
    reveal_roles: bool = True
    public_voting: bool = False
    majority_vote: bool = False

    def duration_for(self, phase: Phase) -> float:
        return {
            Phase.LOBBY: self.lobby_seconds,
            Phase.ROLE_ASSIGNMENT: self.role_assignment_seconds,
            Phase.NIGHT: self.night_seconds,
            Phase.DAY: self.discussion_seconds,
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


@dataclass(frozen=True, slots=True)
class Elimination:
    user_id: int
    name: str
    role: Role | None
    phase: Phase
    day_number: int
    night_number: int


@dataclass(slots=True)
class GameState:
    game_id: str
    guild_id: int
    channel_id: int
    host_id: int
    config: GameConfig = field(default_factory=GameConfig)
    phase: Phase = Phase.LOBBY
    players: dict[int, PlayerState] = field(default_factory=dict)
    night_actions: dict[int, NightAction] = field(default_factory=dict)
    votes: dict[int, int | None] = field(default_factory=dict)
    last_vote_counts: dict[int, int] = field(default_factory=dict)
    private_results: dict[int, list[str]] = field(default_factory=dict)
    eliminations: list[Elimination] = field(default_factory=list)
    public_history: list[str] = field(default_factory=list)
    day_chat: list[str] = field(default_factory=list)
    ai_notes: dict[int, list[str]] = field(default_factory=dict)
    last_ai_reply_at: float = 0.0
    discussion_focus: str | None = None
    log_offset: int = 0
    phase_durations: defaultdict[Phase, float] = field(default_factory=lambda: defaultdict(float))
    phase_counts: Counter[Phase] = field(default_factory=Counter)
    created_at: float = field(default_factory=time.monotonic)
    phase_started_at: float = field(default_factory=time.monotonic)
    overall_started_at: float | None = None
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
    discussion_event: asyncio.Event = field(default_factory=asyncio.Event)
    status_message: discord.PartialMessage | None = None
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
        8: (Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE, Role.DETECTIVE, Role.DOCTOR, Role.VILLAGER, Role.VILLAGER, Role.VILLAGER),
        9: (Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE, Role.DETECTIVE, Role.DOCTOR, Role.VIGILANTE, Role.VILLAGER, Role.VILLAGER, Role.VILLAGER),
        10: (
            Role.MAFIA,
            Role.GODFATHER,
            Role.CONSIGLIERE,
            Role.DETECTIVE,
            Role.DOCTOR,
            Role.VIGILANTE,
            Role.JESTER,
            Role.VILLAGER,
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
            Role.JESTER,
            Role.SERIAL_KILLER,
            Role.VILLAGER,
            Role.VILLAGER,
            Role.VILLAGER,
        ),
        12: (
            Role.MAFIA,
            Role.GODFATHER,
            Role.CONSIGLIERE,
            Role.DETECTIVE,
            Role.DOCTOR,
            Role.VIGILANTE,
            Role.BODYGUARD,
            Role.JESTER,
            Role.SERIAL_KILLER,
            Role.SURVIVOR,
            Role.VILLAGER,
            Role.VILLAGER,
        ),
    }

    @classmethod
    def role_deck(cls, player_count: int) -> list[Role]:
        if not MINIMUM_PLAYER_COUNT <= player_count <= MAXIMUM_PLAYER_COUNT:
            msg = "Mafia games need between 6 and 15 players."
            raise ValueError(msg)
        if player_count <= MAX_PRESET_PLAYER_COUNT:
            return list(cls._ROLE_COUNTS[player_count])
        return [
            *cls._ROLE_COUNTS[MAX_PRESET_PLAYER_COUNT],
            *([Role.VILLAGER] * (player_count - MAX_PRESET_PLAYER_COUNT)),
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

    @classmethod
    def eligible_night_actions(cls, game: GameState) -> dict[int, str]:
        eligible: dict[int, str] = {}
        for player in game.alive_players:
            if player.role is None:
                continue
            definition = ROLE_DEFINITIONS[player.role]
            if definition.ability is None or player.ability_uses >= (definition.max_uses or float("inf")):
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
            targets = [player for player in targets if player.role not in {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}]
        return targets

    @classmethod
    def submit_night_action(cls, game: GameState, actor_id: int, target_id: int) -> None:
        if game.phase != Phase.NIGHT:
            msg = "Night actions are only accepted at night."
            raise ValueError(msg)
        eligible = cls.eligible_night_actions(game)
        ability = eligible.get(actor_id)
        if ability is None:
            msg = "You have no available night action."
            raise ValueError(msg)
        if target_id not in {player.user_id for player in cls.valid_targets(game, actor_id)}:
            msg = "That player is not a valid target."
            raise ValueError(msg)
        actor = game.players[actor_id]
        game.night_actions[actor_id] = NightAction(actor_id, ability, target_id)
        actor.ability_uses += 1
        actor.last_action_night = game.night_number

    @classmethod
    def resolve_night(cls, game: GameState) -> tuple[list[Elimination], dict[int, list[str]]]:  # noqa: PLR0912
        if game.phase != Phase.NIGHT:
            msg = "Night actions can only be resolved after the Night phase."
            raise ValueError(msg)
        actions = tuple(game.night_actions.values())
        private: dict[int, list[str]] = {}

        mafia_votes = [action.target_id for action in actions if action.ability == "mafia_attack" and game.players[action.actor_id].alive]
        mafia_target = cls._plurality(mafia_votes)
        attack_targets = [action.target_id for action in actions if action.ability in {"vigilante_attack", "serial_kill"}]
        if mafia_target is not None:
            attack_targets.append(mafia_target)

        protected = {action.target_id for action in actions if action.ability == "protect"}
        guarded = {action.target_id: action.actor_id for action in actions if action.ability == "bodyguard" and game.players[action.actor_id].alive}

        for action in actions:
            target = game.players.get(action.target_id)
            if target is None or not target.alive:
                continue
            if action.ability == "investigate":
                result = "Mafia" if target.role in {Role.MAFIA, Role.CONSIGLIERE} else "not Mafia"
                if target.role == Role.GODFATHER:
                    result = "not Mafia"
                private.setdefault(action.actor_id, []).append(f"Detective result for {target.name}: appears {result}.")
            elif action.ability == "consigliere_investigate":
                private.setdefault(action.actor_id, []).append(
                    f"Consigliere result for {target.name}: {target.role.value if target.role else 'unknown'}."
                )

        deaths: set[int] = set()
        intercepted_guards: set[int] = set()
        for target_id in attack_targets:
            if target_id not in game.players or not game.players[target_id].alive:
                continue
            bodyguard_id = guarded.get(target_id)
            if bodyguard_id is not None and bodyguard_id not in intercepted_guards:
                deaths.add(bodyguard_id)
                intercepted_guards.add(bodyguard_id)
            elif target_id not in protected:
                deaths.add(target_id)

        eliminations = cls._eliminate(game, deaths, Phase.NIGHT)
        game.night_actions.clear()
        for user_id, lines in private.items():
            game.private_results.setdefault(user_id, []).extend(lines)
        if eliminations:
            names = ", ".join(record.name for record in eliminations)
            game.public_history.append(f"Night {game.night_number}: {names} were eliminated.")
        else:
            game.public_history.append(f"Night {game.night_number}: no one was eliminated.")
        return eliminations, private

    @staticmethod
    def _plurality(values: list[int]) -> int | None:
        if not values:
            return None
        counts = Counter(values)
        leaders = counts.most_common()
        if len(leaders) > 1 and leaders[0][1] == leaders[1][1]:
            return None
        return leaders[0][0]

    @classmethod
    def cast_vote(cls, game: GameState, voter_id: int, target_id: int | None) -> None:
        if game.phase != Phase.VOTING:
            msg = "Voting is not open."
            raise ValueError(msg)
        voter = game.players.get(voter_id)
        if voter is None or not voter.alive:
            msg = "Only living players may vote."
            raise ValueError(msg)
        if target_id is not None and (target_id not in game.players or not game.players[target_id].alive or target_id == voter_id):
            msg = "That is not a valid vote target."
            raise ValueError(msg)
        if voter_id not in game.votes:
            game.total_votes_cast += 1
        game.votes[voter_id] = target_id

    @classmethod
    def resolve_vote(cls, game: GameState) -> tuple[int | None, str]:
        if game.phase != Phase.VOTING:
            msg = "Voting can only be resolved after the Voting phase."
            raise ValueError(msg)
        counts = Counter(target for target in game.votes.values() if target is not None)
        game.last_vote_counts = dict(counts)
        if not counts:
            return None, "No player received a vote."
        leaders = counts.most_common()
        if len(leaders) > 1 and leaders[0][1] == leaders[1][1]:
            return None, "The vote was tied; nobody was executed."
        candidate, votes = leaders[0]
        if game.config.majority_vote and votes <= len(game.alive_players) / 2:
            return None, "Nobody received a majority; nobody was executed."
        return candidate, f"{game.players[candidate].name} was selected for execution."

    @classmethod
    def execute_pending(cls, game: GameState) -> tuple[Elimination | None, str | None]:
        candidate = game.pending_execution
        game.pending_execution = None
        game.votes.clear()
        if candidate is None or candidate not in game.players or not game.players[candidate].alive:
            return None, None
        player = game.players[candidate]
        elimination = cls._eliminate(game, {candidate}, Phase.EXECUTION)[0]
        game.public_history.append(f"Day {game.day_number}: {player.name} was executed.")
        if player.role == Role.JESTER:
            game.winner = "Jester"
            game.winner_ids = {candidate}
        return elimination, f"{player.name} was executed."

    @classmethod
    def check_winner(cls, game: GameState) -> tuple[str | None, set[int]]:
        alive = game.alive_players
        mafia = [player for player in alive if player.role in {Role.MAFIA, Role.GODFATHER, Role.CONSIGLIERE}]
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
    def remove_player(cls, game: GameState, user_id: int) -> Elimination | None:
        player = game.players.get(user_id)
        if player is None or not player.alive:
            return None
        elimination = cls._eliminate(game, {user_id}, game.phase)[0]
        game.night_actions.pop(user_id, None)
        game.pending_execution = None if game.pending_execution == user_id else game.pending_execution
        for voter_id, target_id in tuple(game.votes.items()):
            if user_id in (voter_id, target_id):
                game.votes.pop(voter_id, None)
        return elimination

    @staticmethod
    def _eliminate(game: GameState, player_ids: set[int], phase: Phase) -> list[Elimination]:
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
