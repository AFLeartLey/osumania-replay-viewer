"""osu!stable skin.ini parser, @2x asset loader, and faithful procedural default skin fallback."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import find_fonts


def _parse_rgba(val: str, default: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    try:
        parts = [int(float(x.strip())) for x in val.split(",") if x.strip()]
        if len(parts) == 3:
            return (parts[0], parts[1], parts[2], 255)
        if len(parts) >= 4:
            return (parts[0], parts[1], parts[2], parts[3])
    except Exception:
        pass
    return default


def _parse_float_list(val: str) -> List[float]:
    out = []
    for x in val.split(","):
        x = x.strip()
        if x:
            try:
                out.append(float(x))
            except ValueError:
                pass
    return out


def _default_lane_types(keys: int) -> List[str]:
    """Return osu!stable default key type per lane: '1' (white), '2' (blue/pink), 'S' (gold special)."""
    mapping = {
        1: ["S"],
        2: ["1", "1"],
        3: ["1", "S", "1"],
        4: ["1", "2", "2", "1"],
        5: ["1", "2", "S", "2", "1"],
        6: ["1", "2", "1", "1", "2", "1"],
        7: ["1", "2", "1", "S", "1", "2", "1"],
        8: ["S", "1", "2", "1", "1", "2", "1", "2"],
        9: ["1", "2", "1", "2", "S", "2", "1", "2", "1"],
        10: ["1", "2", "1", "2", "S", "S", "2", "1", "2", "1"],
    }
    if keys in mapping:
        return mapping[keys]
    return ["1" if i % 2 == 0 else "2" for i in range(keys)]


@dataclass
class ManiaSkinSection:
    keys: int
    column_start: float = 136.0
    column_right: float = 19.0
    column_widths: List[float] = field(default_factory=list)
    column_spacing: List[float] = field(default_factory=list)
    column_line_widths: List[float] = field(default_factory=list)
    barline_height: float = 1.2
    hit_position: float = 402.0
    light_position: float = 413.0
    score_position: float = 325.0
    combo_position: float = 111.0
    judgement_line: bool = True
    upside_down: bool = False
    keys_under_notes: bool = False
    special_style: int = 0
    split_stages: bool = False
    stage_separation: float = 40.0
    width_for_note_height_scale: float = 0.0
    note_body_style: int = 1  # 0=stretch, 1=cascade/tile from top, 2=cascade from bottom
    note_body_styles: Dict[int, int] = field(default_factory=dict)
    lighting_n_width: List[float] = field(default_factory=list)
    lighting_l_width: List[float] = field(default_factory=list)
    note_flip_when_upside_down: bool = True
    note_flip_per_col: Dict[int, bool] = field(default_factory=dict)
    note_flip_t_per_col: Dict[int, bool] = field(default_factory=dict)
    colours: Dict[int, Tuple[int, int, int, int]] = field(default_factory=dict)
    colour_lights: Dict[int, Tuple[int, int, int, int]] = field(default_factory=dict)
    colour_column_line: Tuple[int, int, int, int] = (255, 255, 255, 255)
    colour_barline: Tuple[int, int, int, int] = (255, 255, 255, 255)
    colour_judgement_line: Tuple[int, int, int, int] = (255, 255, 255, 255)
    colour_hold: Tuple[int, int, int, int] = (255, 199, 51, 255)
    colour_break: Tuple[int, int, int, int] = (255, 0, 0, 255)
    # Asset overrides
    key_images: Dict[int, str] = field(default_factory=dict)
    key_images_d: Dict[int, str] = field(default_factory=dict)
    note_images: Dict[int, str] = field(default_factory=dict)
    note_images_h: Dict[int, str] = field(default_factory=dict)
    note_images_l: Dict[int, str] = field(default_factory=dict)
    note_images_t: Dict[int, str] = field(default_factory=dict)
    stage_left: str = "mania-stage-left"
    stage_right: str = "mania-stage-right"
    stage_bottom: str = "mania-stage-bottom"
    stage_hint: str = "mania-stage-hint"
    stage_light: str = "mania-stage-light"
    lighting_n: str = "lightingN"
    lighting_l: str = "lightingL"
    hit_images: Dict[str, str] = field(default_factory=lambda: {
        "300g": "mania-hit300g",
        "300": "mania-hit300",
        "200": "mania-hit200",
        "100": "mania-hit100",
        "50": "mania-hit50",
        "miss": "mania-hit0",
    })


def _make_default_mania_section(keys: int) -> ManiaSkinSection:
    sec = ManiaSkinSection(keys=keys)
    # osu!stable default widths: 30px (or 42px nicer default if no skin) -> use faithful stable default 36px centered for default skin!
    w = 36.0 if keys <= 4 else (32.0 if keys <= 7 else 28.0)
    sec.column_widths = [w] * keys
    total_w = w * keys
    sec.column_start = round((640.0 - total_w) / 2.0, 1)
    sec.column_spacing = [0.0] * max(0, keys - 1)
    sec.column_line_widths = [2.0] * (keys + 1)
    sec.hit_position = 402.0
    sec.light_position = 413.0
    sec.score_position = 300.0
    sec.combo_position = 135.0
    for i in range(keys):
        sec.colours[i] = (0, 0, 0, 225)
        sec.colour_lights[i] = (55, 195, 255, 220) if _default_lane_types(keys)[i] == "2" else (
            (255, 210, 60, 230) if _default_lane_types(keys)[i] == "S" else (245, 245, 255, 210)
        )
    return sec


class Skin:
    """Loaded osu!stable skin with parsed skin.ini, image caching, and procedural fallbacks."""

    def __init__(self, skin_dir: Optional[Path] = None, keys: int = 4):
        self.skin_dir = skin_dir if (skin_dir and skin_dir.is_dir()) else None
        self.keys = keys
        self.name = self.skin_dir.name if self.skin_dir else "osu!stable Default"
        self.author = "osu!"
        self.version = "2.5"
        self.animation_framerate = -1
        # Fonts
        self.score_prefix = "score"
        self.score_overlap = 0
        self.combo_prefix = "score"
        self.combo_overlap = 0
        # Colours
        self.song_select_active_text = (255, 255, 255, 255)
        # Mania sections keyed by key count
        self.mania_sections: Dict[int, ManiaSkinSection] = {}
        self._img_cache: Dict[str, Optional[Tuple[np.ndarray, bool]]] = {}  # key -> (BGRA uint8, is_2x)
        self._anim_cache: Dict[str, List[Tuple[np.ndarray, bool]]] = {}
        self._fonts = find_fonts()

        if self.skin_dir:
            self._parse_skin_ini()

        self.mania = self.get_mania_section(keys)

    def _parse_skin_ini(self) -> None:
        ini_path = self.skin_dir / "skin.ini" if self.skin_dir else None
        if not ini_path or not ini_path.is_file():
            return
        text = ini_path.read_text(encoding="utf-8-sig", errors="replace")
        section = ""
        cur_mania: Optional[ManiaSkinSection] = None

        for raw in text.splitlines():
            line = raw.split("//", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip()
                if section.lower() == "mania":
                    cur_mania = ManiaSkinSection(keys=4)
                else:
                    cur_mania = None
                continue
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            kl = k.lower()

            if section.lower() == "general":
                if kl == "name":
                    self.name = v
                elif kl == "author":
                    self.author = v
                elif kl == "version":
                    self.version = v
                elif kl == "animationframerate":
                    try:
                        self.animation_framerate = int(float(v))
                    except ValueError:
                        pass
            elif section.lower() == "fonts":
                if kl == "scoreprefix":
                    self.score_prefix = v.replace("\\", "/")
                elif kl == "scoreoverlap":
                    try:
                        self.score_overlap = int(float(v))
                    except ValueError:
                        pass
                elif kl == "comboprefix":
                    self.combo_prefix = v.replace("\\", "/")
                elif kl == "combooverlap":
                    try:
                        self.combo_overlap = int(float(v))
                    except ValueError:
                        pass
            elif section.lower() == "mania" and cur_mania is not None:
                try:
                    if kl == "keys":
                        cur_mania.keys = int(float(v))
                        self.mania_sections[cur_mania.keys] = cur_mania
                    elif kl == "columnstart":
                        cur_mania.column_start = float(v)
                    elif kl == "columnright":
                        cur_mania.column_right = float(v)
                    elif kl == "columnwidth":
                        cur_mania.column_widths = _parse_float_list(v)
                    elif kl == "columnspacing":
                        cur_mania.column_spacing = _parse_float_list(v)
                    elif kl == "columnlinewidth":
                        cur_mania.column_line_widths = _parse_float_list(v)
                    elif kl == "barlineheight":
                        cur_mania.barline_height = float(v)
                    elif kl == "hitposition":
                        cur_mania.hit_position = max(240.0, min(480.0, float(v)))
                    elif kl == "lightposition":
                        cur_mania.light_position = float(v)
                    elif kl == "scoreposition":
                        cur_mania.score_position = float(v)
                    elif kl == "comboposition":
                        cur_mania.combo_position = float(v)
                    elif kl == "judgementline":
                        cur_mania.judgement_line = v in ("1", "true", "True")
                    elif kl == "upsidedown":
                        cur_mania.upside_down = v in ("1", "true", "True")
                    elif kl == "keysundernotes":
                        cur_mania.keys_under_notes = v in ("1", "true", "True")
                    elif kl == "specialstyle":
                        cur_mania.special_style = int(float(v))
                    elif kl == "splitstages":
                        cur_mania.split_stages = v in ("1", "true", "True")
                    elif kl == "stageseparation":
                        cur_mania.stage_separation = float(v)
                    elif kl == "widthfornoteheightscale":
                        cur_mania.width_for_note_height_scale = float(v)
                    elif kl == "notebodystyle":
                        cur_mania.note_body_style = int(float(v))
                    elif kl.startswith("notebodystyle") and kl[13:].isdigit():
                        cur_mania.note_body_styles[int(kl[13:])] = int(float(v))
                    elif kl == "lightingnwidth":
                        cur_mania.lighting_n_width = _parse_float_list(v)
                    elif kl == "lightinglwidth":
                        cur_mania.lighting_l_width = _parse_float_list(v)
                    elif kl == "noteflipwhenupsidedown":
                        cur_mania.note_flip_when_upside_down = v in ("1", "true", "True")
                    elif kl.startswith("noteflipwhenupsidedown"):
                        rest = kl[22:]
                        flag = v in ("1", "true", "True")
                        if rest.endswith("t") and rest[:-1].isdigit():
                            cur_mania.note_flip_t_per_col[int(rest[:-1])] = flag
                        elif rest.isdigit():
                            cur_mania.note_flip_per_col[int(rest)] = flag
                    elif kl == "colourcolumnline":
                        cur_mania.colour_column_line = _parse_rgba(v, (255, 255, 255, 255))
                    elif kl == "colourbarline":
                        cur_mania.colour_barline = _parse_rgba(v, (255, 255, 255, 255))
                    elif kl == "colourjudgementline":
                        cur_mania.colour_judgement_line = _parse_rgba(v, (255, 255, 255, 255))
                    elif kl == "colourhold":
                        cur_mania.colour_hold = _parse_rgba(v, (255, 199, 51, 255))
                    elif kl == "colourbreak":
                        cur_mania.colour_break = _parse_rgba(v, (255, 0, 0, 255))
                    elif kl.startswith("colourlight") and kl[11:].isdigit():
                        idx = int(kl[11:]) - 1
                        cur_mania.colour_lights[idx] = _parse_rgba(v, (55, 195, 255, 255))
                    elif kl.startswith("colour") and kl[6:].isdigit():
                        idx = int(kl[6:]) - 1
                        cur_mania.colours[idx] = _parse_rgba(v, (0, 0, 0, 255))
                    elif kl.startswith("keyimage"):
                        rest = kl[8:]
                        if rest.endswith("d") and rest[:-1].isdigit():
                            cur_mania.key_images_d[int(rest[:-1])] = v.replace("\\", "/")
                        elif rest.isdigit():
                            cur_mania.key_images[int(rest)] = v.replace("\\", "/")
                    elif kl.startswith("noteimage"):
                        rest = kl[9:]
                        if rest.endswith("h") and rest[:-1].isdigit():
                            cur_mania.note_images_h[int(rest[:-1])] = v.replace("\\", "/")
                        elif rest.endswith("l") and rest[:-1].isdigit():
                            cur_mania.note_images_l[int(rest[:-1])] = v.replace("\\", "/")
                        elif rest.endswith("t") and rest[:-1].isdigit():
                            cur_mania.note_images_t[int(rest[:-1])] = v.replace("\\", "/")
                        elif rest.isdigit():
                            cur_mania.note_images[int(rest)] = v.replace("\\", "/")
                    elif kl == "stageleft":
                        cur_mania.stage_left = v.replace("\\", "/")
                    elif kl == "stageright":
                        cur_mania.stage_right = v.replace("\\", "/")
                    elif kl == "stagebottom":
                        cur_mania.stage_bottom = v.replace("\\", "/")
                    elif kl == "stagehint":
                        cur_mania.stage_hint = v.replace("\\", "/")
                    elif kl == "stagelight":
                        cur_mania.stage_light = v.replace("\\", "/")
                    elif kl == "lightingn":
                        cur_mania.lighting_n = v.replace("\\", "/")
                    elif kl == "lightingl":
                        cur_mania.lighting_l = v.replace("\\", "/")
                    elif kl == "hit300g":
                        cur_mania.hit_images["300g"] = v.replace("\\", "/")
                    elif kl == "hit300":
                        cur_mania.hit_images["300"] = v.replace("\\", "/")
                    elif kl == "hit200":
                        cur_mania.hit_images["200"] = v.replace("\\", "/")
                    elif kl == "hit100":
                        cur_mania.hit_images["100"] = v.replace("\\", "/")
                    elif kl == "hit50":
                        cur_mania.hit_images["50"] = v.replace("\\", "/")
                    elif kl == "hit0":
                        cur_mania.hit_images["miss"] = v.replace("\\", "/")
                except Exception:
                    continue

    def get_mania_section(self, keys: int) -> ManiaSkinSection:
        if keys in self.mania_sections:
            sec = self.mania_sections[keys]
        else:
            sec = _make_default_mania_section(keys)
        # Normalize lists to match keys
        if len(sec.column_widths) < keys:
            fill = sec.column_widths[-1] if sec.column_widths else 30.0
            sec.column_widths = list(sec.column_widths) + [fill] * (keys - len(sec.column_widths))
        if len(sec.column_spacing) < max(0, keys - 1):
            sec.column_spacing = list(sec.column_spacing) + [0.0] * (max(0, keys - 1) - len(sec.column_spacing))
        if len(sec.column_line_widths) < keys + 1:
            sec.column_line_widths = list(sec.column_line_widths) + [2.0] * (keys + 1 - len(sec.column_line_widths))
        lane_types = _default_lane_types(keys)
        for i in range(keys):
            sec.colours.setdefault(i, (0, 0, 0, 225))
            sec.colour_lights.setdefault(
                i,
                (55, 195, 255, 220) if lane_types[i] == "2" else (
                    (255, 210, 60, 230) if lane_types[i] == "S" else (245, 245, 255, 210)
                ),
            )
        return sec

    # ------------------------------------------------------------------
    # Disk asset resolution (case-insensitive, @2x preferred)
    # ------------------------------------------------------------------

    def _find_file(self, rel_base: str) -> Optional[Tuple[Path, bool]]:
        if not self.skin_dir or not rel_base:
            return None
        clean = rel_base.strip().replace("\\", "/")
        if clean.lower().endswith((".png", ".jpg", ".jpeg")):
            stem = clean.rsplit(".", 1)[0]
        else:
            stem = clean
        # Try @2x first, then 1x
        for is_2x, suffix in ((True, "@2x.png"), (False, ".png"), (True, "@2x.jpg"), (False, ".jpg")):
            p = self.skin_dir / (stem + suffix)
            if p.is_file():
                return (p, is_2x)
        return None

    def load_image(self, rel_base: str) -> Optional[Tuple[np.ndarray, bool]]:
        """Load skin image as BGRA numpy array + is_2x boolean."""
        if rel_base in self._img_cache:
            return self._img_cache[rel_base]
        found = self._find_file(rel_base)
        if not found:
            self._img_cache[rel_base] = None
            return None
        path, is_2x = found
        try:
            pil_img = Image.open(path).convert("RGBA")
            arr = np.array(pil_img, dtype=np.uint8)
            bgra = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGRA)
            res = (bgra, is_2x)
            self._img_cache[rel_base] = res
            return res
        except Exception:
            self._img_cache[rel_base] = None
            return None

    def load_animation(self, rel_base: str) -> List[Tuple[np.ndarray, bool]]:
        """Load animated sprite sequence (base-0.png, base-1.png...) or single base.png."""
        if rel_base in self._anim_cache:
            return self._anim_cache[rel_base]
        frames: List[Tuple[np.ndarray, bool]] = []
        # Try numbered frames first (base-0, base-1, ...)
        for idx in range(120):
            img = self.load_image(f"{rel_base}-{idx}")
            if img is None:
                break
            frames.append(img)
        if not frames:
            single = self.load_image(rel_base)
            if single is not None:
                frames.append(single)
        self._anim_cache[rel_base] = frames
        return frames

    # ------------------------------------------------------------------
    # High-level osu!stable element getters with procedural fallbacks
    # ------------------------------------------------------------------

    def get_note_image(self, col: int, part: str = "note") -> Optional[Tuple[np.ndarray, bool]]:
        """part: 'note' | 'head' | 'body' | 'tail'. Returns None when tail should not be drawn."""
        sec = self.mania
        ltype = _default_lane_types(self.keys)[col]
        if part == "tail":
            name = sec.note_images_t.get(col) or f"mania-note{ltype}T"
            img = self.load_image(name)
            if img is not None:
                arr, _is_2x = img
                # Support Percy / blank transparent tails cleanly without drawing anything
                if arr.shape[2] >= 4 and int(arr[:, :, 3].max()) == 0:
                    return None
                return img
            # Never fall back to NoteImageH / NoteImage for LN tails!
            return None

        if part == "note":
            name = sec.note_images.get(col) or f"mania-note{ltype}"
        elif part == "head":
            name = sec.note_images_h.get(col) or sec.note_images.get(col) or f"mania-note{ltype}H"
        else:
            name = sec.note_images_l.get(col) or f"mania-note{ltype}L"

        img = self.load_image(name)
        if img is not None:
            return img
        if part == "head":
            fallback = self.load_image(sec.note_images.get(col) or f"mania-note{ltype}")
            if fallback is not None:
                return fallback
        return self._gen_default_note(ltype, part)

    def get_key_image(self, col: int, pressed: bool = False) -> Tuple[np.ndarray, bool]:
        sec = self.mania
        ltype = _default_lane_types(self.keys)[col]
        if pressed:
            name = sec.key_images_d.get(col) or f"mania-key{ltype}D"
        else:
            name = sec.key_images.get(col) or f"mania-key{ltype}"
        img = self.load_image(name)
        if img is not None:
            return img
        return self._gen_default_key(ltype, pressed)

    def get_stage_element(self, which: str) -> Optional[Tuple[np.ndarray, bool]]:
        sec = self.mania
        name_map = {
            "left": sec.stage_left,
            "right": sec.stage_right,
            "bottom": sec.stage_bottom,
            "hint": sec.stage_hint,
            "light": sec.stage_light,
        }
        img = self.load_image(name_map.get(which, ""))
        if img is not None:
            return img
        return self._gen_default_stage(which)

    def get_hit_explosion(self, is_hold: bool = False) -> List[Tuple[np.ndarray, bool]]:
        name = self.mania.lighting_l if is_hold else self.mania.lighting_n
        frames = self.load_animation(name)
        if frames:
            return frames
        return [self._gen_default_lighting(is_hold)]

    def get_judgement_frames(self, judgement: str) -> List[Tuple[np.ndarray, bool]]:
        name = self.mania.hit_images.get(judgement, f"mania-hit{judgement}")
        frames = self.load_animation(name)
        if frames:
            return frames
        return [self._gen_default_judgement(judgement)]

    def get_score_glyph(self, ch: str, is_combo: bool = False) -> Tuple[np.ndarray, bool]:
        prefix = self.combo_prefix if is_combo else self.score_prefix
        suffix_map = {
            ".": "dot",
            ",": "comma",
            "%": "percent",
            "x": "x",
        }
        suf = suffix_map.get(ch, ch)
        img = self.load_image(f"{prefix}-{suf}")
        if img is not None:
            return img
        if is_combo and prefix != self.score_prefix:
            img2 = self.load_image(f"{self.score_prefix}-{suf}")
            if img2 is not None:
                return img2
        return self._gen_default_digit(ch, is_combo=is_combo)

    def get_grade_image(self, grade: str, small: bool = False) -> Tuple[np.ndarray, bool]:
        suffix = "-small" if small else ""
        img = self.load_image(f"ranking-{grade}{suffix}")
        if img is not None:
            return img
        return self._gen_default_grade(grade)

    def get_mod_icon(self, icon_name: str, short_code: str, use_skin: bool = True) -> Tuple[np.ndarray, bool]:
        """Return skin mod icon if use_skin=True and present, else fallback to osu!stable default mod icon!"""
        if use_skin:
            img = self.load_image(icon_name)
            if img is not None:
                return img
        return self._gen_default_mod_icon(short_code)

    def get_ranking_asset(self, name: str) -> Optional[Tuple[np.ndarray, bool]]:
        return self.load_image(name)

    def get_hitsound_path(self, filename: str) -> Optional[Path]:
        if not self.skin_dir:
            return None
        for ext in ("", ".wav", ".ogg", ".mp3"):
            p = self.skin_dir / (filename + ext)
            if p.is_file():
                return p
        return None

    # ------------------------------------------------------------------
    # Procedural osu!stable Default Skin Generators (clean @2x quality!)
    # ------------------------------------------------------------------

    def _pil_font(self, size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        fp = self._fonts["sans_bold"] if bold else self._fonts["sans"]
        if fp:
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
        return ImageFont.load_default()

    def _gen_default_note(self, ltype: str, part: str) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_note_{ltype}_{part}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        # Faithful osu!stable mania default bar colors
        palettes = {
            "1": ((240, 244, 250), (190, 202, 220), (255, 255, 255)),  # Crisp white-silver
            "2": ((58, 178, 255), (26, 118, 210), (175, 232, 255)),    # osu! cyan-blue
            "S": ((255, 206, 56), (218, 142, 16), (255, 245, 190)),    # Gold special lane
        }
        main_c, dark_c, hi_c = palettes.get(ltype, palettes["1"])

        w = 96
        if part == "body":
            h = 64
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            margin = 8
            # Translucent glowing body with crisp side borders
            draw.rectangle([margin, 0, w - margin, h], fill=(*dark_c, 195))
            draw.rectangle([margin + 6, 0, w - margin - 6, h], fill=(*main_c, 155))
            draw.rectangle([margin, 0, margin + 4, h], fill=(*hi_c, 220))
            draw.rectangle([w - margin - 4, 0, w - margin, h], fill=(*hi_c, 220))
        elif part == "tail":
            h = 28
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle([6, 4, w - 6, h - 2], radius=8, fill=(*main_c, 235), outline=(*hi_c, 255), width=2)
        else:
            # Standard note / LN head: sleek osu!stable bar with top highlight
            h = 34
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle([2, 2, w - 2, h - 2], radius=6, fill=(*dark_c, 255))
            draw.rounded_rectangle([4, 4, w - 4, h - 5], radius=5, fill=(*main_c, 255))
            draw.rounded_rectangle([6, 5, w - 6, 13], radius=3, fill=(*hi_c, 210))

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_key(self, ltype: str, pressed: bool) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_key_{ltype}_{int(pressed)}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        # Calibrated to osu!stable @2x 768p reference (256px @2x = 128px @768p = 80px @480p)
        w, h = 96, 256
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        accent = {
            "1": (215, 224, 238),
            "2": (64, 184, 255),
            "S": (255, 202, 58),
        }.get(ltype, (215, 224, 238))

        base_top = (62, 68, 82) if not pressed else accent
        base_bot = (24, 26, 34) if not pressed else tuple(max(0, c - 70) for c in accent)

        for y in range(h):
            t = y / max(1, h - 1)
            r = int(base_top[0] * (1 - t) + base_bot[0] * t)
            g = int(base_top[1] * (1 - t) + base_bot[1] * t)
            b = int(base_top[2] * (1 - t) + base_bot[2] * t)
            draw.line([(3, y), (w - 4, y)], fill=(r, g, b, 245))

        cap_color = accent if not pressed else (255, 255, 255)
        draw.rectangle([3, 0, w - 4, 18], fill=(*cap_color, 255))
        draw.rectangle([3, 0, w - 4, h - 1], outline=(255, 255, 255, 85 if not pressed else 200), width=2)

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_stage(self, which: str) -> Optional[Tuple[np.ndarray, bool]]:
        cache_key = f"__def_stage_{which}"
        if cache_key in self._img_cache:
            return self._img_cache[cache_key]

        if which in ("left", "right"):
            # @2x 768p reference: 24px wide x 1536px tall
            w, h = 24, 1536
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            if which == "left":
                draw.rectangle([w - 9, 0, w, h], fill=(220, 232, 250, 225))
                draw.rectangle([w - 15, 0, w - 9, h], fill=(120, 150, 195, 120))
            else:
                draw.rectangle([0, 0, 9, h], fill=(220, 232, 250, 225))
                draw.rectangle([9, 0, 15, h], fill=(120, 150, 195, 120))
            bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
            res = (bgra, True)
        elif which == "hint":
            w, h = 128, 32
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 10, w, 22], fill=(255, 255, 255, 185))
            draw.rectangle([0, 13, w, 19], fill=(255, 110, 180, 235))
            img = img.filter(ImageFilter.GaussianBlur(2.0))
            bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
            res = (bgra, True)
        elif which == "light":
            w, h = 64, 360
            arr = np.zeros((h, w, 4), dtype=np.uint8)
            ys = np.linspace(0.0, 1.0, h)[:, None]
            alpha = (np.power(ys, 2.2) * 215.0).astype(np.uint8)
            arr[:, :, 0] = 255
            arr[:, :, 1] = 255
            arr[:, :, 2] = 255
            arr[:, :, 3] = alpha
            res = (arr, True)
        else:
            res = None

        self._img_cache[cache_key] = res
        return res

    def _gen_default_lighting(self, is_hold: bool) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_light_{int(is_hold)}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore
        sz = 220
        yy, xx = np.mgrid[0:sz, 0:sz]
        cx = cy = sz / 2.0
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / (sz / 2.0)
        glow = np.clip(1.0 - dist, 0.0, 1.0) ** 2.2
        arr = np.zeros((sz, sz, 4), dtype=np.uint8)
        if is_hold:
            arr[:, :, 2] = 255
            arr[:, :, 1] = 220
            arr[:, :, 0] = 90
        else:
            arr[:, :, 2] = 215
            arr[:, :, 1] = 245
            arr[:, :, 0] = 255
        arr[:, :, 3] = np.clip(glow * 240.0, 0, 255).astype(np.uint8)
        res = (arr, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_judgement(self, judgement: str) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_judge_{judgement}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        specs = {
            "300g": ("MAX", (255, 255, 255), (120, 225, 255), True),
            "300": ("300", (255, 224, 92), (255, 165, 30), False),
            "200": ("200", (110, 240, 145), (30, 170, 90), False),
            "100": ("100", (96, 192, 255), (36, 112, 215), False),
            "50": ("50", (215, 155, 255), (140, 80, 200), False),
            "miss": ("MISS", (255, 92, 102), (185, 24, 42), False),
        }
        text, fill_c, glow_c, is_rainbow = specs.get(judgement, ("300", (255, 255, 255), (180, 180, 180), False))
        w, h = 380, 128
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        font = self._pil_font(82, bold=True)

        # Glow layer
        glow_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_img)
        bbox = gdraw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = (w - tw) // 2 - bbox[0]
        ty = (h - th) // 2 - bbox[1]
        gdraw.text((tx, ty), text, font=font, fill=(*glow_c, 220), stroke_width=5, stroke_fill=(*glow_c, 200))
        glow_img = glow_img.filter(ImageFilter.GaussianBlur(5))
        img.alpha_composite(glow_img)

        draw = ImageDraw.Draw(img)
        if is_rainbow:
            # Subtle pastel rainbow sheen for 300g (MAX)
            txt_mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(txt_mask).text((tx, ty), text, font=font, fill=255)
            grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            gpx = np.zeros((h, w, 4), dtype=np.uint8)
            xs = np.linspace(0, 1, w)[None, :]
            gpx[:, :, 0] = (200 + 55 * np.sin(xs * 6.28)).astype(np.uint8)
            gpx[:, :, 1] = (205 + 50 * np.sin(xs * 6.28 + 2.09)).astype(np.uint8)
            gpx[:, :, 2] = (210 + 45 * np.sin(xs * 6.28 + 4.18)).astype(np.uint8)
            gpx[:, :, 3] = np.array(txt_mask, dtype=np.uint8)
            draw.text((tx, ty), text, font=font, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(30, 35, 55, 230))
            img.alpha_composite(Image.fromarray(gpx, "RGBA"))
        else:
            draw.text((tx, ty), text, font=font, fill=(*fill_c, 255), stroke_width=3, stroke_fill=(20, 22, 32, 235))

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_digit(self, ch: str, is_combo: bool = False) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_dig_{ch}_{int(is_combo)}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        # @2x 768p reference cell height = 88 (combo) / 76 (score); keep dot/comma compact so proportion matches real skins
        font_size = 76 if is_combo else 66
        font = self._pil_font(font_size, bold=True)
        tmp = Image.new("RGBA", (140, 140), (0, 0, 0, 0))
        tdraw = ImageDraw.Draw(tmp)
        bbox = tdraw.textbbox((0, 0), ch, font=font)
        gw = max(6, bbox[2] - bbox[0])
        gh = max(6, bbox[3] - bbox[1])
        w = gw + 10
        if ch in (".", ","):
            h = max(18, gh + 10)
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            tx = (w - gw) // 2 - bbox[0]
            ty = (h - gh) // 2 - bbox[1]
        else:
            h = int(font_size * 1.18)
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            tx = (w - gw) // 2 - bbox[0]
            ty = (h - gh) // 2 - bbox[1]
        draw.text((tx + 2, ty + 3), ch, font=font, fill=(0, 0, 0, 150))
        draw.text((tx, ty), ch, font=font, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(20, 25, 40, 200))

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_grade(self, grade: str) -> Tuple[np.ndarray, bool]:
        cache_key = f"__def_grade_{grade}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        grade_styles = {
            "XH": ("SS", (235, 245, 255), (170, 210, 255)),
            "X": ("SS", (255, 224, 88), (255, 165, 20)),
            "SH": ("S", (235, 245, 255), (160, 205, 255)),
            "S": ("S", (255, 218, 72), (255, 155, 18)),
            "A": ("A", (92, 232, 128), (24, 155, 72)),
            "B": ("B", (94, 178, 255), (32, 96, 215)),
            "C": ("C", (215, 120, 255), (138, 45, 205)),
            "D": ("D", (255, 96, 102), (185, 24, 36)),
        }
        label, main_c, glow_c = grade_styles.get(grade, ("A", (255, 255, 255), (180, 180, 180)))
        w, h = 280, 280
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        font = self._pil_font(175 if len(label) == 1 else 145, bold=True)
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        bbox = gd.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = (w - tw) // 2 - bbox[0]
        ty = (h - th) // 2 - bbox[1]
        gd.text((tx, ty), label, font=font, fill=(*glow_c, 220), stroke_width=10, stroke_fill=(*glow_c, 190))
        glow = glow.filter(ImageFilter.GaussianBlur(10))
        img.alpha_composite(glow)

        draw = ImageDraw.Draw(img)
        draw.text((tx, ty), label, font=font, fill=(*main_c, 255), stroke_width=6, stroke_fill=(24, 24, 34, 235))

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res

    def _gen_default_mod_icon(self, short_code: str) -> Tuple[np.ndarray, bool]:
        """Generate crisp osu!stable style rounded-badge default mod icon."""
        cache_key = f"__def_mod_{short_code}"
        if cache_key in self._img_cache and self._img_cache[cache_key] is not None:
            return self._img_cache[cache_key]  # type: ignore

        # osu!stable color coding: green = difficulty reduction, red/orange = increase, blue/purple = special/keys
        green_mods = {"EZ", "NF", "HT"}
        red_mods = {"HR", "SD", "PF", "DT", "NC", "HD", "FI", "FL"}
        if short_code in green_mods:
            bg1, bg2 = (128, 205, 58), (68, 148, 28)
        elif short_code in red_mods:
            bg1, bg2 = (242, 92, 102), (186, 36, 56)
        else:
            bg1, bg2 = (96, 168, 248), (44, 104, 196)

        w, h = 112, 100
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # Tilted-feel osu!stable mod emblem shape (rounded hexagon / badge)
        draw.rounded_rectangle([6, 8, w - 6, h - 8], radius=22, fill=(*bg2, 245), outline=(255, 255, 255, 230), width=4)
        draw.rounded_rectangle([11, 13, w - 11, h // 2 + 4], radius=16, fill=(*bg1, 215))

        font = self._pil_font(40 if len(short_code) <= 2 else 32, bold=True)
        bbox = draw.textbbox((0, 0), short_code, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = (w - tw) // 2 - bbox[0]
        ty = (h - th) // 2 - bbox[1]
        draw.text((tx + 2, ty + 2), short_code, font=font, fill=(0, 0, 0, 150))
        draw.text((tx, ty), short_code, font=font, fill=(255, 255, 255, 255))

        bgra = cv2.cvtColor(np.array(img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
        res = (bgra, True)
        self._img_cache[cache_key] = res
        return res
