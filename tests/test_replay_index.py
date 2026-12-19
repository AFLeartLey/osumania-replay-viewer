import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from om_renderer import osu_dir
from tests.audit_scores import add_charts, check, recording_year


class ReplayIndexTests(unittest.TestCase):
    def test_local_only_audit_skips_missing_audio_before_reading_input(self):
        row = {"beatmap_hash": "missing", "mods_text": "V2"}
        with tempfile.TemporaryDirectory() as folder, patch("tests.audit_scores.simulator.rosu", None):
            chart = Path(folder) / "test.osu"
            task = ("unused.osr", row, str(chart), 0, False, False, True)
            self.assertEqual(check(task)["skip"], "no_local_map")
            chart.write_text("[General]\nAudioFilename: missing.mp3\nMode:3\n")
            self.assertEqual(check(task)["skip"], "no_local_audio")

    def test_beijing_recording_year(self):
        self.assertEqual(recording_year("2025-12-31 15:59:59"), 2025)
        self.assertEqual(recording_year("2025-12-31 16:00:00"), 2026)
        self.assertEqual(recording_year("2026-12-31 16:00:00"), 2027)
        self.assertIsNone(recording_year(""))

    def test_extra_chart_uses_contents_instead_of_filename(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ("0" * 32 + ".osu")
            path.write_bytes(b"test chart")
            charts = {}
            add_charts(charts, Path(folder))
            self.assertEqual(charts, {hashlib.md5(b"test chart").hexdigest():
                                      {"path": str(path.resolve())}})

    def test_supplement_db_without_retaining_removed_maps(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            songs, exports = root / "Songs", root / "Exports"
            songs.mkdir()
            exports.mkdir()
            (root / "osu!.db").touch()
            native = songs / "known.osu"
            native.touch()
            loose = songs / "loose.osu"
            loose.write_bytes(b"[General]\nMode:3\n")
            digest = hashlib.md5(loose.read_bytes()).hexdigest()
            archived = b"[General]\nMode:3\n[Metadata]\nTitle:Archived\n"
            other = hashlib.md5(archived).hexdigest()
            archive = exports / "chart.osz"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("../outside.osu", archived)
            replays = root / "Replays"
            replays.mkdir()
            for key in (digest, other):
                (replays / (key + ".osr")).touch()
            db = {"known": {"path": str(native)}}
            index = osu_dir.OsuDirectoryIndex()
            with (patch.object(osu_dir, "CACHE_DIR", root / "cache"),
                  patch.object(osu_dir, "parse_osu_db", return_value=db),
                  patch.object(osu_dir, "parse_replay_header_fast",
                               side_effect=lambda path, mania_only: {"beatmap_hash": Path(path).stem})):
                for _ in range(2):
                    index.scan(str(root))
                    self.assertEqual(set(index.beatmaps_by_md5), {"known", digest, other})
                    self.assertTrue(all(r["matched_beatmap"] for r in index.replays))
                    self.assertEqual(set(index._load_cache(root)["db_beatmaps"]), {"known"})
                    self.assertEqual(Path(index.beatmaps_by_md5[other]["path"]).read_bytes(), archived)
                    self.assertFalse((root / "outside.osu").exists())
                loose.unlink()
                archive.unlink()
                index.scan(str(root))
                self.assertEqual(set(index.beatmaps_by_md5), {"known"})
