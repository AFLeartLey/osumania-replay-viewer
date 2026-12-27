import io
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from om_renderer import video_exporter as video


class ExportShutdown(unittest.TestCase):
    def run_job(self, cancel):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "test.mp4")
            output.write_bytes(b"previous export")
            plugins = Mock()
            plugins.get_active_window_plugins.return_value = []
            job = video.VideoExporter({"output_dir": root}, plugins)
            proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO())
            proc.poll.return_value = None
            proc.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 2), -1]
            renderer = Mock()
            writing = threading.Event()
            killed = threading.Event()

            def blocked_write(chunk):
                writing.set()
                if killed.wait(3):
                    raise BrokenPipeError()
                raise TimeoutError("writer still blocked")

            proc.stdin.write = blocked_write
            proc.kill.side_effect = killed.set

            def render(**kwargs):
                if cancel:
                    return np.zeros(1), False
                raise ValueError("bad frame")

            renderer.render_frame_at.side_effect = render
            remove = shutil.rmtree
            attempts = []

            def locked(path):
                attempts.append((proc.kill.called, proc.wait.call_count, proc.stdin.closed,
                                 proc.stdout.closed, proc.stderr.closed))
                if len(attempts) == 1:
                    raise PermissionError("sharing violation")
                remove(path)

            with patch.object(video, "find_ffmpeg", return_value="ffmpeg"), \
                 patch.object(video, "detect_render_devices", return_value={}), \
                 patch.object(video, "resolve_ffmpeg_video_args", return_value=([], "cpu", False)), \
                 patch.object(video, "mix_replay_audio"), \
                 patch.object(video, "NativeManiaRenderer", return_value=renderer), \
                 patch.object(video.subprocess, "Popen", return_value=proc), \
                 patch.object(shutil, "rmtree", side_effect=locked):
                job.start(SimpleNamespace(first_object_time=0, last_object_time=500), None,
                          SimpleNamespace(clock_rate=1), {}, None, "", "", "test")
                if cancel:
                    self.assertTrue(writing.wait(2))
                    job.cancel()
                job._thread.join(4)
            self.assertFalse(job.is_rendering)
            proc.terminate.assert_called_once()
            self.assertEqual(attempts, [(True, 2, True, True, True)] * 2)
            self.assertEqual(list(Path(root).iterdir()), [output])
            self.assertEqual(output.read_bytes(), b"previous export")
            return job.get_status()

    def test_cancel_during_render(self):
        status = self.run_job(True)
        self.assertEqual((status["phase"], status["error"]), ("cancelled", ""))

    def test_preserves_render_error(self):
        status = self.run_job(False)
        self.assertEqual((status["phase"], status["error"]), ("error", "bad frame"))

    def test_persistent_lock_is_bounded(self):
        remove = Mock(side_effect=PermissionError())
        with patch("time.sleep"):
            video.cleanup(remove)
        self.assertEqual(remove.call_count, 5)
