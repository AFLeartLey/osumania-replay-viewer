"""Pixel-level checks against the original fixed-point blending equations."""

import unittest

import numpy as np

from om_renderer.native_renderer import _alpha_blit, _alpha_blit_additive, _fill_rect_alpha


class CompositingTests(unittest.TestCase):
    def test_sprite_rounding_and_clipping(self):
        rng = np.random.default_rng(71)
        canvas = rng.integers(256, size=(21, 28, 3), dtype=np.uint8)
        sprite = rng.integers(256, size=(20, 20, 4), dtype=np.uint8)
        sprite[:16, 2:18, 3] = np.arange(256).reshape(16, 16)
        source = sprite[:-2, 2:].astype(np.uint32)
        base = canvas[3:, :18].astype(np.uint32)
        for opacity in range(257):
            alpha = source[:, :, 3:]
            if opacity <= 1:
                continue
            if opacity < 255:
                alpha = alpha * opacity >> 8
            product = source[:, :, :3] * alpha
            for func, expected in (
                (_alpha_blit, (product + base * (255 - alpha) + 127) >> 8),
                (_alpha_blit_additive, np.minimum(255, base + (product >> 8))),
            ):
                target = canvas.copy()
                target[3:, :18] = expected
                actual = canvas.copy()
                func(actual, sprite, -2, 3, opacity / 256)
                np.testing.assert_array_equal(actual, target)

    def test_rect_lut(self):
        color = (255, 179, 0)
        canvas = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, axis=2)
        for opacity in range(2, 255):
            expected = (canvas.astype(np.uint32) * (256 - opacity) + np.array(color) * opacity + 128) >> 8
            actual = canvas.copy()
            _fill_rect_alpha(actual, 0, 0, 16, 16, color, opacity / 256)
            np.testing.assert_array_equal(actual, expected)
