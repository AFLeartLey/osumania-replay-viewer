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

    def lane_renderer(self):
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
        r._onlane_marker_positions = [200]
        r._onlane_markers = [(200, 200, 0, "miss")]
        return r

    def test_inverted_lane_edges(self):
        r = self.lane_renderer()
        for r.upside_down in (True, False):
            image = np.zeros((1080, 100, 3), np.uint8)
            r._render_on_lane_key_overlay(image, 0, 0)
            rows = image if r.upside_down else image[::-1]
            self.assertEqual(np.count_nonzero(rows[650, :, 0]), 50)
            np.testing.assert_array_equal(rows[640:643, 50, 0], 178)
            np.testing.assert_array_equal(rows[643:835, 50, 0], 255)
            np.testing.assert_array_equal(rows[835:840, 50, 2], 127)

    def test_lane_line_opacity_and_height(self):
        self.settings.update(pressOpacity=0.5, releaseOpacity=0.25, showHitMarkers=True,
                             hitThickness=6, hitOpacity=0.5)
        r = self.lane_renderer()
        r.upside_down = True
        image = np.zeros((1080, 100, 3), np.uint8)
        r._render_on_lane_key_overlay(image, 0, 0)
        np.testing.assert_array_equal(image[640:643, 50, 0], 217)
        np.testing.assert_array_equal(image[835:840, 50, 2], 32)
        np.testing.assert_array_equal(image[737:743, 10, 2], 128)
        self.assertEqual(np.count_nonzero(image[:, 10, 2]), 6)

    def test_window_line_compositing(self):
        sim = SimpleNamespace(query_key_intervals=lambda *_: [self.interval],
                              query_hit_errors=lambda *_: [dict(col=1, t=200, j="miss")])

        def render(**settings):
            plugin = {"id": "key-visualizer", "config": {"enabled": True, "height": 340,
                      "settings": dict(renderMode="window", **settings)}}
            r = BuiltinPluginsRenderer(SimpleNamespace(key_count=4), None, sim, {}, None,
                                       1920, 1080, [plugin])
            return r._render_key_visualizer(500, dict(kps=1, key_mask=0))

        off = render(pressThickness=0, releaseThickness=0, hitThickness=0)
        np.testing.assert_array_equal(off, render(pressOpacity=0, releaseOpacity=0, hitOpacity=0))
        np.testing.assert_array_equal(off, render(pressThickness=0, releaseThickness=0, showHitMarkers=False))
        for name, height in (("press", 2), ("release", 2), ("hit", 3)):
            with self.subTest(line=name):
                settings = dict(pressOpacity=0, releaseOpacity=0, hitOpacity=0)
                settings[name + "Opacity"] = 0.5
                half = render(**settings)
                settings[name + "Opacity"] = 1
                full = render(**settings)
                mask = np.any(full != off, axis=2)
                self.assertEqual(np.count_nonzero(mask.any(axis=1)), height)
                np.testing.assert_allclose(half[mask, 3], (255.0 + off[mask, 3]) / 2, atol=1)

    def test_saved_line_defaults(self):
        for mode, hit, edge_alpha, hit_alpha in (("window", 3, 1, 1), ("on_lane", 4.5, 0.75, 0.85)):
            settings = dict(renderMode=mode, pressThickness=0, releaseThickness=7, showHitMarkers=False)
            cfg = SimpleNamespace(data={"plugins": {"key-visualizer": {"settings": settings}}}, save=lambda: None)
            manager = PluginManager(cfg)
            self.assertEqual((settings["pressThickness"], settings["releaseThickness"]), (0, 7))
            self.assertFalse(settings["showHitMarkers"])
            self.assertEqual(settings["hitThickness"], hit)
            self.assertEqual(settings["hitOpacity"], hit_alpha)
            self.assertEqual(settings["pressOpacity"], edge_alpha)
            settings.update(pressOpacity=0, hitThickness=8)
            manager.refresh()
            self.assertEqual((settings["pressOpacity"], settings["hitThickness"]), (0, 8))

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
