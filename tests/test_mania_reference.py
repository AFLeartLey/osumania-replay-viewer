import unittest

from om_renderer.simulator import HitEvent
from tests.mania_score_reference import compare_v2


class ReferenceTests(unittest.TestCase):
    def test_perfect_and_legacy_mods(self):
        events = [HitEvent(0, 0, 0, 0, 0, "300g", combo_at_judgement=1)]
        self.assertEqual(set(compare_v2(events, 0).values()), {1_000_000})
        self.assertEqual(compare_v2(events, 1)["ppy"], 500_000)
        self.assertEqual(compare_v2(events, 1)["ppy_v2_weights_and_mods"], 1_000_000)
        self.assertEqual(compare_v2(events, 256)["ppy"], 300_000)

    def test_weights_on_one_miss(self):
        events = [HitEvent(0, 0, 0, 0, 0, "300g", combo_at_judgement=1),
                  HitEvent(1, 1, 1, 1, 0, "miss")]
        scores = compare_v2(events, 0)
        self.assertEqual(scores["ppy"], 75_000 + 850_000 // 8)
        self.assertEqual(scores["ppy_v2_weights"], 200_000)
