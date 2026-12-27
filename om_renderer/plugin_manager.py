"""Unified Plugin Manager compatible with tosu overlays (metadata.txt + settings.json + index.html)."""

from __future__ import annotations

import copy
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import ConfigManager, PLUGINS_DIR


def _parse_metadata_txt(path: Path) -> Dict[str, Any]:
    """Parse standard tosu `metadata.txt` key:value format."""
    meta: Dict[str, Any] = {}
    if not path.is_file():
        return meta
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip().lower()] = v.strip()
    # Parse Resolution like "500x200" or Width/Height
    res = meta.get("resolution", "")
    m = re.match(r"(\d+)\s*[xX×]\s*(\d+)", res)
    if m:
        meta["width"] = int(m.group(1))
        meta["height"] = int(m.group(2))
    else:
        if meta.get("width", "").isdigit():
            meta["width"] = int(meta["width"])
        if meta.get("height", "").isdigit():
            meta["height"] = int(meta["height"])
    return meta


def _parse_settings_json(path: Path) -> List[Dict[str, Any]]:
    """Parse tosu Settings API `settings.json` schema into normalized list of setting definitions."""
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    if isinstance(raw, dict):
        # Support dict-style fallback
        out = []
        for k, v in raw.items():
            out.append({
                "id": k,
                "title": k,
                "type": "checkbox" if isinstance(v, bool) else ("number" if isinstance(v, (int, float)) else "text"),
                "value": v,
                "description": "",
            })
        return out
    if not isinstance(raw, list):
        return []

    normalized: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        sid = item.get("uniqueID") or item.get("id") or item.get("key")
        if not sid:
            continue
        stype = str(item.get("type", "text")).lower()
        # Normalize tosu types: checkbox/boolean, options/select, color, number/range, text
        if stype in ("bool", "boolean"):
            stype = "checkbox"
        elif stype in ("dropdown", "select"):
            stype = "options"
        elif stype == "range":
            stype = "number"
        default_val = item.get("value") if "value" in item else item.get("default")
        normalized.append({
            "id": str(sid),
            "title": str(item.get("title") or item.get("label") or item.get("name") or sid),
            "type": stype,
            "value": default_val,
            "description": str(item.get("description") or ""),
            "labels": item.get("labels") or {},
            "descriptions": item.get("descriptions") or {},
            "options": item.get("options") or [],
            "min": item.get("min"),
            "max": item.get("max"),
            "step": item.get("step"),
        })
    return normalized


class PluginManager:
    """Discovers, configures, and imports tosu-compatible plugins."""

    def __init__(self, config_manager: ConfigManager, plugins_dir: Path = PLUGINS_DIR):
        self.cfg = config_manager
        self.plugins_dir = plugins_dir
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        self._catalog: Dict[str, Dict[str, Any]] = {}
        self.refresh()

    def refresh(self) -> List[Dict[str, Any]]:
        """Scan plugins directory and synchronize with persistent user config."""
        self._catalog = {}
        saved_plugins = self.cfg.data.setdefault("plugins", {})
        dirty = False

        for sub in sorted(self.plugins_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sub.is_dir():
                continue
            index_html = sub / "index.html"
            if not index_html.is_file():
                continue

            pid = sub.name
            meta_txt = _parse_metadata_txt(sub / "metadata.txt")
            manifest = {}
            manifest_path = sub / "manifest.json"
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                except Exception:
                    manifest = {}

            settings_schema = _parse_settings_json(sub / "settings.json")
            default_settings = {s["id"]: s["value"] for s in settings_schema}

            info = {
                "id": pid,
                "name": manifest.get("name") or meta_txt.get("name") or pid,
                "names": manifest.get("names") or {},
                "descriptions": manifest.get("descriptions") or {},
                "author": manifest.get("author") or meta_txt.get("author") or "Unknown",
                "description": manifest.get("description") or meta_txt.get("description") or "",
                "builtin": bool(manifest.get("builtin", False)),
                "supports_on_lane": bool(manifest.get("supports_on_lane", False)),
                "path": str(sub),
                "entry_url": f"/plugins/{pid}/index.html",
                "settings_schema": settings_schema,
                "default_width": int(manifest.get("default_width") or meta_txt.get("width") or 360),
                "default_height": int(manifest.get("default_height") or meta_txt.get("height") or 160),
                "default_x": int(manifest.get("default_x", 24)),
                "default_y": int(manifest.get("default_y", 24)),
                "default_opacity": float(manifest.get("default_opacity", 0.94)),
                "default_enabled": bool(manifest.get("default_enabled", False)),
                "default_show_on_results": bool(manifest.get("default_show_on_results", False)),
                "order": int(manifest.get("order", 100)),
            }
            self._catalog[pid] = info

            # Ensure config entry exists with all defaults
            if pid not in saved_plugins:
                saved_plugins[pid] = {
                    "enabled": info["default_enabled"],
                    "x": info["default_x"],
                    "y": info["default_y"],
                    "width": info["default_width"],
                    "height": info["default_height"],
                    "opacity": info["default_opacity"],
                    "show_on_results": info["default_show_on_results"],
                    "settings": copy.deepcopy(default_settings),
                }
                dirty = True
            else:
                cur_s = saved_plugins[pid].setdefault("settings", {})
                if pid == "key-visualizer" and cur_s.get("renderMode") == "on_lane":
                    # Seed only missing values with the old lane renderer's effective
                    # alpha and its 2 px at 480p, converted to the 1080p UI scale.
                    lane = max(0.05, min(1.0, float(cur_s.get("laneOpacity", 0.45))))
                    default_settings.update(pressOpacity=round(min(1, lane + 0.30), 2),
                                            releaseOpacity=round(min(1, lane + 0.30), 2),
                                            hitOpacity=round(min(1, lane + 0.40), 2),
                                            hitThickness=2 * 1080 / 480)
                for k, v in default_settings.items():
                    if k not in cur_s:
                        cur_s[k] = v
                        dirty = True

        if dirty:
            self.cfg.save()
        return self.list_plugins()

    def list_plugins(self) -> List[Dict[str, Any]]:
        saved_plugins = self.cfg.data.get("plugins", {})
        out = []
        for pid, info in self._catalog.items():
            conf = saved_plugins.get(pid, {})
            out.append({
                **info,
                "config": {
                    "enabled": bool(conf.get("enabled", info["default_enabled"])),
                    "x": int(conf.get("x", info["default_x"])),
                    "y": int(conf.get("y", info["default_y"])),
                    "width": int(conf.get("width", info["default_width"])),
                    "height": int(conf.get("height", info["default_height"])),
                    "opacity": float(conf.get("opacity", info["default_opacity"])),
                    "show_on_results": bool(conf.get("show_on_results", info["default_show_on_results"])),
                    "settings": conf.get("settings", {}),
                },
            })
        out.sort(key=lambda p: (0 if p["builtin"] else 1, p["order"], p["name"].lower()))
        return out

    def get_plugin(self, pid: str) -> Optional[Dict[str, Any]]:
        for p in self.list_plugins():
            if p["id"] == pid:
                return p
        return None

    def get_plugin_settings_values(self, pid: str) -> Dict[str, Any]:
        p = self.get_plugin(pid)
        if not p:
            return {}
        return p["config"].get("settings", {})

    def update_plugin(self, pid: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if pid not in self._catalog:
            return None
        saved = self.cfg.data.setdefault("plugins", {}).setdefault(pid, {})
        for field in ("enabled", "x", "y", "width", "height", "opacity", "show_on_results"):
            if field in patch:
                saved[field] = patch[field]
        if isinstance(patch.get("settings"), dict):
            saved.setdefault("settings", {}).update(patch["settings"])
        self.cfg.save()
        return self.get_plugin(pid)

    def get_active_window_plugins(self, is_results: bool = False) -> List[Dict[str, Any]]:
        """Return enabled plugins that should be rendered as floating windows on the current screen."""
        active = []
        for p in self.list_plugins():
            c = p["config"]
            if not c["enabled"]:
                continue
            if is_results and not c["show_on_results"]:
                continue
            # If key-visualizer is in 'on_lane' mode, it's drawn natively onto the lanes rather than as a window!
            if p["supports_on_lane"] and c.get("settings", {}).get("renderMode") == "on_lane":
                continue
            active.append(p)
        return active

    def get_on_lane_key_config(self) -> Dict[str, Any]:
        """Extract on-lane key visualizer settings if key-visualizer is enabled in on_lane mode."""
        p = self.get_plugin("key-visualizer")
        if not p or not p["config"]["enabled"]:
            return {"enabled": False}
        s = p["config"].get("settings", {})
        if s.get("renderMode") != "on_lane":
            return {"enabled": False}
        return {
            "enabled": True,
            "lane_color": s.get("laneColor", "#00E5FF"),
            "lane_opacity": float(s.get("laneOpacity", 0.45)),
            "below_notes": s.get("laneLayer") == "below",
            "bar_width": float(s.get("barWidth", 75)),
            "press_thickness": float(s.get("pressThickness", 2)),
            "press_opacity": float(s.get("pressOpacity", 1)),
            "release_thickness": float(s.get("releaseThickness", 2)),
            "release_opacity": float(s.get("releaseOpacity", 1)),
            "hit_thickness": float(s.get("hitThickness", 3)),
            "hit_opacity": float(s.get("hitOpacity", 1)),
            "show_hit_markers": bool(s.get("showHitMarkers", True)),
            "bar_style": str(s.get("barStyle", "filled")),
            "border_width": max(1, min(12, int(round(float(s.get("borderWidth", 2)))))),
        }

    def import_from_zip(self, zip_path: Path, custom_id: Optional[str] = None) -> Dict[str, Any]:
        """Import an external tosu plugin archive (.zip)."""
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            # Locate index.html root inside zip
            index_candidates = [n for n in names if n.lower().endswith("index.html") and not n.startswith("__MACOSX")]
            if not index_candidates:
                raise ValueError("压缩包中未找到 index.html，不符合 tosu 插件规范。")
            index_candidates.sort(key=lambda s: s.count("/"))
            root_prefix = index_candidates[0].rsplit("index.html", 1)[0]

            raw_name = custom_id or (root_prefix.strip("/").split("/")[-1] if root_prefix.strip("/") else zip_path.stem)
            safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name).strip("-").lower() or "imported-plugin"
            target_dir = self.plugins_dir / safe_id
            if target_dir.exists():
                shutil.rmtree(target_dir)
            target_dir.mkdir(parents=True, exist_ok=True)

            for member in zf.infolist():
                if member.is_dir():
                    continue
                if root_prefix and not member.filename.startswith(root_prefix):
                    continue
                rel = member.filename[len(root_prefix):].lstrip("/")
                if not rel or ".." in Path(rel).parts:
                    continue
                dest = target_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

        self.refresh()
        return self.get_plugin(safe_id) or {"id": safe_id}

    def import_from_folder(self, folder_path: Path, custom_id: Optional[str] = None) -> Dict[str, Any]:
        """Import an external tosu plugin from a local directory."""
        if not (folder_path / "index.html").is_file():
            raise ValueError("目录中未找到 index.html，不符合 tosu 插件规范。")
        raw_name = custom_id or folder_path.name
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name).strip("-").lower() or "imported-plugin"
        target_dir = self.plugins_dir / safe_id
        if target_dir.resolve() != folder_path.resolve():
            if target_dir.exists():
                shutil.rmtree(target_dir)
            shutil.copytree(folder_path, target_dir)
        self.refresh()
        return self.get_plugin(safe_id) or {"id": safe_id}

    def delete_plugin(self, pid: str) -> bool:
        info = self._catalog.get(pid)
        if not info or info.get("builtin"):
            return False
        target = self.plugins_dir / pid
        if target.is_dir():
            shutil.rmtree(target)
        self.cfg.data.get("plugins", {}).pop(pid, None)
        self.cfg.save()
        self.refresh()
        return True
