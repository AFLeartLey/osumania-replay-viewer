"""Entrypoint for osu!mania Replay Video Renderer (Console + tosu-compatible server)."""

from __future__ import annotations

import argparse
import socket
import subprocess
import threading
import time
import webbrowser

from om_renderer.config import ConfigManager, find_browser
from om_renderer.server import create_app


def _pick_port(preferred: int) -> int:
    for p in [preferred, preferred + 1, preferred + 2, 0]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


def _open_app_window(url: str, browser_path: str | None) -> None:
    time.sleep(0.9)
    if browser_path:
        try:
            subprocess.Popen(
                [browser_path, f"--app={url}", "--window-size=1480,920"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="osu!mania Replay Video Renderer")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=24050, help="Bind port (default: 24050, tosu compatible)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically launch browser window")
    args = parser.parse_args()

    port = _pick_port(args.port)
    app = create_app(port=port)
    url = f"http://{args.host}:{port}"

    print(f"============================================================")
    print(f"  osu!mania Replay Video Renderer")
    print(f"  控制台地址: {url}")
    print(f"  tosu WebSocket v2: ws://{args.host}:{port}/websocket/v2")
    print(f"============================================================")

    if not args.no_browser:
        cfg = ConfigManager()
        browser = find_browser(cfg.get("browser_path", ""))
        threading.Thread(target=_open_app_window, args=(url, browser), daemon=True).start()

    app.run(host=args.host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
