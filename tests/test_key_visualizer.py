"""Key marker geometry without reading local osu! data or saved preferences."""
from types import SimpleNamespace
import unittest

import numpy as np

from om_renderer.builtin_plugins_renderer import BuiltinPluginsRenderer
from om_renderer.native_renderer import NativeManiaRenderer
from om_renderer.plugin_manager import PluginManager


class KeyVisualizerTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(renderMode="on_lane", laneLayer="below", laneOpacity=1,
                             barWidth=50, pressThickness=3, releaseThickness=5,
                             showHitMarkers=False)
        self.interval = SimpleNamespace(column=0, start_time=100, end_time=300)

    def test_inverted_lane_edges(self):
        plugin = {"config": {"enabled": True, "settings": self.settings}}
        manager = SimpleNamespace(get_plugin=lambda _: plugin)
        r = NativeManiaRenderer.__new__(NativeManiaRenderer)
        r.on_lane_key_cfg = PluginManager.get_on_lane_key_config(manager)
        self.assertTrue(r.on_lane_key_cfg["below_notes"])
        r.keys, r.col_w, r.col_x = 1, [100], [0]
        r.H, r.scale, r.hit_y = 1080, 1, 540
        r.iv_start_pos, r.iv_end_pos, r.iv_max_end_pos = [100], [300], [300]
        r.sim = SimpleNamespace(key_intervals=[self.interval],
                                key_interval_prefix_max_end=[300], key_interval_starts=[100])
        for r.upside_down in (True, False):
            image = np.zeros((1080, 100, 3), np.uint8)
            r._render_on_lane_key_overlay(image, 0, 0)
            rows = image if r.upside_down else image[::-1]
            self.assertEqual(np.count_nonzero(rows[650, :, 0]), 50)
            np.testing.assert_array_equal(rows[640:643, 50, 0], 178)
            np.testing.assert_array_equal(rows[643:835, 50, 0], 255)
            np.testing.assert_array_equal(rows[835:840, 50, 2], 127)

    def test_window_release(self):
        sim = SimpleNamespace(query_key_intervals=lambda *_: [self.interval])
        plugin = {"id": "key-visualizer", "config": {"enabled": True,
                  "settings": dict(self.settings, renderMode="window")}}
        r = BuiltinPluginsRenderer(SimpleNamespace(key_count=4), None, sim, {}, None,
                                   1920, 1080, [plugin])
        st = dict(kps=1, key_mask=0)
        held = r._render_key_visualizer(250, st)
        released = r._render_key_visualizer(500, st)
        for img, count in ((held, 0), (released, 5)):
            mask = np.all(img == r._keyviz_static["release_color"], axis=2)
            self.assertEqual(np.count_nonzero(mask.any(axis=1)), count)
