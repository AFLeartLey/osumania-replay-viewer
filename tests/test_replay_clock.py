import lzma
import struct
import tempfile
import unittest
from pathlib import Path

from om_renderer.replay import parse_replay


class ReplayClockTests(unittest.TestCase):
    def read_times(self, stream, mods=1 << 29):
        frames = lzma.compress((stream + "-12345|0|0|123,").encode(), format=lzma.FORMAT_ALONE)
        header = struct.pack("<BI", 3, 20260101) + bytes(3 + 19)
        header += struct.pack("<IBQi", mods, 0, 0, len(frames))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clock.osr"
            path.write_bytes(header + frames + bytes(8))
            replay = parse_replay(path)
        self.assertEqual(replay.random_seed, 123)
        return [frame.time for frame in replay.frames]

    def test_unmarked_idle_preroll_matches_explicit_clock_origin(self):
        data = "-100|0|0|0,110|1|0|0,25|0|0|0,"
        expected = [-101, 9, 34]
        self.assertEqual(self.read_times(data), expected)
        self.assertEqual(self.read_times("0|256|-500|0,-1|256|-500|0," + data), expected)

    def test_other_streams_keep_explicit_timing(self):
        self.assertEqual(self.read_times("0|0|0|0,15|1|0|0,"), [0, 15])
        self.assertEqual(self.read_times("-100|0|0|0,", mods=0), [-100])
        self.assertEqual(self.read_times("-100|0|12.5|0,"), [-100])
        self.assertEqual(self.read_times("-100|1|0|0,"), [-100])
