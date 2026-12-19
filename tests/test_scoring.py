import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from om_renderer.beatmap import Beatmap, HitObject, parse_beatmap
from om_renderer.replay import ReplayData, ReplayFrame
from om_renderer.simulator import compute_hit_windows, recorded_combo_score, simulate_replay
from om_renderer.stall_probe import _press_window, predict_stalls, probe_stalls

V2 = 1 << 29


def simulate(mods, objects, edges, od=7):
    chart = Beatmap(path="", md5="", hit_objects=objects, overall_difficulty=od)
    replay = ReplayData(
        path="", mode=3, game_version=0, beatmap_hash="", username="", replay_hash="",
        count_300=0, count_100=0, count_50=0, count_geki=0, count_katu=0, count_miss=0,
        score=0, max_combo=0, perfect=False, mods=mods, timestamp="",
        frames=[ReplayFrame(t, mask) for t, mask in edges],
    )
    with patch("om_renderer.simulator.rosu", None):
        return simulate_replay(chart, replay)


class ScoreTests(unittest.TestCase):
    def test_tail_trials_do_not_change_raw_timing_or_grades(self):
        from tests.audit_scores import probe_tail_timing

        objects = [HitObject(0, 0, 1000, 1100, True),
                   HitObject(1, 1, 1259, 1259, False),
                   HitObject(2, 0, 2000, 2500, True)]
        raw = simulate(V2, objects, [(1000, 1), (1250, 1), (1259, 3), (1270, 0),
                                     (2000, 1), (2350, 0), (2375, 0), (2659, 0)])
        trials = probe_tail_timing(raw)
        self.assertEqual([(t["object_index"], t["before_ms"], t["after_ms"]) for t in trials],
                         [(0, 1259, 1270), (2, 2659, 2375)])
        self.assertTrue(all(t["unchanged_counts"] for t in trials))
        self.assertEqual([e.time for e in raw.hit_events if e.is_hold_tail], [1259, 2659])
        self.assertEqual(raw.object_states[0].tail_end_time, 1259)
        self.assertEqual(raw.object_states[2].tail_end_time, 2659)

    def test_stall_probe_keeps_ambiguous_taps_out_of_raw_result(self):
        chart = [HitObject(i, i, 1000, 1000, False) for i in range(2)]
        frames = [(950, 0), (1000, 0), (1010, 0)]
        raw = simulate(V2, chart, frames)
        one_hit = simulate(V2, chart, [(950, 0), (1000, 1), (1000, 0), (1010, 0)])
        raw.replay.count_geki = raw.replay.count_miss = 1
        raw.replay.max_combo = 1
        raw.replay.score = one_hit.final_score
        with patch("om_renderer.simulator.rosu", None):
            probe = probe_stalls(raw)
        self.assertEqual([(h["column"], h["score_delta"], h["combo_delta"])
                          for h in probe["hypotheses"]], [(1, 0, 0), (2, 0, 0)])
        self.assertEqual(raw.final_counts["miss"], 2)
        self.assertEqual([(f.time, f.key_mask) for f in raw.replay.frames], frames)
        self.assertEqual(probe["prediction"], dict(score=one_hit.final_score, max_combo=1, alternatives=2))
        raw.replay.score, raw.replay.max_combo = 42, 99
        self.assertEqual(predict_stalls(raw)["prediction"], probe["prediction"])
        self.assertIsNone(predict_stalls(raw, max_attempts=1)["prediction"])

    def test_stall_prediction_requires_agreement_on_event_times(self):
        # Either column produces one MAX and one miss, with the same final
        # totals. The time of the miss differs, so there's no shared timeline.
        raw = simulate(V2, [HitObject(0, 0, 1000, 1000, False),
                            HitObject(1, 1, 1005, 1005, False)],
                       [(950, 0), (1000, 0), (1010, 0)])
        raw.replay.count_geki = raw.replay.count_miss = 1
        report = predict_stalls(raw)
        self.assertEqual(len(report["hypotheses"]), 2)
        self.assertIsNone(report["prediction"])
        # Repeat spacing may rule out one of the competing timelines.
        with patch("om_renderer.stall_probe._press_window", side_effect=[None, [951, 1000]]):
            resolved = predict_stalls(raw)
        self.assertEqual(resolved["prediction"]["alternatives"], 1)
        self.assertEqual(len(resolved["hypotheses"]), 2)

    def test_stall_physical_press_must_fit_between_adjacent_presses(self):
        self.assertEqual(_press_window([900, 1070], 80, 940, 1000), [980, 990])
        self.assertIsNone(_press_window([900, 1059], 80, 940, 1000))
        self.assertIsNone(_press_window([1050], 80, 970, 1000))
        self.assertEqual(_press_window([], 0, 950, 1000), [951, 1000])

    def test_stall_repeat_estimate_only_breaks_ties(self):
        chart = [HitObject(0, 0, 1000, 1000, False)]
        # Removing a fast tap leaves a much slower observed repeat rate.
        frames = [(500, 1), (510, 0), (940, 0), (950, 0), (1000, 0), (1010, 0), (1040, 1)]
        raw = simulate(V2, chart, frames)
        raw.replay.count_geki = 1
        report = predict_stalls(raw)
        self.assertEqual(len(report["hypotheses"]), 1)
        self.assertIsNone(report["hypotheses"][0]["press_window_ms"])
        self.assertEqual(report["prediction"]["max_combo"], 1)

    def test_stall_review_can_revert_and_rejects_stale_sessions(self):
        from om_renderer.server import AppState
        chart = [HitObject(0, 0, 1000, 1000, False)]
        raw = simulate(V2, chart, [(950, 0), (1000, 0), (1010, 0)])
        raw.replay.count_geki = raw.replay.max_combo = 1
        raw.replay.score = 1_000_000
        state = AppState({}, None, None)
        state.raw_sim = state.sim = raw
        state.beatmap, state.replay = raw.beatmap, raw.replay
        with self.assertRaises(ValueError):
            state.review_input(1, "probe")
        self.assertEqual(state.review_input(0, "probe")["input_review"]["choice"], None)
        self.assertIs(state.sim, raw)
        with self.assertRaises(ValueError):
            state.review_input(0, -1)
        with patch("om_renderer.simulator.rosu", None):
            selected = state.review_input(0, 0)
        self.assertEqual(selected["replay"]["simulated_score"], 1_000_000)
        self.assertEqual(selected["input_review"]["raw_score"], 0)
        state.review_input(0, None)
        self.assertIs(state.sim, raw)
        self.assertIs(state.replay, raw.replay)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "build/native/release" /
         ("mania-convert.exe" if sys.platform == "win32" else "mania-convert")).is_file(),
        "Build the mania converter for the integration test",
    )
    def test_v2_standard_conversion_preserves_cached_source(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "convert.osu"
            path.write_text("osu file format v14\n[General]\nMode:0\n[Difficulty]\nCircleSize:4\n"
                            "OverallDifficulty:8\n[HitObjects]\n256,192,1000,1,0,0:0:0:0:\n")
            chart = parse_beatmap(path)
            replay = simulate(V2, [], [(1000, 8), (1050, 0)]).replay
            result = simulate_replay(chart, replay)
        self.assertEqual((chart.mode, chart.key_count), (0, 4))
        self.assertEqual((result.beatmap.mode, result.beatmap.key_count), (3, 7))
        self.assertEqual(result.beatmap.md5, chart.md5)
        self.assertEqual(result.hit_events[0].column, 3)
        self.assertEqual(result.final_score, 1_000_000)

    def test_same_time_inputs_keep_frame_order(self):
        chart = [HitObject(0, 0, 1000, 1000, False), HitObject(1, 1, 1030, 1030, False)]
        for mods in (0, V2):
            result = simulate(mods, chart, [(1030, 2), (1030, 3)])
            self.assertEqual([e.column for e in result.hit_events], [1, 0])

    def test_v1_tick_before_same_millisecond_release(self):
        chart = [HitObject(0, 0, 1000, 1200, True)]
        early = simulate(0, chart, [(1000, 1), (1200, 0)])
        late = simulate(0, chart, [(1000, 1), (1200, 1), (1200, 0)])
        self.assertEqual(early.combo_ticks, [1100])
        self.assertEqual(late.combo_ticks, [1100, 1200])
        self.assertEqual(late.final_max_combo, 3)

    def test_v1_tick_requires_update_before_tail_and_keeps_press_grid(self):
        chart = [HitObject(0, 0, 1000, 1300, True)]
        result = simulate(0, chart, [(1000, 1), (1098, 1), (1104, 1),
                                     (1196, 1), (1200, 1), (1299, 1), (1301, 0)])
        self.assertEqual(result.combo_ticks, [1100, 1200])
        self.assertEqual(result.state_at(1101)["combo"], 1)
        self.assertEqual(result.state_at(1200)["combo"], 2)
        self.assertEqual(result.final_max_combo, 3)

    def test_v1_tick_precedes_regrab_in_other_lane(self):
        chart = [HitObject(0, 0, 1000, 1300, True), HitObject(1, 1, 1010, 1400, True)]
        result = simulate(0, chart, [(1000, 1), (1010, 3), (1070, 1),
                                     (1095, 1), (1105, 3), (1300, 2), (1400, 0)])
        self.assertEqual(result.state_at(1105)["combo"], 0)
        self.assertEqual(result.combo_segments[0], 1)

    def test_v1_expiry_splits_ticks_in_object_order(self):
        chart = [HitObject(0, 0, 990, 1250, True), HitObject(1, 1, 1000, 1000, False),
                 HitObject(2, 2, 1000, 1250, True)]
        result = simulate(0, chart, [(1005, 5), (1104, 5), (1106, 5), (1180, 0)])
        self.assertEqual(result.combo_segments, [1, 3])
        self.assertEqual(result.state_at(1106)["combo"], 1)
        self.assertEqual(result.final_max_combo, 3)

    def test_v1_held_tail_timeout_follows_earlier_release_on_update(self):
        chart = [HitObject(0, 0, 960, 1300, True), HitObject(1, 1, 1000, 1050, True)]
        result = simulate(0, chart, [(970, 1), (1010, 3), (1175, 3), (1181, 2)])
        self.assertEqual([(e.time, e.object_index) for e in result.hit_events],
                         [(1181, 0), (1181, 1)])

    def test_v1_chord_between_expiry_and_tick(self):
        chart = [HitObject(0, 0, 1000, 1000, False), HitObject(1, 1, 1060, 1060, False),
                 HitObject(2, 2, 1080, 1250, True)]
        result = simulate(0, chart, [(1005, 4), (1104, 4), (1106, 6), (1180, 0)])
        self.assertEqual(result.hit_events[1].combo_at_judgement, 1)
        self.assertEqual(result.state_at(1106)["combo"], 2)
        self.assertEqual(result.final_max_combo, 3)

    def test_chord_order_and_same_frame_break(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.osu"
            path.write_text("osu file format v14\n[Difficulty]\nCircleSize:4\n[HitObjects]\n"
                            "192,192,1000,1,0,0:0:0:0:\n64,192,1000,128,0,1500:0:0:0:0:\n")
            chart = parse_beatmap(path).hit_objects
        self.assertEqual([o.column for o in chart], [1, 0])
        result = simulate(V2, chart, [(980, 1), (1010, 2), (1100, 3), (1500, 0)])
        self.assertEqual(result.hit_events[1].combo_at_judgement, 2)
        self.assertEqual(result.state_at(1010)["combo"], 0)
        self.assertEqual(result.combo_segments, [2, 1])

    def test_release_window_does_not_repeat_previous_break(self):
        chart = [HitObject(0, 0, 1000, 1200, True), HitObject(1, 1, 1050, 1050, False)]
        result = simulate(V2, chart, [(1000, 1), (1040, 0), (1069, 2)])
        self.assertEqual(result.combo_segments, [1, 2])
        self.assertEqual(result.hit_events[-1].time, 1070)

    def test_v2_idle_break_requires_an_intervening_frame(self):
        chart = [HitObject(0, 0, 1000, 1500, True), HitObject(1, 1, 1060, 1060, False)]
        before = [(1000, 1), (1030, 0), (1060, 2)]
        after = [(1063, 3), (1500, 0)]
        regrab = simulate(V2, chart, before + after)
        self.assertEqual(regrab.combo_segments, [1, 2])
        self.assertEqual(regrab.state_at(1062)["combo"], 1)
        for check in (1060, 1062):
            idle = simulate(V2, chart, before + [(check, 2)] + after)
            self.assertEqual(idle.combo_segments, [1, 1, 1])
            self.assertEqual(idle.state_at(check)["combo"], 0)
            self.assertEqual(idle.final_counts, regrab.final_counts)

    def test_v2_idle_reset_cannot_affect_chord_after_head_window(self):
        chart = [HitObject(0, 1, 990, 1120, True), HitObject(1, 2, 995, 1140, True),
                 HitObject(2, 0, 1000, 1500, True)]
        result = simulate(V2, chart, [(1000, 7), (1100, 6), (1120, 4), (1140, 0),
                                      (1150, 1), (1500, 0)])
        self.assertEqual(result.state_at(1140)["combo"], 1)
        self.assertEqual(result.hit_events[-1].combo, 2)

    def test_v2_last_idle_check_depends_on_replay_cadence(self):
        chart = [HitObject(0, 1, 980, 1132, True), HitObject(1, 0, 1000, 1500, True)]
        frames = [(1000, 3), (1124, 2), (1132, 0), (1140, 1), (1500, 0)]
        slow = [(t, 0) for t in range(700, 1000, 3)]
        fast = [(t, 0) for t in range(900, 1000)]
        self.assertEqual(simulate(V2, chart, slow + frames).state_at(1132)["combo"], 0)
        self.assertEqual(simulate(V2, chart, fast + frames).state_at(1132)["combo"], 1)
        # An update at 1131 already consumed the final idle check.
        frames.insert(2, (1131, 2))
        self.assertEqual(simulate(V2, chart, slow + frames).state_at(1132)["combo"], 1)

    def test_v2_idle_update_in_last_ms_before_regrab(self):
        chart = [HitObject(0, 0, 1000, 1500, True), HitObject(1, 1, 1060, 1060, False)]
        frames = [(1000, 1), (1030, 0), (1060, 2), (1060, 2), (1061, 3), (1500, 0)]
        self.assertEqual(simulate(V2, chart, frames).combo_segments, [1, 1, 1])

    def test_v2_release_on_last_head_window_ms_allows_one_more_idle_check(self):
        chart = [HitObject(0, 1, 980, 1131, True), HitObject(1, 0, 1000, 1500, True)]
        frames = [(1000, 3), (1130, 2), (1131, 0), (1135, 1), (1500, 0)]
        self.assertEqual(simulate(V2, chart, frames).state_at(1131)["combo"], 0)

    def test_expiry_on_next_recorded_update(self):
        chart = [HitObject(0, 0, 1000, 1000, False), HitObject(1, 1, 1100, 1100, False)]
        for mods in (0, V2):
            result = simulate(mods, chart, [(1104, 0), (1108, 2)])
            self.assertEqual([e.time for e in result.hit_events], [1108, 1108])
            self.assertEqual(result.state_at(1106)["hit_event_index"], -1)
            self.assertEqual(result.hit_events[-1].combo, 1)

    def test_v1_same_frame_release_occurs_after_earlier_note(self):
        chart = [HitObject(0, 1, 1040, 1040, False), HitObject(1, 0, 1050, 1500, True)]
        result = simulate(0, chart, [(1000, 1), (1040, 2), (1100, 3), (1500, 0)])
        self.assertEqual(result.hit_events[0].combo_at_judgement, 1)
        self.assertEqual(result.state_at(1040)["combo"], 0)

    def test_v1_drop_splits_ticks_between_judgements(self):
        chart = [HitObject(0, 0, 100, 1000, True)]
        result = simulate(0, chart, [(100, 1), (340, 0), (360, 1), (990, 0)])
        self.assertEqual(result.state_at(339)["combo"], 2)
        self.assertEqual(result.state_at(340)["combo"], 0)
        self.assertEqual(result.state_at(461)["combo"], 1)
        self.assertEqual(result.combo_segments, [2, 7])
        self.assertEqual(len(result.hit_events), 1)
        self.assertEqual(result.final_max_combo, 7)

    def test_windows(self):
        self.assertEqual(compute_hit_windows(7, V2).w_max, 17)
        self.assertEqual(compute_hit_windows(5, V2).w_max, 19)
        self.assertEqual(compute_hit_windows(0, V2).w_max, 22)
        self.assertEqual(compute_hit_windows(6, 0).w_max, 16)
        self.assertEqual(compute_hit_windows(6, V2 | 64).w_max, 27)

    def test_scaled_windows_and_same_column_expiry(self):
        self.assertEqual(compute_hit_windows(7.8, V2 | 16 | 64).w_100, 110)
        windows = compute_hit_windows(6, V2 | 64)
        self.assertEqual(windows.w_miss, 170)
        self.assertEqual(windows.w_100, 163)
        chart = [HitObject(i, 0, t, t, False) for i, t in enumerate([100, 190])]
        result = simulate(V2, chart, [(190, 1), (215, 0)])
        self.assertEqual(result.final_counts["geki"], 1)
        self.assertEqual(result.final_counts["miss"], 1)

    def test_recorded_component_requires_a_complete_play(self):
        result = simulate(V2, [HitObject(0, 0, 100, 100, False)], [(100, 1)])
        result.replay.score = 1_000_000
        self.assertIsNone(recorded_combo_score(result))
        result.replay.count_geki = 1
        self.assertEqual(recorded_combo_score(result), 200_000)

    def test_hold(self):
        chart = [HitObject(0, 0, 100, 450, True)]
        edges = [(100, 1), (450, 0)]
        v1 = simulate(0, chart, edges)
        self.assertEqual(v1.final_score, 1_000_000)
        self.assertEqual(v1.state_at(299)["combo"], 1)
        self.assertEqual(v1.state_at(301)["combo"], 2)
        self.assertEqual(v1.combo_segments, [4])
        self.assertIsNone(v1.combo_score)
        v2 = simulate(V2, chart, edges)
        self.assertEqual(v2.combo_segments, [2])
        self.assertEqual(v2.final_score, 1_000_000)
        self.assertEqual(v2.combo_score, 200_000)
        self.assertEqual(v2.hit_events[0].score, 500_000)

    def test_miss_and_recovery(self):
        chart = [HitObject(i, 0, t, t, False) for i, t in enumerate([100, 500, 900])]
        result = simulate(V2, chart, [(100, 1), (120, 0), (900, 1)])
        self.assertEqual(result.combo_segments, [1, 1])
        self.assertTrue(result.hit_events[1].combo_break)
        combo = 200_000 * math.log(4) / math.log(12)
        self.assertEqual(result.combo_score, round(combo))
        self.assertEqual(result.final_score, round(combo + 800_000 * (2 / 3) ** (2 + 4 / 3)))

    def test_v2_drop_then_regrab_is_one_tail_not_an_extra_hit(self):
        chart = [HitObject(0, 0, 1000, 1500, True), HitObject(1, 1, 1350, 1350, False)]
        result = simulate(V2, chart, [(1000, 1), (1250, 0), (1300, 1),
                                      (1350, 3), (1370, 1), (1500, 0)])
        self.assertEqual(result.hold_drops, [(1250, 0)])
        self.assertEqual(result.state_at(1251)["combo"], 0)
        self.assertEqual(result.state_at(1351)["combo"], 1)
        self.assertEqual(result.combo_segments, [1, 2])
        self.assertEqual(result.hit_events[-1].judgement, "50")
        self.assertEqual(result.hit_events[-1].time, 1500)
        self.assertEqual(len(result.hit_events), 3)

    def test_v2_overlapping_held_key_delays_missed_tail_until_keyup(self):
        chart = [HitObject(0, 0, 500, 500, False), HitObject(1, 0, 1000, 1172, True)]
        result = simulate(V2, chart, [(500, 1), (1161, 0)])
        self.assertEqual([e.time for e in result.hit_events], [500, 1106, 1161])
        self.assertEqual(result.final_counts["miss"], 2)

    def test_v2_previous_release_also_checks_expired_hold(self):
        chart = [HitObject(0, 0, 700, 990, True), HitObject(1, 0, 1000, 1172, True)]
        result = simulate(V2, chart, [(700, 1), (1135, 0)])
        self.assertEqual([e.time for e in result.hit_events], [700, 1135, 1135, 1135])
        self.assertEqual(result.final_counts["miss"], 2)

    def test_v2_blocked_head_waits_for_release_frame_within_ms(self):
        chart = [HitObject(0, 0, 900, 980, True), HitObject(1, 0, 1000, 1250, True)]
        result = simulate(V2, chart, [(900, 1), (1107, 1), (1107, 0)])
        self.assertEqual([(e.object_index, e.combo) for e in result.hit_events],
                         [(0, 1), (0, 2), (1, 0), (1, 0)])

    def test_v2_expired_hold_does_not_consume_future_keyup(self):
        chart = [HitObject(0, 0, 500, 500, False), HitObject(1, 0, 1000, 1100, True),
                 HitObject(2, 0, 1150, 1300, True)]
        result = simulate(V2, chart, [(500, 1), (1290, 0)])
        self.assertEqual(result.object_states[1].tail_end_time, 1259)
        self.assertEqual(result.object_states[2].tail_end_time, 1290)

    def test_v2_next_hold_can_start_before_previous_head_expires(self):
        chart = [HitObject(0, 0, 1000, 1050, True), HitObject(1, 0, 1101, 1203, True)]
        result = simulate(V2, chart, [(1105, 1), (1106, 1), (1191, 0)])
        self.assertEqual([(e.object_index, e.time, e.judgement) for e in result.hit_events], [
            (1, 1105, "300g"), (0, 1106, "miss"),
            (0, 1191, "miss"), (1, 1191, "300g"),
        ])

    def test_v2_next_press_on_expiry_delays_idle_check_until_keyup(self):
        chart = [HitObject(0, 0, 1000, 1050, True), HitObject(1, 0, 1100, 1160, True)]
        frames = [(1095, 0), (1106, 1), (1160, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual(result.object_states[0].tail_end_time, 1160)
        self.assertEqual(result.final_counts["geki"], 2)
        frames.insert(1, (1106, 0))
        earlier = simulate(V2, chart, frames)
        self.assertEqual(earlier.object_states[0].tail_end_time, 1209)

    def test_v2_tap_expiry_reserves_only_its_own_update(self):
        chart = [HitObject(0, 0, 1000, 1000, False), HitObject(1, 0, 1120, 1120, False)]
        for expiry in (1106, 1108):
            frames = [(1104, 0), (expiry, 1), (1150, 0)]
            self.assertEqual(simulate(V2, chart, frames).final_counts["miss"], 2)
            frames.insert(1, (expiry, 0))
            self.assertEqual(simulate(V2, chart, frames).final_counts["geki"], 1)
        on_next = simulate(V2, chart, [(1104, 0), (1120, 1)])
        self.assertEqual(on_next.final_counts["geki"], 1)

    def test_v2_tap_expiry_after_isolated_stall(self):
        chart = [HitObject(0, 0, 1000, 1000, False), HitObject(1, 0, 1120, 1120, False)]
        result = simulate(V2, chart, [(1040, 0), (1056, 0), (1110, 1), (1115, 1)])
        self.assertEqual(result.hit_events[0].time, 1110)
        self.assertEqual(result.final_counts["miss"], 2)
        chart[1] = HitObject(1, 0, 1150, 1150, False)
        later = simulate(V2, chart, [(1060, 0), (1076, 0), (1135, 1), (1140, 1)])
        self.assertEqual(later.final_counts["geki"], 1)

    def test_v2_idle_update_preceding_regrab_in_same_ms(self):
        chart = [HitObject(0, 0, 1000, 1500, True), HitObject(1, 1, 1060, 1060, False)]
        frames = [(1000, 1), (1040, 0), (1060, 2), (1061, 2), (1061, 3), (1500, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual(result.state_at(1060)["combo"], 1)
        self.assertEqual(result.state_at(1061)["combo"], 0)
        self.assertEqual(result.combo_segments, [1, 1, 1])

    def test_v2_regrab_on_first_frame_inside_tail_window(self):
        chart = [HitObject(0, 0, 1000, 1200, True)]
        # The tail window opens at 1070, between recorded updates.
        frames = [(1000, 1), (1003, 0), (1064, 0), (1072, 1), (1200, 0)]
        tail = simulate(V2, chart, frames).hit_events[-1]
        self.assertEqual((tail.time, tail.judgement), (1200, "50"))

    def test_v2_tail_opening_during_stall_follows_earlier_expiry(self):
        chart = [HitObject(0, 1, 1000, 1000, False), HitObject(1, 0, 1000, 1230, True)]
        frames = [(1000, 1), (1050, 0), (1060, 0), (1110, 0), (1117, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual([(e.time, e.judgement) for e in result.hit_events],
                         [(1000, "300g"), (1110, "miss"), (1110, "50")])
        self.assertEqual(result.hit_events[-1].combo, 1)

    def test_v2_fractional_head_boundary_requires_an_update_at_opening(self):
        # OD 6.5 has a 131.5 ms boundary. A frame at 1133 can still
        # close this tail, but an update later in the window cannot.
        chart = [HitObject(0, 0, 1000, 1264, True)]
        for update, expected in [(1133, 1133), (1134, 1425)]:
            frames = [(1000, 1), (1115, 0), (1127, 0), (update, 0), (1425, 0)]
            result = simulate(V2, chart, frames, od=6.5)
            self.assertEqual(result.hit_events[-1].time, expected)
            self.assertEqual(result.hit_events[-1].judgement, "50")
        # At OD 7 the 130 ms boundary is integral. A frame two ms
        # beyond that boundary is too late at the default update rate.
        chart = [HitObject(0, 0, 1000, 1262, True)]
        frames = [(1000, 1), (1115, 0), (1132, 0), (1421, 0)]
        self.assertEqual(simulate(V2, chart, frames).hit_events[-1].time, 1421)

    def test_v2_idle_frame_at_tail_opening_precedes_same_ms_regrab(self):
        chart = [HitObject(0, 0, 1000, 1200, True)]
        frames = [(1000, 1), (1003, 0), (1064, 0), (1070, 0), (1070, 1), (1200, 0)]
        tail = simulate(V2, chart, frames).hit_events[-1]
        self.assertEqual((tail.time, tail.judgement), (1070, "miss"))

    def test_v2_zero_duration_hold_still_has_a_tail(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "short.osu"
            path.write_text("osu file format v14\n[Difficulty]\nCircleSize:4\n[HitObjects]\n"
                            "64,192,1000,128,0,1000:0:0:0:0:\n")
            chart = parse_beatmap(path).hit_objects
        result = simulate(V2, chart, [(1000, 1), (1050, 0)])
        self.assertEqual([e.judgement for e in result.hit_events], ["300g", "300"])

    def test_v2_regrab_timeout_keeps_prior_release_offset(self):
        chart = [HitObject(0, 0, 1000, 1100, True)]
        for release, grade in [(905, "50"), (904, "miss")]:
            result = simulate(V2, chart, [(850, 1), (release, 0), (1050, 1), (1259, 1)])
            self.assertEqual(result.hit_events[-1].time, 1259)
            self.assertEqual(result.hit_events[-1].judgement, grade)

    def test_v2_opening_hold_uses_initial_release_timestamp_on_timeout(self):
        chart = [HitObject(0, 0, 25, 65, True)]
        result = simulate(V2, chart, [(21, 1), (224, 1), (316, 0)])
        self.assertEqual([(e.time, e.judgement) for e in result.hit_events],
                         [(21, "300g"), (224, "200")])

    def test_v2_stall_crosses_both_head_windows(self):
        chart = [HitObject(0, 0, 1000, 1200, True)]
        frames = [(1070, 0), (1086, 0), (1140, 0), (1147, 0), (1360, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual([e.time for e in result.hit_events], [1140, 1140])
        # Pressing on the first update prevents the idle check.
        frames[2:] = [(1140, 1), (1147, 1), (1200, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual(result.hit_events[-1].time, 1200)
        self.assertEqual(result.hit_events[-1].judgement, "300g")

    def test_v2_repeated_stalls_expire_short_hold_before_next_chord(self):
        # At OD 7 the head expires at 1106. The first update at 1140 is
        # already past 1130 and inside the release window of this short LN.
        chart = [HitObject(0, 0, 1000, 1050, True),
                 HitObject(1, 1, 1190, 1190, False),
                 HitObject(2, 2, 1210, 1210, False)]
        frames = [(1025, 0), (1040, 0), (1090, 0), (1140, 0),
                  (1190, 2), (1200, 0), (1210, 4)]
        result = simulate(V2, chart, frames)
        self.assertEqual([(e.time, e.combo) for e in result.hit_events],
                         [(1140, 0), (1140, 0), (1190, 1), (1210, 2)])
        self.assertEqual(result.final_max_combo, 2)

    def test_v2_stall_sequence_does_not_bridge_a_skip(self):
        chart = [HitObject(0, 0, 1000, 1050, True)]
        frames = [(1025, 0), (1040, 0), (1090, 0), (1500, 0),
                  (1550, 0), (1560, 0)]
        result = simulate(V2, chart, frames)
        self.assertEqual([e.time for e in result.hit_events], [1106, 1209])

    def test_v2_regrab_restores_idle_checks_after_early_missed_head(self):
        chart = [HitObject(0, 0, 1000, 1500, True), HitObject(1, 1, 1080, 1080, False)]
        result = simulate(V2, chart, [(850, 1), (910, 0), (980, 1), (1050, 0),
                                      (1080, 2), (1082, 2), (1090, 3), (1500, 0)])
        self.assertEqual(result.hit_events[0].judgement, "miss")
        self.assertEqual(result.state_at(1082)["combo"], 0)
        self.assertEqual(result.final_max_combo, 1)

    def test_v2_held_column_delays_only_its_own_miss(self):
        chart = [HitObject(0, 0, 1000, 1400, True),
                 HitObject(1, 0, 1420, 1420, False),
                 HitObject(2, 1, 1530, 1530, False)]
        result = simulate(V2, chart, [(1000, 1), (1530, 3), (1580, 0)])
        self.assertEqual([(e.object_index, e.time) for e in result.hit_events],
                         [(0, 1000), (2, 1530), (0, 1559), (1, 1559)])
        self.assertEqual(result.hit_events[-1].offset_ms, 139)
        self.assertEqual(result.final_max_combo, 2)
        released = simulate(V2, chart, [(1000, 1), (1530, 3), (1540, 0)])
        self.assertEqual(released.hit_events[-1].time, 1540)
        self.assertEqual(released.final_counts["miss"], 1)

    def test_v2_unplayed_hold_does_not_block_next_miss(self):
        chart = [HitObject(0, 0, 1000, 1400, True),
                 HitObject(1, 0, 1420, 1420, False)]
        result = simulate(V2, chart, [(900, 0), (1600, 0)])
        self.assertEqual([e.time for e in result.hit_events], [1106, 1526, 1559])

    def test_v2_window_boundary_and_unplayed_hold(self):
        self.assertEqual(compute_hit_windows(9, V2).w_max, 15)
        chart = [HitObject(0, 0, 1000, 1150, True)]
        result = simulate(V2, chart, [(500, 0), (1900, 0)])
        self.assertEqual([e.time for e in result.hit_events], [1106, 1309])
        self.assertEqual(result.final_counts["miss"], 2)

    def test_seeded_random_then_mirror(self):
        from om_renderer.simulator import _apply_column_mods
        objects = [HitObject(i, i, 100, 100, False) for i in range(7)]
        shuffled = _apply_column_mods(objects, 7, 1 << 21, 1234)
        self.assertEqual([o.column for o in shuffled], [2, 6, 5, 3, 4, 0, 1])
        mirrored = _apply_column_mods(objects, 7, (1 << 21) | (1 << 30), 1234)
        self.assertEqual([o.column for o in mirrored], [4, 0, 1, 3, 2, 6, 5])
        self.assertEqual([o.column for o in objects], list(range(7)))
