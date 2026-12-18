"""Persistent application configuration, FFmpeg discovery, and open-source font resolution."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
# A single-file build unpacks resources into a different temporary path each run.
FROZEN = getattr(sys, "frozen", False)
DATA_DIR = (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "OMReplayRenderer"
            if FROZEN else BASE_DIR)
CONFIG_FILE = DATA_DIR / "config.json"
DEFAULT_OUTPUT_DIR = DATA_DIR / "outputs"
PLUGINS_DIR = DATA_DIR / "plugins"
CACHE_DIR = DATA_DIR / ".cache"

DEFAULT_CONFIG: Dict[str, Any] = {
    "osu_dir": "",
    "selected_replay": "",
    "selected_beatmap": "",
    "selected_skin": "__default__",
    "scroll_speed": 26,
    "scale_scroll_with_bpm": False,
    "bg_dim": 70,  # 0..100 (percent dimmed, 100 = pure black, 0 = full brightness; UI also shows brightness)
    "bg_blur": 0,  # 0..30 gaussian blur radius
    "video": {
        "render_device": "gpu", # gpu, cpu
        "width": 1920,
        "height": 1080,
        "fps": 60,
        "format": "mp4",        # mp4, mkv, webm, mov, avi
        "codec": "libx264",     # libx264, libx265, libvpx-vp9, mpeg4
        "quality_mode": "crf",  # crf, bitrate
        "crf": 18,              # 0..51 (lower = higher quality)
        "bitrate": "12M",
        "preset": "medium",     # ultrafast..veryslow
    },
    "audio": {
        "music_volume": 80,     # 0..100
        "sfx_volume": 75,       # 0..100
        "enable_hitsounds": True,
    },
    "native": {
        "show_hp_bar": True,
        "show_hit_error_bar": True,
        "show_replay_watermark": True,
        "show_result_screen": True,
        "result_duration_sec": 5.0,
        "fade_in_sec": 0.6,
        "fade_out_sec": 0.8,
        "intro_lead_sec": 1.2,
        "upside_down_override": None,  # None = follow skin.ini, True/False = override
    },
    "output_dir": str(DEFAULT_OUTPUT_DIR),
    "ffmpeg_path": "",
    "browser_path": "",
    "theme": {
        "seed_color": "#6750A4",
        "mode": "dark",
    },
    "preview_time_ms": 15000,
    "plugins": {},
}


def stable_scroll_settings(osu_dir: str) -> Optional[Dict[str, Any]]:
    """Read only the current Windows user's mania speed fields."""
    user = os.environ.get("USERNAME")
    if not osu_dir or not user or Path(user).name != user:
        return None
    try:
        path = Path(osu_dir) / f"osu!.{user}.cfg"
        fields = {}
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in {"ManiaSpeed", "ManiaSpeedBPMScale"}:
                fields[key.strip()] = int(value)
        speed = fields["ManiaSpeed"]
        scale = fields["ManiaSpeedBPMScale"]
    except (KeyError, ValueError, OSError):
        return None
    if 1 <= speed <= 40 and scale in (0, 1):
        return {"scroll_speed": speed, "scale_scroll_with_bpm": bool(scale)}
    return None


def find_ffmpeg(configured: str = "") -> Optional[str]:
    """Locate ffmpeg executable on Windows/Unix."""
    candidates: List[str] = []
    if configured:
        candidates.append(configured)
    if FROZEN:
        candidates.append(str(BASE_DIR / "ffmpeg.exe"))
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(which)
    candidates.extend([
        r"D:\ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe",
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        str(BASE_DIR / "ffmpeg.exe"),
    ])
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def find_ffprobe(ffmpeg_path: Optional[str]) -> Optional[str]:
    if ffmpeg_path:
        p = Path(ffmpeg_path)
        probe = p.with_name("ffprobe" + p.suffix)
        if probe.is_file():
            return str(probe)
    return shutil.which("ffprobe")


def find_browser(configured: str = "") -> Optional[str]:
    """Locate Chrome or Edge for headless tosu plugin compositing and app window launch."""
    candidates: List[str] = []
    if configured:
        candidates.append(configured)
    candidates.extend([
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ])
    for cmd in ("chrome", "google-chrome", "chromium", "msedge"):
        w = shutil.which(cmd)
        if w:
            candidates.append(w)
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def find_fonts() -> Dict[str, Optional[str]]:
    """Locate open-source multilingual fonts (explicitly avoiding Microsoft YaHei / SimSun)."""
    font_dirs = [
        BASE_DIR / "assets" / "fonts",
        Path(r"C:\Windows\Fonts"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
    ]
    sans_candidates = [
        "NotoSansCJKsc-VF.ttf",
        "NotoSansSC-VF.ttf",
        "NotoSansCJKjp-VF.ttf",
        "SourceHanSansSC-Regular.otf",
        "SarasaTermSCNerd-Regular.ttf",
        "Inter-Regular.ttf",
    ]
    sans_bold_candidates = [
        "SarasaTermSCNerd-Bold.ttf",
        "NotoSansCJKsc-VF.ttf",
        "NotoSansSC-VF.ttf",
        "SourceHanSansSC-Bold.otf",
    ]
    mono_candidates = [
        "SarasaTermSCNerd-Regular.ttf",
        "NotoSansMonoCJKsc-VF.ttf",
        "JetBrainsMono-Regular.ttf",
    ]

    def _find(names: List[str]) -> Optional[str]:
        for name in names:
            for d in font_dirs:
                p = d / name
                if p.is_file():
                    return str(p)
        return None

    return {
        "sans": _find(sans_candidates),
        "sans_bold": _find(sans_bold_candidates),
        "mono": _find(mono_candidates),
    }


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


class ConfigManager:
    """Thread-safe persistent JSON configuration manager."""

    def __init__(self, config_path: Path = CONFIG_FILE):
        self.path = config_path
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = _deep_merge(DEFAULT_CONFIG, raw)
            except Exception:
                self.data = copy.deepcopy(DEFAULT_CONFIG)
        if not FROZEN and not self.data.get("ffmpeg_path"):
            found = find_ffmpeg()
            if found:
                self.data["ffmpeg_path"] = found
        if not self.data.get("browser_path"):
            found_b = find_browser()
            if found_b:
                self.data["browser_path"] = found_b
        Path(self.data.get("output_dir") or DEFAULT_OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        return self.data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        self.data = _deep_merge(self.data, patch)
        self.save()
        return self.data

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)
