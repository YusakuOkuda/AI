import unittest
from concurrent.futures import ThreadPoolExecutor

from game_rules import MatchConfig, Team
from networking import LANClient, RoomService


class NetworkingTests(unittest.TestCase):
    def setUp(self):
        self.room = RoomService("Pilot", "ABC234", bind_host="127.0.0.1", port=0)
        self.host = LANClient("127.0.0.1", self.room.address[1], token=self.room.host_token)

    def tearDown(self):
        self.room.close()

    def test_join_snapshot_and_server_owned_identity(self):
        guest = LANClient("127.0.0.1", self.room.address[1])
        joined = guest.join("Pilot", "Red")
        self.assertEqual(joined["display_name"], "Pilot (2)")
        snapshot = guest.request("snapshot")["snapshot"]
        self.assertEqual(len(snapshot["players"]), 2)
        self.assertTrue(all(p["visible_number"] is None for p in snapshot["players"]))

    def test_only_host_can_start_and_both_teams_are_required(self):
        guest = LANClient("127.0.0.1", self.room.address[1])
        guest.join("Guest", "Red")
        self.assertEqual(self.host.request("start")["phase"], "playing")
        with self.assertRaises(RuntimeError):
            guest.request("start")

    def test_client_cannot_join_after_match_started(self):
        guest = LANClient("127.0.0.1", self.room.address[1])
        guest.join("Guest", "Red")
        self.host.request("start")
        newcomer = LANClient("127.0.0.1", self.room.address[1])
        with self.assertRaises(RuntimeError):
            newcomer.join("Late", "Red")

    def test_near_simultaneous_inputs_are_resolved_as_one_batch(self):
        self.room.close()
        self.room = RoomService("Blue1", "ABC234", MatchConfig(digits=2, target_kills=1),
                                bind_host="127.0.0.1", port=0)
        port = self.room.address[1]
        self.host = LANClient("127.0.0.1", port, token=self.room.host_token)
        blue2 = LANClient("127.0.0.1", port)
        blue2.join("Blue2", "Blue")
        red1 = LANClient("127.0.0.1", port)
        red1.join("Red1", "Red")
        red2 = LANClient("127.0.0.1", port)
        red2.join("Red2", "Red")
        blue_id = self.room.host_id
        blue_other = next(p for p in self.room.engine.players.values() if p.team is Team.BLUE and p.player_id != blue_id)
        red_target = next(p for p in self.room.engine.players.values() if p.display_name == "Red1")
        red_attacker = next(p for p in self.room.engine.players.values() if p.display_name == "Red2")
        self.host.request("start")
        blue_input = str(red_target.number)
        red_input = str(blue_other.number)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.host.request, "input", value=blue_input)
            b = pool.submit(red2.request, "input", value=red_input)
            results = [a.result(timeout=3), b.result(timeout=3)]
        self.assertEqual({item["result"] for item in results}, {"hit"})
        self.assertTrue(self.room.engine.draw)
        self.assertEqual(self.room.engine.finish_reason, "target_kills")

    def test_server_fov_and_occlusion_filter_enemy_numbers(self):
        guest = LANClient("127.0.0.1", self.room.address[1])
        guest.join("Guest", "Red")
        self.host.request("start")
        visible = self.room._visible_enemies(self.room.host_id)
        self.assertIn(next(p.player_id for p in self.room.engine.players.values()
                           if p.team is Team.RED), visible)
        red = next(p for p in self.room.engine.players.values() if p.team is Team.RED)
        red.x, red.y = 0.0, 22.0
        self.assertNotIn(red.player_id, self.room._visible_enemies(self.room.host_id))

    def test_server_rejects_movement_through_walls_and_teleports(self):
        guest = LANClient("127.0.0.1", self.room.address[1])
        guest.join("Guest", "Red")
        self.host.request("start")
        player = self.room.engine.players[self.room.host_id]
        player.x = -9.0
        player.last_position_at = __import__("time").monotonic()
        blocked = self.host.request("sync", x=-9.3, y=-22, z=1.72,
                                    heading=0, pitch=0, crouched=False, sprinting=False)
        self.assertFalse(blocked["accepted"])
        teleport = self.host.request("sync", x=8, y=20, z=1.72,
                                     heading=0, pitch=0, crouched=False, sprinting=False)
        self.assertFalse(teleport["accepted"])


if __name__ == "__main__":
    unittest.main()
