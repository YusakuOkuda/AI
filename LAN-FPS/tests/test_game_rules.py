import unittest

from game_rules import (
    InputEvent,
    InputResult,
    MatchConfig,
    MatchEngine,
    Phase,
    Team,
    allocate_display_name,
)


def make_match(target=20, seconds=120):
    engine = MatchEngine(MatchConfig(digits=1, target_kills=target,
                                     time_limit_seconds=seconds, respawn_seconds=3))
    blue = engine.add_player("b", "Blue", Team.BLUE, now=0)
    red = engine.add_player("r", "Red", Team.RED, now=0)
    return engine, blue, red


class MatchRulesTests(unittest.TestCase):
    def test_each_team_has_unique_enemy_targets_and_opposing_teams_may_overlap(self):
        class FirstAvailable:
            @staticmethod
            def choice(values):
                return values[0]
        engine = MatchEngine(MatchConfig(digits=1), rng=FirstAvailable())
        engine.add_player("b1", "B1", Team.BLUE)
        engine.add_player("b2", "B2", Team.BLUE)
        engine.add_player("r1", "R1", Team.RED)
        engine.add_player("r2", "R2", Team.RED)
        self.assertNotEqual(engine.players["b1"].number, engine.players["b2"].number)
        self.assertNotEqual(engine.players["r1"].number, engine.players["r2"].number)
        self.assertEqual(engine.players["b1"].number, engine.players["r1"].number)

    def test_empty_enter_does_not_count_as_miss(self):
        engine, blue, _ = make_match()
        engine.start(now=0)
        outcome = engine.submit(InputEvent("b", ""), now=1)
        self.assertEqual(outcome.result, InputResult.EMPTY)
        self.assertEqual(blue.total_misses, 0)

    def test_three_misses_start_penalty(self):
        engine, blue, red = make_match()
        engine.start(now=0)
        wrong = next(str(n) for n in engine.config.number_range
                     if n != red.number)
        for now in (1, 2):
            self.assertEqual(engine.submit(InputEvent("b", wrong), now=now).result,
                             InputResult.MISS)
        final = engine.submit(InputEvent("b", wrong), now=3)
        self.assertTrue(final.penalty_started)
        self.assertEqual(blue.total_misses, 3)

    def test_hit_death_respawn_and_new_number(self):
        engine, blue, red = make_match()
        engine.start(now=0)
        old_number = red.number
        outcome = engine.submit(InputEvent("b", str(old_number)), now=1)
        self.assertEqual((outcome.result, outcome.target_id), (InputResult.HIT, "r"))
        self.assertFalse(red.alive)
        self.assertEqual(engine.score[Team.BLUE], 1)
        self.assertEqual(engine.tick(now=4), ["r"])
        self.assertNotEqual(red.number, old_number)
        self.assertGreater(red.invulnerable_until, 4)

    def test_dead_target_is_invalid_not_a_miss(self):
        engine, blue, red = make_match()
        engine.start(now=0)
        number = red.number
        engine.submit(InputEvent("b", str(number)), now=1)
        misses = blue.total_misses
        result = engine.submit(InputEvent("b", str(number)), now=1.1)
        self.assertEqual(result.result, InputResult.INVALID_DEAD_TARGET)
        self.assertEqual(blue.total_misses, misses)

    def test_batched_simultaneous_target_reaches_are_a_draw(self):
        engine, blue, red = make_match(target=1)
        blue_other = engine.add_player("b2", "Blue two", Team.BLUE, now=0)
        red_other = engine.add_player("r2", "Red two", Team.RED, now=0)
        engine.start(now=0)
        result = engine.submit_batch(
            [InputEvent("b", str(red.number)), InputEvent("r2", str(blue_other.number))], now=1)
        self.assertEqual([r.result for r in result], [InputResult.HIT, InputResult.HIT])
        self.assertEqual(engine.phase, Phase.FINISHED)
        self.assertTrue(engine.draw)

    def test_hit_at_time_limit_resolves_goal_before_timeout(self):
        engine, _, red = make_match(target=1, seconds=60)
        engine.start(now=0)
        engine.submit(InputEvent("b", str(red.number)), now=60)
        self.assertEqual(engine.finish_reason, "target_kills")
        self.assertEqual(engine.winner, Team.BLUE)

    def test_visible_number_snapshot_does_not_leak_other_numbers(self):
        engine, blue, red = make_match()
        engine.start(now=0)
        hidden = engine.public_snapshot("b", set())
        self.assertTrue(all(p["visible_number"] is None for p in hidden["players"]))
        visible = engine.public_snapshot("b", {"r"})
        red_record = next(p for p in visible["players"] if p["id"] == "r")
        blue_record = next(p for p in visible["players"] if p["id"] == "b")
        self.assertEqual(red_record["visible_number"], red.number)
        self.assertIsNone(blue_record["visible_number"])

    def test_name_suffix_and_auto_name_reuse(self):
        self.assertEqual(allocate_display_name("Pilot", ["Pilot"]), "Pilot (2)")
        self.assertEqual(allocate_display_name("Pilot", ["Pilot", "Pilot (2)", "Pilot (4)"]),
                         "Pilot (3)")
        self.assertEqual(allocate_display_name("", ["Player1", "Player3"]), "Player2")


if __name__ == "__main__":
    unittest.main()
