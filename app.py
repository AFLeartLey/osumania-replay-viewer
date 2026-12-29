"""Console server and Windows desktop entry point."""

from __future__ import annotations

import argparse
import faulthandler
import logging
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

from om_renderer import __version__
from om_renderer.config import BASE_DIR, DATA_DIR, FROZEN, PLUGINS_DIR, ConfigManager, find_browser, find_ffmpeg

# Intel OpenCL drivers can abort on clReleaseDevice during Python shutdown.
# The renderer uses NumPy arrays and FFmpeg hardware encoding independently.
if sys.platform == "win32":
    os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")


def _pick_port(preferred: int) -> int:
    for p in [preferred, preferred + 1, preferred + 2, 0]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


def _desktop_log() -> Path:
    try:
        directory = DATA_DIR / "logs"
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        directory = Path(tempfile.mkdtemp(prefix="OMReplayRenderer-"))
    path = directory / f"session-{os.getpid()}.log"
    for old in sorted(directory.glob("session-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[9:]:
        try:
            old.unlink()
        except OSError:
            pass
    stream = path.open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = stream
    faulthandler.enable(stream)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.info("Renderer %s, Python %s, %s", __version__, platform.python_version(), platform.platform())
    return path


def _open_browser(url: str, browser: str | None) -> None:
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", "--window-size=1480,920"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def _desktop(app, host: str, port: int, url: str, smoke_test: bool) -> None:
    import webview
    from werkzeug.serving import make_server

    server = make_server(host, port, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        window = webview.create_window("osu!mania Replay Renderer", url, width=1480, height=920,
                                       min_size=(900, 600), hidden=smoke_test)
        passed = threading.Event()

        def check_window():
            try:
                # Loading the demo enables the tab. Opening it mounts the export button.
                probe = """(() => {
                    const tab = document.querySelector('#app:not([inert]) button[data-tab=export]:enabled[aria-selected]');
                    if (!tab) return false;
                    if (tab.getAttribute('aria-selected') !== 'true') tab.click();
                    return !!document.querySelector('button[data-act=go]');
                })()"""
                deadline = time.monotonic() + 30
                if window.events.loaded.wait(30):
                    while time.monotonic() < deadline:
                        if window.evaluate_js(probe):
                            passed.set()
                            break
                        time.sleep(.1)
            finally:
                window.destroy()

        webview.start(check_window if smoke_test else None, gui="edgechromium",
                      private_mode=False, storage_path=str(DATA_DIR / "webview"))
        if smoke_test and not passed.is_set():
            raise RuntimeError("WebView2 did not load the console")
    finally:
        server.shutdown()
        server.server_close()


def _check_export(client, root: Path) -> None:
    """Exercise the frozen parser, preview, bundled native libraries and FFmpeg."""
    from om_renderer.sample_generator import create_demo_workspace

    demo = create_demo_workspace(root / "demo")
    loaded = client.post("/api/session/load", json=demo)
    if not loaded.is_json or not loaded.json.get("ok"):
        raise RuntimeError(f"Demo load failed: {loaded.get_data(as_text=True)}")
    if client.get("/api/preview/frame?time_ms=5000").mimetype != "image/jpeg":
        raise RuntimeError("Preview failed")
    job = client.post("/api/render/start", json={"output_filename": "check", "clip": [5000, 5500]})
    if job.status_code != 200:
        raise RuntimeError(job.get_data(as_text=True))
    for _ in range(600):
        status = client.get("/api/render/status").json
        if not status["rendering"]:
            if status["phase"] == "done" and (root / "check.mp4").stat().st_size > 0:
                logging.info("Bundled preview and video export passed")
                return
            raise RuntimeError(f"Video export failed: {status}")
        time.sleep(.1)
    raise TimeoutError("Test export timed out")


def main() -> None:
    parser = argparse.ArgumentParser(description="osu!mania Replay Video Renderer")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=24050)
    parser.add_argument("--no-browser", action="store_true", help="Only run the server")
    parser.add_argument("--smoke-test", action="store_true", help="Verify the packaged desktop app")
    args = parser.parse_args()
    if args.smoke_test and not FROZEN:
        parser.error("--smoke-test requires the packaged executable")
    if FROZEN:
        # Only the seven shipped plugin folders are included in the build.
        shutil.copytree(BASE_DIR / "plugins", PLUGINS_DIR, dirs_exist_ok=True)

    from om_renderer.server import create_app

    port = _pick_port(args.port)
    url = f"http://{args.host}:{port}"
    print(f"osu!mania Replay Video Renderer {url}")
    if args.smoke_test:
        ffmpeg = find_ffmpeg()
        if not ffmpeg or (FROZEN and Path(ffmpeg) != BASE_DIR / "ffmpeg.exe"):
            raise RuntimeError("Missing bundled FFmpeg")
        subprocess.run([ffmpeg, "-version"], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = ConfigManager(root / "config.json")
            cfg.update({"output_dir": tmp, "video": {"render_device": "cpu", "width": 640,
                        "height": 360, "fps": 30, "codec": "libx264"}})
            app = create_app(port=port, config=cfg)
            _check_export(app.test_client(), root)
            _desktop(app, args.host, port, url, True)
        return

    app = create_app(port=port)
    if not args.no_browser:
        if FROZEN:
            _desktop(app, args.host, port, url, False)
            return
        browser = find_browser(ConfigManager().get("browser_path", ""))
        threading.Timer(0.9, _open_browser, args=(url, browser)).start()
    app.run(host=args.host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    if FROZEN:
        log_path = _desktop_log()
        try:
            main()
        except (Exception, SystemExit) as exc:
            if isinstance(exc, SystemExit) and exc.code == 0:
                raise
            logging.exception("Application failed")
            if "--smoke-test" not in sys.argv and "--no-browser" not in sys.argv:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    None, f"{exc}\n请确认已安装 Microsoft Edge WebView2 运行时。\n"
                    f"反馈问题时请附上操作步骤和日志文件，分享前请检查个人信息。\n{log_path}",
                    "Replay Renderer 启动失败", 0x10)
            sys.exit(1)
    else:
        main()
