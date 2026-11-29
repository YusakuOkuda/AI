"""Authoritative, renderer-independent rules for one LAN FPS match."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable


class Team(str, Enum):
    BLUE = "Blue"
    RED = "Red"

    @property
    def opponent(self) -> "Team":
        return Team.RED if self is Team.BLUE else Team.BLUE


class Phase(str, Enum):
    LOBBY = "lobby"
    PLAYING = "playing"
    FINISHED = "finished"
    CLOSED = "closed"


class InputResult(str, Enum):
    HIT = "hit"
    MISS = "miss"
    EMPTY = "empty"
    INVALID_DEAD_TARGET = "invalid_dead_target"
    INVULNERABLE = "invulnerable"
    PENALIZED = "penalized"
    NOT_PLAYING = "not_playing"


def allocate_display_name(requested: str, existing_names: Iterable[str]) -> str:
    """Apply the room's case-sensitive duplicate-name and automatic-name rules."""
    used = set(existing_names)
    base = requested.strip()
    if not base:
        index = 1
        while f"Player{index}" in used:
            index += 1
        return f"Player{index}"
    if base not in used:
        return base[:20]
    index = 2
    while True:
        suffix = f" ({index})"
        candidate = f"{base[:20-len(suffix)]}{suffix}"
        if candidate not in used:
            return candidate
        index += 1


@dataclass(frozen=True)
class MatchConfig:
    max_players: int = 8
    digits: int = 2
    time_limit_seconds: int = 480
    target_kills: int = 30
    respawn_seconds: float = 5.0
    invulnerability_seconds: float = 3.0
    penalty_seconds: float = 2.0
    misses_before_penalty: int = 3

    def __post_init__(self) -> None:
        if not 2 <= self.max_players <= 8:
            raise ValueError("max_players must be between 2 and 8")
        if self.digits not in (1, 2, 3):
            raise ValueError("digits must be 1, 2, or 3")
        if not 60 <= self.time_limit_seconds <= 900:
            raise ValueError("time_limit_seconds must be between 60 and 900")
        if not 1 <= self.target_kills <= 999:
            raise ValueError("target_kills must be between 1 and 999")
        if not 3 <= self.respawn_seconds <= 10:
            raise ValueError("respawn_seconds must be between 3 and 10")

    @property
    def number_range(self) -> range:
        return range(10 ** (self.digits - 1), 10**self.digits)


@dataclass
class Player:
    player_id: str
    display_name: str
    team: Team
    connected: bool = True
    alive: bool = False
    number: int | None = None
    previous_number: int | None = None
    kills: int = 0
    deaths: int = 0
    consecutive_misses: int = 0
    total_misses: int = 0
    penalties: int = 0
    penalty_until: float = 0.0
    respawn_at: float | None = None
    invulnerable_until: float = 0.0
    x: float = 0.0
    y: float = 0.0
    z: float = 1.72
    heading: float = 0.0
    pitch: float = 0.0
    last_position_at: float = 0.0
    crouched: bool = False


@dataclass(frozen=True)
class InputEvent:
    player_id: str
    value: str


@dataclass(frozen=True)
class InputOutcome:
    player_id: str
    result: InputResult
    target_id: str | None = None
    penalty_started: bool = False


@dataclass
class MatchEngine:
    config: MatchConfig = field(default_factory=MatchConfig)
    rng: random.Random = field(default_factory=random.SystemRandom)
    phase: Phase = Phase.LOBBY
    players: dict[str, Player] = field(default_factory=dict)
    score: dict[Team, int] = field(default_factory=lambda: {Team.BLUE: 0, Team.RED: 0})
    winner: Team | None = None
    draw: bool = False
    started_at: float | None = None
    ends_at: float | None = None
    finish_reason: str | None = None
    event_log: list[dict] = field(default_factory=list)

    def add_player(self, player_id: str, display_name: str, team: Team, now: float | None = None) -> Player:
        if self.phase is not Phase.LOBBY:
            raise RuntimeError("Players may only join in the lobby")
        if player_id in self.players:
            raise ValueError("player_id already exists")
        if len(self.players) >= self.config.max_players:
            raise ValueError("Room is full")
        if sum(p.connected and p.team is Team(team) for p in self.players.values()) >= 4:
            raise ValueError("A team may have at most four players")
        name = display_name.strip()
        if not name or len(name) > 20:
            raise ValueError("display_name must contain 1 to 20 characters")
        player = Player(player_id, name, Team(team))
        self.players[player_id] = player
        self._assign_number(player)
        self.event_log.append({"type": "joined", "player_id": player_id, "team": player.team.value})
        return player

    def set_team(self, player_id: str, team: Team) -> None:
        if self.phase is not Phase.LOBBY:
            raise RuntimeError("Teams may only change in the lobby")
        player = self._player(player_id)
        team = Team(team)
        if player.team is not team and sum(p.connected and p.team is team for p in self.players.values()) >= 4:
            raise ValueError("A team may have at most four players")
        player.team = team
        self._assign_number(player)
        self.event_log.append({"type": "team_changed", "player_id": player_id, "team": player.team.value})

    def start(self, now: float | None = None) -> None:
        if self.phase is not Phase.LOBBY:
            raise RuntimeError("Match is not in the lobby")
        if not any(p.connected and p.team is Team.BLUE for p in self.players.values()):
            raise ValueError("At least one Blue player is required")
        if not any(p.connected and p.team is Team.RED for p in self.players.values()):
            raise ValueError("At least one Red player is required")
        timestamp = time.monotonic() if now is None else now
        self.phase = Phase.PLAYING
        self.started_at = timestamp
        self.ends_at = timestamp + self.config.time_limit_seconds
        spawn_indices = {Team.BLUE: 0, Team.RED: 0}
        for player in self.players.values():
            if player.connected:
                player.alive = True
                index = spawn_indices[player.team]
                spawn_indices[player.team] += 1
                offsets = ((-1.7, -22), (1.7, -22), (-1.7, -19), (1.7, -19))
                player.x, player.y = offsets[index]
                if player.team is Team.RED:
                    player.y = -player.y
                    player.heading = 180.0
                else:
                    player.heading = 0.0
                player.z = 1.72
                player.pitch = 0.0
                player.last_position_at = timestamp
        self.event_log.append({"type": "started", "at": timestamp})

    def submit(self, event: InputEvent, now: float | None = None) -> InputOutcome:
        return self.submit_batch((event,), now)[0]

    def submit_batch(self, events: Iterable[InputEvent], now: float | None = None) -> list[InputOutcome]:
        """Resolve inputs in arrival order, then evaluate end conditions once for the batch."""
        timestamp = time.monotonic() if now is None else now
        outcomes: list[InputOutcome] = []
        if self.phase is not Phase.PLAYING:
            return [InputOutcome(e.player_id, InputResult.NOT_PLAYING) for e in events]
        if self.ends_at is not None and timestamp > self.ends_at:
            self._check_finish(timestamp)
            return [InputOutcome(e.player_id, InputResult.NOT_PLAYING) for e in events]
        for event in events:
            outcomes.append(self._resolve_input(event, timestamp))
        self._check_finish(timestamp)
        return outcomes

    def _resolve_input(self, event: InputEvent, now: float) -> InputOutcome:
        player = self.players.get(event.player_id)
        if player is None or not player.connected or not player.alive:
            return InputOutcome(event.player_id, InputResult.NOT_PLAYING)
        value = event.value.strip()
        if value == "":
            return InputOutcome(event.player_id, InputResult.EMPTY)
        if now < player.penalty_until:
            return InputOutcome(event.player_id, InputResult.PENALIZED)
        if not value.isascii() or not value.isdigit() or len(value) > self.config.digits:
            return self._record_miss(player, now)
        number = int(value)
        enemies = [p for p in self.players.values()
                   if p.connected and p.team is player.team.opponent and p.number == number]
        target = next((p for p in enemies if p.alive), None)
        if target is None:
            if enemies:
                return InputOutcome(event.player_id, InputResult.INVALID_DEAD_TARGET)
            return self._record_miss(player, now)
        if now < target.invulnerable_until:
            return InputOutcome(event.player_id, InputResult.INVULNERABLE, target.player_id)

        target.alive = False
        target.deaths += 1
        target.respawn_at = now + self.config.respawn_seconds
        player.kills += 1
        self.score[player.team] += 1
        player.consecutive_misses = 0
        self.event_log.append({"type": "kill", "killer_id": player.player_id,
                               "target_id": target.player_id, "team": player.team.value})
        return InputOutcome(event.player_id, InputResult.HIT, target.player_id)

    def _record_miss(self, player: Player, now: float) -> InputOutcome:
        player.total_misses += 1
        player.consecutive_misses += 1
        penalty_started = player.consecutive_misses >= self.config.misses_before_penalty
        if penalty_started:
            player.consecutive_misses = 0
            player.penalties += 1
            player.penalty_until = now + self.config.penalty_seconds
            self.event_log.append({"type": "penalty", "player_id": player.player_id,
                                   "until": player.penalty_until})
        return InputOutcome(player.player_id, InputResult.MISS, penalty_started=penalty_started)

    def tick(self, now: float | None = None) -> list[str]:
        timestamp = time.monotonic() if now is None else now
        respawned: list[str] = []
        if self.phase is not Phase.PLAYING:
            return respawned
        for player in self.players.values():
            if (player.connected and not player.alive and player.respawn_at is not None
                    and timestamp >= player.respawn_at):
                player.alive = True
                player.previous_number = player.number
                player.number = self._choose_number(player, avoid_previous=True)
                player.respawn_at = None
                player.invulnerable_until = timestamp + self.config.invulnerability_seconds
                player.x, player.y = ((-1.7, -22) if player.team is Team.BLUE else (-1.7, 22))
                player.z = 1.72
                player.last_position_at = timestamp
                self.event_log.append({"type": "respawn", "player_id": player.player_id,
                                       "number": player.number})
                respawned.append(player.player_id)
        self._check_finish(timestamp)
        return respawned

    def disconnect(self, player_id: str, now: float | None = None) -> None:
        timestamp = time.monotonic() if now is None else now
        self._check_finish(timestamp)
        player = self._player(player_id)
        if not player.connected:
            return
        player.connected = False
        player.alive = False
        if self.phase is Phase.PLAYING:
            for team in Team:
                if not any(p.connected and p.team is team for p in self.players.values()):
                    self.phase = Phase.FINISHED
                    remaining = [t for t in Team if any(p.connected and p.team is t for p in self.players.values())]
                    self.draw = len(remaining) == 0
                    self.winner = remaining[0] if remaining else None
                    self.finish_reason = "both_teams_left" if self.draw else "team_left"
                    break
        self.event_log.append({"type": "disconnected", "player_id": player_id})

    def visible_enemy_numbers(self, viewer_id: str, visible_enemy_ids: set[str]) -> dict[str, int]:
        """Return only server-approved visible enemies' numbers for this recipient."""
        viewer = self._player(viewer_id)
        if not viewer.connected or not viewer.alive or self.phase is not Phase.PLAYING:
            return {}
        return {
            enemy.player_id: enemy.number
            for enemy in self.players.values()
            if enemy.player_id in visible_enemy_ids and enemy.connected and enemy.alive
            and enemy.team is viewer.team.opponent and enemy.number is not None
        }

    def public_snapshot(self, viewer_id: str | None = None,
                        visible_enemy_ids: set[str] | None = None) -> dict:
        visible = self.visible_enemy_numbers(viewer_id, visible_enemy_ids or set()) if viewer_id else {}
        return {
            "phase": self.phase.value,
            "number_digits": self.config.digits,
            "score": {team.value: self.score[team] for team in Team},
            "remaining": max(0, int((self.ends_at or 0) - time.monotonic())) if self.phase is Phase.PLAYING else 0,
            "players": [
                {"id": p.player_id, "name": p.display_name, "team": p.team.value,
                 "alive": p.alive, "kills": p.kills, "deaths": p.deaths,
                 "x": p.x, "y": p.y, "z": p.z, "heading": p.heading,
                 "pitch": p.pitch, "crouched": p.crouched,
                 "respawn_in": max(0.0, p.respawn_at - time.monotonic()) if p.respawn_at else 0.0,
                 "visible_number": visible.get(p.player_id)}
                for p in self.players.values() if p.connected
            ],
            "winner": self.winner.value if self.winner else None,
            "draw": self.draw,
            "finish_reason": self.finish_reason,
        }

    def _assign_number(self, player: Player) -> None:
        player.number = self._choose_number(player, avoid_previous=False)

    def _choose_number(self, player: Player, avoid_previous: bool) -> int:
        used = {p.number for p in self.players.values()
                if p.player_id != player.player_id and p.connected
                and p.team is player.team and p.number is not None}
        choices = [n for n in self.config.number_range if n not in used
                   and (not avoid_previous or n != player.previous_number)]
        if not choices:
            raise RuntimeError("No unique enemy number is available for this player")
        return self.rng.choice(choices)

    def _check_finish(self, now: float) -> None:
        if self.phase is not Phase.PLAYING:
            return
        reached = [team for team in Team if self.score[team] >= self.config.target_kills]
        if reached:
            self.phase = Phase.FINISHED
            self.draw = len(reached) == 2 or self.score[Team.BLUE] == self.score[Team.RED]
            self.winner = None if self.draw else max(Team, key=lambda team: self.score[team])
            self.finish_reason = "target_kills"
            self.event_log.append({"type": "finished", "reason": self.finish_reason,
                                   "winner": self.winner.value if self.winner else None,
                                   "draw": self.draw})
            return
        if self.ends_at is not None and now >= self.ends_at:
            self.phase = Phase.FINISHED
            self.draw = self.score[Team.BLUE] == self.score[Team.RED]
            self.winner = None if self.draw else max(Team, key=lambda team: self.score[team])
            self.finish_reason = "time_limit"
            self.event_log.append({"type": "finished", "reason": self.finish_reason,
                                   "winner": self.winner.value if self.winner else None,
                                   "draw": self.draw})

    def _player(self, player_id: str) -> Player:
        try:
            return self.players[player_id]
        except KeyError as exc:
            raise KeyError(f"Unknown player_id: {player_id}") from exc
