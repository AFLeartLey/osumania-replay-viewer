"""Complete .osu beatmap parser for osu!mania (4K-10K, SVs, BPM, LNs, Hitsounds, Background)."""

from __future__ import annotations

import hashlib
import math
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class TimingPoint:
    time: float               # ms
    beat_length: float        # ms per beat (positive) or -100/sv (negative)
    meter: int = 4
    sample_set: int = 0       # 0=default, 1=normal, 2=soft, 3=drum
    sample_index: int = 0
    volume: int = 100
    uninherited: bool = True
    effects: int = 0

    @property
    def bpm(self) -> float:
        if self.uninherited and self.beat_length > 0:
            return 60000.0 / self.beat_length
        return 0.0

    @property
    def sv_multiplier(self) -> float:
        if not self.uninherited and self.beat_length < 0:
            return max(0.01, min(10.0, -100.0 / self.beat_length))
        return 1.0


@dataclass
class HitObject:
    index: int
    column: int               # 0 .. key_count - 1
    time: float               # ms (start / head time)
    end_time: float           # ms (a zero-duration LN can also end at time)
    is_hold: bool
    hit_sound: int = 0        # bitmask: 2=whistle, 4=finish, 8=clap
    normal_set: int = 0
    addition_set: int = 0
    custom_index: int = 0
    volume: int = 0
    filename: str = ""        # custom hitsound file (e.g. keysounded maps)


@dataclass
class Beatmap:
    path: str
    md5: str
    # General
    audio_filename: str = ""
    audio_lead_in: int = 0
    preview_time: int = -1
    sample_set: str = "Normal"
    mode: int = 3             # 3 = osu!mania
    # Metadata
    title: str = ""
    title_unicode: str = ""
    artist: str = ""
    artist_unicode: str = ""
    creator: str = ""
    version: str = ""
    source: str = ""
    tags: str = ""
    beatmap_id: int = 0
    beatmap_set_id: int = 0
    # Difficulty
    hp_drain_rate: float = 5.0
    circle_size: float = 4.0  # Key count in mania!
    overall_difficulty: float = 5.0
    approach_rate: float = 5.0
    slider_multiplier: float = 1.4
    slider_tick_rate: float = 1.0
    # Events
    background_filename: str = ""
    video_filename: str = ""
    video_offset: int = 0
    # Timing & Objects
    timing_points: List[TimingPoint] = field(default_factory=list)
    hit_objects: List[HitObject] = field(default_factory=list)
    # Derived stats
    key_count: int = 4
    base_bpm: float = 120.0
    min_bpm: float = 120.0
    max_bpm: float = 120.0
    first_object_time: float = 0.0
    last_object_time: float = 0.0
    barlines: List[float] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return Path(self.path).parent

    @property
    def audio_path(self) -> Optional[Path]:
        if not self.audio_filename:
            return None
        p = self.folder / self.audio_filename
        return p if p.is_file() else None

    @property
    def background_path(self) -> Optional[Path]:
        if not self.background_filename:
            return None
        p = self.folder / self.background_filename
        return p if p.is_file() else None

    @property
    def display_title(self) -> str:
        return self.title_unicode or self.title

    @property
    def display_artist(self) -> str:
        return self.artist_unicode or self.artist

    def to_summary(self) -> Dict:
        normal_count = sum(1 for o in self.hit_objects if not o.is_hold)
        hold_count = sum(1 for o in self.hit_objects if o.is_hold)
        duration_ms = max(0.0, self.last_object_time - self.first_object_time)
        return {
            "path": self.path,
            "md5": self.md5,
            "title": self.title,
            "title_unicode": self.title_unicode,
            "artist": self.artist,
            "artist_unicode": self.artist_unicode,
            "creator": self.creator,
            "version": self.version,
            "beatmap_id": self.beatmap_id,
            "beatmap_set_id": self.beatmap_set_id,
            "mode": self.mode,
            "key_count": self.key_count,
            "od": self.overall_difficulty,
            "hp": self.hp_drain_rate,
            "base_bpm": round(self.base_bpm, 2),
            "min_bpm": round(self.min_bpm, 2),
            "max_bpm": round(self.max_bpm, 2),
            "object_count": len(self.hit_objects),
            "normal_count": normal_count,
            "hold_count": hold_count,
            "ln_ratio": round(hold_count / max(1, len(self.hit_objects)), 4),
            "first_object_time": self.first_object_time,
            "last_object_time": self.last_object_time,
            "duration_ms": duration_ms,
            "has_background": self.background_path is not None,
            "background_filename": self.background_filename,
            "audio_filename": self.audio_filename,
        }


def compute_file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _column_from_x(x: float, key_count: int) -> int:
    col = int(math.floor(x * key_count / 512.0))
    return max(0, min(key_count - 1, col))


def _compute_base_bpm(timing_points: List[TimingPoint], last_time: float) -> Tuple[float, float, float]:
    """Compute osu!stable's dominant (mode) BPM, min BPM, max BPM."""
    uninherited = [tp for tp in timing_points if tp.uninherited and tp.beat_length > 0]
    if not uninherited:
        return 120.0, 120.0, 120.0
    durations: Dict[float, float] = {}
    bpms: List[float] = []
    for i, tp in enumerate(uninherited):
        bpm = round(60000.0 / tp.beat_length, 3)
        bpms.append(bpm)
        next_t = uninherited[i + 1].time if i + 1 < len(uninherited) else max(last_time, tp.time + 1000.0)
        dur = max(0.0, next_t - tp.time)
        durations[bpm] = durations.get(bpm, 0.0) + dur
    dominant_bpm = max(durations.items(), key=lambda kv: kv[1])[0]
    return dominant_bpm, min(bpms), max(bpms)


def _compute_barlines(timing_points: List[TimingPoint], last_time: float) -> List[float]:
    """Generate measure barline timestamps for osu!mania stage rendering."""
    uninherited = [tp for tp in timing_points if tp.uninherited and tp.beat_length > 0]
    if not uninherited:
        return []
    bars: List[float] = []
    end_limit = last_time + 2000.0
    for i, tp in enumerate(uninherited):
        if tp.effects & 8:  # Omit first barline flag
            start_offset = tp.beat_length * max(1, tp.meter)
        else:
            start_offset = 0.0
        next_t = uninherited[i + 1].time if i + 1 < len(uninherited) else end_limit
        measure_len = tp.beat_length * max(1, tp.meter)
        if measure_len < 10.0:
            continue
        t = tp.time + start_offset
        # Cap total barlines to avoid pathological BPM maps freezing memory
        count = 0
        while t < next_t - 1.0 and count < 4000:
            bars.append(t)
            t += measure_len
            count += 1
    return bars


def parse_beatmap(path: str | Path, key_count_override: Optional[int] = None) -> Beatmap:
    """Parse an .osu file into a Beatmap dataclass."""
    p = Path(path)
    raw_bytes = p.read_bytes()
    md5 = hashlib.md5(raw_bytes).hexdigest().lower()
    text = raw_bytes.decode("utf-8-sig", errors="replace")

    bm = Beatmap(path=str(p), md5=md5)
    section = ""
    raw_objects: List[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("//"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue

        if section in ("General", "Metadata", "Difficulty"):
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if section == "General":
                if k == "AudioFilename":
                    bm.audio_filename = v
                elif k == "AudioLeadIn":
                    bm.audio_lead_in = int(float(v))
                elif k == "PreviewTime":
                    bm.preview_time = int(float(v))
                elif k == "SampleSet":
                    bm.sample_set = v
                elif k == "Mode":
                    bm.mode = int(float(v))
            elif section == "Metadata":
                if k == "Title":
                    bm.title = v
                elif k == "TitleUnicode":
                    bm.title_unicode = v
                elif k == "Artist":
                    bm.artist = v
                elif k == "ArtistUnicode":
                    bm.artist_unicode = v
                elif k == "Creator":
                    bm.creator = v
                elif k == "Version":
                    bm.version = v
                elif k == "Source":
                    bm.source = v
                elif k == "Tags":
                    bm.tags = v
                elif k == "BeatmapID":
                    try:
                        bm.beatmap_id = int(v)
                    except ValueError:
                        pass
                elif k == "BeatmapSetID":
                    try:
                        bm.beatmap_set_id = int(v)
                    except ValueError:
                        pass
            elif section == "Difficulty":
                if k == "HPDrainRate":
                    bm.hp_drain_rate = float(v)
                elif k == "CircleSize":
                    bm.circle_size = float(v)
                elif k == "OverallDifficulty":
                    bm.overall_difficulty = float(v)
                elif k == "ApproachRate":
                    bm.approach_rate = float(v)
                elif k == "SliderMultiplier":
                    bm.slider_multiplier = float(v)
                elif k == "SliderTickRate":
                    bm.slider_tick_rate = float(v)

        elif section == "Events":
            parts = line.split(",")
            if len(parts) >= 3:
                evt_type = parts[0].strip()
                if evt_type == "0" and not bm.background_filename:
                    bm.background_filename = parts[2].strip().strip('"')
                elif evt_type in ("1", "Video") and not bm.video_filename:
                    try:
                        bm.video_offset = int(float(parts[1].strip()))
                    except ValueError:
                        pass
                    bm.video_filename = parts[2].strip().strip('"')

        elif section == "TimingPoints":
            parts = line.split(",")
            if len(parts) >= 2:
                try:
                    t = float(parts[0])
                    bl = float(parts[1])
                    meter = int(parts[2]) if len(parts) > 2 else 4
                    sample_set = int(parts[3]) if len(parts) > 3 else 0
                    sample_index = int(parts[4]) if len(parts) > 4 else 0
                    volume = int(parts[5]) if len(parts) > 5 else 100
                    uninherited = (int(parts[6]) == 1) if len(parts) > 6 else (bl > 0)
                    effects = int(parts[7]) if len(parts) > 7 else 0
                    bm.timing_points.append(
                        TimingPoint(t, bl, meter, sample_set, sample_index, volume, uninherited, effects)
                    )
                except ValueError:
                    continue

        elif section == "HitObjects":
            raw_objects.append(line)

    # Determine key count (mania uses CircleSize; clamp 1..18)
    if key_count_override is not None:
        bm.key_count = max(1, min(18, int(key_count_override)))
    else:
        bm.key_count = max(1, min(18, int(round(bm.circle_size))))

    bm.timing_points.sort(key=lambda tp: (tp.time, 0 if tp.uninherited else 1))

    # Parse hit objects
    objs: List[HitObject] = []
    for line in raw_objects:
        parts = line.split(",")
        if len(parts) < 5:
            continue
        try:
            x = float(parts[0])
            time_ms = float(parts[2])
            obj_type = int(parts[3])
            hit_sound = int(parts[4])
        except ValueError:
            continue

        col = _column_from_x(x, bm.key_count)
        is_hold = bool(obj_type & 128) and len(parts) >= 6
        end_time = time_ms
        normal_set = 0
        addition_set = 0
        custom_index = 0
        volume = 0
        filename = ""

        if is_hold:
            # Format: endTime:normalSet:additionSet:index:volume:filename
            hs_parts = parts[5].split(":")
            try:
                end_time = float(hs_parts[0])
            except ValueError:
                is_hold = False
                end_time = time_ms
            if end_time < time_ms:
                is_hold = False
                end_time = time_ms
            if len(hs_parts) >= 2 and hs_parts[1]:
                normal_set = int(hs_parts[1])
            if len(hs_parts) >= 3 and hs_parts[2]:
                addition_set = int(hs_parts[2])
            if len(hs_parts) >= 4 and hs_parts[3]:
                custom_index = int(hs_parts[3])
            if len(hs_parts) >= 5 and hs_parts[4]:
                volume = int(hs_parts[4])
            if len(hs_parts) >= 6:
                filename = hs_parts[5].strip()
        elif len(parts) >= 6:
            # Regular note hitSample: normalSet:additionSet:index:volume:filename
            hs_parts = parts[5].split(":")
            try:
                if len(hs_parts) >= 1 and hs_parts[0]:
                    normal_set = int(hs_parts[0])
                if len(hs_parts) >= 2 and hs_parts[1]:
                    addition_set = int(hs_parts[1])
                if len(hs_parts) >= 3 and hs_parts[2]:
                    custom_index = int(hs_parts[2])
                if len(hs_parts) >= 4 and hs_parts[3]:
                    volume = int(hs_parts[3])
                if len(hs_parts) >= 5:
                    filename = hs_parts[4].strip()
            except ValueError:
                pass

        objs.append(
            HitObject(
                index=0,
                column=col,
                time=time_ms,
                end_time=end_time,
                is_hold=is_hold,
                hit_sound=hit_sound,
                normal_set=normal_set,
                addition_set=addition_set,
                custom_index=custom_index,
                volume=volume,
                filename=filename,
            )
        )

    return _finish_objects(bm, objs)


def _finish_objects(bm: Beatmap, objs: List[HitObject]) -> Beatmap:
    # Python's stable sort preserves file order within a chord. This also
    # determines which hit scores before a simultaneous hold break.
    objs.sort(key=lambda o: o.time)
    for i, o in enumerate(objs):
        o.index = i
    bm.hit_objects = objs

    if objs:
        bm.first_object_time = objs[0].time
        bm.last_object_time = max(o.end_time for o in objs)
    else:
        bm.first_object_time = 0.0
        bm.last_object_time = 0.0

    bm.base_bpm, bm.min_bpm, bm.max_bpm = _compute_base_bpm(bm.timing_points, bm.last_object_time)
    bm.barlines = _compute_barlines(bm.timing_points, bm.last_object_time)
    return bm


def convert_standard_to_mania(bm: Beatmap, mods: int) -> Beatmap:
    """Convert standard geometry without modifying the cached source map."""
    if bm.mode != 0:
        return bm
    binary = "mania-convert.exe" if sys.platform == "win32" else "mania-convert"
    root = Path(__file__).resolve().parents[1]
    helper = Path(getattr(sys, "_MEIPASS", root / "build/native/release")) / binary
    if not helper.is_file():
        raise FileNotFoundError("缺少转谱工具 mania-convert，请按 BUILD.md 编译转谱工具。")
    raw = Path(bm.path).read_bytes()
    if hashlib.md5(raw).hexdigest() != bm.md5:
        raise ValueError("转谱前谱面文件已更改，请重新加载。")
    result = subprocess.run(
        [str(helper), str(mods)], input=raw, capture_output=True, check=True,
        timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines = result.stdout.splitlines()
    keys = int(lines[0])
    objects = []
    for line in lines[1:]:
        column, start, end = line.split()
        t, tail = float(start), float(end)
        objects.append(HitObject(len(objects), int(column), t, max(t, tail), tail != -1))
    return _finish_objects(replace(bm, mode=3, key_count=keys, circle_size=float(keys)), objects)


def parse_beatmap_metadata_fast(path: Path) -> Optional[Dict]:
    """Fast header-only parser for scanning Songs/ when osu!.db is unavailable."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    md5 = hashlib.md5(raw).hexdigest().lower()
    text = raw.decode("utf-8-sig", errors="replace")
    section = ""
    info = {
        "path": str(path),
        "md5": md5,
        "mode": 0,
        "title": "",
        "title_unicode": "",
        "artist": "",
        "artist_unicode": "",
        "creator": "",
        "version": "",
        "key_count": 4,
        "od": 5.0,
    }
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section in ("Events", "TimingPoints", "HitObjects"):
                break
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if section == "General" and k == "Mode":
            try:
                info["mode"] = int(float(v))
            except ValueError:
                pass
        elif section == "Metadata":
            if k == "Title":
                info["title"] = v
            elif k == "TitleUnicode":
                info["title_unicode"] = v
            elif k == "Artist":
                info["artist"] = v
            elif k == "ArtistUnicode":
                info["artist_unicode"] = v
            elif k == "Creator":
                info["creator"] = v
            elif k == "Version":
                info["version"] = v
        elif section == "Difficulty":
            if k == "CircleSize":
                try:
                    info["key_count"] = int(round(float(v)))
                except ValueError:
                    pass
            elif k == "OverallDifficulty":
                try:
                    info["od"] = float(v)
                except ValueError:
                    pass
    return info
