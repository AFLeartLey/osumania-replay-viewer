"""osu!mania .osr replay parser, mod decoder, and grade/stats helper."""

from __future__ import annotations

import datetime
import lzma
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# osu!stable bitmask mod definitions
MOD_FLAGS: List[Tuple[int, str, str, str]] = [
    # (bit, short_name, full_name, skin_icon_name)
    (1 << 0, "NF", "No Fail", "selection-mod-nofail"),
    (1 << 1, "EZ", "Easy", "selection-mod-easy"),
    (1 << 3, "HD", "Hidden", "selection-mod-hidden"),
    (1 << 4, "HR", "Hard Rock", "selection-mod-hardrock"),
    (1 << 5, "SD", "Sudden Death", "selection-mod-suddendeath"),
    (1 << 6, "DT", "Double Time", "selection-mod-doubletime"),
    (1 << 8, "HT", "Half Time", "selection-mod-halftime"),
    (1 << 9, "NC", "Nightcore", "selection-mod-nightcore"),
    (1 << 10, "FL", "Flashlight", "selection-mod-flashlight"),
    (1 << 11, "AT", "Autoplay", "selection-mod-autoplay"),
    (1 << 14, "PF", "Perfect", "selection-mod-perfect"),
    (1 << 15, "4K", "4 Keys", "selection-mod-key4"),
    (1 << 16, "5K", "5 Keys", "selection-mod-key5"),
    (1 << 17, "6K", "6 Keys", "selection-mod-key6"),
    (1 << 18, "7K", "7 Keys", "selection-mod-key7"),
    (1 << 19, "8K", "8 Keys", "selection-mod-key8"),
    (1 << 20, "FI", "Fade In", "selection-mod-fadein"),
    (1 << 21, "RD", "Random", "selection-mod-random"),
    (1 << 24, "9K", "9 Keys", "selection-mod-key9"),
    (1 << 25, "CP", "Co-op", "selection-mod-keycoop"),
    (1 << 26, "1K", "1 Key", "selection-mod-key1"),
    (1 << 27, "3K", "3 Keys", "selection-mod-key3"),
    (1 << 28, "2K", "2 Keys", "selection-mod-key2"),
    (1 << 29, "V2", "Score V2", "selection-mod-scorev2"),
    (1 << 30, "MR", "Mirror", "selection-mod-mirror"),
]


def decode_mods(mods_int: int) -> List[Dict[str, str]]:
    """Decode osu! mod bitmask into ordered list of active mods (handles NC->DT and PF->SD)."""
    active: List[Dict[str, str]] = []
    has_nc = bool(mods_int & (1 << 9))
    has_pf = bool(mods_int & (1 << 14))
    for bit, short, full, icon in MOD_FLAGS:
        if not (mods_int & bit):
            continue
        if short == "DT" and has_nc:
            continue
        if short == "SD" and has_pf:
            continue
        active.append({
            "bit": bit,
            "short": short,
            "name": full,
            "icon": icon,
        })
    return active


def mods_short_string(mods_int: int) -> str:
    mods = decode_mods(mods_int)
    return "".join(m["short"] for m in mods) if mods else "NM"


def clock_rate_from_mods(mods_int: int) -> float:
    if mods_int & ((1 << 6) | (1 << 9)):  # DT or NC
        return 1.5
    if mods_int & (1 << 8):  # HT
        return 0.75
    return 1.0


def score_multiplier_from_mods(mods_int: int) -> float:
    """osu!mania ScoreV1 mod score multiplier."""
    mult = 1.0
    if mods_int & (1 << 0):  # NF
        mult *= 0.5
    if mods_int & (1 << 1):  # EZ
        mult *= 0.5
    if mods_int & (1 << 8):  # HT
        mult *= 0.5
    # In osu!mania stable, HD/HR/DT/NC/FI/FL/MR have 1.0x score multiplier!
    return mult


def compute_mania_grade(
    count_geki: int,
    count_300: int,
    count_katu: int,
    count_100: int,
    count_50: int,
    count_miss: int,
    mods_int: int,
    is_v2: bool = False,
) -> str:
    """Compute osu!mania letter grade (XH, X, SH, S, A, B, C, D)."""
    total = count_geki + count_300 + count_katu + count_100 + count_50 + count_miss
    if total <= 0:
        acc = 1.0
    elif is_v2:
        acc = (count_geki * 305 + count_300 * 300 + count_katu * 200 + count_100 * 100 + count_50 * 50) / (305.0 * total)
    else:
        acc = ((count_geki + count_300) * 300 + count_katu * 200 + count_100 * 100 + count_50 * 50) / (300.0 * total)

    is_silver = bool(mods_int & ((1 << 3) | (1 << 10) | (1 << 20)))  # HD / FL / FI
    if acc >= 0.9999999 and count_miss == 0:
        return "XH" if is_silver else "X"
    if acc > 0.95:
        return "SH" if is_silver else "S"
    if acc > 0.90:
        return "A"
    if acc > 0.80:
        return "B"
    if acc > 0.70:
        return "C"
    return "D"


@dataclass
class ReplayFrame:
    time: float     # absolute time in ms
    key_mask: int   # bit i = lane i pressed


@dataclass
class ReplayData:
    path: str
    mode: int
    game_version: int
    beatmap_hash: str
    username: str
    replay_hash: str
    count_300: int
    count_100: int
    count_50: int
    count_geki: int     # 300g / MAX
    count_katu: int     # 200
    count_miss: int
    score: int
    max_combo: int
    perfect: bool
    mods: int
    timestamp: str
    life_bar: List[Tuple[float, float]] = field(default_factory=list)
    frames: List[ReplayFrame] = field(default_factory=list)
    random_seed: Optional[int] = None

    @property
    def accuracy(self) -> float:
        total = self.count_geki + self.count_300 + self.count_katu + self.count_100 + self.count_50 + self.count_miss
        if total <= 0:
            return 100.0
        is_v2 = bool(self.mods & (1 << 29))
        if is_v2:
            return 100.0 * (
                self.count_geki * 305 + self.count_300 * 300 + self.count_katu * 200 + self.count_100 * 100 + self.count_50 * 50
            ) / (305.0 * total)
        return 100.0 * (
            (self.count_geki + self.count_300) * 300 + self.count_katu * 200 + self.count_100 * 100 + self.count_50 * 50
        ) / (300.0 * total)

    @property
    def grade(self) -> str:
        return compute_mania_grade(
            self.count_geki,
            self.count_300,
            self.count_katu,
            self.count_100,
            self.count_50,
            self.count_miss,
            self.mods,
            is_v2=bool(self.mods & (1 << 29)),
        )

    @property
    def mod_list(self) -> List[Dict[str, str]]:
        return decode_mods(self.mods)

    @property
    def mods_text(self) -> str:
        return mods_short_string(self.mods)

    def to_summary(self) -> Dict:
        return {
            "path": self.path,
            "filename": Path(self.path).name,
            "mode": self.mode,
            "beatmap_hash": self.beatmap_hash,
            "username": self.username,
            "score": self.score,
            "max_combo": self.max_combo,
            "perfect": self.perfect,
            "mods": self.mods,
            "mods_text": self.mods_text,
            "mod_list": self.mod_list,
            "accuracy": round(self.accuracy, 2),
            "grade": self.grade,
            "timestamp": self.timestamp,
            "hits": {
                "geki": self.count_geki,
                "300": self.count_300,
                "katu": self.count_katu,
                "100": self.count_100,
                "50": self.count_50,
                "miss": self.count_miss,
            },
            "frame_count": len(self.frames),
        }


def parse_replay(path: str | Path, parse_frames: bool = True) -> ReplayData:
    """Parse an .osr replay file directly per the osu! binary specification."""
    p = Path(path)
    buf = p.read_bytes()
    if len(buf) < 30:
        raise ValueError(f"Invalid .osr replay file (too small): {p}")

    mode_int = int(buf[0])
    game_version = int(struct.unpack_from("<I", buf, 1)[0])
    pos = 5

    beatmap_hash, pos = _read_osr_str(buf, pos)
    username, pos = _read_osr_str(buf, pos)
    replay_hash, pos = _read_osr_str(buf, pos)

    count_300, count_100, count_50, count_geki, count_katu, count_miss = struct.unpack_from("<HHHHHH", buf, pos)
    pos += 12
    score = int(struct.unpack_from("<I", buf, pos)[0])
    pos += 4
    max_combo = int(struct.unpack_from("<H", buf, pos)[0])
    pos += 2
    perfect = bool(buf[pos])
    pos += 1
    mods_int = int(struct.unpack_from("<I", buf, pos)[0])
    pos += 4

    life_bar_str, pos = _read_osr_str(buf, pos)
    life_bar: List[Tuple[float, float]] = []
    if life_bar_str:
        for entry in life_bar_str.split(","):
            if not entry:
                continue
            parts = entry.split("|")
            if len(parts) >= 2:
                try:
                    life_bar.append((float(parts[0]), float(parts[1])))
                except ValueError:
                    pass
        if len(life_bar) > 1:
            life_bar.sort(key=lambda pt: pt[0])

    ts_str = ""
    if pos + 8 <= len(buf):
        ticks = int(struct.unpack_from("<Q", buf, pos)[0])
        pos += 8
        if ticks > 504911232000000000:
            try:
                dt_obj = datetime.datetime(1, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=ticks / 10.0)
                ts_str = dt_obj.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
    else:
        pos = len(buf)

    compressed_len = int(struct.unpack_from("<i", buf, pos)[0]) if pos + 4 <= len(buf) else 0
    pos += 4

    random_seed = None
    frames: List[ReplayFrame] = []
    if parse_frames and compressed_len > 0 and pos + compressed_len <= len(buf):
        raw_bytes = lzma.decompress(buf[pos : pos + compressed_len], format=lzma.FORMAT_AUTO)
        raw_txt = raw_bytes.decode("utf-8", errors="replace")
        parts = [s for s in raw_txt.rstrip(",").split(",") if s]
        cur_time = 0.0
        last_emitted_t: Optional[float] = None
        n_parts = len(parts)
        for i, item in enumerate(parts):
            sp = item.split("|")
            if len(sp) < 4:
                continue
            dt = int(sp[0])
            x_val = float(sp[1])
            y_val = float(sp[2])
            if dt == -12345 and (i == n_parts - 1 or (x_val == 0.0 and y_val == 0.0)):
                try:
                    random_seed = int(sp[3])
                except ValueError:
                    pass
                continue
            # Stable's two lead-in markers normally contribute 0 then -1 ms.
            # Some ScoreV2 streams start directly with negative-time idle
            # input and zero Y instead. Restore the missing clock origin once,
            # without shifting marked streams or non-negative starts.
            if (i == 0 and mode_int == 3 and mods_int & (1 << 29)
                    and dt < 0 and x_val == y_val == 0 and sp[3] == "0"):
                cur_time = -1.0
            # Always accumulate time_delta BEFORE dropping (256, -500) intro-skip sentinels!
            cur_time += float(dt)
            if i < 2 and x_val == 256.0 and y_val == -500.0:
                continue
            emitted_t = cur_time if (last_emitted_t is None or cur_time >= last_emitted_t) else last_emitted_t
            last_emitted_t = emitted_t
            ix = int(x_val)
            key_mask = ix if ix >= 0 else 0
            frames.append(ReplayFrame(time=emitted_t, key_mask=key_mask))

    return ReplayData(
        path=str(p),
        mode=mode_int,
        game_version=game_version,
        beatmap_hash=beatmap_hash.lower(),
        username=username or "Player",
        replay_hash=replay_hash.lower(),
        count_300=int(count_300),
        count_100=int(count_100),
        count_50=int(count_50),
        count_geki=int(count_geki),
        count_katu=int(count_katu),
        count_miss=int(count_miss),
        score=score,
        max_combo=max_combo,
        perfect=perfect,
        mods=mods_int,
        timestamp=ts_str,
        life_bar=life_bar,
        frames=frames,
        random_seed=random_seed,
    )


def _read_osr_str(buf: bytes, pos: int) -> Tuple[str, int]:
    if pos >= len(buf):
        return "", pos
    flag = buf[pos]
    pos += 1
    if flag == 0x00:
        return "", pos
    if flag != 0x0B:
        return "", pos
    length = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        length |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            break
        shift += 7
    s = buf[pos : pos + length].decode("utf-8", errors="replace")
    return s, min(len(buf), pos + length)


def parse_replay_header_fast(path: str | Path, mania_only: bool = True) -> Optional[Dict[str, Any]]:
    """Ultra-fast .osr header-only binary parser (skips LZMA decompression completely)."""
    p = Path(path)
    try:
        # Read only header bytes (life_bar string is rarely > 32KB; read up to 64KB)
        with p.open("rb") as f:
            buf = f.read(65536)
        if len(buf) < 25:
            return None
        mode = buf[0]
        if mania_only and mode != 3:
            return None

        pos = 1
        _game_ver = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        bm_hash, pos = _read_osr_str(buf, pos)
        username, pos = _read_osr_str(buf, pos)
        _rep_hash, pos = _read_osr_str(buf, pos)

        c300, c100, c50, cgeki, ckatu, cmiss = struct.unpack_from("<HHHHHH", buf, pos)
        pos += 12
        score = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        max_combo = struct.unpack_from("<H", buf, pos)[0]
        pos += 2
        perfect = bool(buf[pos])
        pos += 1
        mods = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        # Skip life bar string
        if pos < len(buf):
            _life, pos = _read_osr_str(buf, pos)
        ts_str = ""
        if pos + 8 <= len(buf):
            ticks = struct.unpack_from("<Q", buf, pos)[0]
            if ticks > 504911232000000000:
                try:
                    dt = datetime.datetime(1, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=ticks / 10.0)
                    ts_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass

        is_v2 = bool(mods & (1 << 29))
        total = cgeki + c300 + ckatu + c100 + c50 + cmiss
        if total <= 0:
            acc = 100.0
        elif is_v2:
            acc = 100.0 * (cgeki * 305 + c300 * 300 + ckatu * 200 + c100 * 100 + c50 * 50) / (305.0 * total)
        else:
            acc = 100.0 * ((cgeki + c300) * 300 + ckatu * 200 + c100 * 100 + c50 * 50) / (300.0 * total)

        grade = compute_mania_grade(cgeki, c300, ckatu, c100, c50, cmiss, mods, is_v2=is_v2)

        return {
            "path": str(p),
            "filename": p.name,
            "mode": mode,
            "beatmap_hash": bm_hash.lower(),
            "username": username or "Player",
            "score": int(score),
            "max_combo": int(max_combo),
            "perfect": perfect,
            "mods": int(mods),
            "mods_text": mods_short_string(mods),
            "mod_list": decode_mods(mods),
            "accuracy": round(acc, 2),
            "grade": grade,
            "timestamp": ts_str,
            "hits": {
                "geki": int(cgeki),
                "300": int(c300),
                "katu": int(ckatu),
                "100": int(c100),
                "50": int(c50),
                "miss": int(cmiss),
            },
            "frame_count": 0,
        }
    except Exception:
        return None
