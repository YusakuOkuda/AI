"""Panda3D entry point and keyboard-driven screen flow prototype."""

from __future__ import annotations

import logging
import math
import sys
import time
from dataclasses import replace

from panda3d.core import loadPrcFileData

from config import Settings, load_settings, save_settings
from networking import LANClient, RoomService, discover_rooms


def configure_engine(settings: Settings) -> None:
    loadPrcFileData("warehouse-fps", f"win-size {settings.width} {settings.height}")
    loadPrcFileData("warehouse-fps", f"fullscreen {'true' if settings.fullscreen else 'false'}")
    loadPrcFileData("warehouse-fps", "window-title Warehouse Numbers FPS")
    loadPrcFileData("warehouse-fps", "sync-video true")
    loadPrcFileData("warehouse-fps", "show-frame-rate-meter false")
    loadPrcFileData("warehouse-fps", "audio-library-name null")
    loadPrcFileData("warehouse-fps", "notify-level warning")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()

    try:
        from direct.gui.DirectGui import DirectButton, DirectEntry, DirectFrame, DirectLabel
        from direct.gui.OnscreenText import OnscreenText
        from direct.showbase.ShowBase import ShowBase
        from panda3d.core import (AmbientLight, ClockObject, DirectionalLight, Geom,
                                  GeomNode, GeomTriangles, GeomVertexData,
                                  GeomVertexFormat, GeomVertexWriter, NodePath,
                                  TextNode, WindowProperties)
    except ImportError:
        logging.exception("Panda3D is unavailable. Install dependencies with: python -m pip install -r requirements.txt")
        return 1

    configure_engine(settings)

    class WarehouseFPSApp(ShowBase):
        WIDTH, HEIGHT = 1280, 720
        BLUE = (0.23, 0.72, 0.87, 1)
        WHITE = (0.91, 0.95, 1, 1)
        MUTED = (0.55, 0.68, 0.75, 1)

        def __init__(self) -> None:
            super().__init__()
            self.disableMouse()
            self.setBackgroundColor(0.035, 0.055, 0.075, 1)
            self.current_settings = settings
            self.screen = "title"
            self.team = "Blue"
            self.ready = False
            self.round_seconds = 0
            self.room_code = ""
            self.panel = None
            self._countdown_task = None
            self._movement = set()
            self._yaw = 0.0
            self._pitch = 0.0
            self._vertical_speed = 0.0
            self._player_radius = 0.42
            self._player_height = 1.75
            self._map_root = None
            self._map_hud = None
            self._input_hud = None
            self._score_hud = None
            self._reticle = None
            self._network_match = False
            self._network_accumulator = 0.0
            self._digit_buffer = ""
            self._input_feedback_until = 0.0
            self._remote_avatars = {}
            self._network_snapshot = None
            self._solids = []
            self._mannequins = []
            self.room_service = None
            self.net_client = None
            self.is_host = False
            self.player_id = None
            self._last_room_signature = None
            self._network_error = ""
            self._next_room_poll = 0.0
            self.accept("escape", self.handle_escape)
            self.accept("f11", self.toggle_fullscreen)
            self.accept("window-event", self.on_window_event)
            for key in ("w", "a", "s", "d", "shift", "control"):
                self.accept(key, self.set_movement, [key, True])
                self.accept(f"{key}-up", self.set_movement, [key, False])
            self.accept("space", self.jump)
            self.accept("enter", self.submit_number)
            self.accept("backspace", self.backspace_number)
            for digit in "0123456789":
                self.accept(digit, self.type_digit, [digit])
            self.taskMgr.add(self.poll_network, "network-room-poll")
            self.show_title()

        def clear_panel(self) -> None:
            if self.panel is not None:
                self.panel.destroy()
                self.panel = None

        def new_panel(self, title: str, subtitle: str = "") -> None:
            self.clear_panel()
            self.panel = DirectFrame(
                frameColor=(0.025, 0.045, 0.065, 0.96),
                frameSize=(-0.95, 0.95, -0.88, 0.88),
                pos=(0, 0, 0),
            )
            DirectLabel(
                parent=self.panel,
                text=title,
                text_align=TextNode.ACenter,
                text_fg=self.WHITE,
                text_scale=0.075,
                frameColor=(0, 0, 0, 0),
                pos=(0, 0, 0.64),
            )
            if subtitle:
                DirectLabel(
                    parent=self.panel,
                    text=subtitle,
                    text_align=TextNode.ACenter,
                    text_fg=self.MUTED,
                    text_scale=0.031,
                    frameColor=(0, 0, 0, 0),
                    pos=(0, 0, 0.49),
                )

        def label(self, text: str, y: float, scale: float = 0.042, color=None, x: float = 0) -> None:
            DirectLabel(
                parent=self.panel,
                text=text,
                text_align=TextNode.ACenter,
                text_fg=color or self.WHITE,
                text_scale=scale,
                frameColor=(0, 0, 0, 0),
                pos=(x, 0, y),
            )

        def button(self, text: str, y: float, command, x: float = 0, width: float = 0.7) -> None:
            DirectButton(
                parent=self.panel,
                text=text,
                text_scale=0.038,
                text_fg=self.WHITE,
                frameColor=(0.08, 0.21, 0.28, 1),
                frameSize=(-width, width, -0.065, 0.065),
                pos=(x, 0, y),
                command=command,
                relief=1,
                rolloverSound=None,
                clickSound=None,
            )

        def show_title(self) -> None:
            self.release_room()
            self.screen = "title"
            self.new_panel("WAREHOUSE\nNUMBERS FPS", "LAN TEAM DEATHMATCH")
            self.label(f"Player: {self.current_settings.display_name}", 0.2, color=self.BLUE)
            self.button("CREATE ROOM", 0.02, self.create_room)
            self.button("JOIN BY IP / ROOM CODE", -0.16, self.show_join)
            self.button("CHANGE DISPLAY NAME", -0.34, self.show_name_entry)
            self.label("F11  WINDOW / FULLSCREEN        ESC  BACK OR QUIT", -0.69, 0.025, self.MUTED)
            self.label("SCREEN FLOW PREVIEW  |  NETWORKING NOT CONNECTED", -0.78, 0.022, (0.93, 0.66, 0.32, 1))

        def show_name_entry(self) -> None:
            self.screen = "name"
            self.new_panel("DISPLAY NAME", "Choose a name up to 20 characters")
            self.name_entry = DirectEntry(
                parent=self.panel,
                text="",
                initialText=self.current_settings.display_name,
                scale=0.05,
                pos=(-0.48, 0, 0.18),
                width=19,
                numLines=1,
                focus=1,
                command=self.save_name,
                frameColor=(0.09, 0.14, 0.18, 1),
                text_fg=self.WHITE,
                entryFont=None,
            )
            self.button("SAVE", -0.08, self.save_name)
            self.button("CANCEL", -0.27, self.show_title)
            self.label("ENTER saves   |   ESC returns", -0.60, 0.03, self.MUTED)

        def save_name(self, _text=None) -> None:
            value = self.name_entry.get().strip()[:20]
            if not value:
                self.label("Name cannot be empty", -0.47, 0.03, (1, 0.47, 0.35, 1))
                return
            self.current_settings = replace(self.current_settings, display_name=value)
            try:
                save_settings(self.current_settings)
            except OSError:
                logging.exception("Could not save display name")
            self.show_title()

        def create_room(self) -> None:
            self.room_code = self.make_room_code()
            try:
                self.room_service = RoomService(self.current_settings.display_name, self.room_code)
                host, port = self.room_service.address
                self.net_client = LANClient("127.0.0.1", port, token=self.room_service.host_token)
                self.player_id = self.room_service.host_id
                self.is_host = True
                self._network_error = ""
            except OSError as exc:
                logging.exception("Could not start LAN room")
                self.room_service = None
                self.net_client = None
                self._network_error = f"Could not host room: {exc}"
            self.show_lobby()

        @staticmethod
        def make_room_code() -> str:
            import secrets
            alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
            return "".join(secrets.choice(alphabet) for _ in range(6))

        def show_join(self) -> None:
            self.screen = "join"
            self.new_panel("JOIN A ROOM", "Enter the host address or a 6-character room code")
            self.join_entry = DirectEntry(
                parent=self.panel,
                text="",
                initialText="",
                scale=0.046,
                pos=(-0.53, 0, 0.18),
                width=23,
                numLines=1,
                focus=1,
                frameColor=(0.09, 0.14, 0.18, 1),
                text_fg=self.WHITE,
            )
            self.button("SEARCH LAN ROOMS", -0.06, self.join_preview)
            self.label("Or enter a host IP, IP:port, or 6-character room code above.", -0.18, 0.027, self.MUTED)
            self.button("CONNECT", -0.36, self.join_preview)
            self.button("BACK", -0.55, self.show_title)

        def join_preview(self) -> None:
            value = self.join_entry.get().strip().upper()
            try:
                if not value:
                    rooms = discover_rooms(timeout=0.8)
                elif len(value) == 6 and all(ch in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789" for ch in value):
                    rooms = discover_rooms(timeout=0.8, room_code=value)
                else:
                    endpoint = value
                    port = 47653
                    if ":" in endpoint:
                        endpoint, raw_port = endpoint.rsplit(":", 1)
                        port = int(raw_port)
                    rooms = [{"host": endpoint.lower(), "port": port, "room_code": ""}]
                if not rooms:
                    self.label("No LAN room found. Check the host IP and Windows Firewall.", -0.70, 0.024, (1, 0.47, 0.35, 1))
                    return
                room = rooms[0]
                self.net_client = LANClient(room["host"], room["port"], timeout=3.0)
                joined = self.net_client.join(self.current_settings.display_name, "Red")
                self.player_id = joined["player_id"]
                self.team = joined["team"]
                self.room_code = room.get("room_code", "")
                self.is_host = False
                self._network_error = ""
                self.show_lobby(joining=True)
            except (OSError, ValueError, RuntimeError) as exc:
                logging.info("Room connection failed: %s", exc)
                self._network_error = str(exc)
                self.label(f"Connection failed: {self._network_error[:70]}", -0.70, 0.022, (1, 0.47, 0.35, 1))

        def show_lobby(self, joining: bool = False) -> None:
            self.screen = "lobby"
            response = None
            if self.net_client:
                try:
                    response = self.net_client.request("snapshot")
                    self.room_code = response.get("room_code", self.room_code)
                    self._network_error = ""
                except (OSError, RuntimeError) as exc:
                    self._network_error = str(exc)
            self.new_panel("ROOM LOBBY", "Host-authoritative LAN lobby" if response else "Room is unavailable" if self.net_client else "Room server did not start")
            if self._network_error:
                self.label(f"Network: {self._network_error[:60]}", 0.40, 0.023, (1, 0.47, 0.35, 1))
            self.label(f"ROOM CODE  {self.room_code or '------'}", 0.31, 0.045, self.BLUE)
            if self.room_service:
                self.label(f"TCP port {self.room_service.address[1]}  |  share host IP with players", 0.23, 0.023, self.MUTED)
            players = response["snapshot"]["players"] if response else []
            if not players and not self.net_client:
                players = [{"id": "local", "name": self.current_settings.display_name,
                            "team": self.team, "alive": True}]
            self.label("BLUE TEAM", 0.12, 0.032, (0.32, 0.66, 1, 1), x=-0.47)
            self.label("RED TEAM", 0.12, 0.032, (1, 0.4, 0.36, 1), x=0.47)
            blue = [p for p in players if p["team"] == "Blue"]
            red = [p for p in players if p["team"] == "Red"]
            for index in range(4):
                y = 0.02 - index * 0.085
                if index < len(blue):
                    p = blue[index]
                    ready = (response or {}).get("ready", {}).get(p["id"], False)
                    self.label(f"{p['name']}  {'READY' if ready else 'NOT READY'}", y, 0.025, self.WHITE, x=-0.47)
                if index < len(red):
                    p = red[index]
                    ready = (response or {}).get("ready", {}).get(p["id"], False)
                    self.label(f"{p['name']}  {'READY' if ready else 'NOT READY'}", y, 0.025, self.WHITE, x=0.47)
            self.button("JOIN BLUE", -0.27, lambda: self.set_team("Blue"), x=-0.47, width=0.33)
            self.button("JOIN RED", -0.27, lambda: self.set_team("Red"), x=0.47, width=0.33)
            self.button("READY" if not self.ready else "CANCEL READY", -0.49, self.toggle_ready)
            self.button("ENTER WAREHOUSE PREVIEW", -0.64, self.enter_map_preview)
            if self.is_host and blue and red:
                self.button("START MATCH", -0.49, self.start_countdown, x=0.68, width=0.23)
            elif self.is_host:
                self.label("Both teams need at least one player to start.", -0.49, 0.022, self.MUTED, x=0.68)
            self._last_room_signature = tuple((p["id"], p["team"], (response or {}).get("ready", {}).get(p["id"], False)) for p in players)
            if joining:
                self.label("Connected to the room host.", 0.42, 0.025, self.MUTED)

        def set_team(self, team: str) -> None:
            try:
                if self.net_client:
                    self.net_client.request("set_team", team=team)
                self.team = team
            except (OSError, RuntimeError) as exc:
                self._network_error = str(exc)
            self.show_lobby()

        def toggle_ready(self) -> None:
            self.ready = not self.ready
            try:
                if self.net_client:
                    self.net_client.request("set_ready", ready=self.ready)
            except (OSError, RuntimeError) as exc:
                self._network_error = str(exc)
            self.show_lobby()

        def start_countdown(self) -> None:
            if self._countdown_task:
                self.taskMgr.remove(self._countdown_task)
            self.screen = "countdown"
            self.new_panel("3", "Match controls are disabled during countdown")
            self._countdown_value = 3
            self._countdown_task = self.taskMgr.doMethodLater(1, self.advance_countdown, "match-preview-countdown")

        def advance_countdown(self, task):
            self._countdown_value -= 1
            if self._countdown_value > 0:
                self.new_panel(str(self._countdown_value), "Match controls are disabled during countdown")
                return task.again
            self.new_panel("START!", "Screen flow preview")
            try:
                if self.net_client and self.is_host:
                    self.net_client.request("start")
            except (OSError, RuntimeError) as exc:
                self._network_error = str(exc)
                self.show_lobby()
                return task.done
            self._countdown_task = self.taskMgr.doMethodLater(1, self.show_preview_result, "match-preview-start")
            return task.done

        def show_preview_result(self, task):
            if self.net_client:
                self.show_server_match()
            else:
                self.show_lobby()
            return task.done

        def show_server_match(self) -> None:
            try:
                snapshot = self.net_client.request("snapshot")["snapshot"]
            except (OSError, RuntimeError) as exc:
                self._network_error = str(exc)
                self.show_lobby()
                return
            self.screen = "server_match"
            self.new_panel("MATCH RULES ACTIVE", "Host server started the authoritative match state")
            self.label(f"BLUE  {snapshot['score']['Blue']}     :     {snapshot['score']['Red']}  RED", 0.14, 0.052, self.BLUE)
            self.label("Enter the warehouse to play the networked match.", -0.05, 0.027, self.MUTED)
            self.button("ENTER MATCH MAP", -0.25, self.enter_map_preview)
            self.button("CLOSE ROOM / RETURN TO TITLE", -0.43, self.show_title)

        def handle_escape(self) -> None:
            if self.screen == "map" and self._digit_buffer:
                self._digit_buffer = ""
                if self._input_hud:
                    self._input_hud.setText("")
                return
            self.go_back()

        def type_digit(self, digit: str) -> None:
            if self.screen != "map" or not self._network_match or not self._network_snapshot:
                return
            limit = self._network_snapshot.get("number_digits", 3)
            if len(self._digit_buffer) < limit:
                self._digit_buffer += digit
                self._input_hud.setText(f"TARGET NUMBER: {self._digit_buffer}")

        def backspace_number(self) -> None:
            if self.screen == "map" and self._digit_buffer:
                self._digit_buffer = self._digit_buffer[:-1]
                self._input_hud.setText(f"TARGET NUMBER: {self._digit_buffer}" if self._digit_buffer else "")

        def submit_number(self) -> None:
            if self.screen != "map" or not self._network_match:
                return
            value = self._digit_buffer
            self._digit_buffer = ""
            self._input_hud.setText("")
            try:
                result = self.net_client.request("input", value=value)
                outcome = result["result"].replace("_", " ").upper()
                if result.get("target_id"):
                    target = next((p["name"] for p in self._network_snapshot["players"]
                                   if p["id"] == result["target_id"]), "opponent")
                    outcome = f"ELIMINATED {target}"
                self._input_hud.setText(outcome)
                self._input_feedback_until = time.monotonic() + 1.4
                self._network_snapshot = self.net_client.request("snapshot")["snapshot"]
                self._apply_network_snapshot(self._network_snapshot)
                if self._network_snapshot["phase"] == "finished":
                    snapshot = self._network_snapshot
                    self.exit_map_preview()
                    self.show_server_result(snapshot)
            except (OSError, RuntimeError) as exc:
                self._input_hud.setText(f"NETWORK ERROR: {str(exc)[:40]}")
                self._input_feedback_until = time.monotonic() + 2.0

        def _apply_network_snapshot(self, snapshot) -> None:
            if not snapshot or not self._map_root:
                return
            self._network_snapshot = snapshot
            players = snapshot.get("players", [])
            by_id = {p["id"]: p for p in players if p["id"] != self.player_id}
            for player_id, player in by_id.items():
                avatar = self._remote_avatars.get(player_id)
                if avatar is None:
                    avatar = self._make_mannequin(player["name"], player["team"],
                                                  (player["x"], player["y"]), player_id,
                                                  heading=player.get("heading", 0),
                                                  alive=player["alive"])
                    self._remote_avatars[player_id] = avatar
                avatar["root"].setPos(player["x"], player["y"], 0)
                avatar["root"].setH(player.get("heading", 0))
                avatar["position"] = (player["x"], player["y"])
                avatar["alive"] = player["alive"]
                avatar["root"].clearColorScale() if player["alive"] else avatar["root"].setColorScale(0.45, 0.45, 0.48, 0.72)
                number = player.get("visible_number")
                if number is not None and player["alive"]:
                    avatar["number"].node().setText(str(number))
                    avatar["number"].show()
                else:
                    avatar["number"].hide()
            for stale_id in set(self._remote_avatars) - set(by_id):
                self._remote_avatars.pop(stale_id)["root"].removeNode()
            if self._score_hud:
                score = snapshot.get("score", {})
                self._score_hud.setText(f"BLUE  {score.get('Blue', 0)}  :  {score.get('Red', 0)}  RED")
            if self._map_hud:
                own = next((p for p in players if p["id"] == self.player_id), None)
                if own and not own["alive"]:
                    self._movement.clear()
                    self._digit_buffer = ""
                    if self._input_hud:
                        self._input_hud.setText("")
                    self._map_hud.setText(f"ELIMINATED  |  RESPAWNING IN {own.get('respawn_in', 0):.1f}s\nESC returns to match lobby")
                else:
                    remaining = snapshot.get("remaining", 0)
                    self._map_hud.setText(f"WASD move   SHIFT sprint   CTRL crouch   SPACE jump\nType target number, ENTER confirm, BACKSPACE edit, ESC cancel\nMouse look   TIME {remaining // 60:02d}:{remaining % 60:02d}")

        def poll_network(self, task):
            now = time.monotonic()
            if self.net_client and self.screen in ("lobby", "server_match") and now >= self._next_room_poll:
                self._next_room_poll = now + 0.5
                try:
                    response = self.net_client.request("snapshot")
                    phase = response["snapshot"]["phase"]
                    if phase == "playing" and self.screen == "lobby":
                        self.show_server_match()
                    elif phase == "finished" and self.screen == "server_match":
                        self.show_server_result(response["snapshot"])
                    elif phase == "lobby" and self.screen == "lobby":
                        players = response["snapshot"]["players"]
                        signature = tuple((p["id"], p["team"], response["ready"].get(p["id"], False)) for p in players)
                        if signature != self._last_room_signature:
                            self.show_lobby()
                except (OSError, RuntimeError):
                    pass
            return task.again

        def show_server_result(self, snapshot) -> None:
            self.screen = "result"
            headline = "DRAW" if snapshot["draw"] else f"{snapshot['winner']} TEAM WINS"
            self.new_panel("MATCH RESULT", "Authoritative result from room host")
            self.label(headline, 0.20, 0.07, self.BLUE)
            self.label(f"Blue  {snapshot['score']['Blue']}          {snapshot['score']['Red']}  Red", 0.0, 0.045)
            self.label(f"Reason: {snapshot['finish_reason']}", -0.18, 0.03, self.MUTED)
            self.button("CLOSE ROOM / RETURN TO TITLE", -0.43, self.show_title)

        def return_to_lobby(self) -> None:
            self.ready = False
            self.show_lobby()

        def set_movement(self, key: str, pressed: bool) -> None:
            if pressed:
                self._movement.add(key)
            else:
                self._movement.discard(key)

        def enter_map_preview(self) -> None:
            self.clear_panel()
            self.screen = "map"
            self._movement.clear()
            self._yaw = 0.0
            self._pitch = 0.0
            self._vertical_speed = 0.0
            self._solids.clear()
            self._mannequins.clear()
            self._remote_avatars.clear()
            self._map_root = self.render.attachNewNode("warehouse-preview")
            self._network_match = False
            initial_snapshot = None
            if self.net_client and self.screen == "map":
                try:
                    candidate = self.net_client.request("snapshot")["snapshot"]
                    self._network_match = candidate["phase"] == "playing"
                    initial_snapshot = candidate if self._network_match else None
                except (OSError, RuntimeError):
                    self._network_match = False
            self._make_warehouse()
            self.camera.reparentTo(self._map_root)
            if initial_snapshot:
                self._network_snapshot = initial_snapshot
                own = next((p for p in initial_snapshot["players"] if p["id"] == self.player_id), None)
                if own:
                    self.camera.setPos(own["x"], own["y"], own["z"])
                    self._yaw, self._pitch = own["heading"], own["pitch"]
                self._apply_network_snapshot(initial_snapshot)
            else:
                self.camera.setPos(-1.7, -22, 1.72)
            self.camera.setHpr(self._yaw, self._pitch, 0)
            self.camLens.setFov(110, 80)
            self._map_hud = OnscreenText(
                text="WASD move   SHIFT sprint   CTRL crouch   SPACE jump\nType target number, ENTER confirm, BACKSPACE edit, ESC cancel",
                pos=(-1.25, 0.91), scale=0.036, fg=self.WHITE, align=TextNode.ALeft,
                shadow=(0, 0, 0, 0.8), mayChange=True,
            )
            self._input_hud = OnscreenText(text="", pos=(0, -0.79), scale=0.06,
                                            fg=(1, 0.82, 0.38, 1), align=TextNode.ACenter,
                                            shadow=(0, 0, 0, 0.9), mayChange=True)
            self._score_hud = OnscreenText(text="", pos=(0.93, 0.91), scale=0.045,
                                            fg=self.WHITE, align=TextNode.ARight,
                                            shadow=(0, 0, 0, 0.9), mayChange=True)
            self._reticle = OnscreenText(text="+", pos=(0, -0.02), scale=0.035,
                                          fg=(1, 1, 1, 0.8), align=TextNode.ACenter,
                                          mayChange=False)
            self._pointer_center()
            props = WindowProperties()
            props.setCursorHidden(True)
            props.setMouseMode(WindowProperties.M_relative)
            self.win.requestProperties(props)
            self.taskMgr.add(self.update_map_preview, "warehouse-preview-update")

        def _make_warehouse(self) -> None:
            ambient = AmbientLight("warehouse-ambient")
            ambient.setColor((0.52, 0.56, 0.62, 1))
            self._map_root.setLight(self._map_root.attachNewNode(ambient))
            key = DirectionalLight("warehouse-key")
            key.setColor((0.92, 0.87, 0.74, 1))
            key_np = self._map_root.attachNewNode(key)
            key_np.setHpr(-35, -55, 0)
            self._map_root.setLight(key_np)
            self._box("concrete floor", (0, 0, -0.35), (22, 28, 0.35), (0.22, 0.25, 0.27, 1))
            self._box("ceiling", (0, 0, 7.5), (22, 28, 0.3), (0.16, 0.19, 0.21, 1))
            self._box("west wall", (-10.5, 0, 3.6), (0.5, 27.5, 3.6), (0.31, 0.34, 0.35, 1))
            self._box("east wall", (10.5, 0, 3.6), (0.5, 27.5, 3.6), (0.31, 0.34, 0.35, 1))
            self._box("north wall", (0, 27, 3.6), (10, 0.5, 3.6), (0.31, 0.34, 0.35, 1))
            self._box("south wall", (0, -27, 3.6), (10, 0.5, 3.6), (0.31, 0.34, 0.35, 1))
            # Rows of freight containers leave broad cross-lanes and narrow cover routes.
            for x, y, sx, sy, color in [
                (-6.5, -4, 2.2, 3.4, (0.28, 0.39, 0.43, 1)),
                (6.5, 4, 2.2, 3.4, (0.48, 0.30, 0.22, 1)),
                (-6.5, 10, 2.2, 3.4, (0.48, 0.30, 0.22, 1)),
                (6.5, -10, 2.2, 3.4, (0.28, 0.39, 0.43, 1)),
                (-3.2, 8, 1.4, 2.1, (0.38, 0.35, 0.26, 1)),
                (3.2, -8, 1.4, 2.1, (0.38, 0.35, 0.26, 1)),
                (0, 1.2, 1.1, 2.5, (0.35, 0.38, 0.38, 1)),
                (-8.5, 15, 0.8, 1.4, (0.55, 0.40, 0.27, 1)),
                (8.4, -16, 0.9, 1.5, (0.55, 0.40, 0.27, 1)),
            ]:
                height = 2.4 if sx > 1.5 else 1.5
                self._box("cargo container", (x, y, height), (sx, sy, height), color)
            for x, y in [(-8.7, -15), (8.7, 15), (-8.7, 0), (8.7, 0)]:
                self._box("steel pillar", (x, y, 1.8), (0.45, 0.45, 1.8), (0.52, 0.53, 0.50, 1))
            # Pallet stacks add low cover beside the main aisles.
            for x, y in [(-2.2, -13), (2.2, 13), (-8.2, 7), (8.2, -7)]:
                self._box("crate stack", (x, y, 0.72), (0.85, 0.85, 0.72), (0.43, 0.29, 0.16, 1))
            self._map_root.flattenStrong()
            if self._network_match:
                self._apply_network_snapshot(self._network_snapshot)
            else:
                self._make_mannequin("Aoi", "Blue", (1.5, -22), "dummy-blue")
                self._make_mannequin("Ren", "Red", (-1.5, 22), "dummy-red-1")
                self._make_mannequin("Mika", "Red", (1.5, 22), "dummy-red-2")

        def _make_mannequin(self, name: str, team: str, position: tuple[float, float],
                            player_id: str, heading: float = 0.0, alive: bool = True):
            color = (0.18, 0.42, 0.90, 1) if team == "Blue" else (0.82, 0.20, 0.18, 1)
            trim = (0.76, 0.84, 0.91, 1)
            root = self._map_root.attachNewNode(f"player-{player_id}")
            root.setPos(position[0], position[1], 0)
            root.setH(heading)
            self._box(f"{team} torso", (0, 0, 1.22), (0.34, 0.23, 0.48), color, solid=False, parent=root)
            self._box(f"{team} head", (0, 0, 1.93), (0.24, 0.23, 0.25), trim, solid=False, parent=root)
            self._box(f"{team} left arm", (-0.45, 0, 1.23), (0.13, 0.20, 0.42), color, solid=False, parent=root)
            self._box(f"{team} right arm", (0.45, 0, 1.23), (0.13, 0.20, 0.42), color, solid=False, parent=root)
            leg_color = (0.16, 0.19, 0.23, 1)
            self._box(f"{team} left leg", (-0.18, 0, 0.43), (0.14, 0.19, 0.40), leg_color, solid=False, parent=root)
            self._box(f"{team} right leg", (0.18, 0, 0.43), (0.14, 0.19, 0.40), leg_color, solid=False, parent=root)
            name_node = TextNode(f"name-{name}")
            name_node.setText(name)
            name_node.setTextColor(0.90, 0.96, 1, 1)
            name_node.setAlign(TextNode.ACenter)
            name_path = root.attachNewNode(name_node)
            name_path.setPos(0, 0, 2.48)
            name_path.setScale(0.42)
            name_path.setBillboardPointEye()
            number_node = TextNode(f"number-{player_id}")
            number_node.setText("")
            number_node.setTextColor(1.0, 0.91, 0.35, 1)
            number_node.setAlign(TextNode.ACenter)
            number_path = root.attachNewNode(number_node)
            number_path.setPos(0, -0.25, 1.96)
            number_path.setScale(0.52)
            number_path.setBillboardPointEye()
            number_path.hide()
            if not alive:
                root.setColorScale(0.45, 0.45, 0.48, 0.75)
            avatar = {"id": player_id, "team": team, "root": root, "name": name_path,
                      "number": number_path, "alive": alive, "position": position}
            self._mannequins.append(avatar)
            return avatar

        def _box(self, name, pos, half_extents, color, solid: bool = True, parent=None) -> None:
            vertex_data = GeomVertexData(name, GeomVertexFormat.getV3c4(), Geom.UHStatic)
            vertices = GeomVertexWriter(vertex_data, "vertex")
            colors = GeomVertexWriter(vertex_data, "color")
            triangles = GeomTriangles(Geom.UHStatic)
            faces = (
                ((-1,-1,-1),(-1,-1,1),(-1,1,1),(-1,1,-1)),
                ((1,-1,-1),(1,1,-1),(1,1,1),(1,-1,1)),
                ((-1,-1,-1),(1,-1,-1),(1,-1,1),(-1,-1,1)),
                ((-1,1,-1),(-1,1,1),(1,1,1),(1,1,-1)),
                ((-1,-1,-1),(-1,1,-1),(1,1,-1),(1,-1,-1)),
                ((-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)),
            )
            row = 0
            for face in faces:
                for point in face:
                    vertices.addData3(*point)
                    colors.addData4(*color)
                triangles.addVertices(row, row + 1, row + 2)
                triangles.addVertices(row, row + 2, row + 3)
                row += 4
            mesh = Geom(vertex_data)
            mesh.addPrimitive(triangles)
            geom_node = GeomNode(name)
            geom_node.addGeom(mesh)
            model = NodePath((parent or self._map_root).attachNewNode(geom_node))
            model.setPos(*pos)
            model.setScale(*half_extents)
            model.setColor(*color)
            model.setColorScale(1, 1, 1, 1)
            model.setTwoSided(True)
            if solid:
                model.setTag("solid", "1")
            if solid and parent is None and name not in ("concrete floor", "ceiling"):
                self._solids.append((pos[0], pos[1], half_extents[0], half_extents[1], pos[2], half_extents[2]))

        def _pointer_center(self) -> None:
            if self.win:
                self.win.movePointer(0, self.win.getXSize() // 2, self.win.getYSize() // 2)

        def jump(self) -> None:
            floor_height = 1.0 if "control" in self._movement else 1.72
            if self.screen == "map" and "control" not in self._movement and self._vertical_speed == 0.0 and self.camera.getZ() <= floor_height + 0.03:
                self._vertical_speed = 6.0

        def update_map_preview(self, task):
            if self.screen != "map" or not self.win:
                return task.done
            dt = min(ClockObject.getGlobalClock().getDt(), 0.05)
            pointer = self.win.getPointer(0)
            center_x, center_y = self.win.getXSize() // 2, self.win.getYSize() // 2
            dx, dy = pointer.getX() - center_x, pointer.getY() - center_y
            self._yaw -= dx * 0.12
            self._pitch = max(-75, min(75, self._pitch - dy * 0.12))
            self.camera.setHpr(self._yaw, self._pitch, 0)
            self._pointer_center()

            forward = float("w" in self._movement) - float("s" in self._movement)
            strafe = float("d" in self._movement) - float("a" in self._movement)
            length = max(1.0, (forward * forward + strafe * strafe) ** 0.5)
            speed = 9.0 if "shift" in self._movement and "control" not in self._movement else 3.2 if "control" in self._movement else 5.6
            heading = self._yaw * 3.141592653589793 / 180
            dx = (strafe * math.cos(heading) + forward * math.sin(heading)) / length
            dy = (-strafe * math.sin(heading) + forward * math.cos(heading)) / length
            pos = self.camera.getPos(self._map_root)
            next_x = pos.x + dx * speed * dt
            if self._walkable(next_x, pos.y):
                pos.x = next_x
            next_y = pos.y + dy * speed * dt
            if self._walkable(pos.x, next_y):
                pos.y = next_y

            self._vertical_speed -= 16.0 * dt
            next_z = pos.z + self._vertical_speed * dt
            floor_height = 1.0 if "control" in self._movement else 1.72
            if next_z <= floor_height:
                next_z = floor_height
                self._vertical_speed = 0.0
            pos.z = next_z
            self.camera.setPos(self._map_root, pos)
            if self._network_match:
                self._network_accumulator += dt
                if self._network_accumulator >= 0.1:
                    self._network_accumulator = 0.0
                    try:
                        response = self.net_client.request(
                            "sync", x=float(pos.x), y=float(pos.y), z=float(pos.z),
                            heading=float(self._yaw), pitch=float(self._pitch),
                            crouched="control" in self._movement,
                            sprinting="shift" in self._movement,
                        )
                        snapshot = response["snapshot"]
                        self._apply_network_snapshot(snapshot)
                        if snapshot["phase"] == "finished":
                            self.exit_map_preview()
                            self.show_server_result(snapshot)
                            return task.done
                        own = next((p for p in snapshot["players"] if p["id"] == self.player_id), None)
                        if own:
                            if not response["accepted"]:
                                self.camera.setPos(self._map_root, own["x"], own["y"], own["z"])
                            self._yaw = own["heading"]
                            self._pitch = own["pitch"]
                    except (OSError, RuntimeError) as exc:
                        self._map_hud.setText(f"NETWORK LOST: {str(exc)[:60]}\nESC returns to match lobby")
            if self._input_feedback_until and time.monotonic() >= self._input_feedback_until:
                self._input_hud.setText("")
                self._input_feedback_until = 0.0
            stance = "CROUCH" if "control" in self._movement else "STAND"
            if not self._network_match:
                self._map_hud.setText(f"WAREHOUSE MAP PREVIEW   |   {stance}\nWASD move   SHIFT sprint   CTRL crouch   SPACE jump\nMouse look   ESC return to lobby")
            return task.cont

        def _walkable(self, x: float, y: float) -> bool:
            radius = self._player_radius
            if x < -9.6 + radius or x > 9.6 - radius or y < -26.0 + radius or y > 26.0 - radius:
                return False
            # Keep walls solid; the floor and ceiling do not block horizontal movement.
            for cx, cy, sx, sy, cz, sz in self._solids:
                if abs(x - cx) < sx + radius and abs(y - cy) < sy + radius:
                    if cz - sz < 2.0 and cz + sz > 0:
                        return False
            for avatar in self._mannequins:
                if avatar["alive"] and (x - avatar["position"][0]) ** 2 + (y - avatar["position"][1]) ** 2 < (radius + 0.40) ** 2:
                    return False
            return True

        def exit_map_preview(self) -> None:
            self.taskMgr.remove("warehouse-preview-update")
            self._movement.clear()
            if self._map_hud:
                self._map_hud.destroy()
                self._map_hud = None
            for hud_name in ("_input_hud", "_score_hud", "_reticle"):
                hud = getattr(self, hud_name)
                if hud:
                    hud.destroy()
                    setattr(self, hud_name, None)
            if self._map_root:
                self._map_root.removeNode()
                self._map_root = None
            self._solids.clear()
            self._mannequins.clear()
            self._remote_avatars.clear()
            self._network_snapshot = None
            self._network_match = False
            self.camera.reparentTo(self.render)
            self.camera.setPos(0, 0, 0)
            self.camLens.setFov(40, 30)
            props = WindowProperties()
            props.setCursorHidden(False)
            props.setMouseMode(WindowProperties.M_absolute)
            self.win.requestProperties(props)

        def go_back(self) -> None:
            if self.screen == "title":
                self.userExit()
            elif self.screen == "lobby":
                self.show_title()
            elif self.screen == "join":
                self.show_title()
            elif self.screen == "name":
                self.show_title()
            elif self.screen == "result":
                self.show_lobby()
            elif self.screen == "countdown":
                if self._countdown_task:
                    self.taskMgr.remove(self._countdown_task)
                    self._countdown_task = None
                self.show_lobby()
            elif self.screen == "map":
                was_network_match = self._network_match
                self.exit_map_preview()
                if was_network_match:
                    self.show_server_match()
                else:
                    self.show_lobby()
            else:
                self.show_title()

        def release_room(self) -> None:
            if self.net_client and not self.is_host:
                try:
                    self.net_client.request("leave")
                except (OSError, RuntimeError):
                    pass
            if self.room_service:
                self.room_service.close()
            self.net_client = None
            self.room_service = None
            self.player_id = None
            self.is_host = False
            self.ready = False

        def toggle_fullscreen(self) -> None:
            if not self.win:
                return
            properties = WindowProperties()
            properties.setFullscreen(not self.win.getProperties().getFullscreen())
            self.win.requestProperties(properties)

        def on_window_event(self, window) -> None:
            if window is None:
                return
            properties = window.getProperties()
            if properties.getOpen() and properties.getXSize() > 0 and properties.getYSize() > 0:
                updated = replace(
                    self.current_settings,
                    width=properties.getXSize(),
                    height=properties.getYSize(),
                    fullscreen=properties.getFullscreen(),
                )
                if updated != self.current_settings:
                    self.current_settings = updated
                    try:
                        save_settings(updated)
                    except OSError:
                        logging.exception("Could not save local settings")

    try:
        app = WarehouseFPSApp()
        app.run()
    except Exception:
        logging.exception("The game stopped because of an unexpected error")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
