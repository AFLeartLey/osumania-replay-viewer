import unittest
from dataclasses import replace
from unittest.mock import patch

from om_renderer.beatmap import HitObject
from om_renderer.life_recovery import (
    _consistent_frames, _life_errors, infer_from_life, simulate_with_recovery, without_statistics,
)
from om_renderer.simulator import HitEvent
from tests.test_scoring import V2, simulate


class LifeRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.raw = simulate(V2, [HitObject(0, 0, 1000, 1000, False),
                                 HitObject(1, 1, 1200, 1200, False)],
                            [(935, 0), (950, 0), (1000, 0), (1010, 0), (1200, 2)])
        self.raw.replay.life_bar = [(1200, 1.)]

    def test_statistics_do_not_control_the_result(self):
        fake = replace(self.raw.replay, score=131, max_combo=232, count_miss=499,
                       count_geki=129, count_300=217, count_katu=71, count_100=66,
                       count_50=42, perfect=True)
        masked = without_statistics(fake)
        self.assertFalse(any(masked.to_summary()["hits"].values()))
        self.assertEqual((masked.score, masked.max_combo, masked.perfect), (0, 0, False))
        for replay in (fake, masked):
            selected, raw, evidence = simulate_with_recovery(self.raw.beatmap, replay, calculate_pp=False)
            self.assertEqual(evidence["hypotheses"][0]["column"], 1)
            self.assertEqual((selected.final_score, selected.final_max_combo), (1000000, 2))
            self.assertEqual(selected.final_counts["geki"], 2)
            self.assertEqual(raw.final_counts["miss"], 1)
            self.assertIs(raw.replay, replay)
            self.assertEqual(len(replay.frames), 5)

    def test_no_evidence_no_inference(self):
        self.assertIsNone(infer_from_life(self.raw, max_attempts=1))
        for samples in ([], [(1201, 1.)], [(1200, .94)]):
            self.raw.replay.life_bar = samples
            self.assertIsNone(infer_from_life(self.raw))
        self.raw.replay.life_bar = [(1200, 1.)]
        self.raw.replay.mods = 0
        self.assertIsNone(infer_from_life(self.raw))
        self.raw.replay.mods = V2
        self.raw.replay.beatmap_hash = "different"
        self.assertIsNone(infer_from_life(self.raw))

    def test_sample_after_first_chord_member_and_half_hold_penalty(self):
        miss = HitEvent(1000, 0, 897, 0, 103, "miss")
        events = [miss, replace(miss, object_index=1, column=1),
                  replace(miss, object_index=2, time=1100, is_hold_tail=True)]
        errors = _life_errors(events, {1000: 1, 1100: 1}, 7, 1, 0)
        self.assertEqual(errors, {1000: 12, 1100: 30})

    def test_discarded_expiry_cannot_leave_two_passive_frames_too_close(self):
        trial = replace(self.raw, hit_event_times=[1200])
        raw = replace(self.raw, hit_event_times=[1000, 1200],
                      key_frame_times=[950, 1000, 1005, 1200], key_frame_masks=[0, 0, 0, 2])
        self.assertFalse(_consistent_frames(raw, trial))
        raw.key_frame_times[2] = 1017
        self.assertTrue(_consistent_frames(raw, trial))
        raw.key_frame_times[2] = 1005
        raw.key_frame_masks[2] = 1
        self.assertTrue(_consistent_frames(raw, trial))

    def test_disagreeing_timelines_are_not_selected_by_header(self):
        self.raw.replay.score = 1000000
        with patch("om_renderer.life_recovery._press_window", side_effect=[None, [951, 1000]]), \
                patch("om_renderer.life_recovery._life_errors", side_effect=[
                {1200: 10}, {1200: 0}, {1200: 0}, {1200: 10}, {1200: 10}]):
            self.assertIsNone(infer_from_life(self.raw))

    def test_life_match_alone_does_not_override_impossible_repeat(self):
        with patch("om_renderer.life_recovery._press_window", return_value=None):
            self.assertIsNone(infer_from_life(self.raw))

    def test_equivalent_lanes_remain_visible(self):
        raw = simulate(V2, [HitObject(0, 0, 1000, 1000, False),
                            HitObject(1, 1, 1000, 1000, False),
                            HitObject(2, 2, 1200, 1200, False)],
                       [(935, 0), (950, 0), (1000, 0), (1010, 0), (1200, 4)])
        with patch("om_renderer.life_recovery._life_errors", side_effect=[
                {1200: 10}, {1200: 0}, {1200: 0}, {1200: 10}, {1200: 10}]):
            raw.replay.life_bar = [(1200, .9)]
            report = infer_from_life(raw)
        self.assertEqual([h["column"] for h in report["hypotheses"]], [1, 2])
