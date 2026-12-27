"""High-speed pipelined video render pipeline:
- Audio mixing with DT/HT/NC & hitsounds
- Parallel multi-core native osu!stable frame rendering
- Native C-speed built-in plugin compositing (BuiltinPluginsRenderer)
- Clipped Headless Chrome CDP capture ONLY when external imported tosu plugins are active
- Dedicated async FFmpeg pipe writer thread for GPU (QSV/NVENC/AMF) & CPU encoding
"""

from __future__ import annotations

import datetime
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .audio import mix_replay_audio
from .beatmap import Beatmap
from .builtin_plugins_renderer import BuiltinPluginsRenderer
from .config import ConfigManager, find_browser, find_ffmpeg
from .gpu import detect_render_devices, resolve_ffmpeg_video_args
from .native_renderer import NativeManiaRenderer, _alpha_blit
from .plugin_compositor import BrowserPluginCompositor
from .plugin_manager import PluginManager
from .process_cleanup import cleanup, close_pipes, stop_process
from .replay import ReplayData
from .simulator import SimulationResult
from .skin import Skin
from .tosu_protocol import (
    build_gosumemory_payload,
    build_tosu_precise_payload,
    build_tosu_v2_payload,
)


def _safe_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._")
    return s[:120] or "osu_mania_replay"


class VideoExporter:
    """Manages a single locked background render job with live progress telemetry."""

    def __init__(self, cfg: ConfigManager, plugin_manager: PluginManager):
        self.cfg = cfg
        self.plugin_manager = plugin_manager
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.status: Dict[str, Any] = {
            "rendering": False,
            "phase": "idle",
            "message": "就绪",
            "progress": 0.0,
            "current_frame": 0,
            "total_frames": 0,
            "render_fps": 0.0,
            "eta_sec": 0.0,
            "elapsed_sec": 0.0,
            "output_path": "",
            "error": "",
        }

    @property
    def is_rendering(self) -> bool:
        with self._lock:
            return bool(self.status["rendering"])

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.status)

    def _set_status(self, **kwargs: Any) -> None:
        with self._lock:
            if not self._cancel_event.is_set():
                self.status.update(kwargs)

    def cancel(self) -> None:
        with self._lock:
            if self.status["rendering"]:
                self._cancel_event.set()
                self.status["message"] = "正在取消渲染..."

    def start(
        self,
        beatmap: Beatmap,
        replay: ReplayData,
        sim: SimulationResult,
        analysis: Dict[str, Any],
        skin: Skin,
        skin_id: str,
        server_base_url: str,
        output_filename: Optional[str] = None,
        clip: Optional[Tuple[int, int]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self.status["rendering"]:
                raise RuntimeError("当前已有渲染任务正在运行。")
            self._cancel_event.clear()
            self.status.update({
                "rendering": True,
                "phase": "preparing",
                "message": "正在初始化渲染管线...",
                "progress": 0.0,
                "current_frame": 0,
                "total_frames": 0,
                "render_fps": 0.0,
                "eta_sec": 0.0,
                "elapsed_sec": 0.0,
                "output_path": "",
                "error": "",
            })

        self._thread = threading.Thread(
            target=self._run_job,
            args=(beatmap, replay, sim, analysis, skin, skin_id, server_base_url, output_filename, clip),
            daemon=True,
        )
        self._thread.start()
        return self.get_status()

    def _run_job(
        self,
        beatmap: Beatmap,
        replay: ReplayData,
        sim: SimulationResult,
        analysis: Dict[str, Any],
        skin: Skin,
        skin_id: str,
        server_base_url: str,
        output_filename: Optional[str],
        clip: Optional[Tuple[int, int]],
    ) -> None:
        t0_job = time.time()
        partial = None
        failure = None
        compositor = None

        try:
            ffmpeg_path = find_ffmpeg(self.cfg.get("ffmpeg_path", ""))
            if not ffmpeg_path:
                raise RuntimeError("未找到 FFmpeg 可执行文件，请在配置中指定 FFmpeg 路径。")

            vcfg = self.cfg.get("video", {})
            acfg = self.cfg.get("audio", {})
            ncfg = self.cfg.get("native", {})

            render_device = str(vcfg.get("render_device", "gpu")).lower()
            gpu_info = detect_render_devices(ffmpeg_path)
            use_gpu = (render_device == "gpu") and bool(gpu_info.get("gpu_available"))
            try:
                import cv2
                cv2.ocl.setUseOpenCL(use_gpu and bool(gpu_info.get("opencl")))
            except Exception:
                pass

            width = max(320, int(vcfg.get("width", 1920)) & ~1)
            height = max(240, int(vcfg.get("height", 1080)) & ~1)
            fps = max(15, min(240, int(vcfg.get("fps", 60))))
            container = str(vcfg.get("format", "mp4")).lower().lstrip(".")
            codec = str(vcfg.get("codec", "libx264"))
            quality_mode = str(vcfg.get("quality_mode", "crf"))
            crf = int(vcfg.get("crf", 18))
            bitrate = str(vcfg.get("bitrate", "12M"))
            preset = str(vcfg.get("preset", "medium"))

            video_args, actual_encoder, used_gpu = resolve_ffmpeg_video_args(
                render_device=render_device,
                codec=codec,
                container=container,
                quality_mode=quality_mode,
                crf=crf,
                bitrate=bitrate,
                preset=preset,
                gpu_info=gpu_info,
            )
            audio_codec = "libopus" if container == "webm" else "aac"
            device_tag = f"GPU · {actual_encoder}" if used_gpu else f"CPU · {actual_encoder}"

            out_dir = Path(self.cfg.get("output_dir") or "outputs")
            out_dir.mkdir(parents=True, exist_ok=True)
            if not output_filename:
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                stem = _safe_filename(f"{replay.username}_{beatmap.artist}-{beatmap.title}_{beatmap.version}_{replay.mods_text}_{ts}")
                output_filename = f"{stem}.{container}"
            elif not output_filename.lower().endswith(f".{container}"):
                output_filename = f"{output_filename}.{container}"
            out_path = out_dir / output_filename

            clock_rate = sim.clock_rate
            intro_lead_sec = float(ncfg.get("intro_lead_sec", 1.2))
            show_result_screen = bool(ncfg.get("show_result_screen", True))
            result_dur_sec = float(ncfg.get("result_duration_sec", 5.0)) if show_result_screen else 0.0
            fade_in_ms = float(ncfg.get("fade_in_sec", 0.6)) * 1000.0 * clock_rate
            fade_out_ms = float(ncfg.get("fade_out_sec", 0.8)) * 1000.0 * clock_rate

            start_map_ms = max(-2000.0, beatmap.first_object_time - intro_lead_sec * 1000.0 * clock_rate)
            gameplay_end_map_ms = beatmap.last_object_time + 1500.0 * clock_rate
            total_map_end_ms = gameplay_end_map_ms + result_dur_sec * 1000.0 * clock_rate
            total_real_sec = max(1.0, (total_map_end_ms - start_map_ms) / (1000.0 * clock_rate))
            total_frames = max(1, int(round(total_real_sec * fps)))
            # Keep the full simulation, mix and fade boundaries. Trim the normalized
            # WAV at sample precision, including hitsounds that cross the cut.
            first_ms = start_map_ms
            audio_seek = []
            trim = []
            if clip:
                first_ms, end_ms = clip
                duration = (end_ms - first_ms) / (1000 * clock_rate)
                total_frames = max(1, math.ceil(duration * fps - 1e-9))
                offset = max(0, (first_ms - start_map_ms) / (1000 * clock_rate))
                audio_seek = ["-ss", f"{offset:.9f}"]
                trim = ["-t", f"{duration:.9f}"]

            self._set_status(
                phase="audio",
                message="正在混音背景音乐与打击音效...",
                total_frames=total_frames,
                output_path=str(out_path),
            )

            with ExitStack() as resources:
                tmpdir = tempfile.mkdtemp(prefix="om_render_")
                resources.callback(cleanup, lambda: shutil.rmtree(tmpdir))
                wav_path = Path(tmpdir) / "mixed_audio.wav"
                if self._cancel_event.is_set():
                    raise InterruptedError()
                mix_replay_audio(
                    ffmpeg_path=ffmpeg_path,
                    beatmap=beatmap,
                    replay=replay,
                    sim=sim,
                    skin=skin,
                    start_map_ms=start_map_ms,
                    total_real_sec=total_real_sec,
                    music_volume=float(acfg.get("music_volume", 80)),
                    sfx_volume=float(acfg.get("sfx_volume", 75)),
                    enable_hitsounds=bool(acfg.get("enable_hitsounds", True)),
                    out_wav_path=wav_path,
                    cancel=self._cancel_event,
                )

                if self._cancel_event.is_set():
                    raise InterruptedError("用户取消了渲染。")

                on_lane_cfg = self.plugin_manager.get_on_lane_key_config()
                renderer = NativeManiaRenderer(
                    beatmap=beatmap,
                    replay=replay,
                    sim=sim,
                    skin=skin,
                    width=width,
                    height=height,
                    scroll_speed=float(self.cfg.get("scroll_speed", 26)),
                    scale_scroll_with_bpm=bool(self.cfg.get("scale_scroll_with_bpm", False)),
                    bg_dim=float(self.cfg.get("bg_dim", 70)),
                    bg_blur=float(self.cfg.get("bg_blur", 0)),
                    native_opts=ncfg,
                    on_lane_key_cfg=on_lane_cfg,
                )

                # Partition active window plugins into Built-in (native C-speed!) vs External tosu (CDP Chrome)
                theme = self.cfg.get("theme", {})
                scroll_speed = float(self.cfg.get("scroll_speed", 26))
                all_active = list(
                    {
                        p["id"]: p
                        for p in (
                            self.plugin_manager.get_active_window_plugins(is_results=False)
                            + (self.plugin_manager.get_active_window_plugins(is_results=True) if show_result_screen else [])
                        )
                    }.values()
                )
                builtin_plugins = [p for p in all_active if p.get("builtin", False) and p["id"] in BuiltinPluginsRenderer.BUILTIN_IDS]
                external_plugins = [p for p in all_active if p not in builtin_plugins]

                builtin_renderer: Optional[BuiltinPluginsRenderer] = None
                if builtin_plugins:
                    builtin_renderer = BuiltinPluginsRenderer(
                        beatmap=beatmap,
                        replay=replay,
                        sim=sim,
                        analysis=analysis,
                        skin=skin,
                        width=width,
                        height=height,
                        plugins_list=builtin_plugins,
                        theme=theme,
                    )

                if external_plugins:
                    browser_path = find_browser(self.cfg.get("browser_path", ""))
                    if not browser_path:
                        raise RuntimeError("已启用外部第三方 tosu 插件，但未检测到 Chrome / Edge 浏览器。")
                    sx, sy = width / 1920.0, height / 1080.0
                    min_x = min(int(p["config"]["x"] * sx) for p in external_plugins)
                    min_y = min(int(p["config"]["y"] * sy) for p in external_plugins)
                    max_x = max(int((p["config"]["x"] + p["config"]["width"]) * sx) for p in external_plugins)
                    max_y = max(int((p["config"]["y"] + p["config"]["height"]) * sy) for p in external_plugins)
                    clip_rect = (min_x, min_y, max(1, max_x - min_x), max(1, max_y - min_y))
                    self._set_status(phase="plugins", message=f"启动外部插件合成器 ({device_tag})")
                    compositor = BrowserPluginCompositor(
                        browser_path,
                        server_base_url,
                        width,
                        height,
                        use_gpu=use_gpu,
                        only_external=True,
                        clip_rect=clip_rect,
                    )
                    compositor.start()
                    # Stateful third-party overlays need the same preceding updates.
                    if clip:
                        for index in range(math.ceil((first_ms - start_map_ms) * fps / (1000 * clock_rate))):
                            if self._cancel_event.is_set():
                                raise InterruptedError("用户取消了渲染。")
                            t = start_map_ms + index * 1000 * clock_rate / fps
                            v2 = build_tosu_v2_payload(
                                beatmap, replay, sim, analysis, t,
                                is_results=show_result_screen and t >= gameplay_end_map_ms,
                                skin_name=skin.name, skin_id=skin_id, theme=theme,
                                scroll_speed=scroll_speed, include_static_analysis=False,
                            )
                            compositor.push_frame(v2, build_tosu_precise_payload(beatmap, sim, t),
                                                  build_gosumemory_payload(v2))

                # Launch FFmpeg encoder process
                cmd = [
                    ffmpeg_path,
                    "-y",
                    "-v", "error",
                    "-f", "rawvideo",
                    "-vcodec", "rawvideo",
                    "-pix_fmt", "bgr24",
                    "-s", f"{width}x{height}",
                    "-r", str(fps),
                    "-i", "pipe:0",
                    *audio_seek, "-i", str(wav_path), *trim,
                    *video_args,
                    "-c:a", audio_codec, "-b:a", "192k", "-shortest",
                ]
                if container == "mp4":
                    cmd.extend(["-movflags", "+faststart"])
                # Publish only a completed file, preserving any previous export.
                with tempfile.NamedTemporaryFile(dir=out_path.parent, prefix=".partial-",
                                                 suffix=f".{container}", delete=False) as staging:
                    partial = Path(staging.name)
                cmd.append(str(partial))
                # A pipe left unread until the last frame can stall a verbose encoder.
                log = resources.enter_context(tempfile.TemporaryFile())
                ffmpeg_proc = subprocess.Popen(
                    cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdin=subprocess.PIPE, stderr=log,
                )
                resources.callback(close_pipes, ffmpeg_proc)
                write_queue: queue.Queue[Optional[bytes]] = queue.Queue(maxsize=16)
                writer_err: List[Exception] = []
                stopping = threading.Event()

                def _pipe_writer() -> None:
                    try:
                        while not stopping.is_set():
                            try:
                                chunk = write_queue.get(timeout=.1)
                            except queue.Empty:
                                continue
                            if chunk is None:
                                return
                            ffmpeg_proc.stdin.write(chunk)
                    except Exception as exc:
                        writer_err.append(exc)

                def check_writer() -> None:
                    if self._cancel_event.is_set():
                        raise InterruptedError()
                    if writer_err:
                        raise RuntimeError(f"视频管道写入异常: {writer_err[0]}")

                def enqueue(chunk: Optional[bytes]) -> None:
                    while True:
                        check_writer()
                        try:
                            write_queue.put(chunk, timeout=.1)
                            return
                        except queue.Full:
                            continue

                writer_thread = threading.Thread(target=_pipe_writer, daemon=True, name="ffmpeg-writer")

                def shutdown() -> None:
                    # Terminating the reader releases a blocked write. Never close
                    # stdin from this thread while the writer holds its lock.
                    stopping.set()
                    stop_process(ffmpeg_proc)
                    if writer_thread.ident is not None:
                        writer_thread.join()

                resources.callback(shutdown)
                writer_thread.start()

                self._set_status(phase="rendering", message=f"渲染中 ({device_tag})")
                render_t0 = time.time()

                def _render_native_one(f_idx: int) -> Tuple[float, np.ndarray, bool]:
                    real_sec = f_idx / float(fps)
                    map_ms = first_ms + real_sec * 1000.0 * clock_rate
                    frame, is_res = renderer.render_frame_at(
                        timeline_ms=map_ms,
                        gameplay_end_ms=gameplay_end_map_ms,
                        fade_in_ms=fade_in_ms,
                        fade_out_ms=fade_out_ms,
                        total_video_ms=total_map_end_ms,
                        show_result_screen=show_result_screen,
                    )
                    return map_ms, frame, is_res

                if compositor is None:
                    # High-speed multi-core pipelined path (all native & built-in plugins!)
                    n_workers = min(4, max(2, (os.cpu_count() or 2)))
                    in_flight = n_workers * 3
                    with ThreadPoolExecutor(max_workers=n_workers) as pool:
                        pending: Dict[int, Future[Tuple[float, np.ndarray, bool]]] = {}
                        next_submit = 0
                        while next_submit < min(total_frames, in_flight):
                            pending[next_submit] = pool.submit(_render_native_one, next_submit)
                            next_submit += 1

                        for frame_idx in range(total_frames):
                            check_writer()

                            map_ms, frame, is_results = pending.pop(frame_idx).result()
                            if next_submit < total_frames:
                                pending[next_submit] = pool.submit(_render_native_one, next_submit)
                                next_submit += 1

                            if builtin_renderer is not None:
                                builtin_renderer.composite_onto(frame, map_ms, is_results=is_results)

                            enqueue(frame.tobytes())

                            if frame_idx % 8 == 0 or frame_idx == total_frames - 1:
                                elapsed = max(0.001, time.time() - render_t0)
                                cur_fps = (frame_idx + 1) / elapsed
                                eta = (total_frames - (frame_idx + 1)) / max(0.01, cur_fps)
                                pct = ((frame_idx + 1) / total_frames) * 100.0
                                self._set_status(
                                    phase="rendering",
                                    message=f"渲染中 ({device_tag})",
                                    progress=round(pct, 1),
                                    current_frame=frame_idx + 1,
                                    render_fps=round(cur_fps, 1),
                                    eta_sec=round(eta, 1),
                                    elapsed_sec=round(time.time() - t0_job, 1),
                                )
                else:
                    # Hybrid path: native + built-in + external tosu plugins via clipped CDP capture
                    ext_active_gp = [p for p in external_plugins if p["config"]["enabled"]]
                    ext_active_res = [p for p in external_plugins if p["config"]["enabled"] and p["config"]["show_on_results"]]
                    cached_ext_result: Optional[Tuple[np.ndarray, int, int]] = None

                    for frame_idx in range(total_frames):
                        check_writer()

                        map_ms, frame, is_results = _render_native_one(frame_idx)
                        if builtin_renderer is not None:
                            builtin_renderer.composite_onto(frame, map_ms, is_results=is_results)

                        need_ext = ext_active_res if is_results else ext_active_gp
                        if need_ext:
                            if is_results and cached_ext_result is not None:
                                ov_bgra, ox, oy = cached_ext_result
                            else:
                                v2 = build_tosu_v2_payload(
                                    beatmap, replay, sim, analysis, map_ms,
                                    is_results=is_results,
                                    skin_name=skin.name,
                                    skin_id=skin_id,
                                    theme=theme,
                                    scroll_speed=scroll_speed,
                                    include_static_analysis=False,
                                )
                                precise = build_tosu_precise_payload(beatmap, sim, map_ms)
                                gosu = build_gosumemory_payload(v2)
                                ov_bgra, ox, oy = compositor.render_overlay(v2, precise, gosu)
                                if is_results:
                                    cached_ext_result = (ov_bgra, ox, oy)
                            _alpha_blit(frame, ov_bgra, ox, oy)

                        enqueue(frame.tobytes())

                        if frame_idx % 5 == 0 or frame_idx == total_frames - 1:
                            elapsed = max(0.001, time.time() - render_t0)
                            cur_fps = (frame_idx + 1) / elapsed
                            eta = (total_frames - (frame_idx + 1)) / max(0.01, cur_fps)
                            pct = ((frame_idx + 1) / total_frames) * 100.0
                            self._set_status(
                                phase="rendering",
                                message=f"渲染中 ({device_tag})",
                                progress=round(pct, 1),
                                current_frame=frame_idx + 1,
                                render_fps=round(cur_fps, 1),
                                eta_sec=round(eta, 1),
                                elapsed_sec=round(time.time() - t0_job, 1),
                            )

                enqueue(None)
                while writer_thread.is_alive():
                    check_writer()
                    writer_thread.join(.1)
                check_writer()
                self._set_status(phase="finalizing", message="正在封装视频...", progress=99.5)
                ffmpeg_proc.stdin.close()
                while ffmpeg_proc.poll() is None:
                    if self._cancel_event.wait(.1):
                        raise InterruptedError()
                if ffmpeg_proc.returncode:
                    log.seek(0)
                    detail = log.read(1600).decode("utf-8", errors="replace")
                    raise RuntimeError(f"FFmpeg 编码失败 (code {ffmpeg_proc.returncode}): {detail[:400]}")
        except Exception as exc:
            failure = exc
        finally:
            if compositor is not None:
                try:
                    compositor.close()
                except Exception as exc:
                    failure = failure or exc

        # Serialize the final cancel check and publication with cancel()/start().
        with self._lock:
            if not self._cancel_event.is_set() and failure is None:
                try:
                    partial.replace(out_path)
                except OSError as exc:
                    failure = exc
                else:
                    self.status.update(rendering=False, phase="done", message=f"渲染完成 ({device_tag})",
                                       progress=100.0, current_frame=total_frames, eta_sec=0.0,
                                       elapsed_sec=round(time.time() - t0_job, 1), error="")
                    return
            if partial is not None:
                cleanup(lambda: partial.unlink(missing_ok=True))
            if self._cancel_event.is_set():
                self.status.update(rendering=False, phase="cancelled", message="用户取消了渲染。", error="")
            else:
                self.status.update(rendering=False, phase="error", message=f"渲染失败: {failure}", error=str(failure))
