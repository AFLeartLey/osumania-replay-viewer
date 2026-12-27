"""Native high-speed Python renderer for all 7 built-in MD3/tosu window plugins.

Eliminates Headless Chrome CDP screenshot overhead when rendering built-in plugins
while keeping pixel-accurate parity with the browser-previewed HTML plugins,
dynamic MD3 seed colors, open-source fonts (Noto Sans CJK / Sarasa Term),
exact bounding-box caching, and top-to-bottom ManiaRTRender scrolling.
"""

from __future__ import annotations

import bisect
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .beatmap import Beatmap
from .config import find_fonts
from .native_renderer import _alpha_blit, _key_edge_px
from .replay import ReplayData, decode_mods
from .simulator import SimulationResult
from .skin import Skin


def _draw_key_line(dst: np.ndarray, color: Tuple[int, int, int, int], opacity: float) -> None:
    """Composite a solid line over a straight-alpha BGRA bar or track."""
    if opacity <= 0 or not dst.size:
        return
    if opacity >= 1:
        dst[:] = color
        return
    remaining = dst[:, :, 3:].astype(np.float32) * ((1 - opacity) / 255)
    alpha = opacity + remaining
    src = np.asarray(color[:3], dtype=np.float32)
    dst[:, :, :3] = np.rint((src * opacity + dst[:, :, :3] * remaining) / alpha)
    dst[:, :, 3:] = np.rint(alpha * 255)


def _hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    clean = str(hex_str or "#6750A4").lstrip("#")
    if len(clean) != 6:
        return (103, 80, 164)
    try:
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except Exception:
        return (103, 80, 164)


def _mix_rgb(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    return (
        int(round(c1[0] * (1.0 - t) + c2[0] * t)),
        int(round(c1[1] * (1.0 - t) + c2[1] * t)),
        int(round(c1[2] * (1.0 - t) + c2[2] * t)),
    )


def _rgb_to_bgr(c: Tuple[int, int, int]) -> Tuple[int, int, int]:
    return (c[2], c[1], c[0])


def _build_md3_palette(theme: Optional[Dict[str, Any]]) -> Dict[str, Tuple[int, int, int, int]]:
    th = theme or {}
    seed = _hex_to_rgb(th.get("seed_color", "#6750A4"))
    is_light = th.get("mode", "dark") == "light"
    if is_light:
        return {
            "primary": (*_mix_rgb(seed, (0, 0, 0), 0.12), 255),
            "primary_container": (*_mix_rgb(seed, (255, 255, 255), 0.78), 255),
            "on_primary_container": (*_mix_rgb(seed, (0, 0, 0), 0.60), 255),
            "surface": (*_mix_rgb(seed, (250, 250, 254), 0.94), 226),
            "surface_high": (*_mix_rgb(seed, (240, 240, 248), 0.86), 240),
            "on_surface": (28, 27, 31, 255),
            "on_surface_var": (73, 69, 79, 255),
            "outline": (*seed, 72),
            "canvas_bg": (22, 24, 34, 155),
            "track_bg": (0, 0, 0, 32),
        }
    prim = _mix_rgb(seed, (255, 255, 255), 0.52)
    return {
        "primary": (*prim, 255),
        "primary_container": (*_mix_rgb(seed, (18, 16, 24), 0.45), 255),
        "on_primary_container": (*_mix_rgb(seed, (255, 255, 255), 0.82), 255),
        "surface": (*_mix_rgb(seed, (16, 15, 22), 0.90), 222),
        "surface_high": (*_mix_rgb(seed, (28, 26, 36), 0.84), 236),
        "on_surface": (236, 230, 245, 255),
        "on_surface_var": (196, 189, 208, 255),
        "outline": (*prim, 72),
        "canvas_bg": (10, 11, 18, 150),
        "track_bg": (255, 255, 255, 26),
    }


class BuiltinPluginsRenderer:
    """Renders all enabled built-in window plugins natively in Python with per-card caching."""

    BUILTIN_IDS = {
        "pp-counter",
        "judgement-stats",
        "mod-display",
        "ur-display",
        "hit-error-scatter",
        "map-analyser",
        "key-visualizer",
    }

    def __init__(
        self,
        beatmap: Beatmap,
        replay: ReplayData,
        sim: SimulationResult,
        analysis: Dict[str, Any],
        skin: Skin,
        width: int,
        height: int,
        plugins_list: List[Dict[str, Any]],
        theme: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.beatmap = beatmap
        self.replay = replay
        self.sim = sim
        self.analysis = analysis
        self.skin = skin
        self.W = int(width)
        self.H = int(height)
        self.sx = self.W / 1920.0
        self.sy = self.H / 1080.0
        self.pal = _build_md3_palette(theme)
        self._fonts = find_fonts()
        self._font_cache: Dict[Tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

        self.active_plugins: List[Dict[str, Any]] = []
        for p in plugins_list:
            pid = p.get("id")
            cfg = p.get("config", {})
            if pid not in self.BUILTIN_IDS or not cfg.get("enabled"):
                continue
            if p.get("supports_on_lane") and cfg.get("settings", {}).get("renderMode") == "on_lane":
                continue
            bx = int(round(cfg.get("x", 0) * self.sx))
            by = int(round(cfg.get("y", 0) * self.sy))
            bw = max(40, int(round(cfg.get("width", 280) * self.sx)))
            bh = max(30, int(round(cfg.get("height", 120) * self.sy)))
            # Uniform local UI density factor matching plugin iframe scaling!
            u_scale = min(bw / max(1.0, float(cfg.get("width", 280))), bh / max(1.0, float(cfg.get("height", 120))))
            self.active_plugins.append({
                "id": pid,
                "x": bx,
                "y": by,
                "w": bw,
                "h": bh,
                "u": max(0.35, u_scale),
                "opacity": float(cfg.get("opacity", 0.94)),
                "show_on_results": bool(cfg.get("show_on_results", False)),
                "settings": dict(cfg.get("settings") or {}),
            })

        # State caches per plugin
        self._card_cache: Dict[str, Tuple[Any, np.ndarray]] = {}
        self._static_cards: Dict[str, np.ndarray] = {}
        self._scatter_state: Optional[Dict[str, Any]] = None
        self._analyser_static: Optional[Dict[str, Any]] = None
        self._keyviz_static: Optional[Dict[str, Any]] = None

        self._init_static_plugins()

    def _font(self, kind: str, px: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        sz = max(7, int(round(px)))
        key = (kind, sz)
        if key not in self._font_cache:
            fp = self._fonts.get(kind) or self._fonts.get("sans")
            if fp:
                try:
                    self._font_cache[key] = ImageFont.truetype(fp, sz)
                except Exception:
                    self._font_cache[key] = ImageFont.load_default()
            else:
                self._font_cache[key] = ImageFont.load_default()
        return self._font_cache[key]

    def _make_card_base(self, w: int, h: int, u: float) -> Tuple[Image.Image, ImageDraw.ImageDraw]:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        rad = max(4, int(round(16 * u)))
        draw.rounded_rectangle(
            [0, 0, w - 1, h - 1],
            radius=rad,
            fill=self.pal["surface"],
            outline=self.pal["outline"],
            width=max(1, int(round(1.2 * u))),
        )
        return img, draw

    @staticmethod
    def _pil_to_bgra(img: Image.Image) -> np.ndarray:
        return cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)

    def _init_static_plugins(self) -> None:
        for p in self.active_plugins:
            pid = p["id"]
            if pid == "mod-display":
                self._static_cards[pid] = self._build_mod_display(p)
            elif pid == "hit-error-scatter":
                self._init_hit_error_scatter(p)
            elif pid == "map-analyser":
                self._init_map_analyser(p)
            elif pid == "key-visualizer":
                self._init_key_visualizer(p)

    # ------------------------------------------------------------------
    # 1. PP Counter
    # ------------------------------------------------------------------
    def _render_pp_counter(self, p: Dict[str, Any], st: Dict[str, Any], hit_idx: int, is_results: bool) -> np.ndarray:
        cache_key = (hit_idx, is_results)
        prev = self._card_cache.get("pp-counter")
        if prev is not None and prev[0] == cache_key:
            return prev[1]

        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        dec = max(0, min(2, int(s.get("decimals", 1))))
        show_fc = s.get("showFcPp", True) is not False
        show_ss = s.get("showSsPp", True) is not False

        pp_cur = float(self.sim.final_pp if is_results else st["pp_current"])
        pp_fc = float(st["pp_fc"])
        pp_ss = float(self.sim.ss_pp)
        sr = float(self.sim.star_rating)

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(14 * u))
        pad_y = int(round(10 * u))
        f_lbl = self._font("sans_bold", 11 * u)
        f_sr = self._font("mono", 11 * u)
        f_main = self._font("mono", 36 * u)
        f_unit = self._font("sans_bold", 14 * u)
        f_chip = self._font("mono", 12 * u)

        draw.text((pad_x, pad_y), "PERFORMANCE", font=f_lbl, fill=self.pal["on_surface_var"])
        sr_txt = f"★ {sr:.2f}"
        sb = draw.textbbox((0, 0), sr_txt, font=f_sr)
        draw.text((w - pad_x - (sb[2] - sb[0]), pad_y), sr_txt, font=f_sr, fill=self.pal["on_surface_var"])

        val_txt = f"{pp_cur:.{dec}f}"
        vy = pad_y + int(round(16 * u))
        draw.text((pad_x, vy), val_txt, font=f_main, fill=self.pal["primary"])
        vb = draw.textbbox((pad_x, vy), val_txt, font=f_main)
        draw.text((vb[2] + int(round(5 * u)), vb[3] - int(round(15 * u))), "pp", font=f_unit, fill=self.pal["on_surface_var"])

        cx = pad_x
        cy = h - pad_y - int(round(24 * u))
        for enabled, lbl, val in ((show_fc, "FC", pp_fc), (show_ss, "SS", pp_ss)):
            if not enabled:
                continue
            txt = f"{lbl} {val:.{dec}f}"
            tb = draw.textbbox((0, 0), txt, font=f_chip)
            cw = (tb[2] - tb[0]) + int(round(18 * u))
            ch = int(round(22 * u))
            draw.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=ch // 2, fill=self.pal["surface_high"], outline=self.pal["outline"], width=1)
            draw.text((cx + int(round(9 * u)), cy + int(round(3 * u))), txt, font=f_chip, fill=self.pal["on_surface"])
            cx += cw + int(round(8 * u))

        bgra = self._pil_to_bgra(img)
        self._card_cache["pp-counter"] = (cache_key, bgra)
        return bgra

    # ------------------------------------------------------------------
    # 2. Judgement Stats
    # ------------------------------------------------------------------
    def _render_judgement_stats(self, p: Dict[str, Any], st: Dict[str, Any], hit_idx: int, is_results: bool) -> np.ndarray:
        cache_key = (hit_idx, is_results)
        prev = self._card_cache.get("judgement-stats")
        if prev is not None and prev[0] == cache_key:
            return prev[1]

        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        show_ratio = s.get("showRatio", True) is not False
        compact = bool(s.get("compact", False))

        if is_results and self.replay.score > 0:
            c = {
                "geki": self.replay.count_geki,
                "300": self.replay.count_300,
                "katu": self.replay.count_katu,
                "100": self.replay.count_100,
                "50": self.replay.count_50,
                "miss": self.replay.count_miss,
            }
        else:
            c = st["counts"]

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(14 * u))
        pad_y = int(round(10 * u))
        f_lbl = self._font("sans_bold", 11 * u)
        f_row = self._font("mono", 13 * u)
        f_sm = self._font("mono", 11 * u)

        total = sum(c.values())
        draw.text((pad_x, pad_y), "JUDGEMENTS", font=f_lbl, fill=self.pal["on_surface_var"])
        t_txt = f"{total} hits"
        tb = draw.textbbox((0, 0), t_txt, font=f_lbl)
        draw.text((w - pad_x - (tb[2] - tb[0]), pad_y), t_txt, font=f_lbl, fill=self.pal["on_surface_var"])

        rows = [
            ("MAX", c["geki"], (139, 233, 253, 255)),
            ("300", c["300"], (255, 216, 102, 255)),
            ("200", c["katu"], (105, 240, 174, 255)),
            ("100", c["100"], (86, 182, 255, 255)),
            ("50", c["50"], (208, 155, 255, 255)),
            ("MISS", c["miss"], (255, 110, 122, 255)),
        ]
        top_y = pad_y + int(round(20 * u))
        bot_y = h - pad_y - (int(round(20 * u)) if show_ratio else 0)
        avail_h = max(30, bot_y - top_y)

        if compact:
            cols_n, rows_n = 2, 3
            cell_w = (w - pad_x * 2 - int(round(6 * u))) // 2
            cell_h = max(14, (avail_h - int(round(10 * u))) // rows_n)
            for idx, (name, val, col) in enumerate(rows):
                gx, gy = idx % 2, idx // 2
                rx = pad_x + gx * (cell_w + int(round(6 * u)))
                ry = top_y + gy * (cell_h + int(round(4 * u)))
                draw.rounded_rectangle([rx, ry, rx + cell_w, ry + cell_h], radius=max(3, int(round(7 * u))), fill=self.pal["surface_high"])
                dr = max(2, int(round(3.5 * u)))
                cy = ry + cell_h // 2
                draw.ellipse([rx + int(round(7 * u)), cy - dr, rx + int(round(7 * u)) + dr * 2, cy + dr], fill=col)
                draw.text((rx + int(round(18 * u)), ry + int(round(3 * u))), name, font=f_row, fill=self.pal["on_surface"])
                vs = str(val)
                vb = draw.textbbox((0, 0), vs, font=f_row)
                draw.text((rx + cell_w - int(round(8 * u)) - (vb[2] - vb[0]), ry + int(round(3 * u))), vs, font=f_row, fill=self.pal["on_surface"])
        else:
            step_y = avail_h / 6.0
            row_h = max(12, int(round(step_y - 3 * u)))
            for idx, (name, val, col) in enumerate(rows):
                ry = int(round(top_y + idx * step_y))
                draw.rounded_rectangle([pad_x, ry, w - pad_x, ry + row_h], radius=max(3, int(round(7 * u))), fill=self.pal["surface_high"])
                dr = max(2, int(round(3.5 * u)))
                cy = ry + row_h // 2
                draw.ellipse([pad_x + int(round(8 * u)), cy - dr, pad_x + int(round(8 * u)) + dr * 2, cy + dr], fill=col)
                draw.text((pad_x + int(round(20 * u)), ry + max(1, (row_h - int(round(14 * u))) // 2)), name, font=f_row, fill=self.pal["on_surface"])
                vs = str(val)
                vb = draw.textbbox((0, 0), vs, font=f_row)
                draw.text((w - pad_x - int(round(8 * u)) - (vb[2] - vb[0]), ry + max(1, (row_h - int(round(14 * u))) // 2)), vs, font=f_row, fill=self.pal["on_surface"])

        if show_ratio:
            ry = h - pad_y - int(round(14 * u))
            draw.text((pad_x, ry), "MA Ratio (300g / 300)", font=f_sm, fill=self.pal["on_surface_var"])
            ratio_s = f"{c['geki'] / c['300']:.2f} : 1" if c["300"] > 0 else ("∞ : 1" if c["geki"] > 0 else "0.00 : 1")
            rb = draw.textbbox((0, 0), ratio_s, font=f_sm)
            draw.text((w - pad_x - (rb[2] - rb[0]), ry), ratio_s, font=f_sm, fill=self.pal["primary"])

        bgra = self._pil_to_bgra(img)
        self._card_cache["judgement-stats"] = (cache_key, bgra)
        return bgra

    # ------------------------------------------------------------------
    # 3. Mod Display (pre-rendered ONCE at init -> 0ms per frame!)
    # ------------------------------------------------------------------
    def _build_mod_display(self, p: Dict[str, Any]) -> np.ndarray:
        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        mode = s.get("displayMode", "skin_icon")
        show_nm = s.get("showNoMod", True) is not False
        icon_h = max(12, int(round(float(s.get("iconSize", 44)) * u)))
        mods = decode_mods(self.replay.mods)

        if not mods:
            if not show_nm:
                return np.zeros((h, w, 4), dtype=np.uint8)
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            txt = "No Mod" if mode == "text_full" else "NM"
            f = self._font("mono", 14 * u)
            tb = draw.textbbox((0, 0), txt, font=f)
            pw = (tb[2] - tb[0]) + int(round(22 * u))
            ph = int(round(30 * u))
            px = w - int(round(10 * u)) - pw
            py = (h - ph) // 2
            draw.rounded_rectangle([px, py, px + pw, py + ph], radius=max(4, int(round(10 * u))), fill=self.pal["surface"], outline=self.pal["outline"])
            draw.text((px + int(round(11 * u)), py + int(round(7 * u))), txt, font=f, fill=self.pal["on_surface_var"])
            return self._pil_to_bgra(img)

        if mode in ("text_short", "text_full"):
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            f = self._font("sans_bold", 14 * u)
            cx = w - int(round(8 * u))
            for m in reversed(mods):
                txt = m["name"] if mode == "text_full" else m["short"]
                tb = draw.textbbox((0, 0), txt, font=f)
                pw = (tb[2] - tb[0]) + int(round(22 * u))
                ph = int(round(30 * u))
                px = cx - pw
                py = (h - ph) // 2
                if px < 0:
                    break
                draw.rounded_rectangle([px, py, px + pw, py + ph], radius=max(4, int(round(10 * u))), fill=self.pal["surface"], outline=self.pal["outline"])
                draw.text((px + int(round(11 * u)), py + int(round(6 * u))), txt, font=f, fill=self.pal["on_surface"])
                cx = px - int(round(8 * u))
            return self._pil_to_bgra(img)

        # Icon mode (skin_icon with automatic default fallback, or default_icon)
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        cx = w - int(round(8 * u))
        use_skin = mode == "skin_icon"
        for m in reversed(mods):
            m_bgra, _ = self.skin.get_mod_icon(m["icon"], m["short"], use_skin=use_skin)
            mw = max(8, int(round(m_bgra.shape[1] * (icon_h / max(1, m_bgra.shape[0])))))
            res = cv2.resize(m_bgra, (mw, icon_h), interpolation=cv2.INTER_AREA)
            px = cx - mw
            py = max(0, (h - icon_h) // 2)
            if px < 0:
                break
            canvas[py : min(h, py + icon_h), px : px + mw] = res[: min(icon_h, h - py)]
            cx = px - int(round(8 * u))
        return canvas

    # ------------------------------------------------------------------
    # 4. UR Display
    # ------------------------------------------------------------------
    def _render_ur_display(self, p: Dict[str, Any], st: Dict[str, Any], hit_idx: int, is_results: bool) -> np.ndarray:
        cache_key = (hit_idx, is_results)
        prev = self._card_cache.get("ur-display")
        if prev is not None and prev[0] == cache_key:
            return prev[1]

        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        show_mean = s.get("showMeanOffset", True) is not False
        show_cv = s.get("showConverted", True) is not False

        ur = float(self.sim.final_ur if is_results else st["ur"])
        mean_off = float(st["mean_offset"])
        rate = self.sim.clock_rate

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(14 * u))
        pad_y = int(round(10 * u))
        f_lbl = self._font("sans_bold", 11 * u)
        f_val = self._font("mono", 30 * u)
        f_sm = self._font("mono", 11.5 * u)

        draw.text((pad_x, pad_y), "UNSTABLE RATE", font=f_lbl, fill=self.pal["on_surface_var"])
        if show_cv and abs(rate - 1.0) > 0.01:
            cv_txt = f"cv. {ur / rate:.2f}"
            cb = draw.textbbox((0, 0), cv_txt, font=f_lbl)
            draw.text((w - pad_x - (cb[2] - cb[0]), pad_y), cv_txt, font=f_lbl, fill=self.pal["on_surface_var"])

        vy = pad_y + int(round(15 * u))
        draw.text((pad_x, vy), f"{ur:.2f}", font=f_val, fill=self.pal["primary"])
        ub = draw.textbbox((0, 0), "UR", font=f_lbl)
        draw.text((w - pad_x - (ub[2] - ub[0]), vy + int(round(14 * u))), "UR", font=f_lbl, fill=self.pal["on_surface_var"])

        bar_y = vy + int(round(38 * u))
        bar_h = max(3, int(round(5 * u)))
        draw.rounded_rectangle([pad_x, bar_y, w - pad_x, bar_y + bar_h], radius=bar_h // 2, fill=self.pal["surface_high"])
        fill_w = int(round(min(1.0, ur / 220.0) * (w - pad_x * 2)))
        if fill_w > 2:
            c_bar = (105, 240, 174, 255) if ur < 90 else ((255, 216, 102, 255) if ur < 150 else (255, 110, 122, 255))
            draw.rounded_rectangle([pad_x, bar_y, pad_x + fill_w, bar_y + bar_h], radius=bar_h // 2, fill=c_bar)

        if show_mean:
            my = h - pad_y - int(round(14 * u))
            draw.text((pad_x, my), "Mean Offset", font=f_sm, fill=self.pal["on_surface_var"])
            sign = "+" if mean_off >= 0 else ""
            d_txt = "On" if abs(mean_off) < 0.5 else ("Early" if mean_off < 0 else "Late")
            m_txt = f"{sign}{mean_off:.2f} ms ({d_txt})"
            mb = draw.textbbox((0, 0), m_txt, font=f_sm)
            draw.text((w - pad_x - (mb[2] - mb[0]), my), m_txt, font=f_sm, fill=self.pal["on_surface"])

        bgra = self._pil_to_bgra(img)
        self._card_cache["ur-display"] = (cache_key, bgra)
        return bgra

    # ------------------------------------------------------------------
    # 5. Hit Error Scatter (Incremental dot canvas -> <0.2ms/frame!)
    # ------------------------------------------------------------------
    def _init_hit_error_scatter(self, p: Dict[str, Any]) -> None:
        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        y_max = max(40.0, float(s.get("yRangeMs", 150)))
        dot_r = max(1, int(round(float(s.get("dotRadius", 2.4)) * u)))
        show_lines = s.get("showWindowLines", True) is not False

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(14 * u))
        pad_y = int(round(10 * u))
        f_lbl = self._font("sans_bold", 11 * u)
        f_leg = self._font("sans_bold", 9.5 * u)
        f_ax = self._font("mono", 9 * u)

        draw.text((pad_x, pad_y), "HIT DISTRIBUTION", font=f_lbl, fill=self.pal["on_surface_var"])
        legend = [("MAX", (139, 233, 253, 255)), ("300", (255, 216, 102, 255)), ("200", (105, 240, 174, 255)), ("100", (86, 182, 255, 255)), ("50", (208, 155, 255, 255))]
        lx = w - pad_x
        for lname, lcol in reversed(legend):
            lb = draw.textbbox((0, 0), lname, font=f_leg)
            lw = lb[2] - lb[0]
            lx -= lw
            draw.text((lx, pad_y + 1), lname, font=f_leg, fill=self.pal["on_surface_var"])
            lx -= int(round(10 * u))
            dr = max(2, int(round(3 * u)))
            cy = pad_y + int(round(6 * u))
            draw.ellipse([lx, cy - dr, lx + dr * 2, cy + dr], fill=lcol)
            lx -= int(round(8 * u))

        box_x1, box_y1 = pad_x, pad_y + int(round(20 * u))
        box_x2, box_y2 = w - pad_x, h - pad_y
        draw.rounded_rectangle([box_x1, box_y1, box_x2, box_y2], radius=max(4, int(round(10 * u))), fill=self.pal["canvas_bg"])

        pl = box_x1 + int(round(32 * u))
        pr = box_x2 - int(round(8 * u))
        pt = box_y1 + int(round(8 * u))
        pb = box_y2 - int(round(10 * u))
        plot_w = max(10, pr - pl)
        plot_h = max(10, pb - pt)
        mid_y = pt + plot_h // 2

        def to_y(ms: float) -> int:
            return int(round(mid_y + (max(-y_max, min(y_max, ms)) / y_max) * (plot_h / 2.0)))

        if show_lines:
            win = self.sim.windows
            bands = [
                (win.w_100, (86, 182, 255, 65)),
                (win.w_200, (105, 240, 174, 65)),
                (win.w_300, (255, 216, 102, 80)),
                (win.w_max, (139, 233, 253, 95)),
            ]
            for ms, col in bands:
                if ms > y_max:
                    continue
                for sgn in (-1, 1):
                    yy = to_y(sgn * ms)
                    draw.line([(pl, yy), (pr, yy)], fill=col, width=1)

        draw.line([(pl, mid_y), (pr, mid_y)], fill=(255, 255, 255, 115), width=max(1, int(round(1.2 * u))))
        for txt, yy in ((f"-{int(y_max)}", pt), ("0", mid_y - int(round(5 * u))), (f"+{int(y_max)}", pb - int(round(10 * u)))):
            tb = draw.textbbox((0, 0), txt, font=f_ax)
            draw.text((pl - int(round(4 * u)) - (tb[2] - tb[0]), yy), txt, font=f_ax, fill=(220, 220, 235, 180))

        base_bgra = self._pil_to_bgra(img)
        self._scatter_state = {
            "base": base_bgra,
            "accum": base_bgra.copy(),
            "drawn_count": 0,
            "pl": pl, "pr": pr, "pt": pt, "pb": pb,
            "plot_w": plot_w, "plot_h": plot_h, "mid_y": mid_y,
            "y_max": y_max, "dot_r": dot_r,
            "t_first": self.beatmap.first_object_time,
            "t_last": max(self.beatmap.first_object_time + 1000.0, self.beatmap.last_object_time),
        }

    def _render_hit_error_scatter(self, time_ms: float) -> np.ndarray:
        st = self._scatter_state
        assert st is not None
        pts = self.sim.hit_error_points
        hi = bisect.bisect_right(self.sim.hit_error_times, time_ms) if self.sim.hit_error_times else 0
        # If scrubbing backward, reset accumulator cleanly
        if hi < st["drawn_count"]:
            st["accum"] = st["base"].copy()
            st["drawn_count"] = 0

        if hi > st["drawn_count"]:
            j_bgr = {
                "300g": (253, 233, 139, 255),
                "300": (102, 216, 255, 255),
                "200": (174, 240, 105, 255),
                "100": (255, 182, 86, 255),
                "50": (255, 155, 208, 255),
                "miss": (122, 110, 255, 255),
            }
            pl, plot_w, mid_y, plot_h, y_max, dr = st["pl"], st["plot_w"], st["mid_y"], st["plot_h"], st["y_max"], st["dot_r"]
            t0, span = st["t_first"], max(1.0, st["t_last"] - st["t_first"])
            acc = st["accum"]
            for pt in pts[st["drawn_count"] : hi]:
                nx = max(0.0, min(1.0, (pt["t"] - t0) / span))
                x = int(round(pl + nx * plot_w))
                y = int(round(mid_y + (max(-y_max, min(y_max, pt["err"])) / y_max) * (plot_h / 2.0)))
                cv2.circle(acc, (x, y), dr, j_bgr.get(pt["j"], (255, 255, 255, 255)), -1, cv2.LINE_AA)
            st["drawn_count"] = hi

        out = st["accum"].copy()
        prog = max(0.0, min(1.0, (time_ms - st["t_first"]) / max(1.0, st["t_last"] - st["t_first"])))
        px = int(round(st["pl"] + prog * st["plot_w"]))
        cv2.line(out, (px, st["pt"]), (px, st["pb"]), (255, 255, 255, 85), 1)
        return out

    # ------------------------------------------------------------------
    # 6. Map Analyser (osumania_map_analyser replica: Sunny SR + Dan + 5-dot + Patterns + Curve)
    # ------------------------------------------------------------------
    def _init_map_analyser(self, p: Dict[str, Any]) -> None:
        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        an = self.analysis
        dan = an.get("dan") or {}

        star_source = s.get("starSource", "sunny")
        sr = float(an.get("star_rating", 0) if star_source == "official" else an.get("sunny_sr", an.get("star_rating", 0)))
        bar_mode = s.get("barMode", "patterns")
        show_curve = s.get("showCurve", True) is not False
        always_ln = bool(s.get("alwaysShowLnDan", False))

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(14 * u))
        pad_y = int(round(10 * u))

        # Top star-block
        f_sr = self._font("mono", 34 * u)
        f_meta = self._font("mono", 10.5 * u)
        f_dan = self._font("sans_bold", 19 * u)
        f_dan_ln = self._font("sans_bold", 11.5 * u)
        f_cap = self._font("sans_bold", 9.5 * u)

        draw.text((pad_x, pad_y), f"{sr:.2f}★", font=f_sr, fill=self.pal["primary"])
        meta_txt = f"LN%: {float(an.get('ln_ratio', 0)):.0f}% · {self.beatmap.key_count}K · osu ★{float(an.get('star_rating', 0)):.2f}"
        draw.text((pad_x, pad_y + int(round(38 * u))), meta_txt, font=f_meta, fill=self.pal["on_surface_var"])

        # Right side: Dan label + 5-dot vertical gauge
        dot_x = w - pad_x - int(round(5 * u))
        tier = int(dan.get("rc_tier", 3))
        for idx_d, lv in enumerate((5, 4, 3, 2, 1)):
            dy = pad_y + int(round(2 * u)) + idx_d * int(round(9 * u))
            lit = lv <= tier
            draw.rounded_rectangle(
                [dot_x, dy, dot_x + int(round(4 * u)), dy + int(round(6 * u))],
                radius=2,
                fill=self.pal["primary"] if lit else (0, 0, 0, 0),
                outline=self.pal["primary"] if lit else (255, 255, 255, 90),
                width=1,
            )

        right_edge = dot_x - int(round(8 * u))
        dan_rc = dan.get("rc_label", "—")
        db = draw.textbbox((0, 0), dan_rc, font=f_dan)
        draw.text((right_edge - (db[2] - db[0]), pad_y + int(round(2 * u))), dan_rc, font=f_dan, fill=self.pal["on_surface"])

        cur_ry = pad_y + int(round(24 * u))
        show_ln_dan = bool(dan.get("ln_label")) and (float(an.get("ln_ratio", 0)) >= 15.0 or always_ln)
        if show_ln_dan:
            ln_txt = str(dan.get("ln_label"))
            lb = draw.textbbox((0, 0), ln_txt, font=f_dan_ln)
            draw.text((right_edge - (lb[2] - lb[0]), cur_ry), ln_txt, font=f_dan_ln, fill=(255, 216, 102, 255))
            cur_ry += int(round(14 * u))

        cb = draw.textbbox((0, 0), "EST. DIFF", font=f_cap)
        draw.text((right_edge - (cb[2] - cb[0]), cur_ry), "EST. DIFF", font=f_cap, fill=self.pal["on_surface_var"])

        cur_y = pad_y + int(round(58 * u))

        # Pattern Clusters (Top 5)
        if bar_mode in ("patterns", "both"):
            clusters = (an.get("pattern_clusters") or [])[:5]
            f_cl = self._font("sans_bold", 11 * u)
            f_cl_m = self._font("mono", 10.5 * u)
            for cl in clusters:
                draw.text((pad_x, cur_y), cl["name"], font=f_cl, fill=self.pal["on_surface"])
                bpm_s = str(cl["bpm"])
                bb = draw.textbbox((0, 0), bpm_s, font=f_cl_m)
                bx_r = pad_x + int(round(118 * u))
                draw.text((bx_r - (bb[2] - bb[0]), cur_y + 1), bpm_s, font=f_cl_m, fill=self.pal["on_surface_var"])

                pct_s = f"{int(round(cl['share']))}%"
                pb = draw.textbbox((0, 0), pct_s, font=f_cl_m)
                draw.text((w - pad_x - (pb[2] - pb[0]), cur_y + 1), pct_s, font=f_cl_m, fill=self.pal["on_surface"])

                tx1 = bx_r + int(round(8 * u))
                tx2 = w - pad_x - int(round(38 * u))
                ty = cur_y + int(round(4 * u))
                th = max(4, int(round(6 * u)))
                draw.rounded_rectangle([tx1, ty, tx2, ty + th], radius=th // 2, fill=self.pal["track_bg"])
                fw = int(round(min(1.0, cl["share"] / 100.0) * (tx2 - tx1)))
                if fw > 2:
                    c_rgb = _hex_to_rgb(cl.get("color", "#56B6FF"))
                    draw.rounded_rectangle([tx1, ty, tx1 + fw, ty + th], radius=th // 2, fill=(*c_rgb, 255))
                cur_y += int(round(18 * u))

        # 6-Skill Bars
        if bar_mode in ("skills", "both"):
            skills = an.get("skills") or {}
            max_sk = max(20.0, *(float(v) for v in skills.values())) if skills else 20.0
            sk_meta = [
                ("stream", "Stream", (86, 182, 255, 255)),
                ("chord", "Chord", (105, 240, 174, 255)),
                ("jack", "Jack", (255, 110, 122, 255)),
                ("ln", "LN", (255, 216, 102, 255)),
                ("tech", "Tech", (208, 155, 255, 255)),
                ("stamina", "Stamina", (255, 171, 112, 255)),
            ]
            f_sk = self._font("sans_bold", 10.5 * u)
            f_sk_v = self._font("mono", 10.5 * u)
            col_w = (w - pad_x * 2 - int(round(10 * u))) // 2
            for idx_s, (sk_k, sk_lbl, sk_c) in enumerate(sk_meta):
                gx, gy = idx_s % 2, idx_s // 2
                sx = pad_x + gx * (col_w + int(round(10 * u)))
                sy = cur_y + gy * int(round(16 * u))
                val = float(skills.get(sk_k, 0))
                draw.text((sx, sy), sk_lbl, font=f_sk, fill=self.pal["on_surface_var"])
                bx1 = sx + int(round(50 * u))
                bx2 = sx + col_w - int(round(32 * u))
                draw.rounded_rectangle([bx1, sy + int(round(4 * u)), bx2, sy + int(round(9 * u))], radius=3, fill=self.pal["track_bg"])
                fw = int(round(min(1.0, val / max_sk) * (bx2 - bx1)))
                if fw > 2:
                    draw.rounded_rectangle([bx1, sy + int(round(4 * u)), bx1 + fw, sy + int(round(9 * u))], radius=3, fill=sk_c)
                vs = f"{val:.1f}"
                vb = draw.textbbox((0, 0), vs, font=f_sk_v)
                draw.text((sx + col_w - (vb[2] - vb[0]), sy), vs, font=f_sk_v, fill=self.pal["on_surface"])
            cur_y += int(round(52 * u))

        # Footer tags
        foot_h = int(round(22 * u))
        fy = h - pad_y - int(round(16 * u))
        f_tag = self._font("sans_bold", 10 * u)
        mode_tag = an.get("mode_tag", "RC")
        mb = draw.textbbox((0, 0), mode_tag, font=f_tag)
        mw = (mb[2] - mb[0]) + int(round(16 * u))
        draw.rounded_rectangle([pad_x, fy, pad_x + mw, fy + int(round(16 * u))], radius=8, fill=self.pal["primary_container"])
        draw.text((pad_x + int(round(8 * u)), fy + int(round(2 * u))), mode_tag, font=f_tag, fill=self.pal["on_primary_container"])
        tx_cur = pad_x + mw + int(round(6 * u))
        if an.get("has_sv"):
            sb = draw.textbbox((0, 0), "SV", font=f_tag)
            sw = (sb[2] - sb[0]) + int(round(14 * u))
            draw.rounded_rectangle([tx_cur, fy, tx_cur + sw, fy + int(round(16 * u))], radius=8, fill=(255, 110, 122, 65), outline=(255, 110, 122, 130))
            draw.text((tx_cur + int(round(7 * u)), fy + int(round(2 * u))), "SV", font=f_tag, fill=(255, 138, 149, 255))

        sub_s = f"{int(round(an.get('bpm_effective', 0)))} BPM · {float(an.get('avg_nps', 0)):.1f} NPS"
        sb2 = draw.textbbox((0, 0), sub_s, font=f_meta)
        draw.text((w - pad_x - (sb2[2] - sb2[0]), fy + int(round(2 * u))), sub_s, font=f_meta, fill=self.pal["on_surface_var"])

        # Difficulty Graph box
        gx1, gy1 = pad_x, cur_y + int(round(4 * u))
        gx2, gy2 = w - pad_x, h - pad_y - foot_h - int(round(2 * u))
        gpts = an.get("sunny_graph") if an.get("sunny_graph") else [{"t": t["t"], "v": t["strain"]} for t in (an.get("timeline") or [])]

        pts_xy: List[Tuple[int, int]] = []
        if show_curve and gy2 - gy1 >= 26 and len(gpts) >= 2:
            draw.rounded_rectangle([gx1, gy1, gx2, gy2], radius=max(4, int(round(8 * u))), fill=self.pal["canvas_bg"])
            pad_g = int(round(5 * u))
            px1, py1, px2, py2 = gx1 + pad_g, gy1 + pad_g, gx2 - pad_g, gy2 - pad_g
            pw, ph = max(10, px2 - px1), max(10, py2 - py1)
            max_v = max(1.0, *(float(pt["v"]) for pt in gpts))
            for idx_g, pt in enumerate(gpts):
                gx = int(round(px1 + (idx_g / max(1, len(gpts) - 1)) * pw))
                gy = int(round(py2 - (float(pt["v"]) / max_v) * ph * 0.9))
                pts_xy.append((gx, gy))
            # Pre-bake unplayed polygon + stroke on base image
            poly = [(px1, py2), *pts_xy, (px2, py2)]
            draw.polygon(poly, fill=(139, 233, 253, 38))
            draw.line(pts_xy, fill=(139, 233, 253, 240), width=max(1, int(round(1.8 * u))))

        self._analyser_static = {
            "base": self._pil_to_bgra(img),
            "pts": pts_xy,
            "px1": gx1 + int(round(5 * u)),
            "py1": gy1 + int(round(5 * u)),
            "px2": gx2 - int(round(5 * u)),
            "py2": gy2 - int(round(5 * u)),
            "t_first": self.beatmap.first_object_time,
            "t_last": max(self.beatmap.first_object_time + 1000.0, self.beatmap.last_object_time),
            "show_curve": show_curve and len(pts_xy) >= 2,
            "dot_r": max(2, int(round(3 * u))),
        }

    def _render_map_analyser(self, time_ms: float) -> np.ndarray:
        st = self._analyser_static
        assert st is not None
        out = st["base"].copy()
        if not st["show_curve"]:
            return out

        prog = max(0.0, min(1.0, (time_ms - st["t_first"]) / max(1.0, st["t_last"] - st["t_first"])))
        px1, py1, px2, py2 = st["px1"], st["py1"], st["px2"], st["py2"]
        cx = int(round(px1 + prog * (px2 - px1)))
        pts = st["pts"]
        c_idx = min(len(pts) - 1, max(0, int(round(prog * (len(pts) - 1)))))
        cy = pts[c_idx][1]

        # Highlight played region cleanly
        if cx > px1 + 2:
            played_pts = [pt for pt in pts if pt[0] <= cx]
            if played_pts:
                poly = np.array([[px1, py2], *played_pts, [cx, cy], [cx, py2]], dtype=np.int32)
                ov = out.copy()
                cv2.fillPoly(ov, [poly], _rgb_to_bgr(self.pal["primary"][:3]) + (95,))
                out[py1:py2, px1:cx] = cv2.addWeighted(ov[py1:py2, px1:cx], 0.45, out[py1:py2, px1:cx], 0.55, 0)

        cv2.line(out, (cx, py1), (cx, py2), (255, 255, 255, 180), 1)
        cv2.circle(out, (cx, cy), st["dot_r"], (255, 255, 255, 255), -1, cv2.LINE_AA)
        return out

    # ------------------------------------------------------------------
    # 7. Key Visualizer (ManiaRTRender window mode: keycaps at TOP, bars scroll TOP -> BOTTOM!)
    # ------------------------------------------------------------------
    def _init_key_visualizer(self, p: Dict[str, Any]) -> None:
        w, h, u = p["w"], p["h"], p["u"]
        s = p["settings"]
        keys = max(1, self.beatmap.key_count)
        span_ms = max(500.0, float(s.get("scrollWindowMs", 1600)))
        bar_rgb = _hex_to_rgb(s.get("laneColor", "#00E5FF"))
        show_markers = s.get("showHitMarkers", True) is not False
        bar_style = str(s.get("barStyle", "filled")).lower()
        border_w = max(1, int(round(float(s.get("borderWidth", 2)) * u)))

        img, draw = self._make_card_base(w, h, u)
        pad_x = int(round(12 * u))
        pad_y = int(round(10 * u))
        f_lbl = self._font("sans_bold", 11 * u)
        draw.text((pad_x, pad_y + int(round(2 * u))), "KEY VISUALIZER", font=f_lbl, fill=self.pal["on_surface_var"])

        box_x1, box_y1 = pad_x, pad_y + int(round(22 * u))
        box_x2, box_y2 = w - pad_x, h - pad_y
        draw.rounded_rectangle([box_x1, box_y1, box_x2, box_y2], radius=max(4, int(round(10 * u))), fill=self.pal["canvas_bg"])

        inner_pad = int(round(8 * u))
        cap_h = int(round(24 * u))
        cap_y = box_y1 + int(round(6 * u))
        track_top = cap_y + cap_h + int(round(4 * u))
        track_bot = box_y2 - int(round(6 * u))
        track_h = max(20, track_bot - track_top)
        col_w = (box_x2 - box_x1 - inner_pad * 2) / float(keys)
        gap = max(2, int(round(col_w * 0.12)))

        for c in range(keys):
            lx1 = int(round(box_x1 + inner_pad + c * col_w + gap / 2.0))
            lx2 = int(round(box_x1 + inner_pad + (c + 1) * col_w - gap / 2.0))
            draw.rectangle([lx1, track_top, lx2, track_bot], fill=(255, 255, 255, 10))

        self._keyviz_static = {
            "base": self._pil_to_bgra(img),
            "u": u,
            "keys": keys,
            "span_ms": span_ms,
            "bar_bgra": (*_rgb_to_bgr(bar_rgb), 220),
            "bar_solid_bgra": (*_rgb_to_bgr(bar_rgb), 255),
            "bar_style": bar_style,
            "border_w": border_w,
            "bar_width": min(100, max(5, float(s.get("barWidth", 75)))) / 100,
            "press": _key_edge_px(float(s.get("pressThickness", 2)), u),
            "release": _key_edge_px(float(s.get("releaseThickness", 2)), u),
            "hit": _key_edge_px(float(s.get("hitThickness", 3)), u),
            "press_alpha": float(s.get("pressOpacity", 1)),
            "release_alpha": float(s.get("releaseOpacity", 1)),
            "hit_alpha": float(s.get("hitOpacity", 1)),
            "press_color": (*(round(c * 0.7) for c in _rgb_to_bgr(bar_rgb)), 255),
            "release_color": (*((c + 255) // 2 for c in _rgb_to_bgr(bar_rgb)), 255),
            "show_markers": show_markers,
            "box_x1": box_x1,
            "inner_pad": inner_pad,
            "cap_y": cap_y,
            "cap_h": cap_h,
            "track_top": track_top,
            "track_bot": track_bot,
            "track_h": track_h,
            "col_w": col_w,
            "gap": gap,
            "kps_rx": w - pad_x,
            "kps_ry": pad_y,
        }

    def _render_key_visualizer(self, time_ms: float, st: Dict[str, Any]) -> np.ndarray:
        kv = self._keyviz_static
        assert kv is not None
        u = kv["u"]
        out = kv["base"].copy()
        keys = kv["keys"]
        span_ms = kv["span_ms"]
        track_top, track_bot, track_h = kv["track_top"], kv["track_bot"], kv["track_h"]
        col_w, gap = kv["col_w"], kv["gap"]
        bx1, ip = kv["box_x1"], kv["inner_pad"]
        bar_style = kv["bar_style"]
        bw = kv["border_w"]

        # Falling key press intervals: TOP -> BOTTOM!
        intervals = self.sim.query_key_intervals(time_ms - span_ms, time_ms)
        for iv in intervals:
            if iv.column < 0 or iv.column >= keys:
                continue
            age_start = time_ms - iv.start_time
            age_end = time_ms - iv.end_time
            if age_end > span_ms:
                continue
            yt = int(round(track_top + max(0.0, age_end / span_ms) * track_h))
            yb = int(round(track_top + min(1.0, age_start / span_ms) * track_h))
            yb = max(yt + max(2, int(round(2 * u))), yb)
            yb_c = min(track_bot, yb)
            if yb_c < yt or yt > track_bot:
                continue
            bar_w = max(1, round((col_w - gap) * kv["bar_width"]))
            x1 = round(bx1 + ip + (iv.column + 0.5) * col_w - bar_w / 2)
            x2 = x1 + bar_w - 1

            if bar_style == "hollow":
                col_edge = kv["bar_solid_bgra"]
                draw_top = age_end >= 0.0
                draw_bot = age_start <= span_ms
                if (yb_c - yt + 1) <= bw * (int(draw_top) + int(draw_bot)) or (x2 - x1 + 1) <= 2 * bw:
                    cv2.rectangle(out, (x1, yt), (x2, yb_c), col_edge, -1)
                else:
                    vy1 = yt + bw if draw_top else yt
                    vy2 = yb_c - bw if draw_bot else yb_c
                    if draw_top:
                        cv2.rectangle(out, (x1, yt), (x2, min(yb_c, yt + bw - 1)), col_edge, -1)
                    if draw_bot:
                        cv2.rectangle(out, (x1, max(yt, yb_c - bw + 1)), (x2, yb_c), col_edge, -1)
                    if vy2 >= vy1:
                        cv2.rectangle(out, (x1, vy1), (x1 + bw - 1, vy2), col_edge, -1)
                        cv2.rectangle(out, (x2 - bw + 1, vy1), (x2, vy2), col_edge, -1)
            else:
                cv2.rectangle(out, (x1, yt), (x2, yb_c), kv["bar_bgra"], -1)
            if kv["press"] and age_start <= span_ms:
                _draw_key_line(out[max(yt, yb_c - kv["press"] + 1):yb_c + 1, x1:x2 + 1],
                               kv["press_color"], kv["press_alpha"])
            if kv["release"] and age_end >= 0:
                _draw_key_line(out[yt:min(yt + kv["release"], yb_c + 1), x1:x2 + 1],
                               kv["release_color"], kv["release_alpha"])

        # Hit markers: TOP -> BOTTOM!
        if kv["show_markers"] and kv["hit"] and kv["hit_alpha"] > 0:
            j_bgra = {
                "300g": (253, 233, 139, 255),
                "300": (102, 216, 255, 255),
                "200": (174, 240, 105, 255),
                "100": (255, 182, 86, 255),
                "50": (255, 155, 208, 255),
                "miss": (122, 110, 255, 255),
            }
            for m in self.sim.query_hit_errors(time_ms, time_ms - span_ms):
                col = m["col"]
                if col < 0 or col >= keys:
                    continue
                ym = int(round(track_top + ((time_ms - m["t"]) / span_ms) * track_h))
                x1 = int(round(bx1 + ip + col * col_w + gap / 2.0))
                x2 = int(round(bx1 + ip + (col + 1) * col_w - gap / 2.0))
                top = ym - kv["hit"] // 2
                _draw_key_line(out[max(track_top, top):min(track_bot + 1, top + kv["hit"]), x1:x2 + 1],
                               j_bgra.get(m["j"], (255, 255, 255, 255)), kv["hit_alpha"])

        # Top active keycaps + KPS badge
        key_mask = st["key_mask"]
        cap_y, cap_h = kv["cap_y"], kv["cap_h"]
        font_scale = max(0.32, 0.38 * u)
        for c in range(keys):
            pressed = bool(key_mask & (1 << c))
            x1 = int(round(bx1 + ip + c * col_w + gap / 2.0))
            x2 = int(round(bx1 + ip + (c + 1) * col_w - gap / 2.0))
            col_fill = kv["bar_solid_bgra"] if pressed else (68, 72, 88, 225)
            cv2.rectangle(out, (x1, cap_y), (x2, cap_y + cap_h), col_fill, -1)
            lbl = f"K{c + 1}"
            txt_col = (18, 16, 13, 255) if pressed else (240, 240, 248, 235)
            (tw, th), _ = cv2.getTextSize(lbl, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
            tx = x1 + max(1, (x2 - x1 - tw) // 2)
            ty = cap_y + (cap_h + th) // 2
            cv2.putText(out, lbl, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, font_scale, txt_col, 1, cv2.LINE_AA)

        kps_txt = f"{st['kps']} KPS"
        (kw, kh), _ = cv2.getTextSize(kps_txt, cv2.FONT_HERSHEY_SIMPLEX, max(0.34, 0.40 * u), 1)
        pill_w = kw + int(round(16 * u))
        pill_h = int(round(18 * u))
        px2 = kv["kps_rx"]
        px1 = px2 - pill_w
        py1 = kv["kps_ry"]
        cv2.rectangle(out, (px1, py1), (px2, py1 + pill_h), _rgb_to_bgr(self.pal["primary_container"][:3]) + (245,), -1)
        cv2.putText(
            out,
            kps_txt,
            (px1 + int(round(8 * u)), py1 + (pill_h + kh) // 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            max(0.34, 0.40 * u),
            _rgb_to_bgr(self.pal["on_primary_container"][:3]) + (255,),
            1,
            cv2.LINE_AA,
        )
        return out

    # ------------------------------------------------------------------
    # Public Frame Compositor
    # ------------------------------------------------------------------
    def composite_onto(self, frame_bgr: np.ndarray, time_ms: float, is_results: bool = False) -> None:
        if not self.active_plugins:
            return
        st = self.sim.state_at(time_ms)
        hit_idx = st["hit_event_index"]

        for p in self.active_plugins:
            if is_results and not p["show_on_results"]:
                continue
            pid = p["id"]
            if pid == "pp-counter":
                card = self._render_pp_counter(p, st, hit_idx, is_results)
            elif pid == "judgement-stats":
                card = self._render_judgement_stats(p, st, hit_idx, is_results)
            elif pid == "mod-display":
                card = self._static_cards[pid]
            elif pid == "ur-display":
                card = self._render_ur_display(p, st, hit_idx, is_results)
            elif pid == "hit-error-scatter":
                card = self._render_hit_error_scatter(time_ms)
            elif pid == "map-analyser":
                card = self._render_map_analyser(time_ms)
            elif pid == "key-visualizer":
                card = self._render_key_visualizer(time_ms, st)
            else:
                continue

            _alpha_blit(frame_bgr, card, p["x"], p["y"], opacity=p["opacity"])
