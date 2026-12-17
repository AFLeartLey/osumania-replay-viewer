"""Run from repository root with python -m tests.check_clip (requires FFmpeg)."""
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from om_renderer import server


def export(client, directory, name, clip=None):
    response = client.post("/api/render/start", json={"output_filename": name, "clip": clip})
    assert response.status_code == 200, response.json
    for _ in range(600):
        status = client.get("/api/render/status").json
        if not status["rendering"]:
            break
        time.sleep(.1)
    assert status["phase"] == "done", status
    path = directory / (name + ".mp4")
    pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-vn", "-f", "f32le",
        "-ac", "1", "-ar", "44100", "-"
    ])
    video = cv2.VideoCapture(str(path))
    video.set(cv2.CAP_PROP_POS_FRAMES, 0 if clip else 150)
    frames = [video.read()[1] for _ in range(15)]
    video.release()
    assert all(f is not None for f in frames)
    return np.frombuffer(pcm, np.float32), np.stack(frames)


def main(root):
    cfg = server.ConfigManager(root / "config.json")
    cfg.update(dict(output_dir=str(root), video=dict(render_device="cpu", crf=0, preset="ultrafast",
                                                     width=640, height=360, fps=30, codec="libx264")))
    with patch.object(server, "ConfigManager", return_value=cfg):
        client = server.create_app().test_client()
    demo = server.create_demo_workspace(root / "demo")
    response = client.post("/api/session/load", json=demo)
    assert response.status_code == 200, response.json
    for bad in [[100, 100], [500, 400], [300, 80000]]:
        assert client.post("/api/render/start", json={"clip": bad}).status_code == 400
    origin = round(response.json["session"]["timeline"]["start_ms"])
    full, x = export(client, root, "full")
    section, y = export(client, root, "clip", [origin + 5000, origin + 6000])
    corr = np.corrcoef(full[220500:264600], section[:44100])[0, 1]
    print("Audio correlation", corr, "identical frames", np.array_equal(x, y))
    assert corr > .98 and np.array_equal(x, y)


if __name__ == "__main__":
    os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
    with tempfile.TemporaryDirectory() as temp:
        main(Path(temp))
