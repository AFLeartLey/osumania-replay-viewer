"""Flask + WebSocket HTTP server for the Material Design 3 Console and tosu-compatible Plugin API."""

from __future__ import annotations

import base64
import json
import mimetypes
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Optional

import cv2
import numpy as np
from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from flask_sock import Sock

from .analyser import analyse_beatmap
from .beatmap import Beatmap, parse_beatmap
from .config import BASE_DIR, DATA_DIR, ConfigManager, PLUGINS_DIR, find_ffmpeg, find_fonts, stable_scroll_settings
from .gpu import detect_render_devices
from .life_recovery import simulate_with_recovery
from .native_renderer import NativeManiaRenderer
from .osu_dir import OsuDirectoryIndex
from .plugin_manager import PluginManager
from .replay import ReplayData, parse_replay
from .sample_generator import create_demo_workspace
from .simulator import SimulationResult, recorded_combo_score, simulate_replay
from .skin import Skin
from .stall_probe import probe_stalls, with_tap
from .tosu_protocol import (
    build_gosumemory_payload,
    build_tosu_precise_payload,
    build_tosu_v2_payload,
)
from .video_exporter import VideoExporter

WEB_DIR = BASE_DIR / "web"


# Tiny JS shim injected into plugin index.html so BOTH built-in AND external tosu/gosumemory plugins
# seamlessly receive deterministic frame updates (in offline CDP export AND console live preview!)
TOSU_SHIM_SCRIPT = r"""
<script data-om-tosu-shim="1">
(function() {
  const params = new URLSearchParams(window.location.search);
  const pluginId = params.get('om_plugin_id') || '';
  const isManaged = params.get('om_managed') === '1';

  window.__OM_PLUGIN_ID__ = pluginId;
  window.__OM_SETTINGS__ = {};
  window.__OM_LAST_V2__ = null;

  const sockets = [];
  const NativeWS = window.WebSocket;

  class ManagedWebSocket extends EventTarget {
    constructor(url, protocols) {
      super();
      this.url = String(url);
      this.readyState = 0; // CONNECTING
      this.CONNECTING = 0; this.OPEN = 1; this.CLOSING = 2; this.CLOSED = 3;
      this.onopen = null; this.onmessage = null; this.onclose = null; this.onerror = null;

      // Determine channel type (v2/precise, v2, or legacy gosu /ws)
      if (this.url.includes('/websocket/v2/precise')) {
        this._channel = 'precise';
      } else if (this.url.includes('/websocket/v2')) {
        this._channel = 'v2';
      } else {
        this._channel = 'gosu';
      }
      sockets.push(this);
      setTimeout(() => {
        this.readyState = 1;
        const ev = new Event('open');
        if (this.onopen) this.onopen(ev);
        this.dispatchEvent(ev);
        if (window.__OM_LAST_BUNDLE__) {
          this._deliver(window.__OM_LAST_BUNDLE__);
        }
      }, 0);
    }
    _deliver(bundle) {
      if (this.readyState !== 1) return;
      const payload = bundle[this._channel];
      if (!payload) return;
      const dataStr = typeof payload === 'string' ? payload : JSON.stringify(payload);
      const ev = new MessageEvent('message', { data: dataStr });
      if (this.onmessage) {
        try { this.onmessage(ev); } catch (e) { console.error(e); }
      }
      this.dispatchEvent(ev);
    }
    send() {}
    close() { this.readyState = 3; }
  }

  if (isManaged) {
    window.WebSocket = function(url, protocols) {
      const s = String(url);
      if (s.includes('/websocket/v2') || s.endsWith('/ws') || s.includes(':24050')) {
        return new ManagedWebSocket(s, protocols);
      }
      return new NativeWS(url, protocols);
    };
    window.WebSocket.CONNECTING = 0;
    window.WebSocket.OPEN = 1;
    window.WebSocket.CLOSING = 2;
    window.WebSocket.CLOSED = 3;
  }

  function applySettings(settings) {
    window.__OM_SETTINGS__ = settings || {};
    window.dispatchEvent(new CustomEvent('om:settings', { detail: window.__OM_SETTINGS__ }));
    if (typeof window.onOmSettings === 'function') {
      try { window.onOmSettings(window.__OM_SETTINGS__); } catch (e) {}
    }
  }

  // Receive frame pushes & settings updates from parent compositor or console preview
  window.addEventListener('message', (ev) => {
    const msg = ev.data;
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'om:settings') {
      applySettings(msg.settings);
    } else if (msg.type === 'om:frame') {
      if (msg.settings) applySettings(msg.settings);
      window.__OM_LAST_BUNDLE__ = msg.bundle;
      window.__OM_LAST_V2__ = msg.bundle && msg.bundle.v2;
      for (const ws of sockets) ws._deliver(msg.bundle);
      window.dispatchEvent(new CustomEvent('om:frame', { detail: msg.bundle }));
    }
  });

  // Fetch initial plugin settings via tosu-compatible settings API
  if (pluginId) {
    fetch(`/api/settings/${encodeURIComponent(pluginId)}`)
      .then(r => r.ok ? r.json() : {})
      .then(s => applySettings(s))
      .catch(() => {});
  }
})();
</script>
"""


class AppState:
    """Holds loaded beatmap, replay, simulation, difficulty analysis, skin, and cached preview renderer."""

    def __init__(self, cfg: ConfigManager, osu_index: OsuDirectoryIndex, plugin_manager: PluginManager):
        self.cfg = cfg
        self.osu_index = osu_index
        self.plugin_manager = plugin_manager
        self.lock = threading.RLock()

        self.beatmap: Optional[Beatmap] = None
        self.replay: Optional[ReplayData] = None
        self.sim: Optional[SimulationResult] = None
        self.raw_sim: Optional[SimulationResult] = None
        self.stall_report = None
        self.tap_index = None
        self.session_id = 0
        self.analysis: Optional[Dict[str, Any]] = None
        self.skin: Optional[Skin] = None
        self.skin_id: str = "__default__"

        # Cached preview renderer (invalidated when visual settings or session change)
        self._preview_renderer: Optional[NativeManiaRenderer] = None
        self._preview_sig: Optional[tuple] = None

    def load_session(self, replay_path: str, beatmap_path: str, skin_id: Optional[str] = None) -> Dict[str, Any]:
        with self.lock:
            rep = parse_replay(replay_path, parse_frames=True)
            bm = parse_beatmap(beatmap_path)
            sim, raw, recovery = simulate_with_recovery(bm, rep)
            bm = sim.beatmap
            analysis = analyse_beatmap(bm, mods=rep.mods)

            sid = skin_id if skin_id is not None else self.cfg.get("selected_skin", "__default__")
            skin_dir = self.osu_index.resolve_skin_path(sid)
            skin = Skin(skin_dir=skin_dir, keys=bm.key_count)

            self.replay = sim.replay
            self.beatmap = bm
            self.sim = sim
            self.raw_sim = raw
            self.session_id += 1
            self.stall_report = recovery
            self.tap_index = 0 if recovery else None
            self.analysis = analysis
            self.skin = skin
            self.skin_id = sid
            self._preview_renderer = None
            self._preview_sig = None

            self.cfg.update({
                "selected_replay": str(replay_path),
                "selected_beatmap": str(beatmap_path),
                "selected_skin": sid,
            })

            return self.session_info()

    def review_input(self, session_id, choice):
        with self.lock:
            raw = self.raw_sim
            if raw is None or self.session_id != session_id:
                raise ValueError("当前回放已切换。")
            replay = raw.replay
            if (not replay.mods & (1 << 29) or raw.beatmap.md5 != replay.beatmap_hash
                    or (not self.stall_report and raw.final_counts == replay.to_summary()["hits"])):
                raise ValueError("仅支持谱面匹配且判定有差异的 ScoreV2 回放。")
            if choice == "probe":
                if self.stall_report is None:
                    report = probe_stalls(raw, max_attempts=64)
                    report["hypotheses"] = [h for h in report["hypotheses"]
                                            if not h["score_delta"] and not h["combo_delta"]]
                    self.stall_report = report
                return self.session_info()
            if choice is None:
                sim = raw
            else:
                options = (self.stall_report or {}).get("hypotheses", [])
                if type(choice) is not int or not 0 <= choice < len(options):
                    raise ValueError("无效的补按候选。")
                h = options[choice]
                trial = with_tap(replay, h["frame_index"], h["column"])
                sim = simulate_replay(raw.beatmap, trial)
            self.sim, self.replay, self.tap_index = sim, sim.replay, choice
            self._preview_renderer = self._preview_sig = None
            return self.session_info()

    def reload_skin(self, skin_id: str) -> None:
        with self.lock:
            self.skin_id = skin_id
            if self.beatmap is not None:
                skin_dir = self.osu_index.resolve_skin_path(skin_id)
                self.skin = Skin(skin_dir=skin_dir, keys=self.beatmap.key_count)
                self._preview_renderer = None
                self._preview_sig = None

    def get_preview_renderer(self, preview_w: int = 960, preview_h: int = 540) -> Optional[NativeManiaRenderer]:
        with self.lock:
            if not (self.beatmap and self.replay and self.sim and self.skin):
                return None
            ncfg = self.cfg.get("native", {})
            on_lane = self.plugin_manager.get_on_lane_key_config()
            sig = (
                self.beatmap.md5,
                self.replay.replay_hash,
                self.skin_id,
                preview_w,
                preview_h,
                float(self.cfg.get("scroll_speed", 26)),
                bool(self.cfg.get("scale_scroll_with_bpm", False)),
                float(self.cfg.get("bg_dim", 70)),
                float(self.cfg.get("bg_blur", 0)),
                bool(ncfg.get("show_hp_bar", True)),
                bool(ncfg.get("show_hit_error_bar", True)),
                ncfg.get("upside_down_override"),
                on_lane,
            )
            if self._preview_renderer is None or self._preview_sig != sig:
                self._preview_renderer = NativeManiaRenderer(
                    beatmap=self.beatmap,
                    replay=self.replay,
                    sim=self.sim,
                    skin=self.skin,
                    width=preview_w,
                    height=preview_h,
                    scroll_speed=float(self.cfg.get("scroll_speed", 26)),
                    scale_scroll_with_bpm=bool(self.cfg.get("scale_scroll_with_bpm", False)),
                    bg_dim=float(self.cfg.get("bg_dim", 70)),
                    bg_blur=float(self.cfg.get("bg_blur", 0)),
                    native_opts=ncfg,
                    on_lane_key_cfg=on_lane,
                )
                self._preview_sig = sig
            return self._preview_renderer

    def timeline_bounds(self) -> Dict[str, float]:
        if not (self.beatmap and self.sim):
            return {"start_ms": 0.0, "gameplay_end_ms": 10000.0, "total_end_ms": 15000.0, "clock_rate": 1.0}
        ncfg = self.cfg.get("native", {})
        cr = self.sim.clock_rate
        start_ms = max(-2000.0, self.beatmap.first_object_time - float(ncfg.get("intro_lead_sec", 1.2)) * 1000.0 * cr)
        gp_end = self.beatmap.last_object_time + 1500.0 * cr
        res_dur = float(ncfg.get("result_duration_sec", 5.0)) * 1000.0 * cr if ncfg.get("show_result_screen", True) else 0.0
        return {
            "start_ms": round(start_ms, 1),
            "gameplay_end_ms": round(gp_end, 1),
            "total_end_ms": round(gp_end + res_dur, 1),
            "clock_rate": cr,
        }

    def session_info(self) -> Dict[str, Any]:
        if not (self.beatmap and self.replay and self.sim):
            return {"loaded": False}
        return {
            "loaded": True,
            "session_id": self.session_id,
            "input_review": {
                "available": bool(self.raw_sim and self.replay.mods & (1 << 29)
                                  and self.beatmap.md5 == self.replay.beatmap_hash
                                  and (self.stall_report or self.raw_sim.final_counts != self.replay.to_summary()["hits"])),
                "report": self.stall_report,
                "choice": self.tap_index,
                "raw_score": self.raw_sim.final_score if self.raw_sim else None,
            },
            "beatmap": self.beatmap.to_summary(),
            "replay": {
                **self.replay.to_summary(),
                "simulated_score": self.sim.final_score,
                "combo_segments": self.sim.combo_segments,
                "combo_score": self.sim.combo_score,
                "recorded_combo_score": recorded_combo_score(self.sim),
                "combo_score_max": self.sim.combo_score_max,
                "counts_match": self.sim.final_counts == self.replay.to_summary()["hits"],
                "combo_match": self.sim.final_max_combo == self.replay.max_combo,
                "simulated_accuracy": round(self.sim.final_accuracy, 2),
                "simulated_ur": round(self.sim.final_ur, 2),
                "simulated_pp": round(self.sim.final_pp, 1),
                "ss_pp": round(self.sim.ss_pp, 1),
                "star_rating": round(self.sim.star_rating, 2),
            },
            "analysis": self.analysis,
            "skin": {
                "id": self.skin_id,
                "name": self.skin.name if self.skin else "osu!stable Default",
            },
            "timeline": self.timeline_bounds(),
            "markers": sorted(
                [[round(ev.time), ev.judgement, ev.combo_break, ev.column + 1]
                 for ev in self.sim.hit_events]
                + [[round(t), "break", True, col + 1] for t, col in self.sim.hold_drops],
                key=lambda row: row[0],
            ),
        }

    def build_frame_bundle(self, time_ms: float, include_analysis: bool = True) -> Optional[Dict[str, Any]]:
        with self.lock:
            if not (self.beatmap and self.replay and self.sim and self.analysis is not None):
                return None
            bounds = self.timeline_bounds()
            ncfg = self.cfg.get("native", {})
            is_results = bool(ncfg.get("show_result_screen", True)) and time_ms >= bounds["gameplay_end_ms"]
            v2 = build_tosu_v2_payload(
                self.beatmap,
                self.replay,
                self.sim,
                self.analysis,
                time_ms,
                is_results=is_results,
                include_static_analysis=include_analysis,
                skin_name=self.skin.name if self.skin else "osu!stable Default",
                skin_id=self.skin_id,
                theme=self.cfg.get("theme", {}),
                scroll_speed=float(self.cfg.get("scroll_speed", 26)),
            )
            precise = build_tosu_precise_payload(self.beatmap, self.sim, time_ms)
            gosu = build_gosumemory_payload(v2)
            return {"v2": v2, "precise": precise, "gosu": gosu, "is_results": is_results}


class ScanManager:
    """Background osu! directory scan runner with real-time progress telemetry."""

    def __init__(self, osu_index: OsuDirectoryIndex) -> None:
        self.osu_index = osu_index
        self._lock = threading.Lock()
        self._gen = 0
        self.status: Dict[str, Any] = {
            "scanning": False,
            "phase": "idle",
            "progress": 0.0,
            "current": 0,
            "total": 0,
            "error": "",
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.status)

    def bump_generation(self, mark_idle: bool = False) -> int:
        with self._lock:
            self._gen += 1
            if mark_idle:
                self.status["scanning"] = False
                self.status["phase"] = "done"
                self.status["progress"] = 100.0
            return self._gen

    def _update(self, gen: Optional[int] = None, **kwargs: Any) -> bool:
        with self._lock:
            if gen is not None and gen != self._gen:
                return False
            self.status.update(kwargs)
            return True

    def start(
        self,
        osu_dir: str,
        force_songs_scan: bool = False,
        on_complete: Optional[Any] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self.status["scanning"]:
                return dict(self.status)
            self._gen += 1
            gen = self._gen
            self.status.update({
                "scanning": True,
                "phase": "beatmaps",
                "progress": 1.0,
                "current": 0,
                "total": 0,
                "error": "",
            })

        def _worker() -> None:
            try:
                def _cb(phase: str, pct: float, cur: int, tot: int) -> None:
                    self._update(gen=gen, phase=phase, progress=pct, current=cur, total=tot)

                self.osu_index.scan(osu_dir, force_songs_scan=force_songs_scan, progress_cb=_cb)
                with self._lock:
                    is_current = (gen == self._gen)
                if is_current and on_complete:
                    try:
                        on_complete(lambda: self._gen == gen)
                    except TypeError:
                        on_complete()
                    except Exception:
                        pass
                self._update(gen=gen, scanning=False, phase="done", progress=100.0)
            except Exception as e:
                self._update(gen=gen, scanning=False, phase="error", error=str(e))

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_status()


def create_app(port: int = 24050, config: Optional[ConfigManager] = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    sock = Sock(app)

    cfg = config or ConfigManager()
    osu_index = OsuDirectoryIndex()
    scan_manager = ScanManager(osu_index)
    plugin_manager = PluginManager(cfg)
    state = AppState(cfg, osu_index, plugin_manager)
    exporter = VideoExporter(cfg, plugin_manager)

    # Pre-warm GPU hardware encoder probe in background
    threading.Thread(
        target=lambda: detect_render_devices(find_ffmpeg(cfg.get("ffmpeg_path", ""))),
        daemon=True,
    ).start()

    # Auto-restore last osu! directory & session asynchronously so startup is instant
    last_osu = cfg.get("osu_dir", "")
    if last_osu and Path(last_osu).is_dir():
        def _restore_session(is_current=lambda: True) -> None:
            if not is_current() or state.replay is not None:
                return
            last_rep = cfg.get("selected_replay", "")
            last_bm = cfg.get("selected_beatmap", "")
            if last_rep and last_bm and Path(last_rep).is_file() and Path(last_bm).is_file():
                if is_current() and state.replay is None:
                    state.load_session(last_rep, last_bm, cfg.get("selected_skin", "__default__"))

        scan_manager.start(last_osu, force_songs_scan=False, on_complete=_restore_session)

    def _reject_if_rendering():
        if exporter.is_rendering:
            return jsonify({"error": "渲染中，配置已锁定"}), 423
        return None

    # ------------------------------------------------------------------
    # Console Web UI Static Serving
    # ------------------------------------------------------------------

    @app.route("/")
    def index():
        return send_from_directory(WEB_DIR, "index.html")

    @app.route("/web/<path:filename>")
    def serve_web(filename: str):
        return send_from_directory(WEB_DIR, filename)

    @app.route("/fonts/<kind>")
    def serve_font(kind: str):
        fonts = find_fonts()
        fp = fonts.get(kind) or fonts.get("sans")
        if fp and Path(fp).is_file():
            return send_file(fp)
        return ("Font not found", 404)

    # ------------------------------------------------------------------
    # Console REST API
    # ------------------------------------------------------------------

    @app.route("/api/config", methods=["GET"])
    def api_get_config():
        return jsonify({
            "config": cfg.data,
            "osu_summary": osu_index.summary(),
            "scan_status": scan_manager.get_status(),
            "session": state.session_info(),
            "render_status": exporter.get_status(),
            "render_devices": detect_render_devices(find_ffmpeg(cfg.get("ffmpeg_path", ""))),
            "plugins": plugin_manager.list_plugins(),
        })

    @app.route("/api/osu/scroll")
    def api_stable_scroll():
        settings = stable_scroll_settings(cfg.get("osu_dir", ""))
        if settings is None:
            return jsonify({"error": "在当前 osu! 目录中未找到本机用户的有效流速设置。"}), 404
        return jsonify(settings)

    @app.route("/api/system/devices", methods=["GET"])
    def api_system_devices():
        force = request.args.get("refresh") == "1"
        return jsonify(detect_render_devices(find_ffmpeg(cfg.get("ffmpeg_path", "")), force=force))

    @app.route("/api/config", methods=["POST"])
    def api_update_config():
        locked = _reject_if_rendering()
        if locked:
            return locked
        patch = request.get_json(force=True, silent=True) or {}
        old_skin = cfg.get("selected_skin")
        cfg.update(patch)
        if "selected_skin" in patch and patch["selected_skin"] != old_skin:
            state.reload_skin(patch["selected_skin"])
        return jsonify({"ok": True, "config": cfg.data, "session": state.session_info()})

    @app.route("/api/osu/scan", methods=["POST"])
    def api_scan_osu():
        locked = _reject_if_rendering()
        if locked:
            return locked
        body = request.get_json(force=True, silent=True) or {}
        osu_dir = str(body.get("osu_dir") or cfg.get("osu_dir") or "").strip()
        force_songs = bool(body.get("force_songs_scan", False))
        sync_mode = bool(body.get("sync", False))
        cfg.update({"osu_dir": osu_dir})
        if sync_mode:
            scan_manager.bump_generation(mark_idle=True)
            summary = osu_index.scan(osu_dir, force_songs_scan=force_songs)
            return jsonify({"ok": True, "summary": summary, "replays": osu_index.replays[:200]})
        status = scan_manager.start(osu_dir, force_songs_scan=force_songs)
        return jsonify({"ok": True, "scan_status": status})

    @app.route("/api/osu/scan/status", methods=["GET"])
    def api_scan_status():
        st = scan_manager.get_status()
        resp: Dict[str, Any] = {"scan_status": st}
        if not st["scanning"]:
            resp["summary"] = osu_index.summary()
            resp["replays"] = osu_index.replays[:200]
            resp["session"] = state.session_info()
        return jsonify(resp)

    @app.route("/api/osu/create-demo", methods=["POST"])
    def api_create_demo():
        locked = _reject_if_rendering()
        if locked:
            return locked
        scan_manager.bump_generation(mark_idle=True)
        demo_dir = DATA_DIR / "demo_osu"
        info = create_demo_workspace(demo_dir)
        cfg.update({"osu_dir": info["osu_dir"], "selected_skin": info["skin_id"]})
        summary = osu_index.scan(info["osu_dir"])
        session = state.load_session(info["replay_path"], info["beatmap_path"], info["skin_id"])
        return jsonify({"ok": True, "summary": summary, "session": session, "replays": osu_index.replays})

    @app.route("/api/replays", methods=["GET"])
    def api_search_replays():
        q = request.args.get("q", "")
        res = osu_index.search_replays(q)
        return jsonify({"replays": res[:300], "total": len(res)})

    @app.route("/api/beatmaps", methods=["GET"])
    def api_search_beatmaps():
        q = request.args.get("q", "")
        mania_only = request.args.get("mania_only", "1") != "0"
        res = osu_index.search_beatmaps(q, mania_only=mania_only, limit=150)
        return jsonify({"beatmaps": res})

    @app.route("/api/session/load", methods=["POST"])
    def api_load_session():
        locked = _reject_if_rendering()
        if locked:
            return locked
        body = request.get_json(force=True, silent=True) or {}
        replay_path = body.get("replay_path") or cfg.get("selected_replay")
        beatmap_path = body.get("beatmap_path") or cfg.get("selected_beatmap")
        skin_id = body.get("skin_id", cfg.get("selected_skin", "__default__"))

        if not replay_path or not Path(replay_path).is_file():
            return jsonify({"error": "所选回放文件不存在。"}), 400
        if not beatmap_path or not Path(beatmap_path).is_file():
            return jsonify({"error": "未找到对应的谱面文件，请手动指定 .osu 谱面文件。"}), 400
        try:
            session = state.load_session(replay_path, beatmap_path, skin_id)
            return jsonify({"ok": True, "session": session})
        except Exception as e:
            return jsonify({"error": f"加载回放/谱面失败: {e}"}), 500

    @app.route("/api/session/input-review", methods=["POST"])
    def api_review_input():
        locked = _reject_if_rendering()
        if locked:
            return locked
        body = request.get_json(silent=True) or {}
        try:
            session = state.review_input(body.get("session_id"), body.get("choice", "probe"))
            return jsonify({"session": session})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/beatmap/background")
    def api_beatmap_bg():
        if state.beatmap and state.beatmap.background_path and state.beatmap.background_path.is_file():
            return send_file(state.beatmap.background_path)
        return ("No background", 404)

    @app.route("/api/beatmap/patterns/<digest>")
    def pattern_source(digest):
        bm = state.beatmap
        if not bm or bm.md5 != digest or Path(bm.path).suffix.lower() != ".osu":
            return "", 404
        return send_file(Path(bm.path).resolve(), mimetype="text/plain", max_age=0)

    @app.route("/api/preview/music")
    def preview_music():
        bm = state.beatmap
        path = bm.audio_path if bm else None
        if (not path or not path.resolve().is_relative_to(bm.folder.resolve())
                or path.suffix.lower() not in {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".aac"}):
            return "", 404
        return send_file(path, conditional=True, max_age=0)

    @app.route("/api/preview/frame")
    def api_preview_frame():
        time_ms = float(request.args.get("time_ms", cfg.get("preview_time_ms", 5000)))
        pw = max(320, min(1920, int(request.args.get("w", 960))))
        ph = max(180, min(1080, int(request.args.get("h", 540))))
        renderer = state.get_preview_renderer(pw, ph)
        if renderer is None:
            return jsonify({"error": "尚未加载回放和谱面"}), 404
        bounds = state.timeline_bounds()
        ncfg = cfg.get("native", {})
        frame, is_results = renderer.render_frame_at(
            timeline_ms=time_ms,
            gameplay_end_ms=bounds["gameplay_end_ms"],
            fade_in_ms=0.0,
            fade_out_ms=0.0,
            total_video_ms=bounds["total_end_ms"],
            show_result_screen=bool(ncfg.get("show_result_screen", True)),
        )
        ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok:
            return jsonify({"error": "Frame encode failed"}), 500
        return Response(enc.tobytes(), mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.route("/api/preview/state")
    def api_preview_state():
        time_ms = float(request.args.get("time_ms", cfg.get("preview_time_ms", 5000)))
        bundle = state.build_frame_bundle(time_ms, request.args.get("compact") != "1")
        if not bundle:
            return jsonify({"loaded": False}), 404
        # Normalized edges of the console's 960 x 540 preview, after skin fitting.
        renderer = state.get_preview_renderer()
        if renderer:
            bundle["lane_bounds"] = [renderer.stage_left_x / renderer.W, renderer.stage_right_x / renderer.W]
        return jsonify(bundle)

    @app.route("/api/mods/icon/<short_code>")
    def api_mod_icon(short_code: str):
        """Serve mod icon PNG: mode=skin uses current skin with automatic fallback to osu!stable default."""
        mode = request.args.get("mode", "skin")
        icon_name = request.args.get("icon", f"selection-mod-{short_code.lower()}")
        skin = state.skin if state.skin is not None else Skin(None, 4)
        bgra, _ = skin.get_mod_icon(icon_name, short_code.upper(), use_skin=(mode == "skin"))
        ok, enc = cv2.imencode(".png", bgra)
        if not ok:
            return ("Encode failed", 500)
        return Response(enc.tobytes(), mimetype="image/png", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------
    # Plugin Management API
    # ------------------------------------------------------------------

    @app.route("/api/plugins", methods=["GET"])
    def api_list_plugins():
        return jsonify({"plugins": plugin_manager.list_plugins()})

    @app.route("/api/plugins/<pid>", methods=["POST"])
    def api_update_plugin(pid: str):
        locked = _reject_if_rendering()
        if locked:
            return locked
        patch = request.get_json(force=True, silent=True) or {}
        updated = plugin_manager.update_plugin(pid, patch)
        if not updated:
            return jsonify({"error": "插件不存在"}), 404
        return jsonify({"ok": True, "plugin": updated})

    @app.route("/api/plugins/import", methods=["POST"])
    def api_import_plugin():
        locked = _reject_if_rendering()
        if locked:
            return locked
        try:
            if "file" in request.files:
                f = request.files["file"]
                with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
                    f.save(tmp.name)
                    tmp_path = Path(tmp.name)
                try:
                    imported = plugin_manager.import_from_zip(tmp_path)
                finally:
                    tmp_path.unlink(missing_ok=True)
                return jsonify({"ok": True, "plugin": imported, "plugins": plugin_manager.list_plugins()})
            body = request.get_json(force=True, silent=True) or {}
            folder = body.get("folder_path", "").strip()
            if not folder:
                return jsonify({"error": "请上传插件 ZIP 包或提供插件本地目录路径。"}), 400
            p = Path(folder)
            if p.is_file() and p.suffix.lower() == ".zip":
                imported = plugin_manager.import_from_zip(p)
            elif p.is_dir():
                imported = plugin_manager.import_from_folder(p)
            else:
                return jsonify({"error": "指定路径不存在或格式不支持。"}), 400
            return jsonify({"ok": True, "plugin": imported, "plugins": plugin_manager.list_plugins()})
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/plugins/<pid>", methods=["DELETE"])
    def api_delete_plugin(pid: str):
        locked = _reject_if_rendering()
        if locked:
            return locked
        ok = plugin_manager.delete_plugin(pid)
        if not ok:
            return jsonify({"error": "无法删除内置插件或插件不存在。"}), 400
        return jsonify({"ok": True, "plugins": plugin_manager.list_plugins()})

    @app.route("/api/settings/<pid>", methods=["GET"])
    def api_plugin_settings(pid: str):
        """Tosu Settings API compatible endpoint returning active setting values for a plugin."""
        return jsonify(plugin_manager.get_plugin_settings_values(pid))

    # ------------------------------------------------------------------
    # Render Control API
    # ------------------------------------------------------------------

    @app.route("/api/render/start", methods=["POST"])
    def api_render_start():
        if not (state.beatmap and state.replay and state.sim and state.analysis is not None and state.skin):
            return jsonify({"error": "请先选择回放和对应的谱面文件。"}), 400
        body = request.get_json(force=True, silent=True) or {}
        out_name = body.get("output_filename")
        base_url = f"http://127.0.0.1:{port}"
        try:
            clip = body.get("clip")
            if clip is not None:
                bounds = state.timeline_bounds()
                if (not isinstance(clip, list) or len(clip) != 2
                        or not all(type(t) is int for t in clip)
                        or not round(bounds["start_ms"]) <= clip[0] < clip[1] <= round(bounds["total_end_ms"])):
                    raise ValueError("切片时间无效，请在当前时间轴范围内选择起止点。")
            st = exporter.start(
                clip=tuple(clip) if clip else None,
                beatmap=state.beatmap,
                replay=state.replay,
                sim=state.sim,
                analysis=state.analysis,
                skin=state.skin,
                skin_id=state.skin_id,
                server_base_url=base_url,
                output_filename=out_name,
            )
            return jsonify({"ok": True, "status": st})
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/render/status", methods=["GET"])
    def api_render_status():
        return jsonify(exporter.get_status())

    @app.route("/api/render/cancel", methods=["POST"])
    def api_render_cancel():
        exporter.cancel()
        return jsonify({"ok": True, "status": exporter.get_status()})

    # ------------------------------------------------------------------
    # Native Windows Folder / File Picker helper (tkinter)
    # ------------------------------------------------------------------

    @app.route("/api/system/pick-path", methods=["POST"])
    def api_pick_path():
        locked = _reject_if_rendering()
        if locked:
            return locked
        body = request.get_json(force=True, silent=True) or {}
        mode = body.get("mode", "folder")  # folder | osu | osr | zip
        initial = body.get("initial_dir") or ""
        # Localize the native picker per request, without persisting a UI preference.
        picker = {
            "zh": ("选择目录", "选择 .osu 谱面文件", "选择 .osr 回放文件", "选择插件压缩包 (.zip)",
                   "osu! 谱面", "osu! 回放", "插件压缩包", "所有文件"),
            "en": ("Choose folder", "Choose .osu beatmap", "Choose .osr replay", "Choose plugin ZIP",
                   "osu! Beatmap", "osu! Replay", "Plugin Archive", "All Files"),
            "ja": ("フォルダーを選択", ".osu 譜面を選択", ".osr リプレイを選択", "プラグイン ZIP を選択",
                   "osu! 譜面", "osu! リプレイ", "プラグイン ZIP", "すべてのファイル"),
            "ko": ("폴더 선택", ".osu 비트맵 선택", ".osr 리플레이 선택", "플러그인 ZIP 선택",
                   "osu! 비트맵", "osu! 리플레이", "플러그인 ZIP", "모든 파일"),
        }
        folder, beatmap, replay, archive, osu, osr, zip_label, all_files = picker.get(
            str(body.get("language")), picker["zh"]
        )
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            if mode == "folder":
                selected = filedialog.askdirectory(initialdir=initial or None, title=folder)
            elif mode == "osu":
                selected = filedialog.askopenfilename(
                    initialdir=initial or None,
                    title=beatmap,
                    filetypes=[(osu, "*.osu"), (all_files, "*.*")],
                )
            elif mode == "osr":
                selected = filedialog.askopenfilename(
                    initialdir=initial or None,
                    title=replay,
                    filetypes=[(osr, "*.osr"), (all_files, "*.*")],
                )
            else:
                selected = filedialog.askopenfilename(
                    initialdir=initial or None,
                    title=archive,
                    filetypes=[(zip_label, "*.zip"), (all_files, "*.*")],
                )
            root.destroy()
            return jsonify({"path": selected or ""})
        except Exception as e:
            return jsonify({"path": "", "error": str(e)})

    # ------------------------------------------------------------------
    # Plugin Static Serving (with tosu shim auto-injection) & Compositor Page
    # ------------------------------------------------------------------

    @app.route("/plugins/<pid>/<path:subpath>")
    def serve_plugin_file(pid: str, subpath: str):
        pdir = PLUGINS_DIR / pid
        target = (pdir / subpath).resolve()
        if not str(target).startswith(str(pdir.resolve())) or not target.is_file():
            return ("Not found", 404)
        if target.name.lower() == "index.html":
            html = target.read_text(encoding="utf-8-sig", errors="replace")
            if "</head>" in html:
                html = html.replace("</head>", TOSU_SHIM_SCRIPT + "\n</head>", 1)
            elif "<body" in html:
                html = TOSU_SHIM_SCRIPT + "\n" + html
            else:
                html = TOSU_SHIM_SCRIPT + "\n" + html
            return Response(html, mimetype="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})
        mime, _ = mimetypes.guess_type(str(target))
        return send_file(target, mimetype=mime or "application/octet-stream")

    @app.route("/compositor")
    def compositor_page():
        """Transparent full-canvas page hosting active window plugins for offline CDP capture."""
        w = int(request.args.get("w", 1920))
        h = int(request.args.get("h", 1080))
        only_external = request.args.get("only_external") == "1"
        all_plugins = [
            p for p in plugin_manager.list_plugins()
            if p["config"]["enabled"]
            and not (p["supports_on_lane"] and p["config"].get("settings", {}).get("renderMode") == "on_lane")
            and (not only_external or not p.get("builtin", False))
        ]
        plugins_json = json.dumps(all_plugins, ensure_ascii=False)
        html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  html, body {{
    margin: 0; padding: 0; width: {w}px; height: {h}px;
    overflow: hidden; background: transparent !important;
  }}
  .plugin-slot {{
    position: absolute;
    overflow: hidden;
    background: transparent;
    border: none;
  }}
  .plugin-slot iframe {{
    width: 100%; height: 100%; border: 0; background: transparent;
    display: block;
  }}
</style>
</head>
<body>
<div id="stage"></div>
<script>
  const PLUGINS = {plugins_json};
  const stage = document.getElementById('stage');
  const slots = [];
  let loadedCount = 0;

  if (PLUGINS.length === 0) {{
    window.__OM_COMPOSITOR_READY__ = true;
  }}

  for (const p of PLUGINS) {{
    const cfg = p.config;
    // Scale coordinates from 1920x1080 virtual layout space to actual target W x H
    const sx = {w} / 1920.0;
    const sy = {h} / 1080.0;
    const wrap = document.createElement('div');
    wrap.className = 'plugin-slot';
    wrap.style.left = Math.round(cfg.x * sx) + 'px';
    wrap.style.top = Math.round(cfg.y * sy) + 'px';
    wrap.style.width = Math.round(cfg.width * sx) + 'px';
    wrap.style.height = Math.round(cfg.height * sy) + 'px';
    wrap.style.opacity = String(cfg.opacity);

    const ifr = document.createElement('iframe');
    ifr.allowTransparency = 'true';
    ifr.style.width = cfg.width + 'px';
    ifr.style.height = cfg.height + 'px';
    ifr.style.transformOrigin = '0 0';
    ifr.style.transform = `scale(${{sx}}, ${{sy}})`;
    ifr.src = `/plugins/${{encodeURIComponent(p.id)}}/index.html?om_managed=1&om_plugin_id=${{encodeURIComponent(p.id)}}`;
    ifr.onload = () => {{
      loadedCount++;
      try {{
        ifr.contentWindow.postMessage({{ type: 'om:settings', settings: cfg.settings || {{}} }}, '*');
      }} catch (e) {{}}
      if (loadedCount >= PLUGINS.length) {{
        window.__OM_COMPOSITOR_READY__ = true;
      }}
    }};
    wrap.appendChild(ifr);
    stage.appendChild(wrap);
    slots.push({{ plugin: p, wrap, ifr }});
  }}

  window.__OM_PUSH_FRAME__ = function(bundle) {{
    const isRes = Boolean(bundle && bundle.v2 && bundle.v2.om && bundle.v2.om.isResultsScreen);
    for (const s of slots) {{
      const show = !isRes || Boolean(s.plugin.config.show_on_results);
      s.wrap.style.display = show ? 'block' : 'none';
      if (show && s.ifr.contentWindow) {{
        s.ifr.contentWindow.postMessage({{
          type: 'om:frame',
          bundle: bundle,
          settings: s.plugin.config.settings || {{}},
        }}, '*');
      }}
    }}
    return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }};
</script>
</body>
</html>"""
        return Response(html, mimetype="text/html; charset=utf-8")

    # ------------------------------------------------------------------
    # Tosu-compatible HTTP & WebSocket Endpoints
    # ------------------------------------------------------------------

    @app.route("/json/v2")
    def tosu_json_v2():
        t = float(request.args.get("time_ms", cfg.get("preview_time_ms", 5000)))
        b = state.build_frame_bundle(t)
        return jsonify(b["v2"] if b else {})

    @app.route("/json/v2/precise")
    def tosu_json_precise():
        t = float(request.args.get("time_ms", cfg.get("preview_time_ms", 5000)))
        b = state.build_frame_bundle(t)
        return jsonify(b["precise"] if b else {})

    @app.route("/json")
    def tosu_json_gosu():
        t = float(request.args.get("time_ms", cfg.get("preview_time_ms", 5000)))
        b = state.build_frame_bundle(t)
        return jsonify(b["gosu"] if b else {})

    @app.route("/api/calculate/pp")
    def tosu_calc_pp():
        if not (state.beatmap and state.sim):
            return jsonify({"pp": 0.0, "stars": 0.0})
        return jsonify({
            "stars": round(state.sim.star_rating, 2),
            "pp": round(state.sim.final_pp, 2),
            "ss_pp": round(state.sim.ss_pp, 2),
        })

    @sock.route("/websocket/v2")
    def ws_v2(ws):
        t = float(cfg.get("preview_time_ms", 5000))
        b = state.build_frame_bundle(t)
        if b:
            ws.send(json.dumps(b["v2"]))
        while True:
            msg = ws.receive(timeout=5.0)
            if msg is None:
                continue

    @sock.route("/websocket/v2/precise")
    def ws_v2_precise(ws):
        t = float(cfg.get("preview_time_ms", 5000))
        b = state.build_frame_bundle(t)
        if b:
            ws.send(json.dumps(b["precise"]))
        while True:
            msg = ws.receive(timeout=5.0)
            if msg is None:
                continue

    @sock.route("/ws")
    def ws_gosu(ws):
        t = float(cfg.get("preview_time_ms", 5000))
        b = state.build_frame_bundle(t)
        if b:
            ws.send(json.dumps(b["gosu"]))
        while True:
            msg = ws.receive(timeout=5.0)
            if msg is None:
                continue

    return app
