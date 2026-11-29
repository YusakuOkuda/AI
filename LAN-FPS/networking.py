"""TCP room server and client for the LAN FPS control plane."""

from __future__ import annotations

import json
import math
import secrets
import socket
import socketserver
import threading
import time
import uuid
import logging
from typing import Any

from game_rules import InputEvent, MatchConfig, MatchEngine, Phase, Team, allocate_display_name
from map_layout import SOLID_AABBS, position_blocked, segment_intersects_box

MAX_MESSAGE_BYTES = 16 * 1024
DEFAULT_PORT = 47653
DISCOVERY_PORT = 47654
CLIENT_TIMEOUT_SECONDS = 6.0
LOGGER = logging.getLogger(__name__)


class RoomService:
    """Threaded TCP endpoint that keeps the authoritative match state on host."""

    def __init__(self, host_name: str, room_code: str, config: MatchConfig | None = None,
                 bind_host: str = "0.0.0.0", port: int = DEFAULT_PORT):
        self.engine = MatchEngine(config=config or MatchConfig())
        self.room_code = room_code
        self.lock = threading.RLock()
        self._input_condition = threading.Condition()
        self._pending_inputs = []
        self._input_batch_active = False
        self.ready: dict[str, bool] = {}
        self.tokens: dict[str, str] = {}
        self.last_seen: dict[str, float] = {}
        self.host_id = uuid.uuid4().hex
        self.host_token = secrets.token_urlsafe(32)
        self.engine.add_player(self.host_id, host_name, Team.BLUE)
        self.tokens[self.host_token] = self.host_id
        self.last_seen[self.host_id] = time.monotonic()
        self.ready[self.host_id] = False
        server_type, handler_type = self._make_server_type()
        self.server = server_type((bind_host, port), handler_type)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="warehouse-lan-server", daemon=True)
        self.thread.start()
        self._discovery_socket = None
        self._discovery_thread = None
        try:
            self._discovery_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._discovery_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._discovery_socket.bind(("0.0.0.0", DISCOVERY_PORT))
            self._discovery_socket.settimeout(0.5)
            self._discovery_thread = threading.Thread(target=self._serve_discovery,
                                                       name="warehouse-lan-discovery", daemon=True)
            self._discovery_thread.start()
        except OSError:
            LOGGER.exception("LAN discovery could not bind UDP port %s", DISCOVERY_PORT)

    @property
    def address(self) -> tuple[str, int]:
        host, port = self.server.server_address[:2]
        return str(host), int(port)

    def close(self) -> None:
        if self._discovery_socket:
            self._discovery_socket.close()
        if self._discovery_thread:
            self._discovery_thread.join(timeout=1)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        with self.lock:
            self.engine.phase = Phase.CLOSED

    def _serve_discovery(self) -> None:
        while self._discovery_socket:
            try:
                packet, address = self._discovery_socket.recvfrom(256)
            except socket.timeout:
                continue
            except OSError:
                return
            if packet not in (b"WAREHOUSE_DISCOVER", f"WAREHOUSE_DISCOVER:{self.room_code}".encode("ascii")):
                continue
            if self.engine.phase in (Phase.CLOSED, Phase.FINISHED):
                continue
            response = json.dumps({"room_code": self.room_code,
                                   "port": self.address[1]}).encode("ascii")
            try:
                self._discovery_socket.sendto(response, address)
            except OSError:
                return

    def _make_server_type(self):
        service = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                self.connection.settimeout(5.0)
                line = self.rfile.readline(MAX_MESSAGE_BYTES + 1)
                if not line or len(line) > MAX_MESSAGE_BYTES or not line.endswith(b"\n"):
                    self._send({"ok": False, "error": "invalid_message"})
                    return
                try:
                    request = json.loads(line.decode("utf-8"))
                    if not isinstance(request, dict):
                        raise ValueError("request must be an object")
                    result = service.dispatch(request)
                    self._send({"ok": True, "result": result})
                except (UnicodeError, json.JSONDecodeError):
                    self._send({"ok": False, "error": "invalid_json"})
                except (ValueError, TypeError, KeyError, RuntimeError) as exc:
                    self._send({"ok": False, "error": str(exc)[:160]})

            def _send(self, payload: dict) -> None:
                try:
                    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                    self.wfile.write(data)
                    self.wfile.flush()
                except OSError:
                    pass

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True
            request_queue_size = 16

        return Server, Handler

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        if not isinstance(command, str):
            raise ValueError("missing command")
        if command == "input":
            return self._dispatch_input(request)
        with self.lock:
            now = time.monotonic()
            self._prune_stale_players(now)
            self.engine.tick(now)
            if command == "join":
                return self._join(request)
            player_id = self._authenticate(request.get("token"))
            if command == "snapshot":
                visible = self._visible_enemies(player_id) if self.engine.phase is Phase.PLAYING else set()
                return {"snapshot": self.engine.public_snapshot(player_id, visible),
                        "ready": dict(self.ready), "room_code": self.room_code}
            if command == "sync":
                player = self.engine.players[player_id]
                if self.engine.phase is not Phase.PLAYING or not player.alive:
                    visible = self._visible_enemies(player_id) if self.engine.phase is Phase.PLAYING else set()
                    return {"accepted": False, "snapshot": self.engine.public_snapshot(player_id, visible)}
                try:
                    x, y, z = (float(request[key]) for key in ("x", "y", "z"))
                    heading = float(request["heading"]) % 360.0
                    pitch = max(-75.0, min(75.0, float(request["pitch"])))
                    crouched = request.get("crouched", False)
                    sprinting = request.get("sprinting", False)
                    values = (x, y, z, heading, pitch)
                    if not all(math.isfinite(value) for value in values) or type(crouched) is not bool or type(sprinting) is not bool:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise ValueError("invalid player state")
                elapsed = min(0.25, max(0.02, now - player.last_position_at))
                max_speed = 9.0 if sprinting and not crouched else 3.2 if crouched else 5.6
                allowed_distance = max_speed * elapsed + 0.5
                if math.hypot(x - player.x, y - player.y) > allowed_distance:
                    return self._sync_rejected(player_id)
                if abs(z - player.z) > 7.0 * elapsed + 0.55 or not 0.95 <= z <= 3.3:
                    return self._sync_rejected(player_id)
                if position_blocked(x, y, z, crouched):
                    return self._sync_rejected(player_id)
                for other in self.engine.players.values():
                    if other.player_id == player_id or not other.connected or not other.alive:
                        continue
                    if abs(z - other.z) < 1.5 and math.hypot(x - other.x, y - other.y) < 0.84:
                        return self._sync_rejected(player_id)
                player.x, player.y, player.z = x, y, z
                player.heading, player.pitch = heading, pitch
                player.crouched = crouched
                player.last_position_at = now
                visible = self._visible_enemies(player_id)
                return {"accepted": True, "snapshot": self.engine.public_snapshot(player_id, visible)}
            if command == "set_team":
                target_id = request.get("player_id", player_id)
                if target_id != player_id and player_id != self.host_id:
                    raise ValueError("only host may change another player's team")
                team = Team(request.get("team"))
                self.engine.set_team(target_id, team)
                return {"player_id": target_id, "team": team.value}
            if command == "set_ready":
                if self.engine.phase is not Phase.LOBBY:
                    raise ValueError("ready state is lobby-only")
                ready = request.get("ready")
                if not isinstance(ready, bool):
                    raise ValueError("ready must be a boolean")
                self.ready[player_id] = ready
                return {"ready": ready}
            if command == "start":
                if player_id != self.host_id:
                    raise ValueError("only host may start the match")
                self.engine.start(now)
                return {"phase": self.engine.phase.value, "started_at": self.engine.started_at}
            if command == "leave":
                self.engine.disconnect(player_id, now)
                self.ready.pop(player_id, None)
                return {"left": True}
            if command == "ping":
                return {"server_time": now, "player_id": player_id}
            raise ValueError("unknown command")

    def _dispatch_input(self, request: dict[str, Any]) -> dict[str, Any]:
        value = request.get("value")
        if not isinstance(value, str) or len(value) > 8:
            raise ValueError("value must be a short string")
        with self.lock:
            now = time.monotonic()
            self._prune_stale_players(now)
            self.engine.tick(now)
            player_id = self._authenticate(request.get("token"))
        item = {"event": InputEvent(player_id, value), "ready": threading.Event(), "outcome": None}
        with self._input_condition:
            self._pending_inputs.append(item)
            leader = not self._input_batch_active
            if leader:
                self._input_batch_active = True
            if not leader:
                self._input_condition.wait_for(lambda: item["ready"].is_set(), timeout=0.06)
        if leader:
            # Let concurrently arriving network inputs enter one authoritative batch.
            with self._input_condition:
                self._input_condition.wait(timeout=0.03)
                batch = self._pending_inputs
                self._pending_inputs = []
                self._input_batch_active = False
            with self.lock:
                outcomes = self.engine.submit_batch([entry["event"] for entry in batch], time.monotonic())
            for entry, outcome in zip(batch, outcomes):
                entry["outcome"] = outcome
                entry["ready"].set()
            with self._input_condition:
                self._input_condition.notify_all()
        elif not item["ready"].wait(timeout=0.06):
            raise TimeoutError("input batch timed out")
        outcome = item["outcome"]
        if outcome is None:
            raise RuntimeError("input was not resolved")
        return {"result": outcome.result.value, "target_id": outcome.target_id,
                "penalty_started": outcome.penalty_started}

    def _join(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.engine.phase is not Phase.LOBBY:
            raise ValueError("match_in_progress")
        team = Team(request.get("team", Team.RED.value))
        requested_name = request.get("display_name", "")
        if not isinstance(requested_name, str):
            raise ValueError("display_name must be text")
        existing = [p.display_name for p in self.engine.players.values() if p.connected]
        display_name = allocate_display_name(requested_name, existing)
        player_id = uuid.uuid4().hex
        player = self.engine.add_player(player_id, display_name, team)
        token = secrets.token_urlsafe(32)
        self.tokens[token] = player_id
        self.last_seen[player_id] = time.monotonic()
        self.ready[player_id] = False
        return {"token": token, "player_id": player.player_id,
                "display_name": player.display_name, "team": player.team.value}

    def _authenticate(self, token: Any) -> str:
        if not isinstance(token, str) or len(token) > 128:
            raise ValueError("invalid_token")
        player_id = self.tokens.get(token)
        player = self.engine.players.get(player_id) if player_id else None
        if player is None or not player.connected:
            raise ValueError("invalid_token")
        self.last_seen[player_id] = time.monotonic()
        return player_id

    def _prune_stale_players(self, now: float) -> None:
        for player_id, last_seen in list(self.last_seen.items()):
            if now - last_seen <= CLIENT_TIMEOUT_SECONDS:
                continue
            player = self.engine.players.get(player_id)
            if player is None or not player.connected:
                continue
            self.engine.disconnect(player_id, now)
            self.ready.pop(player_id, None)
            self.last_seen.pop(player_id, None)
            if player_id == self.host_id:
                self.engine.phase = Phase.CLOSED

    def _sync_rejected(self, player_id: str) -> dict[str, Any]:
        visible = self._visible_enemies(player_id)
        return {"accepted": False, "snapshot": self.engine.public_snapshot(player_id, visible)}

    def _visible_enemies(self, viewer_id: str) -> set[str]:
        viewer = self.engine.players.get(viewer_id)
        if viewer is None or not viewer.alive:
            return set()
        visible: set[str] = set()
        for target in self.engine.players.values():
            if not target.connected or not target.alive or target.team is viewer.team:
                continue
            dx, dy = target.x - viewer.x, target.y - viewer.y
            horizontal = math.hypot(dx, dy)
            if horizontal < 0.01:
                visible.add(target.player_id)
                continue
            direction = math.degrees(math.atan2(dx, dy))
            yaw_delta = (direction - viewer.heading + 180.0) % 360.0 - 180.0
            if abs(yaw_delta) > 55.0:
                continue
            target_eye = target.z + (0.12 if target.crouched else 0.25)
            vertical_angle = math.degrees(math.atan2(target_eye - viewer.z, horizontal))
            if abs(vertical_angle - viewer.pitch) > 40.0:
                continue
            start = (viewer.x, viewer.y, viewer.z)
            end = (target.x, target.y, target_eye)
            if any(segment_intersects_box(start, end, box) for box in SOLID_AABBS):
                continue
            visible.add(target.player_id)
        return visible


class LANClient:
    """One-request TCP client helper for the game and manual LAN diagnosis."""

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = 3.0,
                 token: str | None = None):
        self.host, self.port, self.timeout, self.token = host, port, timeout, token

    def request(self, command: str, **payload) -> dict[str, Any]:
        request = {"command": command, **payload}
        if self.token is not None:
            request["token"] = self.token
        encoded = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(encoded) > MAX_MESSAGE_BYTES:
            raise ValueError("request is too large")
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as connection:
            connection.sendall(encoded)
            with connection.makefile("rb") as stream:
                line = stream.readline(MAX_MESSAGE_BYTES + 1)
        if not line or len(line) > MAX_MESSAGE_BYTES:
            raise ConnectionError("invalid response from room host")
        response = json.loads(line.decode("utf-8"))
        if not response.get("ok"):
            raise RuntimeError(response.get("error", "room request failed"))
        return response["result"]

    def join(self, display_name: str, team: str = "Red") -> dict[str, Any]:
        result = self.request("join", display_name=display_name, team=team)
        self.token = result["token"]
        return result


def discover_rooms(timeout: float = 1.0, room_code: str | None = None) -> list[dict[str, Any]]:
    """Search broadcast-visible hosts. Returns an empty list if LAN broadcast is filtered."""
    query = (f"WAREHOUSE_DISCOVER:{room_code}" if room_code else "WAREHOUSE_DISCOVER").encode("ascii")
    found: dict[tuple[str, int], dict[str, Any]] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.1)
        sock.bind(("", 0))
        sock.sendto(query, ("255.255.255.255", DISCOVERY_PORT))
        deadline = time.monotonic() + max(0.1, timeout)
        while time.monotonic() < deadline:
            try:
                payload, (host, _port) = sock.recvfrom(512)
                room = json.loads(payload.decode("ascii"))
                endpoint = (host, int(room["port"]))
                if room_code is None or room.get("room_code") == room_code.upper():
                    found[endpoint] = {"host": host, "port": endpoint[1],
                                       "room_code": room.get("room_code", "")}
            except socket.timeout:
                continue
            except (OSError, UnicodeError, ValueError, KeyError, json.JSONDecodeError):
                continue
    return list(found.values())
