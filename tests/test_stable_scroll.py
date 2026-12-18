import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from om_renderer.config import stable_scroll_settings


class StableScrollTests(unittest.TestCase):
    @patch.dict(os.environ, USERNAME="Player")
    def test_current_profile_only(self):
        with TemporaryDirectory() as root:
            profile = Path(root) / "osu!.Player.cfg"
            (Path(root) / "osu!.Other.cfg").write_text("ManiaSpeed = 20\nManiaSpeedBPMScale = 1")
            self.assertIsNone(stable_scroll_settings(root))
            profile.write_text("ManiaSpeed = 32\nManiaSpeedBPMScale = 0\nOther = private")
            self.assertEqual(stable_scroll_settings(root),
                             {"scroll_speed": 32, "scale_scroll_with_bpm": False})
            profile.write_text("ManiaSpeed = 0\nManiaSpeedBPMScale = 2")
            self.assertIsNone(stable_scroll_settings(root))
