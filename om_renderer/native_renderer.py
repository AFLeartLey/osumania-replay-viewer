"""High-fidelity osu!stable native osu!mania frame renderer (gameplay + result screen).

Faithfully reproduces osu!stable's 640x480 logical playfield layout paired with 768p native
skin texture scaling (1.6x ratio), SV/BPM scroll physics, skin.ini parameters, notes & LNs
(with accurate LN head/body/tail placement and no duplicate head at tail), hit explosions,
stage lights, score/accuracy/progress HUD, combo/judgement animations, vertical mania HP bar,
native hit error bar, visual mods (HD/FI/FL), top-to-bottom on-lane key visualizer
(ManiaRTRender mode), and the osu!stable ranking/result screen.
"""

from __future__ import annotations

import bisect
import math
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .beatmap import Beatmap
from .config import find_fonts
from .replay import ReplayData, decode_mods
from .simulator import SimulationResult
from .skin import Skin


def _sprite_channels(src: np.ndarray, opacity: float) -> Tuple[np.ndarray, np.ndarray]:
    """Expand alpha for SIMD multiplication. Preserve the original 8-bit floor."""
    alpha = cv2.extractChannel(src, 3)
    if opacity < 0.996:
        # Shifting by 8 floors the product. Move cvRound's threshold from
        # 0.5 to 255.5/256, avoiding ties even for integer multiples of 256.
        alpha = cv2.convertScaleAbs(alpha, alpha=round(opacity * 256) / 256, beta=-127.5 / 256)
    return cv2.cvtColor(src, cv2.COLOR_BGRA2BGR), cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR)


def _alpha_blit(dst_bgr: np.ndarray, src_bgra: np.ndarray, x: int, y: int, opacity: float = 1.0) -> None:
    """Fast uint16 alpha compositing of BGRA sprite onto BGR canvas in-place."""
    if opacity <= 0.004 or src_bgra is None or src_bgra.size == 0:
        return
    dh, dw = dst_bgr.shape[:2]
    sh, sw = src_bgra.shape[:2]

    x1 = max(0, x)
    y1 = max(0, y)
    x2 = min(dw, x + sw)
    y2 = min(dh, y + sh)
    if x1 >= x2 or y1 >= y2:
        return

    sx1 = x1 - x
    sy1 = y1 - y
    sx2 = sx1 + (x2 - x1)
    sy2 = sy1 + (y2 - y1)

    roi_src = src_bgra[sy1:sy2, sx1:sx2]
    roi_dst = dst_bgr[y1:y2, x1:x2]

    color, alpha = _sprite_channels(roi_src, opacity)
    fg = cv2.multiply(color, alpha, dtype=cv2.CV_16U)
    bg = cv2.multiply(roi_dst, cv2.bitwise_not(alpha), dtype=cv2.CV_16U)
    # Exact equivalent of (fg + bg + 127) >> 8, with no half-way ties.
    cv2.addWeighted(fg, 1 / 256, bg, 1 / 256, -0.5 / 256, dst=roi_dst, dtype=cv2.CV_8U)


def _alpha_blit_additive(dst_bgr: np.ndarray, src_bgra: np.ndarray, x: int, y: int, opacity: float = 1.0) -> None:
    """Fast uint16 additive blending (for osu!stable stage lights & hit lighting)."""
    if opacity <= 0.004 or src_bgra is None or src_bgra.size == 0:
        return
    dh, dw = dst_bgr.shape[:2]
    sh, sw = src_bgra.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(dw, x + sw), min(dh, y + sh)
    if x1 >= x2 or y1 >= y2:
        return
    sx1, sy1 = x1 - x, y1 - y
    roi_src = src_bgra[sy1 : sy1 + (y2 - y1), sx1 : sx1 + (x2 - x1)]
    roi_dst = dst_bgr[y1:y2, x1:x2]

    color, alpha = _sprite_channels(roi_src, opacity)
    product = cv2.multiply(color, alpha, dtype=cv2.CV_16U)
    add = cv2.convertScaleAbs(product, alpha=1 / 256, beta=-127.5 / 256)
    cv2.add(roi_dst, add, dst=roi_dst)


@lru_cache(maxsize=2048)
def _rect_lut(bgr: Tuple[int, int, int], a256: int) -> np.ndarray:
    # Hit-error ticks reuse a small palette with quantised opacity.
    values = np.arange(256, dtype=np.uint16)[:, None, None]
    color = np.asarray(bgr, dtype=np.uint16)
    return ((values * (256 - a256) + color * a256 + 128) >> 8).astype(np.uint8)


def _fill_rect_alpha(dst_bgr: np.ndarray, x1: int, y1: int, x2: int, y2: int, bgr: Tuple[int, int, int], alpha: float) -> None:
    if alpha <= 0.004:
        return
    dh, dw = dst_bgr.shape[:2]
    rx1, ry1 = max(0, x1), max(0, y1)
    rx2, ry2 = min(dw, x2), min(dh, y2)
    if rx1 >= rx2 or ry1 >= ry2:
        return
    if alpha >= 0.996:
        dst_bgr[ry1:ry2, rx1:rx2] = bgr
        return
    a256 = int(round(alpha * 256.0))
    roi = dst_bgr[ry1:ry2, rx1:rx2]
    cv2.LUT(roi, _rect_lut(bgr, a256), dst=roi)


def _tint_bgra(img: np.ndarray, rgba: Tuple[int, int, int, int]) -> np.ndarray:
    out = img.copy().astype(np.float32)
    out[:, :, 0] *= rgba[2] / 255.0
    out[:, :, 1] *= rgba[1] / 255.0
    out[:, :, 2] *= rgba[0] / 255.0
    out[:, :, 3] *= rgba[3] / 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def _key_edge_px(value: float, scale: float) -> int:
    return max(1, round(min(16, value) * scale)) if value > 0 else 0


def _scroll_bpm(beatmap: Beatmap) -> float:
    """Stable counts the first red line from zero and breaks duration ties backwards."""
    durations: Dict[float, int] = {}
    end = beatmap.last_object_time
    for index in range(len(beatmap.timing_points) - 1, -1, -1):
        tp = beatmap.timing_points[index]
        if not tp.uninherited or tp.beat_length <= 0 or tp.time > end:
            continue
        duration = int(end - (tp.time if index else 0))
        durations[tp.beat_length] = durations.get(tp.beat_length, 0) + duration
        end = tp.time
    if not durations:
        return max(1, round(beatmap.base_bpm))
    return max(1, round(60000 / max(durations, key=durations.get)))


class ScrollTimeline:
    """Piecewise-linear osu!stable SV/BPM scroll integral for exact note Y positioning."""

    def __init__(self, beatmap: Beatmap, scroll_speed: float, scale_with_bpm: bool, clock_rate: float):
        self.speed = max(1, min(40, round(scroll_speed)))
        self.scale_with_bpm = scale_with_bpm
        self.base_bpm = _scroll_bpm(beatmap)
        # Stable advances 21 logical units per speed step per beat. Fixed speed
        # normalises once against the map's dominant BPM including DT/HT;
        # red-line changes and inherited SV still affect individual sections.
        effective_speed = self.speed
        if not scale_with_bpm:
            effective_speed *= 100 / max(1, self.base_bpm * clock_rate)
        self.base_px_per_ms = 21 * effective_speed * self.base_bpm / 60000

        self.seg_times: List[float] = [0.0]
        self.seg_vels: List[float] = [self.base_px_per_ms]
        self.seg_pos: List[float] = [0.0]

        cur_bpm = self.base_bpm
        cur_sv = 1.0

        changes: List[Tuple[float, float]] = []
        for tp in beatmap.timing_points:
            if tp.uninherited and tp.beat_length > 0:
                cur_bpm = 60000.0 / tp.beat_length
                cur_sv = 1.0
            elif not tp.uninherited and tp.beat_length < 0:
                cur_sv = tp.sv_multiplier

            vel_mult = cur_sv * cur_bpm / self.base_bpm
            vel = self.base_px_per_ms * vel_mult
            if changes and abs(changes[-1][0] - tp.time) < 0.01:
                changes[-1] = (tp.time, vel)
            else:
                changes.append((tp.time, vel))

        if changes:
            self.seg_vels[0] = changes[0][1]
            prev_t = changes[0][0]
            self.seg_times = [prev_t]
            self.seg_vels = [changes[0][1]]
            self.seg_pos = [0.0]
            for t, v in changes[1:]:
                dt = t - prev_t
                pos = self.seg_pos[-1] + dt * self.seg_vels[-1]
                self.seg_times.append(t)
                self.seg_vels.append(v)
                self.seg_pos.append(pos)
                prev_t = t

    def pos_at(self, time_ms: float) -> float:
        idx = bisect.bisect_right(self.seg_times, time_ms) - 1
        if idx < 0:
            return (time_ms - self.seg_times[0]) * self.seg_vels[0]
        return self.seg_pos[idx] + (time_ms - self.seg_times[idx]) * self.seg_vels[idx]


class NativeManiaRenderer:
    """Renders osu!stable-faithful gameplay & result screen frames."""

    def __init__(
        self,
        beatmap: Beatmap,
        replay: ReplayData,
        sim: SimulationResult,
        skin: Skin,
        width: int,
        height: int,
        scroll_speed: float = 26.0,
        scale_scroll_with_bpm: bool = False,
        bg_dim: float = 70.0,
        bg_blur: float = 0.0,
        native_opts: Optional[Dict[str, Any]] = None,
        on_lane_key_cfg: Optional[Dict[str, Any]] = None,
    ):
        self.beatmap = beatmap
        self.replay = replay
        self.sim = sim
        self.skin = skin
        self.W = int(width)
        self.H = int(height)
        # osu!stable coordinate grid is 640x480; skin texture baseline is 768p (ratio 1.6x!)
        self.scale = self.H / 480.0
        self.tex_scale = self.H / 768.0
        self.origin_x = (self.W - 640.0 * self.scale) / 2.0
        self.native_opts = native_opts or {}
        self.on_lane_key_cfg = on_lane_key_cfg or {"enabled": False}
        self._fonts = find_fonts()

        self.mania = skin.mania
        self.keys = beatmap.key_count
        self.upside_down = (
            bool(self.native_opts["upside_down_override"])
            if self.native_opts.get("upside_down_override") is not None
            else self.mania.upside_down
        )

        self.scroll = ScrollTimeline(beatmap, scroll_speed, scale_scroll_with_bpm, sim.clock_rate)

        self._layout_stage()

        # Precompute object scroll positions & barlines
        self.obj_start_pos: List[float] = [self.scroll.pos_at(o.time) for o in sim.effective_objects]
        self.obj_end_pos: List[float] = [self.scroll.pos_at(o.end_time) for o in sim.effective_objects]
        self.obj_max_end_pos = [self.scroll.pos_at(t) for t in sim.obj_prefix_max_end]
        self.barline_times: List[float] = list(beatmap.barlines)
        self.barline_pos: List[float] = [self.scroll.pos_at(t) for t in self.barline_times]

        # Precompute key press interval & hit marker positions on the beatmap scroll timeline
        self.iv_start_pos: List[float] = [self.scroll.pos_at(iv.start_time) for iv in sim.key_intervals]
        self.iv_max_end_pos = [self.scroll.pos_at(t) for t in sim.key_interval_prefix_max_end]
        self.iv_end_pos: List[float] = [self.scroll.pos_at(iv.end_time) for iv in sim.key_intervals]
        onlane_markers: List[Tuple[float, float, int, str]] = []
        for ev in sim.hit_events:
            t_m = ev.object_time if ev.judgement == "miss" else ev.time
            onlane_markers.append((t_m, self.scroll.pos_at(t_m), ev.column, ev.judgement))
        onlane_markers.sort(key=lambda m: m[0])
        self._onlane_markers: List[Tuple[float, float, int, str]] = onlane_markers
        self._onlane_marker_positions: List[float] = [m[1] for m in onlane_markers]

        # Precompute visual mod vertical attenuation ramps (vectorized)
        self._hd_ramp, self._fi_ramp, self._fl_ramp = self._build_mod_ramps()

        # Pre-scale sprites & pre-warm glyph caches (making render_gameplay_frame thread-safe!)
        self._prepare_scaled_sprites()

        self.bg_frame = self._build_background(bg_dim, bg_blur)
        self.gameplay_base = self._build_gameplay_base(self.bg_frame)
        self.result_base = self._build_result_screen_canvas()

    def _layout_stage(self) -> None:
        # ColumnStart is measured from the display edge in 480-high units.
        # Only the HUD uses the centred 640x480 origin. Reserve ColumnRight
        # and compress overflowing layouts horizontally as stable does.
        self.col_x: List[int] = []
        self.col_w: List[int] = []
        logical_width = math.ceil(self.W / self.scale)
        start = min(self.mania.column_start, logical_width - self.mania.column_right)
        right = min(self.mania.column_right, logical_width - self.mania.column_start)
        span = sum(self.mania.column_widths[:self.keys]) + sum(self.mania.column_spacing[:self.keys - 1])
        fit = min(1.0, (logical_width - start - right) / max(1, span))
        cur_lx = start
        for i in range(self.keys):
            cw = self.mania.column_widths[i]
            sx = round(cur_lx * self.scale)
            cur_lx += cw * fit
            sw = max(1, round(cur_lx * self.scale) - sx)
            self.col_x.append(sx)
            self.col_w.append(sw)
            if i < self.keys - 1:
                cur_lx += self.mania.column_spacing[i] * fit
        self.stage_left_x = self.col_x[0]
        self.stage_right_x = self.col_x[-1] + self.col_w[-1]
        self.stage_width = self.stage_right_x - self.stage_left_x
        self.stage_center_x = (self.stage_left_x + self.stage_right_x) // 2

        def screen_y(position: float) -> int:
            return round((480 - position if self.upside_down else position) * self.scale)

        self.hit_y = screen_y(self.mania.hit_position)
        self.light_y = screen_y(self.mania.light_position)
        self.score_y = screen_y(self.mania.score_position)
        self.combo_y = screen_y(self.mania.combo_position)

    def _build_mod_ramps(self) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[np.ndarray]]:
        travel = self.H - self.hit_y if self.upside_down else self.hit_y
        if travel <= 1:
            return None, None, None
        cover_h = max(1, int(round(travel * 0.42)))
        grad_h = max(10.0, 48.0 * self.scale)

        # HD: bottom ~42% above hit_y fades to 0
        hd_y0 = max(0, travel - cover_h)
        ys_hd = np.arange(hd_y0, travel, dtype=np.float32)
        hd_ramp = np.clip(1.0 - (ys_hd - hd_y0) / grad_h, 0.0, 1.0)[:, None, None]

        # FI: top ~42% fades from 0
        ys_fi = np.arange(0, cover_h, dtype=np.float32)
        fi_ramp = np.clip(1.0 - (cover_h - ys_fi) / grad_h, 0.0, 1.0)[:, None, None]

        # FL: narrow slit around mid
        mid = travel // 2
        slit = 70.0 * self.scale
        ys_fl = np.arange(0, travel, dtype=np.float32)
        dist = np.abs(ys_fl - mid)
        fl_ramp = np.clip(1.0 - np.maximum(0.0, dist - slit) / max(10.0, 40.0 * self.scale), 0.0, 1.0)[:, None, None]
        return hd_ramp, fi_ramp, fl_ramp

    def _pil_font(self, px_size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        key = "mono" if mono else ("sans_bold" if bold else "sans")
        fp = self._fonts.get(key) or self._fonts.get("sans")
        if fp:
            try:
                return ImageFont.truetype(fp, max(8, int(px_size)))
            except Exception:
                pass
        return ImageFont.load_default()

    def _build_background(self, bg_dim: float, bg_blur: float) -> np.ndarray:
        canvas = np.zeros((self.H, self.W, 3), dtype=np.uint8)
        bg_path = self.beatmap.background_path
        if bg_path and bg_path.is_file():
            try:
                pil = Image.open(bg_path).convert("RGB")
                bw, bh = pil.size
                scale = max(self.W / max(1, bw), self.H / max(1, bh))
                nw, nh = int(round(bw * scale)), int(round(bh * scale))
                pil = pil.resize((nw, nh), Image.Resampling.LANCZOS)
                left = (nw - self.W) // 2
                top = (nh - self.H) // 2
                pil = pil.crop((left, top, left + self.W, top + self.H))
                bgr = cv2.cvtColor(np.array(pil, dtype=np.uint8), cv2.COLOR_RGB2BGR)
                if bg_blur > 0.2:
                    k = int(round(bg_blur * self.scale * 2.0)) | 1
                    k = max(3, min(151, k))
                    bgr = cv2.GaussianBlur(bgr, (k, k), 0)
                brightness = max(0.0, min(1.0, 1.0 - float(bg_dim) / 100.0))
                canvas = np.clip(bgr.astype(np.float32) * brightness, 0, 255).astype(np.uint8)
            except Exception:
                pass
        else:
            ys = np.linspace(0, 1, self.H)[:, None]
            canvas[:, :, 0] = (24 * (1 - ys) + 12 * ys).astype(np.uint8)
            canvas[:, :, 1] = (18 * (1 - ys) + 10 * ys).astype(np.uint8)
            canvas[:, :, 2] = (22 * (1 - ys) + 12 * ys).astype(np.uint8)
            brightness = max(0.0, min(1.0, 1.0 - float(bg_dim) / 100.0))
            canvas = (canvas.astype(np.float32) * max(0.25, brightness)).astype(np.uint8)
        return canvas

    def _build_gameplay_base(self, bg: np.ndarray) -> np.ndarray:
        frame = bg.copy()
        for i in range(self.keys):
            r, g, b, a = self.mania.colours.get(i, (0, 0, 0, 225))
            _fill_rect_alpha(frame, self.col_x[i], 0, self.col_x[i] + self.col_w[i], self.H, (b, g, r), a / 255.0)

        lr, lg, lb, la = self.mania.colour_column_line
        for i in range(self.keys + 1):
            lw = self.mania.column_line_widths[i] if i < len(self.mania.column_line_widths) else 2.0
            if lw <= 0.01:
                continue
            px_w = max(1, int(round(lw * self.scale * 0.5)))
            if i == 0:
                x = self.col_x[0]
            elif i == self.keys:
                x = self.stage_right_x - px_w
            else:
                x = self.col_x[i] - px_w // 2
            _fill_rect_alpha(frame, x, 0, x + px_w, self.H, (lb, lg, lr), (la / 255.0) * 0.65)

        # StageLeft & StageRight using exact 768p tex_scale for width (no horizontal stretching!)
        for which, anchor_right in (("left", False), ("right", True)):
            se = self.skin.get_stage_element(which)
            if se is None:
                continue
            img, is_2x = se
            s = self.tex_scale * (0.5 if is_2x else 1.0)
            nw = max(1, int(round(img.shape[1] * s)))
            resized = cv2.resize(img, (nw, self.H), interpolation=cv2.INTER_AREA)
            bx = self.stage_right_x if anchor_right else (self.stage_left_x - nw)
            _alpha_blit(frame, resized, bx, 0)

        # StageBottom if provided by custom skin
        sb = self.skin.get_stage_element("bottom")
        if sb is not None:
            bimg, is_2x = sb
            s = self.tex_scale * (0.5 if is_2x else 1.0) * 1.6
            nw = max(4, int(round(bimg.shape[1] * s)))
            nh = max(4, int(round(bimg.shape[0] * s)))
            resized = cv2.resize(bimg, (nw, nh), interpolation=cv2.INTER_AREA)
            by = 0 if self.upside_down else (self.H - nh)
            _alpha_blit(frame, resized, self.stage_center_x - nw // 2, by)

        # StageHint (judgement line glow)
        hint = self.skin.get_stage_element("hint")
        if hint is not None:
            img, is_2x = hint
            s = self.tex_scale * (0.5 if is_2x else 1.0) * 1.44
            nh = max(2, int(round(img.shape[0] * s)))
            resized = cv2.resize(img, (self.stage_width, nh), interpolation=cv2.INTER_AREA)
            _alpha_blit(frame, resized, self.stage_left_x, self.hit_y - nh // 2)
        elif self.mania.judgement_line:
            jr, jg, jb, ja = self.mania.colour_judgement_line
            _fill_rect_alpha(frame, self.stage_left_x, self.hit_y - 1, self.stage_right_x, self.hit_y + 2, (jb, jg, jr), ja / 255.0)

        return frame

    def _prepare_scaled_sprites(self) -> None:
        self.scaled_notes: List[np.ndarray] = []
        self.scaled_heads: List[np.ndarray] = []
        self.scaled_bodies: List[np.ndarray] = []
        self.scaled_tails: List[Optional[np.ndarray]] = []
        self.scaled_keys_up: List[np.ndarray] = []
        self.scaled_keys_dn: List[np.ndarray] = []
        self.scaled_stage_lights: List[Optional[np.ndarray]] = []

        w_scale_ref = self.mania.width_for_note_height_scale

        for i in range(self.keys):
            cw = self.col_w[i]
            ref_w = int(round(w_scale_ref * self.scale)) if w_scale_ref > 0 else cw

            for part, target_list in (
                ("note", self.scaled_notes),
                ("head", self.scaled_heads),
                ("body", self.scaled_bodies),
            ):
                loaded = self.skin.get_note_image(i, part)
                assert loaded is not None
                img, _is_2x = loaded
                ih, iw = img.shape[:2]
                nh = max(2, int(round(ih * (ref_w / max(1, iw)))))
                if self.upside_down and part == "head":
                    flip = self.mania.note_flip_per_col.get(i, self.mania.note_flip_when_upside_down)
                    if flip:
                        img = cv2.flip(img, 0)
                resized = cv2.resize(img, (cw, nh), interpolation=cv2.INTER_AREA)
                target_list.append(resized)

            # Tail sprite (None when skin has no explicit NoteImageT / blank Percy tail!)
            tail_loaded = self.skin.get_note_image(i, "tail")
            if tail_loaded is not None:
                timg, _is_2x = tail_loaded
                ih, iw = timg.shape[:2]
                nh = max(2, int(round(ih * (ref_w / max(1, iw)))))
                if self.upside_down:
                    flip_t = self.mania.note_flip_t_per_col.get(i, self.mania.note_flip_when_upside_down)
                    if flip_t:
                        timg = cv2.flip(timg, 0)
                self.scaled_tails.append(cv2.resize(timg, (cw, nh), interpolation=cv2.INTER_AREA))
            else:
                self.scaled_tails.append(None)

            # Key receptors: exact LegacyKeyArea scaling (width=cw, height scaled by 768p tex_scale!)
            for pressed, target_list in ((False, self.scaled_keys_up), (True, self.scaled_keys_dn)):
                kimg, is_2x = self.skin.get_key_image(i, pressed)
                ih, _iw = kimg.shape[:2]
                s_h = self.tex_scale * (0.5 if is_2x else 1.0)
                nh = max(6, int(round(ih * s_h)))
                if self.upside_down:
                    kimg = cv2.flip(kimg, 0)
                resized = cv2.resize(kimg, (cw, nh), interpolation=cv2.INTER_AREA)
                target_list.append(resized)

            # StageLight: width=cw, height scaled by 768p tex_scale
            sl = self.skin.get_stage_element("light")
            if sl is not None:
                limg, is_2x = sl
                s_h = self.tex_scale * (0.5 if is_2x else 1.0)
                nh = max(12, int(round(limg.shape[0] * s_h)))
                if self.upside_down:
                    limg = cv2.flip(limg, 0)
                resized = cv2.resize(limg, (cw, nh), interpolation=cv2.INTER_AREA)
                tinted = _tint_bgra(resized, self.mania.colour_lights.get(i, (255, 255, 255, 220)))
                self.scaled_stage_lights.append(tinted)
            else:
                self.scaled_stage_lights.append(None)

        # Pre-scale LightingN / LightingL per column (zero per-frame cv2.resize!)
        raw_ln = self.skin.get_hit_explosion(is_hold=False)
        raw_ll = self.skin.get_hit_explosion(is_hold=True)
        min_cw_logical = min(self.mania.column_widths) if self.mania.column_widths else 30.0
        self.scaled_lighting_n: List[List[np.ndarray]] = [[] for _ in range(self.keys)]
        self.scaled_lighting_l: List[List[np.ndarray]] = [[] for _ in range(self.keys)]

        for col in range(self.keys):
            wn = self.mania.lighting_n_width[col] if col < len(self.mania.lighting_n_width) and self.mania.lighting_n_width[col] > 0 else min_cw_logical
            wl = self.mania.lighting_l_width[col] if col < len(self.mania.lighting_l_width) and self.mania.lighting_l_width[col] > 0 else min_cw_logical
            scale_n_factor = (wn / 30.0) * self.tex_scale
            scale_l_factor = (wl / 30.0) * self.tex_scale
            for img, is_2x in raw_ln:
                s = scale_n_factor * (0.5 if is_2x else 1.0)
                nw = max(4, int(round(img.shape[1] * s)))
                nh = max(4, int(round(img.shape[0] * s)))
                self.scaled_lighting_n[col].append(cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA))
            for img, is_2x in raw_ll:
                s = scale_l_factor * (0.5 if is_2x else 1.0)
                nw = max(4, int(round(img.shape[1] * s)))
                nh = max(4, int(round(img.shape[0] * s)))
                self.scaled_lighting_l[col].append(cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA))

        # Pre-scale judgement sprites ONCE at native tex_scale + quantized pop scales
        raw_judges = {j: self.skin.get_judgement_frames(j) for j in ("300g", "300", "200", "100", "50", "miss")}
        self.judgement_frames = raw_judges
        self._scaled_judgement_cache: Dict[Tuple[str, int, int], np.ndarray] = {}
        pop_steps = [85, 90, 95, 100, 105, 110]
        for jkey, frames in raw_judges.items():
            for f_idx, (jimg, is_2x) in enumerate(frames):
                base_s = self.tex_scale * (0.5 if is_2x else 1.0) * 0.92
                for p_pct in pop_steps:
                    s = base_s * (p_pct / 100.0)
                    nw = max(4, int(round(jimg.shape[1] * s)))
                    nh = max(4, int(round(jimg.shape[0] * s)))
                    self._scaled_judgement_cache[(jkey, f_idx, p_pct)] = cv2.resize(jimg, (nw, nh), interpolation=cv2.INTER_AREA)

        # Pre-warm digit sprite caches for all HUD & ranking scales (thread-safe!)
        self._digit_cache: Dict[Tuple[str, bool, int], np.ndarray] = {}
        self._digit_ref: Dict[bool, Tuple[int, bool]] = {}
        for is_c in (False, True):
            r_img, r_2x = self.skin.get_score_glyph("0", is_combo=is_c)
            self._digit_ref[is_c] = (max(1, r_img.shape[0]), r_2x)

        combo_hs = [int(round(34 * self.scale * (1.0 + 0.04 * k))) for k in range(5)]
        score_hs = [int(round(30 * self.scale)), int(round(19 * self.scale)), int(round(22 * self.scale)), int(round(26 * self.scale))]
        for ch in "0123456789.,%x":
            for h_px in combo_hs:
                self._get_scaled_digit(ch, True, h_px)
            for h_px in score_hs:
                self._get_scaled_digit(ch, False, h_px)

    def _get_scaled_digit(self, ch: str, is_combo: bool, target_h: int) -> np.ndarray:
        """Uniform aspect-preserving scaling relative to '0' glyph height (never stretches '.', ',', '%', 'x'!)."""
        key = (ch, is_combo, target_h)
        if key in self._digit_cache:
            return self._digit_cache[key]
        img, ch_2x = self.skin.get_score_glyph(ch, is_combo=is_combo)
        ref_h, ref_2x = self._digit_ref[is_combo]
        scale_u = (target_h / float(ref_h)) * ((0.5 if ch_2x else 1.0) / (0.5 if ref_2x else 1.0))
        nw = max(2, int(round(img.shape[1] * scale_u)))
        nh = max(2, int(round(img.shape[0] * scale_u)))
        res = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        self._digit_cache[key] = res
        return res

    def _draw_sprite_text(
        self,
        frame: np.ndarray,
        text: str,
        x: int,
        y: int,
        target_h: int,
        align: str = "left",
        is_combo: bool = False,
        opacity: float = 1.0,
    ) -> int:
        glyphs = [self._get_scaled_digit(c, is_combo, target_h) for c in text]
        overlap_px = int(round((self.skin.combo_overlap if is_combo else self.skin.score_overlap) * self.tex_scale))
        total_w = sum(g.shape[1] for g in glyphs) - overlap_px * max(0, len(glyphs) - 1)
        if align == "right":
            cx = x - total_w
        elif align == "center":
            cx = x - total_w // 2
        else:
            cx = x

        # Align all glyphs cleanly along bottom baseline so '.' and ',' sit at the bottom!
        baseline_y = y + target_h // 2
        for g in glyphs:
            gy = baseline_y - g.shape[0]
            _alpha_blit(frame, g, cx, gy, opacity=opacity)
            cx += g.shape[1] - overlap_px
        return total_w

    # ------------------------------------------------------------------
    # Gameplay Frame Rendering
    # ------------------------------------------------------------------

    def _note_screen_y(self, obj_pos: float, cur_pos: float) -> float:
        delta_logical = obj_pos - cur_pos
        if self.upside_down:
            return self.hit_y + delta_logical * self.scale
        return self.hit_y - delta_logical * self.scale

    def render_gameplay_frame(self, time_ms: float) -> np.ndarray:
        frame = self.gameplay_base.copy()
        state = self.sim.state_at(time_ms)
        cur_pos = self.scroll.pos_at(time_ms)
        key_mask = state["key_mask"]

        # 1. Measure barlines (O(log N) bisect window)
        if self.mania.barline_height > 0.01 and self.barline_times:
            br, bg_c, bb, ba = self.mania.colour_barline
            bh = max(1, int(round(self.mania.barline_height * self.scale)))
            b_lo = bisect.bisect_left(self.barline_pos, cur_pos - 20)
            b_hi = bisect.bisect_right(self.barline_pos, cur_pos + 500)
            for bpos in self.barline_pos[b_lo:b_hi]:
                by = self._note_screen_y(bpos, cur_pos)
                if -20 <= by <= self.H + 20:
                    if (not self.upside_down and by <= self.hit_y) or (self.upside_down and by >= self.hit_y):
                        _fill_rect_alpha(
                            frame,
                            self.stage_left_x,
                            int(by) - bh // 2,
                            self.stage_right_x,
                            int(by) + max(1, bh - bh // 2),
                            (bb, bg_c, br),
                            (ba / 255.0) * 0.45,
                        )

        # 2. StageLight (column key press beams)
        for col in range(self.keys):
            slight = self.scaled_stage_lights[col]
            if slight is None:
                continue
            pressed = bool(key_mask & (1 << col))
            alpha = 0.0
            if pressed:
                alpha = 0.92
            else:
                last_rel = self.sim.last_key_press_time(col, time_ms)
                if last_rel is not None:
                    age = time_ms - last_rel
                    if 0.0 <= age < 140.0:
                        alpha = 0.92 * (1.0 - age / 140.0)
            if alpha > 0.01:
                lh = slight.shape[0]
                ly = self.light_y if self.upside_down else (self.light_y - lh)
                _alpha_blit_additive(frame, slight, self.col_x[col], ly, opacity=alpha)

        def _draw_receptors() -> None:
            for col in range(self.keys):
                pressed = bool(key_mask & (1 << col))
                kimg = self.scaled_keys_dn[col] if pressed else self.scaled_keys_up[col]
                ky = 0 if self.upside_down else (self.H - kimg.shape[0])
                _alpha_blit(frame, kimg, self.col_x[col], ky)

        if self.mania.keys_under_notes:
            _draw_receptors()

        show_keys = self.on_lane_key_cfg.get("enabled")
        below_notes = self.on_lane_key_cfg.get("below_notes", False)
        if show_keys and below_notes:
            self._render_on_lane_key_overlay(frame, time_ms, cur_pos)

        # 3. Notes & Hold Notes (LNs) using O(log N) bisect bounds
        has_hd = bool(self.replay.mods & (1 << 3))
        has_fi = bool(self.replay.mods & (1 << 20))
        has_fl = bool(self.replay.mods & (1 << 10))

        margin = int(round(120 * self.scale))
        objs = self.sim.effective_objects
        obj_states = self.sim.object_states
        o_lo = bisect.bisect_left(self.obj_max_end_pos, cur_pos - 600) if self.sim.obj_prefix_max_end else 0
        o_hi = bisect.bisect_right(self.obj_start_pos, cur_pos + 600) if self.sim.obj_times else len(objs)

        for idx in range(o_lo, o_hi):
            obj = objs[idx]
            if self.obj_end_pos[idx] < cur_pos - 600:
                continue

            st = obj_states.get(obj.index)
            col = obj.column
            cx = self.col_x[col]

            if not obj.is_hold:
                if st and st.head_hit_time is not None and time_ms >= st.head_hit_time:
                    continue
                ny = self._note_screen_y(self.obj_start_pos[idx], cur_pos)
                if ny < -margin or ny > self.H + margin:
                    continue
                nimg = self.scaled_notes[col]
                nh = nimg.shape[0]
                draw_y = int(round(ny - nh)) if not self.upside_down else int(round(ny))
                _alpha_blit(frame, nimg, cx, draw_y)
            else:
                if st and st.tail_end_time is not None and time_ms >= st.tail_end_time and not st.dropped_early:
                    continue
                head_y = self._note_screen_y(self.obj_start_pos[idx], cur_pos)
                tail_y = self._note_screen_y(self.obj_end_pos[idx], cur_pos)

                actively_held = (
                    st is not None
                    and st.head_hit_time is not None
                    and time_ms >= st.head_hit_time
                    and bool(key_mask & (1 << col))
                    and (st.tail_end_time is None or time_ms < st.tail_end_time)
                )
                dimmed_ln = (
                    st is not None
                    and (
                        (st.head_missed and time_ms > obj.time + self.sim.windows.w_50)
                        or (st.dropped_early and st.head_hit_time is not None
                            and time_ms >= st.head_hit_time and not actively_held)
                    )
                )
                ln_opacity = 0.42 if dimmed_ln else 1.0

                if actively_held:
                    head_y = float(self.hit_y)
                    if (not self.upside_down and tail_y >= head_y) or (self.upside_down and tail_y <= head_y):
                        continue

                y_top = min(head_y, tail_y)
                y_bot = max(head_y, tail_y)
                if y_bot < -margin or y_top > self.H + margin:
                    continue

                himg = self.scaled_heads[col]
                bimg = self.scaled_bodies[col]
                timg = self.scaled_tails[col]
                hh = himg.shape[0]
                th = timg.shape[0] if timg is not None else 0

                # Exact osu!stable LN body bounds anchored between tail & head center
                if not self.upside_down:
                    raw_top = tail_y + (th * 0.5 if timg is not None else 0.0)
                    raw_bot = head_y - hh * 0.5
                else:
                    raw_top = head_y + hh * 0.5
                    raw_bot = tail_y - (th * 0.5 if timg is not None else 0.0)

                clip_top = int(round(max(0.0, raw_top)))
                clip_bot = int(round(min(float(self.H), raw_bot)))

                if clip_bot > clip_top:
                    bstyle = self.mania.note_body_styles.get(col, self.mania.note_body_style)
                    bh_src = bimg.shape[0]
                    if bstyle == 0:
                        raw_span = max(1.0, raw_bot - raw_top)
                        sy1 = max(0, min(bh_src - 1, int(math.floor(((clip_top - raw_top) / raw_span) * bh_src))))
                        sy2 = max(sy1 + 1, min(bh_src, int(math.ceil(((clip_bot - raw_top) / raw_span) * bh_src))))
                        src_slice = bimg[sy1:sy2]
                        stretched = cv2.resize(src_slice, (self.col_w[col], clip_bot - clip_top), interpolation=cv2.INTER_LINEAR)
                        _alpha_blit(frame, stretched, cx, clip_top, opacity=ln_opacity)
                    else:
                        # Stable phase-locked tiling so body never jumps/swims at screen top!
                        anchor = raw_bot
                        y_cur = clip_top
                        while y_cur < clip_bot:
                            phase = int(round(y_cur - anchor)) % bh_src
                            take = min(bh_src - phase, clip_bot - y_cur)
                            _alpha_blit(frame, bimg[phase : phase + take], cx, y_cur, opacity=ln_opacity)
                            y_cur += take

                # Draw Tail ONLY if skin explicitly provides a non-blank NoteImageT!
                if timg is not None and -th <= tail_y <= self.H + th:
                    if not self.upside_down:
                        ty_draw = int(round(tail_y))
                        if ty_draw + th > int(round(head_y)):
                            vis_h = max(0, int(round(head_y)) - ty_draw)
                            if vis_h > 0:
                                _alpha_blit(frame, timg[:vis_h], cx, ty_draw, opacity=ln_opacity)
                        else:
                            _alpha_blit(frame, timg, cx, ty_draw, opacity=ln_opacity)
                    else:
                        ty_draw = int(round(tail_y - th))
                        if ty_draw < int(round(head_y)):
                            cut = int(round(head_y)) - ty_draw
                            if cut < th:
                                _alpha_blit(frame, timg[cut:], cx, ty_draw + cut, opacity=ln_opacity)
                        else:
                            _alpha_blit(frame, timg, cx, ty_draw, opacity=ln_opacity)

                # Head cap (clipped cleanly against tail_y if holding an almost-finished LN!)
                if -hh <= head_y <= self.H + hh:
                    if not self.upside_down:
                        hy_draw = int(round(head_y - hh))
                        if actively_held and tail_y > hy_draw:
                            cut = int(round(tail_y)) - hy_draw
                            if 0 <= cut < hh:
                                _alpha_blit(frame, himg[cut:], cx, hy_draw + cut, opacity=ln_opacity)
                        else:
                            _alpha_blit(frame, himg, cx, hy_draw, opacity=ln_opacity)
                    else:
                        hy_draw = int(round(head_y))
                        if actively_held and tail_y < hy_draw + hh:
                            vis_h = max(0, int(round(tail_y)) - hy_draw)
                            if vis_h > 0:
                                _alpha_blit(frame, himg[:vis_h], cx, hy_draw, opacity=ln_opacity)
                        else:
                            _alpha_blit(frame, himg, cx, hy_draw, opacity=ln_opacity)

        # 4. Visual Mods (HD / FI / FL) vectorized
        if has_hd or has_fi or has_fl:
            self._apply_visual_mods(frame, has_hd, has_fi, has_fl)

        # 5. On-lane Key Visualizer overlay (drawn on exact beatmap timeline, after visual mods)
        if show_keys and not below_notes:
            self._render_on_lane_key_overlay(frame, time_ms, cur_pos)

        if not self.mania.keys_under_notes:
            _draw_receptors()

        # 6. Pre-scaled Hit Lighting Explosions (zero per-frame resize!)
        for col, exp in state["col_explosions"].items():
            age = exp["age_ms"]
            dur = 260.0
            if age > dur or col >= self.keys:
                continue
            frames = self.scaled_lighting_l[col] if exp["is_hold"] else self.scaled_lighting_n[col]
            if not frames:
                continue
            t_norm = age / dur
            f_idx = min(len(frames) - 1, int(t_norm * len(frames)))
            limg = frames[f_idx]
            alpha = (1.0 - t_norm) ** 1.3
            cx_mid = self.col_x[col] + self.col_w[col] // 2
            _alpha_blit_additive(frame, limg, cx_mid - limg.shape[1] // 2, self.hit_y - limg.shape[0] // 2, opacity=alpha)

        # 7. Native HUD
        self._render_native_hud(frame, time_ms, state)

        return frame

    def _render_on_lane_key_overlay(self, frame: np.ndarray, time_ms: float, cur_pos: float) -> None:
        """Render replay key press intervals & hit markers aligned directly onto the beatmap scroll timeline."""
        cfg = self.on_lane_key_cfg
        opacity = max(0.05, min(1.0, float(cfg.get("lane_opacity", 0.45))))
        hex_color = str(cfg.get("lane_color", "#00E5FF")).lstrip("#")
        try:
            cr = int(hex_color[0:2], 16)
            cg = int(hex_color[2:4], 16)
            cb = int(hex_color[4:6], 16)
        except Exception:
            cr, cg, cb = 0, 229, 255
        show_markers = bool(cfg.get("show_hit_markers", True))
        bar_style = str(cfg.get("bar_style", "filled")).lower()
        bw = max(1, int(round(float(cfg.get("border_width", 2)) * (self.H / 1080.0))))
        width = min(100, max(5, float(cfg.get("bar_width", 75)))) / 100
        press = _key_edge_px(cfg.get("press_thickness", 2), self.H / 1080)
        release = _key_edge_px(cfg.get("release_thickness", 2), self.H / 1080)
        press_color = tuple(round(c * 0.7) for c in (cb, cg, cr))
        release_color = tuple((c + 255) // 2 for c in (cb, cg, cr))

        # Search by distance, since a low inherited SV can keep notes visible
        # for much longer than a fixed time window.
        lower = cur_pos - 500
        upper = cur_pos + 500

        if self.sim.key_intervals:
            lo = bisect.bisect_left(self.iv_max_end_pos, lower)
            hi = bisect.bisect_right(self.iv_start_pos, upper)
            for idx in range(lo, hi):
                iv = self.sim.key_intervals[idx]
                if self.iv_end_pos[idx] < lower:
                    continue
                col = iv.column
                if col < 0 or col >= self.keys:
                    continue
                y_start = self._note_screen_y(self.iv_start_pos[idx], cur_pos)
                y_end = self._note_screen_y(self.iv_end_pos[idx], cur_pos)
                raw_top = min(y_start, y_end)
                raw_bot = max(y_start, y_end)
                if raw_bot < 0.0 or raw_top > float(self.H):
                    continue
                yt = max(0, int(round(raw_top)))
                yb = min(self.H, int(round(raw_bot)))
                if yb <= yt:
                    if raw_top < float(self.H):
                        yb = min(self.H, yt + max(2, bw if bar_style == "hollow" else 2))
                    else:
                        continue
                    if yb <= yt:
                        continue
                bar_w = max(1, round(self.col_w[col] * width))
                x1 = self.col_x[col] + (self.col_w[col] - bar_w) // 2
                x2 = x1 + bar_w

                if bar_style == "hollow":
                    draw_top = raw_top >= 0.0
                    draw_bot = raw_bot <= float(self.H)
                    if (yb - yt) <= bw * (int(draw_top) + int(draw_bot)) or (x2 - x1) <= 2 * bw:
                        _fill_rect_alpha(frame, x1, yt, x2, yb, (cb, cg, cr), opacity)
                    else:
                        vy1 = yt + bw if draw_top else yt
                        vy2 = yb - bw if draw_bot else yb
                        if draw_top:
                            _fill_rect_alpha(frame, x1, yt, x2, yt + bw, (cb, cg, cr), opacity)
                        if draw_bot:
                            _fill_rect_alpha(frame, x1, yb - bw, x2, yb, (cb, cg, cr), opacity)
                        if vy2 > vy1:
                            _fill_rect_alpha(frame, x1, vy1, x1 + bw, vy2, (cb, cg, cr), opacity)
                            _fill_rect_alpha(frame, x2 - bw, vy1, x2, vy2, (cb, cg, cr), opacity)
                else:
                    _fill_rect_alpha(frame, x1, yt, x2, yb, (cb, cg, cr), opacity)

                # Keep each edge anchored to its actual timestamp when clipped or inverted.
                for y, size, color in ((y_start, press, press_color), (y_end, release, release_color)):
                    if size and 0 <= y <= self.H:
                        top = yt if y == raw_top else max(yt, yb - size)
                        _fill_rect_alpha(frame, x1, top, x2, min(top + size, yb), color, min(1.0, opacity + 0.30))

        if show_markers and self._onlane_marker_positions:
            j_colors = {
                "300g": (255, 240, 120),
                "300": (60, 215, 255),
                "200": (90, 235, 130),
                "100": (255, 180, 70),
                "50": (210, 110, 235),
                "miss": (70, 70, 255),
            }
            lo_m = bisect.bisect_left(self._onlane_marker_positions, lower)
            hi_m = bisect.bisect_right(self._onlane_marker_positions, upper)
            mh = max(2, int(round(2.0 * self.scale)))
            half_top = mh // 2
            half_bot = max(1, mh - half_top)
            for _tm, pos_m, col, jud in self._onlane_markers[lo_m:hi_m]:
                if col < 0 or col >= self.keys:
                    continue
                ym = int(round(self._note_screen_y(pos_m, cur_pos)))
                if -mh <= ym <= self.H + mh:
                    mt = max(0, ym - half_top)
                    mb = min(self.H, ym + half_bot)
                    if mb > mt:
                        bgr = j_colors.get(jud, (255, 255, 255))
                        _fill_rect_alpha(
                            frame,
                            self.col_x[col] + 2,
                            mt,
                            self.col_x[col] + self.col_w[col] - 2,
                            mb,
                            bgr,
                            min(1.0, opacity + 0.40),
                        )

    def _apply_visual_mods(self, frame: np.ndarray, has_hd: bool, has_fi: bool, has_fl: bool) -> None:
        travel = self.H - self.hit_y if self.upside_down else self.hit_y
        if self.upside_down:
            frame = frame[::-1]
        x1, x2 = self.stage_left_x, self.stage_right_x
        if has_hd and self._hd_ramp is not None:
            y0 = travel - self._hd_ramp.shape[0]
            frame[y0 : travel, x1:x2] = (frame[y0 : travel, x1:x2].astype(np.float32) * self._hd_ramp).astype(np.uint8)
        if has_fi and self._fi_ramp is not None:
            ch = self._fi_ramp.shape[0]
            frame[0:ch, x1:x2] = (frame[0:ch, x1:x2].astype(np.float32) * self._fi_ramp).astype(np.uint8)
        if has_fl and self._fl_ramp is not None:
            frame[0 : travel, x1:x2] = (frame[0 : travel, x1:x2].astype(np.float32) * self._fl_ramp).astype(np.uint8)

    def _render_native_hud(self, frame: np.ndarray, time_ms: float, state: Dict[str, Any]) -> None:
        # 1. Combo (quantized pop scale for lock-free cache hits!)
        combo = state["combo"]
        if combo > 0:
            pop = 1.0
            if state["last_judgement"] is not None:
                age = state["last_judgement"]["age_ms"]
                if 0.0 <= age < 110.0:
                    pop = 1.0 + 0.16 * (1.0 - age / 110.0)
            pop_q = round((pop - 1.0) / 0.04) * 0.04 + 1.0
            combo_h = int(round(34 * self.scale * pop_q))
            self._draw_sprite_text(
                frame,
                str(combo),
                self.stage_center_x,
                self.combo_y,
                combo_h,
                align="center",
                is_combo=True,
                opacity=0.96,
            )

        # 2. Judgement sprite (pre-scaled cache!)
        lj = state["last_judgement"]
        if lj is not None and 0.0 <= lj["age_ms"] <= 480.0:
            age = lj["age_ms"]
            jkey = lj["judgement"]
            jframes = self.judgement_frames.get(jkey, [])
            if jframes:
                fps = self.skin.animation_framerate if self.skin.animation_framerate > 0 else 60
                f_idx = int((age / 1000.0) * fps) % len(jframes)
                if age < 55.0:
                    j_scale = 0.85 + 0.25 * (age / 55.0)
                elif age < 110.0:
                    j_scale = 1.10 - 0.10 * ((age - 55.0) / 55.0)
                else:
                    j_scale = 1.0
                p_pct = min(110, max(85, int(round(j_scale * 20.0) * 5)))
                j_alpha = 1.0 if age < 260.0 else max(0.0, 1.0 - (age - 260.0) / 220.0)
                jimg = self._scaled_judgement_cache.get((jkey, f_idx, p_pct))
                if jimg is not None:
                    _alpha_blit(frame, jimg, self.stage_center_x - jimg.shape[1] // 2, self.score_y - jimg.shape[0] // 2, opacity=j_alpha)

        # 3. Top-right Score
        pad_r = int(round(10 * self.scale))
        score_h = int(round(30 * self.scale))
        score_y = int(round(20 * self.scale))
        self._draw_sprite_text(frame, f"{int(state['score']):08d}", self.W - pad_r, score_y, score_h, align="right", is_combo=False)

        # 4. Top-right Accuracy
        acc_h = int(round(19 * self.scale))
        acc_y = int(round(48 * self.scale))
        acc_w = self._draw_sprite_text(frame, f"{state['accuracy']:.2f}%", self.W - pad_r, acc_y, acc_h, align="right", is_combo=False)

        # 5. Song Progress Pie
        pie_r = max(6, int(round(10.5 * self.scale)))
        pie_cx = self.W - pad_r - acc_w - int(round(16 * self.scale))
        pie_cy = acc_y
        total_span = max(1.0, self.beatmap.last_object_time - self.beatmap.first_object_time)
        prog = max(0.0, min(1.0, (time_ms - self.beatmap.first_object_time) / total_span))
        cv2.circle(frame, (pie_cx, pie_cy), pie_r, (30, 30, 36), -1, cv2.LINE_AA)
        if prog > 0.002:
            cv2.ellipse(frame, (pie_cx, pie_cy), (pie_r - 1, pie_r - 1), -90, 0, int(round(360.0 * prog)), (235, 240, 248), -1, cv2.LINE_AA)
        cv2.circle(frame, (pie_cx, pie_cy), pie_r, (245, 248, 255), max(1, int(round(1.3 * self.scale))), cv2.LINE_AA)

        # 6. Native osu!mania Vertical HP Bar
        if self.native_opts.get("show_hp_bar", True):
            hp = max(0.0, min(1.0, float(state["hp"])))
            bar_w = max(5, int(round(8 * self.scale)))
            bar_h = int(round(270 * self.scale))
            bar_x = self.stage_right_x + int(round(10 * self.scale))
            bar_y2 = self.H - int(round(24 * self.scale))
            bar_y1 = bar_y2 - bar_h
            _fill_rect_alpha(frame, bar_x, bar_y1, bar_x + bar_w, bar_y2, (16, 18, 24), 0.72)
            fill_h = int(round(bar_h * hp))
            if fill_h > 0:
                hp_bgr = (235, 215, 90) if hp > 0.5 else ((60, 200, 255) if hp > 0.25 else (70, 70, 245))
                _fill_rect_alpha(frame, bar_x + 1, bar_y2 - fill_h, bar_x + bar_w - 1, bar_y2, hp_bgr, 0.92)
            cv2.rectangle(frame, (bar_x, bar_y1), (bar_x + bar_w, bar_y2), (210, 220, 235), 1, cv2.LINE_AA)

        # 7. Native osu!stable Hit Error Bar
        if self.native_opts.get("show_hit_error_bar", True):
            self._render_native_hit_error_bar(frame, state["recent_errors"])

    def _render_native_hit_error_bar(self, frame: np.ndarray, recent_errors: List[Dict[str, Any]]) -> None:
        cx = self.W // 2
        cy = self.H - int(round(14 * self.scale))
        bar_half_w = int(round(115 * self.scale))
        bar_h = max(3, int(round(4.5 * self.scale)))
        w_max_ms = max(120.0, self.sim.windows.w_50)

        def ms_to_px(ms: float) -> int:
            return int(round((ms / w_max_ms) * bar_half_w))

        zones = [
            (self.sim.windows.w_50, (70, 145, 225)),
            (self.sim.windows.w_100, (90, 215, 110)),
            (self.sim.windows.w_300, (245, 195, 70)),
            (self.sim.windows.w_max, (255, 255, 255)),
        ]
        for w_ms, bgr in zones:
            hw = ms_to_px(w_ms)
            _fill_rect_alpha(frame, cx - hw, cy - bar_h // 2, cx + hw, cy + max(1, bar_h // 2), bgr, 0.72)

        tick_h = int(round(9 * self.scale))
        _fill_rect_alpha(frame, cx - 1, cy - tick_h, cx + 1, cy + tick_h, (255, 255, 255), 0.95)

        j_bgr = {
            "300g": (255, 255, 255),
            "300": (245, 200, 75),
            "200": (105, 235, 125),
            "100": (80, 190, 250),
            "50": (220, 130, 240),
        }
        avg_sum = 0.0
        avg_n = 0
        for item in recent_errors:
            age = item["age_ms"]
            alpha = max(0.0, min(0.95, 1.0 - age / 4500.0))
            dx = max(-bar_half_w, min(bar_half_w, ms_to_px(item["offset"])))
            bgr = j_bgr.get(item["judgement"], (255, 255, 255))
            _fill_rect_alpha(frame, cx + dx - 1, cy - tick_h + 2, cx + dx + 1, cy + tick_h - 2, bgr, alpha)
            avg_sum += item["offset"]
            avg_n += 1

        if avg_n > 0:
            mean_dx = max(-bar_half_w, min(bar_half_w, ms_to_px(avg_sum / avg_n)))
            mx = cx + mean_dx
            tri_y = cy - tick_h - int(round(2 * self.scale))
            tri_sz = max(3, int(round(4.5 * self.scale)))
            pts = np.array([[mx, tri_y], [mx - tri_sz, tri_y - tri_sz], [mx + tri_sz, tri_y - tri_sz]], dtype=np.int32)
            cv2.fillPoly(frame, [pts], (255, 255, 255), cv2.LINE_AA)

    # ------------------------------------------------------------------
    # Native osu!stable Result (Ranking) Screen (768p uniform skin scaling)
    # ------------------------------------------------------------------

    def _build_result_screen_canvas(self) -> np.ndarray:
        frame = self._build_background(bg_dim=45.0, bg_blur=2.0)

        header_h = int(round(62 * self.scale))
        _fill_rect_alpha(frame, 0, 0, self.W, header_h, (12, 14, 18), 0.88)
        _fill_rect_alpha(frame, 0, header_h - 2, self.W, header_h, (190, 200, 220), 0.35)

        pil_overlay = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(pil_overlay)
        f_title = self._pil_font(int(round(22 * self.scale)), bold=True)
        f_sub = self._pil_font(int(round(13.5 * self.scale)), bold=False)
        f_label = self._pil_font(int(round(12.5 * self.scale)), bold=True)

        pad_l = int(round(18 * self.scale))
        title_str = f"{self.beatmap.display_artist} - {self.beatmap.display_title} [{self.beatmap.version}]"
        draw.text((pad_l, int(round(7 * self.scale))), title_str, font=f_title, fill=(255, 255, 255, 255))
        draw.text((pad_l, int(round(33 * self.scale))), f"Beatmap by {self.beatmap.creator}", font=f_sub, fill=(215, 222, 235, 235))
        draw.text((pad_l, int(round(47 * self.scale))), f"Played by {self.replay.username} on {self.replay.timestamp or 'osu!mania'}", font=f_sub, fill=(185, 195, 212, 225))

        r_title = self.skin.get_ranking_asset("ranking-title")
        if r_title is not None:
            rt_img, is_2x = r_title
            s = self.tex_scale * (0.5 if is_2x else 1.0)
            nw, nh = max(8, int(round(rt_img.shape[1] * s))), max(8, int(round(rt_img.shape[0] * s)))
            rt_res = cv2.resize(rt_img, (nw, nh), interpolation=cv2.INTER_AREA)
            _alpha_blit(frame, rt_res, self.W - nw - int(round(16 * self.scale)), int(round(6 * self.scale)))
        else:
            f_rank = self._pil_font(int(round(34 * self.scale)), bold=True)
            bbox = draw.textbbox((0, 0), "Ranking", font=f_rank)
            tw = bbox[2] - bbox[0]
            draw.text((self.W - tw - int(round(20 * self.scale)), int(round(12 * self.scale))), "Ranking", font=f_rank, fill=(255, 255, 255, 235))

        px_x = int(round(self.origin_x + 12 * self.scale))
        px_y = int(round(76 * self.scale))
        panel_w = int(round(340 * self.scale))
        panel_h = int(round(355 * self.scale))

        r_panel = self.skin.get_ranking_asset("ranking-panel")
        if r_panel is not None:
            rp_img, is_2x = r_panel
            s = self.tex_scale * (0.5 if is_2x else 1.0)
            nw, nh = max(16, int(round(rp_img.shape[1] * s))), max(16, int(round(rp_img.shape[0] * s)))
            rp_res = cv2.resize(rp_img, (nw, nh), interpolation=cv2.INTER_AREA)
            _alpha_blit(frame, rp_res, px_x, px_y)
        else:
            draw.rounded_rectangle(
                [px_x, px_y, px_x + panel_w, px_y + panel_h],
                radius=int(round(10 * self.scale)),
                fill=(18, 22, 32, 205),
                outline=(135, 165, 215, 140),
                width=max(1, int(round(1.5 * self.scale))),
            )
            draw.rounded_rectangle(
                [px_x + int(round(12 * self.scale)), px_y + int(round(12 * self.scale)), px_x + panel_w - int(round(12 * self.scale)), px_y + int(round(62 * self.scale))],
                radius=int(round(6 * self.scale)),
                fill=(30, 38, 56, 215),
            )
            draw.text((px_x + int(round(22 * self.scale)), px_y + int(round(28 * self.scale))), "SCORE", font=f_label, fill=(180, 198, 230, 220))

        _alpha_blit(frame, cv2.cvtColor(np.array(pil_overlay, dtype=np.uint8), cv2.COLOR_RGBA2BGRA), 0, 0)

        score_val = self.replay.score if self.replay.score > 0 else self.sim.final_score
        self._draw_sprite_text(
            frame,
            f"{score_val:08d}",
            px_x + panel_w - int(round(24 * self.scale)),
            px_y + int(round(37 * self.scale)),
            int(round(30 * self.scale)),
            align="right",
        )

        counts = {
            "300": self.replay.count_300 if self.replay.score > 0 else self.sim.final_counts["300"],
            "300g": self.replay.count_geki if self.replay.score > 0 else self.sim.final_counts["geki"],
            "100": self.replay.count_100 if self.replay.score > 0 else self.sim.final_counts["100"],
            "200": self.replay.count_katu if self.replay.score > 0 else self.sim.final_counts["katu"],
            "50": self.replay.count_50 if self.replay.score > 0 else self.sim.final_counts["50"],
            "miss": self.replay.count_miss if self.replay.score > 0 else self.sim.final_counts["miss"],
        }
        grid = [
            ("300", 0, 0), ("300g", 1, 0),
            ("100", 0, 1), ("200", 1, 1),
            ("50", 0, 2), ("miss", 1, 2),
        ]
        for jkey, gx, gy in grid:
            cell_x = px_x + int(round((22 + gx * 160) * self.scale))
            cell_y = px_y + int(round((98 + gy * 46) * self.scale))
            jframes = self.judgement_frames.get(jkey, [])
            if jframes:
                jimg, _ = jframes[0]
                target_h = int(round(24 * self.scale))
                nw = max(6, int(round(jimg.shape[1] * (target_h / max(1, jimg.shape[0])))))
                max_w = int(round(68 * self.scale))
                if nw > max_w:
                    target_h = max(6, int(round(target_h * (max_w / nw))))
                    nw = max_w
                res = cv2.resize(jimg, (nw, target_h), interpolation=cv2.INTER_AREA)
                _alpha_blit(frame, res, cell_x, cell_y - target_h // 2)
            self._draw_sprite_text(
                frame,
                f"{counts[jkey]}x",
                cell_x + int(round(74 * self.scale)),
                cell_y,
                int(round(22 * self.scale)),
                align="left",
            )

        row_y = px_y + int(round(248 * self.scale))
        pil2 = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d2 = ImageDraw.Draw(pil2)
        d2.text((px_x + int(round(22 * self.scale)), row_y - int(round(22 * self.scale))), "COMBO", font=f_label, fill=(180, 198, 230, 220))
        d2.text((px_x + int(round(182 * self.scale)), row_y - int(round(22 * self.scale))), "ACCURACY", font=f_label, fill=(180, 198, 230, 220))
        _alpha_blit(frame, cv2.cvtColor(np.array(pil2, dtype=np.uint8), cv2.COLOR_RGBA2BGRA), 0, 0)

        max_combo = self.replay.max_combo if self.replay.max_combo > 0 else self.sim.final_max_combo
        final_acc = self.replay.accuracy if self.replay.score > 0 else self.sim.final_accuracy
        self._draw_sprite_text(frame, f"{max_combo}x", px_x + int(round(22 * self.scale)), row_y + int(round(10 * self.scale)), int(round(26 * self.scale)), align="left")
        self._draw_sprite_text(frame, f"{final_acc:.2f}%", px_x + int(round(182 * self.scale)), row_y + int(round(10 * self.scale)), int(round(26 * self.scale)), align="left")

        gx1 = px_x + int(round(18 * self.scale))
        gy1 = px_y + int(round(284 * self.scale))
        gx2 = px_x + panel_w - int(round(18 * self.scale))
        gy2 = px_y + panel_h - int(round(14 * self.scale))
        _fill_rect_alpha(frame, gx1, gy1, gx2, gy2, (14, 18, 26), 0.82)
        cv2.rectangle(frame, (gx1, gy1), (gx2, gy2), (100, 125, 165), 1, cv2.LINE_AA)
        curve = self.replay.life_bar if len(self.replay.life_bar) >= 2 else self.sim.hp_curve
        if len(curve) >= 2:
            t_min = curve[0][0]
            t_max = max(t_min + 1.0, curve[-1][0])
            pts = []
            for t, hp_v in curve:
                fx = gx1 + int(round(((t - t_min) / (t_max - t_min)) * (gx2 - gx1)))
                fy = gy2 - int(round(max(0.0, min(1.0, hp_v)) * (gy2 - gy1 - 4))) - 2
                pts.append([fx, fy])
            pts_arr = np.array(pts, dtype=np.int32)
            poly = np.vstack([[[gx1, gy2]], pts_arr, [[gx2, gy2]]])
            overlay_g = frame.copy()
            cv2.fillPoly(overlay_g, [poly], (190, 175, 80))
            frame[gy1:gy2, gx1:gx2] = cv2.addWeighted(overlay_g[gy1:gy2, gx1:gx2], 0.28, frame[gy1:gy2, gx1:gx2], 0.72, 0)
            cv2.polylines(frame, [pts_arr], False, (240, 220, 105), max(1, int(round(1.6 * self.scale))), cv2.LINE_AA)

        grade = self.replay.grade if self.replay.score > 0 else self.sim.final_grade
        g_img, g_2x = self.skin.get_grade_image(grade, small=False)
        if g_img is not None:
            s_g = self.tex_scale * (0.5 if g_2x else 1.0)
            grade_w = max(16, int(round(g_img.shape[1] * s_g)))
            grade_h = max(16, int(round(g_img.shape[0] * s_g)))
            # Clamp max height cleanly so huge custom grade textures fit 480p panel
            max_gh = int(round(230 * self.scale))
            if grade_h > max_gh:
                grade_w = max(16, int(round(grade_w * (max_gh / grade_h))))
                grade_h = max_gh
            g_res = cv2.resize(g_img, (grade_w, grade_h), interpolation=cv2.INTER_AREA)
            grade_cx = int(round(self.origin_x + 505 * self.scale))
            grade_cy = int(round(225 * self.scale))
            _alpha_blit(frame, g_res, grade_cx - grade_w // 2, grade_cy - grade_h // 2)
        else:
            grade_cx = int(round(self.origin_x + 505 * self.scale))
            grade_cy = int(round(225 * self.scale))
            grade_h = int(round(200 * self.scale))

        mods = decode_mods(self.replay.mods)
        if mods:
            m_h = int(round(36 * self.scale))
            spacing = int(round(40 * self.scale))
            start_mx = grade_cx - (len(mods) * spacing) // 2 + spacing // 2
            my = grade_cy + grade_h // 2 + int(round(28 * self.scale))
            for idx_m, m in enumerate(mods):
                m_img, _ = self.skin.get_mod_icon(m["icon"], m["short"], use_skin=True)
                mw = max(12, int(round(m_img.shape[1] * (m_h / max(1, m_img.shape[0])))))
                m_res = cv2.resize(m_img, (mw, m_h), interpolation=cv2.INTER_AREA)
                _alpha_blit(frame, m_res, start_mx + idx_m * spacing - mw // 2, my - m_h // 2)

        return frame

    def render_result_frame(self, transition_progress: float = 1.0) -> np.ndarray:
        if transition_progress >= 0.995:
            return self.result_base.copy()
        t = max(0.0, min(1.0, transition_progress))
        return ((self.result_base.astype(np.uint16) * int(round(t * 256.0))) >> 8).astype(np.uint8)

    def render_frame_at(
        self,
        timeline_ms: float,
        gameplay_end_ms: float,
        fade_in_ms: float = 600.0,
        fade_out_ms: float = 800.0,
        total_video_ms: Optional[float] = None,
        show_result_screen: bool = True,
    ) -> Tuple[np.ndarray, bool]:
        if show_result_screen and timeline_ms >= gameplay_end_ms:
            trans = min(1.0, (timeline_ms - gameplay_end_ms) / 500.0)
            frame = self.render_result_frame(trans)
            is_results = True
        else:
            frame = self.render_gameplay_frame(timeline_ms)
            is_results = False

        if fade_in_ms > 1.0:
            intro_start = max(
                -2000.0,
                self.beatmap.first_object_time - float(self.native_opts.get("intro_lead_sec", 1.2)) * 1000.0 * self.sim.clock_rate,
            )
            rel = timeline_ms - intro_start
            if 0.0 <= rel < fade_in_ms:
                a256 = int(round(max(0.0, min(1.0, rel / fade_in_ms)) * 256.0))
                frame = ((frame.astype(np.uint16) * a256) >> 8).astype(np.uint8)
            elif rel < 0.0:
                frame[:] = 0

        if total_video_ms is not None and fade_out_ms > 1.0:
            rem = total_video_ms - timeline_ms
            if rem < fade_out_ms:
                a256 = int(round(max(0.0, min(1.0, rem / fade_out_ms)) * 256.0))
                frame = ((frame.astype(np.uint16) * a256) >> 8).astype(np.uint8)

        return frame, is_results
