"""Geometry checks independent of the local skin and replay library."""
import unittest

import numpy as np

from om_renderer.beatmap import Beatmap, TimingPoint
from om_renderer.native_renderer import NativeManiaRenderer, ScrollTimeline
from om_renderer.skin import Skin


def layout(width, height, start=270, upside_down=False):
    renderer = NativeManiaRenderer.__new__(NativeManiaRenderer)
    renderer.W, renderer.H = width, height
    renderer.scale = height / 480
    renderer.upside_down = upside_down
    renderer.keys = 4
    mania = renderer.mania = Skin(keys=4).mania
    mania.column_start = start
    mania.column_widths = [50] * 4
    mania.hit_position = 430
    renderer._layout_stage()
    return renderer


class PositionTests(unittest.TestCase):
    def test_left_edge_and_shared_boundaries(self):
        for width in (1440, 1920, 2560):
            r = layout(width, 1080)
            self.assertEqual(r.col_x, [608, 720, 832, 945])
            self.assertEqual(r.stage_right_x, 1058)
            for i in range(3):
                self.assertEqual(r.col_x[i] + r.col_w[i], r.col_x[i+1])
        narrow = layout(640, 480, start=500)
        self.assertEqual(narrow.stage_right_x, 640 - 19)

    def test_upscroll_mirrors_lane_elements_and_visibility(self):
        down = layout(1280, 720)
        up = layout(1280, 720, upside_down=True)
        for key in ("hit_y", "light_y", "score_y", "combo_y"):
            self.assertEqual(getattr(down, key) + getattr(up, key), 720)
        for mods in [(True, False, False), (False, True, False), (False, False, True)]:
            images = []
            for r in (up, down):
                r._hd_ramp, r._fi_ramp, r._fl_ramp = r._build_mod_ramps()
                image = np.full((720, 1280, 3), 255, dtype=np.uint8)
                r._apply_visual_mods(image, *mods)
                images.append(image)
            np.testing.assert_array_equal(images[0], images[1][::-1])

    def test_red_lines_inherited_sv_and_clock_rate(self):
        bm = Beatmap("", "", last_object_time=4000, timing_points=[
            TimingPoint(0, 500), TimingPoint(1000, -50, uninherited=False),
            TimingPoint(3000, 250),
        ])
        for rate in (0.75, 1, 1.5):
            fixed = ScrollTimeline(bm, 32, False, rate)
            self.assertAlmostEqual(fixed.pos_at(100), 112 / rate)
            self.assertAlmostEqual(fixed.pos_at(1100) - fixed.pos_at(900), 336 / rate)
            self.assertAlmostEqual(fixed.pos_at(3100) - fixed.pos_at(3000), 224 / rate)
            scaled = ScrollTimeline(bm, 32, True, rate)
            self.assertAlmostEqual(scaled.pos_at(500), 21 * 32)

    def test_stable_defaults(self):
        m = Skin(keys=7).mania
        self.assertEqual(m.column_start, 136)
        self.assertEqual(m.column_widths, [30] * 7)
        self.assertEqual((m.combo_position, m.score_position), (111, 325))
