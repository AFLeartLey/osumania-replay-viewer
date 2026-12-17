"""Deterministic Headless Chrome/Edge CDP compositor for rendering tosu HTML/JS plugins with alpha."""

from __future__ import annotations

import base64
import json
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

import cv2
import numpy as np
import websocket


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class BrowserPluginCompositor:
    """Renders external tosu window plugins on a transparent Chrome/Edge viewport via CDP."""

    def __init__(
        self,
        browser_path: str,
        server_base_url: str,
        width: int,
        height: int,
        use_gpu: bool = True,
        only_external: bool = True,
        clip_rect: Optional[Tuple[int, int, int, int]] = None,
    ):
        self.browser_path = browser_path
        self.server_base_url = server_base_url.rstrip("/")
        self.width = int(width)
        self.height = int(height)
        self.use_gpu = bool(use_gpu)
        self.only_external = bool(only_external)
        self.clip_rect = clip_rect
        self._proc: Optional[subprocess.Popen] = None
        self._ws: Optional[websocket.WebSocket] = None
        self._tmp_profile: Optional[tempfile.TemporaryDirectory] = None
        self._cmd_id = 0

    def start(self) -> None:
        port = _find_free_port()
        self._tmp_profile = tempfile.TemporaryDirectory(prefix="om_cdp_")
        cmd = [
            self.browser_path,
            "--headless=new",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--autoplay-policy=no-user-gesture-required",
            "--hide-scrollbars",
            f"--window-size={self.width},{self.height}",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={self._tmp_profile.name}",
        ]
        if self.use_gpu:
            cmd.append("--disable-gpu-sandbox")
        else:
            cmd.extend(["--disable-gpu", "--disable-gpu-compositing"])
        cmd.append("about:blank")
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Wait for CDP HTTP endpoint
        ws_url = None
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1.0) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
            except Exception:
                time.sleep(0.15)

        if not ws_url:
            self.close()
            raise RuntimeError("无法启动无头浏览器渲染插件 (CDP 连接超时)。")

        self._ws = websocket.create_connection(ws_url, timeout=15.0)
        self._cdp("Page.enable")
        self._cdp("Runtime.enable")
        self._cdp("Emulation.setDeviceMetricsOverride", {
            "width": self.width,
            "height": self.height,
            "deviceScaleFactor": 1,
            "mobile": False,
        })
        # Transparent page background for clean RGBA alpha overlay!
        self._cdp("Emulation.setDefaultBackgroundColorOverride", {
            "color": {"r": 0, "g": 0, "b": 0, "a": 0},
        })

        # Navigate to our compositor page
        ext_flag = "&only_external=1" if self.only_external else ""
        url = f"{self.server_base_url}/compositor?w={self.width}&h={self.height}&offline=1{ext_flag}"
        self._cdp("Page.navigate", {"url": url})

        # Wait until window.__OM_COMPOSITOR_READY__ === true
        deadline = time.time() + 12.0
        while time.time() < deadline:
            res = self._cdp("Runtime.evaluate", {"expression": "Boolean(window.__OM_COMPOSITOR_READY__)", "returnByValue": True})
            if res.get("result", {}).get("value") is True:
                break
            time.sleep(0.1)
        # Allow iframes a short moment to finish initial DOM load
        time.sleep(0.35)

    def _cdp(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self._ws:
            raise RuntimeError("CDP WebSocket not connected")
        self._cmd_id += 1
        cid = self._cmd_id
        payload = {"id": cid, "method": method, "params": params or {}}
        self._ws.send(json.dumps(payload))
        while True:
            raw = self._ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error in {method}: {msg['error']}")
                return msg.get("result", {})

    def push_frame(self, v2_payload: Dict[str, Any], precise_payload: Dict[str, Any], gosu_payload: Dict[str, Any]) -> None:
        bundle = json.dumps({
            "v2": v2_payload,
            "precise": precise_payload,
            "gosu": gosu_payload,
        }, separators=(",", ":"))
        expr = f"window.__OM_PUSH_FRAME__({bundle})"
        self._cdp("Runtime.evaluate", {"expression": expr, "awaitPromise": True})

    def render_overlay(self, v2_payload: Dict[str, Any], precise_payload: Dict[str, Any], gosu_payload: Dict[str, Any]) -> Tuple[np.ndarray, int, int]:
        self.push_frame(v2_payload, precise_payload, gosu_payload)
        shot_params: Dict[str, Any] = {
            "format": "png",
            "fromSurface": True,
            "omitBackground": True,
        }
        ox, oy = 0, 0
        if self.clip_rect is not None:
            cx, cy, cw, ch = self.clip_rect
            ox = max(0, min(self.width - 1, int(cx)))
            oy = max(0, min(self.height - 1, int(cy)))
            cw = max(1, min(self.width - ox, int(cw)))
            ch = max(1, min(self.height - oy, int(ch)))
            shot_params["clip"] = {"x": ox, "y": oy, "width": cw, "height": ch, "scale": 1}

        shot = self._cdp("Page.captureScreenshot", shot_params)
        png_bytes = base64.b64decode(shot["data"])
        buf = np.frombuffer(png_bytes, dtype=np.uint8)
        bgra = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
        if bgra is None:
            return np.zeros((1, 1, 4), dtype=np.uint8), 0, 0
        if bgra.shape[2] == 3:
            alpha = np.full((bgra.shape[0], bgra.shape[1], 1), 255, dtype=np.uint8)
            bgra = np.concatenate([bgra, alpha], axis=2)
        return bgra, ox, oy

    def close(self) -> None:
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        if self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._tmp_profile:
            try:
                self._tmp_profile.cleanup()
            except Exception:
                pass
            self._tmp_profile = None
