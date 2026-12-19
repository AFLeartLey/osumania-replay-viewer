"""Accurate osu!mania stable gameplay simulator & timeline state query engine."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    import rosu_pp_py as rosu
except ImportError:
    rosu = None

from .beatmap import Beatmap, HitObject, convert_standard_to_mania
from .replay import (
    ReplayData,
    clock_rate_from_mods,
    compute_mania_grade,
    score_multiplier_from_mods,
)


# Judgement IDs
JUDGEMENT_MAX = "300g"
JUDGEMENT_300 = "300"
JUDGEMENT_200 = "200"
JUDGEMENT_100 = "100"
JUDGEMENT_50 = "50"
JUDGEMENT_MISS = "miss"

SCOREV1_HIT_VALUE = {
    JUDGEMENT_MAX: 320,
    JUDGEMENT_300: 300,
    JUDGEMENT_200: 200,
    JUDGEMENT_100: 100,
    JUDGEMENT_50: 50,
    JUDGEMENT_MISS: 0,
}
SCOREV1_HIT_BONUS_VALUE = {
    JUDGEMENT_MAX: 32,
    JUDGEMENT_300: 32,
    JUDGEMENT_200: 16,
    JUDGEMENT_100: 8,
    JUDGEMENT_50: 4,
    JUDGEMENT_MISS: 0,
}
SCOREV1_HIT_BONUS = {
    JUDGEMENT_MAX: 2,
    JUDGEMENT_300: 1,
    JUDGEMENT_200: -8,
    JUDGEMENT_100: -24,
    JUDGEMENT_50: -44,
    JUDGEMENT_MISS: -100,
}


@dataclass
class HitWindows:
    w_max: float
    w_300: float
    w_200: float
    w_100: float
    w_50: float
    w_miss: float
    # Idle updates can straddle a fractional boundary even though the
    # judgement itself uses an integer window.
    idle_50_end: int = 0

    def judge(self, abs_err_ms: float) -> str:
        if abs_err_ms <= self.w_max:
            return JUDGEMENT_MAX
        if abs_err_ms <= self.w_300:
            return JUDGEMENT_300
        if abs_err_ms <= self.w_200:
            return JUDGEMENT_200
        if abs_err_ms <= self.w_100:
            return JUDGEMENT_100
        if abs_err_ms <= self.w_50:
            return JUDGEMENT_50
        return JUDGEMENT_MISS


def compute_hit_windows(od: float, mods: int) -> HitWindows:
    """Compute osu!mania stable hit windows (ms in beatmap time)."""
    is_ez = bool(mods & (1 << 1))
    is_hr = bool(mods & (1 << 4))
    is_v2 = bool(mods & (1 << 29))

    # ppy/osu ManiaHitWindows.cs (native mania). Stable operates on
    # integer windows before applying the 1.5x LN release allowance.
    perfect = 16.0
    if is_v2:
        # Stable stores OD as Single before interpolating the windows in
        # double precision. This matters at integer boundaries after mods.
        od = float(np.float32(od))
        perfect = 19.4 - (od - 5) * (0.6 if od < 5 else 1.1)
    scale = clock_rate_from_mods(mods)
    if is_ez:
        scale *= 1.4
    elif is_hr:
        scale /= 1.4
    base = [perfect] + [v - 3 * od for v in (64, 97, 127, 151, 188)]
    # Stable leaves the earliest V2 press boundary in unscaled map time.
    # Avoid classifying OD9 as 14 ms due to 14.999999999999998.
    return HitWindows(*(math.floor(v * scale + 1e-9) for v in base[:-1]),
                      math.floor(base[-1] if is_v2 else base[-1] * scale),
                      idle_50_end=math.ceil(base[-2] * scale - 1e-9))


# https://osu.ppy.sh/community/forums/topics/466617
# Log base cancels when dividing by the perfect play's combo weight.
# A one-hit segment has the same weight per hit as a two-hit segment
# (checked against stable replays with one isolated combo break).
_COMBO_WEIGHTS = (0.0,) + tuple(math.log(max(2, i)) for i in range(1, 401))


def _combo_weight(combo: int) -> float:
    return _COMBO_WEIGHTS[min(combo, 400)]


def _accuracy_points(accuracy: float) -> float:
    # Keep intermediate precision through the exponent, rounding only the sum.
    fraction = accuracy / 100
    return 800_000 * fraction ** (2 + 2 * fraction)


def recorded_combo_score(sim: "SimulationResult") -> Optional[int]:
    """Recover the component from a complete ScoreV2 record, up to score rounding."""
    replay = sim.replay
    maximum = sim.combo_score_max
    if not maximum or not replay.score or replay.beatmap_hash != sim.beatmap.md5:
        return None
    if sum(replay.to_summary()["hits"].values()) != len(sim.hit_events):
        return None
    accuracy_points = _accuracy_points(replay.accuracy) * maximum / 200_000
    points = round(replay.score - accuracy_points)
    return points if 0 <= points <= maximum else None


def _maximum_weight(count: int) -> float:
    return sum(_COMBO_WEIGHTS[:count + 1]) + max(0, count - 400) * _COMBO_WEIGHTS[400]


def _combine_ln_judgement(head_err: float, tail_err: float, windows: HitWindows) -> str:
    """osu!mania stable ScoreV1 combined hold-note judgement (head + tail)."""
    # In osu!stable, LN release has 1.5x window leniency and total error = |head| + |tail|
    # with specific thresholds (1.2x for 300g, 1.1x for 300, etc.)
    a_head = abs(head_err)
    a_tail = abs(tail_err)
    comb = a_head + a_tail
    if a_head <= windows.w_max * 1.2 and comb <= windows.w_max * 2.4:
        return JUDGEMENT_MAX
    if a_head <= windows.w_300 * 1.1 and comb <= windows.w_300 * 2.2:
        return JUDGEMENT_300
    if a_head <= windows.w_200 and comb <= windows.w_200 * 2:
        return JUDGEMENT_200
    if a_head <= windows.w_100 and comb <= windows.w_100 * 2:
        return JUDGEMENT_100
    return JUDGEMENT_50


@dataclass
class HitEvent:
    time: float           # ms when judgement fired
    object_index: int
    object_time: float    # target time (head or tail)
    column: int
    offset_ms: float      # hit_time - target_time (negative=early, positive=late)
    judgement: str        # 300g / 300 / 200 / 100 / 50 / miss
    is_hold_head: bool = False
    is_hold_tail: bool = False
    combo_break: bool = False
    combo_at_judgement: int = 0
    # Cumulative state right after this event:
    score: int = 0
    combo: int = 0
    max_combo: int = 0
    accuracy: float = 100.0
    hp: float = 1.0
    counts: Tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0)  # geki, 300, katu, 100, 50, miss
    ur: float = 0.0
    mean_offset: float = 0.0
    pp_current: float = 0.0
    pp_fc: float = 0.0


@dataclass
class KeyPressInterval:
    column: int
    start_time: float
    end_time: float


@dataclass
class ObjectRuntimeState:
    object_index: int
    head_hit_time: Optional[float] = None
    held_until: Optional[float] = None
    tail_end_time: Optional[float] = None
    head_missed: bool = False
    dropped_early: bool = False
    final_judgement: Optional[str] = None


@dataclass
class SimulationResult:
    beatmap: Beatmap
    replay: ReplayData
    windows: HitWindows
    clock_rate: float
    effective_objects: List[HitObject]
    hit_events: List[HitEvent]
    hit_event_times: List[float]
    key_intervals: List[KeyPressInterval]
    key_frame_times: List[float]
    key_frame_masks: List[int]
    object_states: Dict[int, ObjectRuntimeState]
    star_rating: float
    ss_pp: float
    final_pp: float
    final_score: int
    final_accuracy: float
    final_max_combo: int
    final_counts: Dict[str, int]
    final_grade: str
    final_ur: float
    hold_drops: List[Tuple[float, int]] = field(default_factory=list)
    combo_resets: List[float] = field(default_factory=list)
    peak_at_reset: List[int] = field(default_factory=list)
    combo_ticks: List[float] = field(default_factory=list)
    combo_segments: List[int] = field(default_factory=list)
    combo_score: Optional[int] = None
    combo_score_max: Optional[int] = None
    # Precomputed hit error samples for scatter plot / hit error bar
    hit_error_points: List[Dict[str, Any]] = field(default_factory=list)
    hp_curve: List[Tuple[float, float]] = field(default_factory=list)
    # Precomputed bisect indices for O(log N) queries
    hit_error_times: List[float] = field(default_factory=list)
    key_interval_starts: List[float] = field(default_factory=list)
    key_interval_prefix_max_end: List[float] = field(default_factory=list)
    col_iv_ends: List[List[float]] = field(default_factory=list)
    obj_times: List[float] = field(default_factory=list)
    obj_prefix_max_end: List[float] = field(default_factory=list)
    hp_curve_times: List[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.hit_error_times = [p["t"] for p in self.hit_error_points]
        self.key_interval_starts = [iv.start_time for iv in self.key_intervals]
        max_e = -1e18
        self.key_interval_prefix_max_end = []
        col_ends: List[List[float]] = [[] for _ in range(self.beatmap.key_count)]
        for iv in self.key_intervals:
            if iv.end_time > max_e:
                max_e = iv.end_time
            self.key_interval_prefix_max_end.append(max_e)
            if 0 <= iv.column < self.beatmap.key_count:
                col_ends[iv.column].append(iv.end_time)
        for lst in col_ends:
            lst.sort()
        self.col_iv_ends = col_ends

        self.obj_times = [o.time for o in self.effective_objects]
        self.obj_prefix_max_end = []
        max_oe = -1e18
        for o in self.effective_objects:
            if o.end_time > max_oe:
                max_oe = o.end_time
            self.obj_prefix_max_end.append(max_oe)
        self.hp_curve_times = [p[0] for p in self.replay.life_bar] if self.replay.life_bar else []

    def key_mask_at(self, time_ms: float) -> int:
        if not self.key_frame_times:
            return 0
        idx = bisect.bisect_right(self.key_frame_times, time_ms) - 1
        if idx < 0:
            return 0
        return self.key_frame_masks[idx]

    def last_key_press_time(self, column: int, time_ms: float) -> Optional[float]:
        """Return end_time of most recent press (or time_ms if currently pressed) in O(log N)."""
        mask = self.key_mask_at(time_ms)
        if mask & (1 << column):
            return time_ms
        if column < 0 or column >= len(self.col_iv_ends):
            return None
        ends = self.col_iv_ends[column]
        if not ends:
            return None
        idx = bisect.bisect_right(ends, time_ms) - 1
        return ends[idx] if idx >= 0 else None

    def query_key_intervals(self, min_end_ms: float, max_start_ms: float) -> List[KeyPressInterval]:
        """Return intervals overlapping [min_end_ms, max_start_ms] in O(log N + k)."""
        if not self.key_intervals:
            return []
        lo = bisect.bisect_left(self.key_interval_prefix_max_end, min_end_ms)
        hi = bisect.bisect_right(self.key_interval_starts, max_start_ms)
        if lo >= hi:
            return []
        return [iv for iv in self.key_intervals[lo:hi] if iv.end_time >= min_end_ms]

    def query_hit_errors(self, max_time_ms: float, min_time_ms: Optional[float] = None) -> List[Dict[str, Any]]:
        """Slice precomputed hit_error_points by time in O(log N + k)."""
        if not self.hit_error_points:
            return []
        hi = bisect.bisect_right(self.hit_error_times, max_time_ms)
        lo = bisect.bisect_left(self.hit_error_times, min_time_ms) if min_time_ms is not None else 0
        if lo >= hi:
            return []
        return self.hit_error_points[lo:hi]

    def state_at(self, time_ms: float) -> Dict[str, Any]:
        """O(log N) query of complete gameplay state at any beatmap timestamp (ms)."""
        idx = bisect.bisect_right(self.hit_event_times, time_ms) - 1
        if idx < 0:
            counts = (0, 0, 0, 0, 0, 0)
            score = 0
            combo = 0
            max_combo = 0
            acc = 100.0
            hp = 1.0
            ur = 0.0
            mean_off = 0.0
            pp_cur = 0.0
            pp_fc = self.ss_pp
            last_ev = None
        else:
            ev = self.hit_events[idx]
            counts = ev.counts
            score = ev.score
            combo = ev.combo
            max_combo = ev.max_combo
            acc = ev.accuracy
            hp = ev.hp
            ur = ev.ur
            mean_off = ev.mean_offset
            pp_cur = ev.pp_current
            pp_fc = ev.pp_fc
            last_ev = ev

        since = last_ev.time if last_ev else -math.inf
        if self.combo_resets:
            drop = bisect.bisect_right(self.combo_resets, time_ms) - 1
            if drop >= 0 and (not last_ev or self.combo_resets[drop] > last_ev.time):
                combo = 0
                since = self.combo_resets[drop]
                max_combo = max(max_combo, self.peak_at_reset[drop])

        if self.combo_ticks:
            before = bisect.bisect_right(self.combo_ticks, since)
            combo += bisect.bisect_right(self.combo_ticks, time_ms) - before
            max_combo = max(max_combo, combo)

        # Smooth HP from replay life_bar if available (O(log N))
        if self.hp_curve_times:
            lb_idx = bisect.bisect_right(self.hp_curve_times, time_ms) - 1
            if lb_idx >= 0:
                hp = max(0.0, min(1.0, self.replay.life_bar[lb_idx][1]))

        # Recent hit errors within last 4500ms (for native hit error bar)
        recent_errors: List[Dict[str, Any]] = []
        if idx >= 0:
            j = idx
            while j >= 0 and (time_ms - self.hit_events[j].time) <= 4500.0:
                hev = self.hit_events[j]
                if hev.judgement != JUDGEMENT_MISS:
                    recent_errors.append({
                        "time": hev.time,
                        "offset": hev.offset_ms,
                        "judgement": hev.judgement,
                        "age_ms": time_ms - hev.time,
                    })
                j -= 1
            recent_errors.reverse()

        # Recent per-column hit events (for lighting explosions within 350ms)
        col_explosions: Dict[int, Dict[str, Any]] = {}
        if idx >= 0:
            j = idx
            while j >= 0 and (time_ms - self.hit_events[j].time) <= 350.0:
                hev = self.hit_events[j]
                if hev.column not in col_explosions and hev.judgement != JUDGEMENT_MISS:
                    col_explosions[hev.column] = {
                        "time": hev.time,
                        "age_ms": time_ms - hev.time,
                        "judgement": hev.judgement,
                        "is_hold": hev.is_hold_head or hev.is_hold_tail,
                    }
                j -= 1

        # Current KPS in O(log N) via bisect on key_interval_starts
        kps_window = 1000.0 * self.clock_rate
        k_hi = bisect.bisect_right(self.key_interval_starts, time_ms)
        k_lo = bisect.bisect_left(self.key_interval_starts, time_ms - kps_window)
        kps = max(0, k_hi - k_lo)

        grade = compute_mania_grade(
            counts[0], counts[1], counts[2], counts[3], counts[4], counts[5],
            self.replay.mods,
            is_v2=bool(self.replay.mods & (1 << 29)),
        )

        return {
            "time_ms": time_ms,
            "score": score,
            "combo": combo,
            "max_combo": max_combo,
            "accuracy": acc,
            "hp": hp,
            "ur": ur,
            "mean_offset": mean_off,
            "pp_current": pp_cur,
            "pp_fc": pp_fc,
            "pp_ss": self.ss_pp,
            "star_rating": self.star_rating,
            "grade": grade,
            "counts": {
                "geki": counts[0],
                "300": counts[1],
                "katu": counts[2],
                "100": counts[3],
                "50": counts[4],
                "miss": counts[5],
            },
            "key_mask": self.key_mask_at(time_ms),
            "kps": kps,
            "last_judgement": {
                "judgement": last_ev.judgement,
                "time": last_ev.time,
                "age_ms": time_ms - last_ev.time,
                "offset_ms": last_ev.offset_ms,
            } if last_ev is not None else None,
            "recent_errors": recent_errors,
            "col_explosions": col_explosions,
            "hit_event_index": idx,
        }


def _random_columns(keys: int, seed: int) -> List[int]:
    """Replay the seeded .NET Framework Random.Next(0, keys) draw order."""
    modulus = 2147483647
    state = [0] * 56
    previous = 161803398 - min(abs(seed), modulus)
    state[55] = previous
    current = 1
    for i in range(1, 55):
        index = 21 * i % 55
        state[index] = current
        previous, current = current, (previous - current) % modulus
    for _ in range(4):
        for i in range(1, 56):
            state[i] = (state[i] - state[1 + (i + 30) % 55]) % modulus

    result = []
    i = 0
    while len(result) < keys:
        i = i % 55 + 1
        state[i] = (state[i] - state[1 + (i + 20) % 55]) % modulus
        column = int(state[i] * (1.0 / modulus) * keys)
        if column not in result:
            result.append(column)
    return result


def _apply_column_mods(objects: List[HitObject], key_count: int, mods: int,
                       seed: Optional[int] = None) -> List[HitObject]:
    """Apply stable's fixed Random permutation before Mirror."""
    columns = (_random_columns(key_count, seed) if mods & (1 << 21) and seed is not None
               else list(range(key_count)))
    is_mirror = bool(mods & (1 << 30))
    out: List[HitObject] = []
    for o in objects:
        col = columns[o.column]
        if is_mirror:
            col = key_count - 1 - col
        out.append(
            HitObject(
                index=o.index,
                column=col,
                time=o.time,
                end_time=o.end_time,
                is_hold=o.is_hold,
                hit_sound=o.hit_sound,
                normal_set=o.normal_set,
                addition_set=o.addition_set,
                custom_index=o.custom_index,
                volume=o.volume,
                filename=o.filename,
            )
        )
    return out


def _extract_key_edges(replay: ReplayData, key_count: int) -> Tuple[List[List[Tuple[float, bool]]], List[KeyPressInterval], List[float], List[int]]:
    """Extract per-column (time, is_press) edge transitions and press intervals from replay frames."""
    edges: List[List[Tuple[float, bool]]] = [[] for _ in range(key_count)]
    intervals: List[KeyPressInterval] = []
    open_start: List[Optional[float]] = [None] * key_count

    times: List[float] = []
    masks: List[int] = []
    prev_mask = 0

    for fr in replay.frames:
        t = fr.time
        mask = fr.key_mask
        times.append(t)
        masks.append(mask)
        diff = mask ^ prev_mask
        if diff:
            for col in range(key_count):
                bit = 1 << col
                if diff & bit:
                    pressed = bool(mask & bit)
                    edges[col].append((t, pressed))
                    if pressed:
                        open_start[col] = t
                    elif open_start[col] is not None:
                        intervals.append(KeyPressInterval(col, open_start[col], t))
                        open_start[col] = None
        prev_mask = mask

    last_t = times[-1] if times else 0.0
    for col in range(key_count):
        if open_start[col] is not None:
            intervals.append(KeyPressInterval(col, open_start[col], last_t + 50.0))

    intervals.sort(key=lambda iv: (iv.start_time, iv.column))
    return edges, intervals, times, masks


def _frame_at_or_after(times, target, max_gap, stall_limit=0):
    """Use the recorded update for an automatic judgement in continuous play."""
    idx = bisect.bisect_left(times, target)
    if 0 < idx < len(times) and times[idx] - times[idx - 1] <= max_gap:
        return times[idx]
    if stall_limit and _within_stall(times, idx, max_gap, stall_limit):
        return times[idx]
    return target


def _within_stall(times, idx, max_gap, stall_limit):
    """Recognise adjacent delayed frames bounded by normal sampling on both sides."""
    if not 1 < idx < len(times) - 1 or times[idx] - times[idx - 1] > stall_limit:
        return False
    first = last = idx
    while first > 1 and max_gap < times[first - 1] - times[first - 2] <= stall_limit:
        first -= 1
    while last + 1 < len(times) and max_gap < times[last + 1] - times[last] <= stall_limit:
        last += 1
    return (1 < first < last < len(times) - 1
            and times[first - 1] - times[first - 2] <= max_gap
            and times[last + 1] - times[last] <= max_gap)


def _append_hold_ticks(ticks, times, max_gap, press, obj, last_held):
    # The next recorded update must still be inside the hold. Keep the
    # press-relative tick time for ordering against intervening drops:
    # re-grabbing another lane on that update must not move the tick
    # from the broken combo into the new one.
    tick = press + 100
    while tick <= last_held:
        due = max(obj.time, tick)
        update = _frame_at_or_after(times, due, max_gap)
        if update > last_held:
            break
        ticks.append((due, update, obj.index))
        tick += 100


def _v1_hold(obj, state, windows, edges, cursor, drops, gaps, ticks,
             later_edges, kf_times, max_gap):
    """V1 has one combined result and independent 100 ms hold ticks."""
    start, end = obj.time, obj.end_time
    when = end + windows.w_100
    opening = end - windows.w_50
    press = release = None
    check = start + windows.w_50
    first = cursor
    while first < len(edges) and not edges[first][1]:
        check = max(check, edges[first][0])
        first += 1
    if first == len(edges) or edges[first][0] > check:
        if check >= opening:
            when = min(when, check)
        else:
            state.dropped_early = True
            drops.append((_frame_at_or_after(kf_times, check, max_gap), obj.column, obj.index))
    while cursor < len(edges):
        t, down = edges[cursor]
        if t >= when:
            break
        cursor += 1
        if down:
            if state.head_hit_time is None:
                state.head_hit_time = t
            press = t
            release = None
        elif press is not None and release is None:
            release = t
            # A tick can precede key-up in an earlier frame of the same ms.
            last_held = release if (release, obj.column, True) in later_edges else release - 1
            _append_hold_ticks(ticks, kf_times, max_gap, press, obj, min(end, last_held))
            if t >= opening:
                when = t
                break
            drops.append((t, obj.column, obj.index))
            state.dropped_early = True
            regrab = edges[cursor][0] if cursor < len(edges) else math.inf
            until = min(start + windows.w_50 + 1, regrab - 1, opening - 1)
            if until > t:
                gaps.append((t, until, obj.column, obj.index, min(regrab, opening)))
            if opening <= start + windows.w_50 + 1 and opening < regrab:
                when = opening
                break
    if press is not None and release is None:
        _append_hold_ticks(ticks, kf_times, max_gap, press, obj, end)
        when = end + windows.w_50
        release = when
    state.tail_end_time = when
    state.head_missed = press is None
    if release is None or release < opening:
        grade = JUDGEMENT_MISS
    else:
        head_error = press - start if press >= start - windows.w_50 else end - start - 1
        grade = _combine_ln_judgement(head_error, release - end, windows)
        if state.dropped_early and grade in (JUDGEMENT_MAX, JUDGEMENT_300):
            grade = JUDGEMENT_200
    state.final_judgement = grade
    return cursor, HitEvent(time=when, object_index=obj.index, object_time=end, column=obj.column,
                            offset_ms=(release if release is not None else when) - end,
                            judgement=grade, is_hold_tail=True)


def _v2_idle_step(times: List[float]) -> int:
    """Estimate the last idle update from the fast end of the frame distribution."""
    # Recorded frames omit unchanged input. The median spacing therefore
    # overestimates the update interval. Use the lower 5% of frame gaps
    # and cap the estimate at 2 ms, even for long stretches of silence.
    if len(times) < 100:
        return 1
    fast = sum(b - a <= 1 for a, b in zip(times, times[1:]))
    return 1 if fast * 20 >= len(times) - 1 else 2


def _v2_tail(
    obj: HitObject, state: ObjectRuntimeState, windows: HitWindows,
    edges: List[Tuple[float, bool]], cursor: int, next_time: float,
    drops: List[Tuple[float, int, int]], gaps: List[Tuple[float, float, int, int, float]],
    frame_times: List[float], later_edges: Dict[Tuple[float, int, bool], int],
    head_expiry: Optional[float] = None, press_on_update: bool = True,
) -> Tuple[int, HitEvent]:
    """Resolve the end of a hold independently of its head and any combo drops."""
    end = obj.end_time
    timeout = math.ceil(end + windows.w_100 * 1.5)
    # In overlapping windows the next head takes precedence at its timestamp.
    # A wide gap extends the re-grab opportunity to the next early window.
    cutoff = min(obj.time + windows.w_50, next_time - 1)
    cutoff += max(0, next_time - obj.time - 2 * windows.w_50)
    opening = end - windows.w_50
    released = None
    when = timeout
    held = state.head_hit_time is not None
    valid_head = held and abs(state.head_hit_time - obj.time) <= windows.w_50
    if not held:
        # A missed head cannot acquire the key held over from a previous note.
        # Its idle check is delayed until that key is released.
        check = head_expiry if head_expiry is not None else obj.time + windows.w_100
        # A later object can own a press before this head expires. Inspect
        # the physical key state without consuming that object's edges.
        look = cursor
        while look < len(edges) and edges[look][0] < check:
            look += 1
        pressing = press_on_update and look < len(edges) and edges[look] == (check, True)
        if pressing and check > cutoff:
            # The next note owns this press. Its physical key state delays
            # the missed hold's idle check until key-up, just as for a key
            # already down. A later frame in this ms cannot delay the check.
            look += 1
            if look < len(edges):
                pressing = False
        if look < len(edges) and not edges[look][1]:
            check = edges[look][0]
        # A previous LN may already have consumed this release edge.
        # Its key-up still permits an idle check on the newly expired LN.
        if not pressing and obj.time + windows.w_50 <= check < timeout:
            if check >= opening:
                when = check
            else:
                drops.append((check, obj.column, obj.index))
                state.dropped_early = True
    while cursor < len(edges):
        t, down = edges[cursor]
        if t >= when or (down and t > cutoff):
            break
        cursor += 1
        if down:
            held = True
            # A re-grab clears the previous head result for subsequent
            # idle checks. It does not replace the scored head judgement.
            valid_head = True
        elif held:
            held = False
            released = t
            if t >= opening:
                when = t
                break
            state.dropped_early = True
            drops.append((t, obj.column, obj.index))
            if valid_head and t <= obj.time + windows.w_50:
                regrab = edges[cursor][0] if cursor < len(edges) else math.inf
                # Re-grabs end the gap at a particular frame, which can
                # follow another idle update in the same millisecond.
                until = min(obj.time + windows.w_50 + 1, opening - 1)
                if until > t:
                    gaps.append((t, until, obj.column, obj.index, min(regrab, opening)))
                last_idle = obj.time + windows.w_50 + 1
                if opening <= last_idle + 1 and opening <= regrab:
                    # The first update inside the tail window can itself
                    # re-grab the hold. Only an earlier idle frame ends it,
                    # even when both frames share the same millisecond.
                    first = bisect.bisect_left(frame_times, opening)
                    update = frame_times[first] if first < len(frame_times) else opening
                    if opening > last_idle:
                        # Estimate the final update at the edge of the head
                        # window. A late frame cannot reopen an expired hold.
                        if update != opening or (windows.idle_50_end == windows.w_50
                                                  and _v2_idle_step(frame_times) == 1):
                            continue
                    if update < regrab or (regrab, obj.column, False) in later_edges:
                        # An isolated stall can span the opening. Judge
                        # alongside the other objects on the resumed frame.
                        when = min(update, timeout)
                        break
    if held:
        state.held_until = timeout
    elif released is not None:
        state.held_until = released
    # Stable grades the last release timestamp even at timeout. Its initial
    # value of zero is within the release window for some opening notes.
    last_release = 0 if released is None else released
    grade = windows.judge(abs(last_release - end) / 1.5)
    if state.dropped_early and grade != JUDGEMENT_MISS:
        grade = JUDGEMENT_50
    state.final_judgement = grade
    state.tail_end_time = when
    return cursor, HitEvent(time=when, object_index=obj.index, object_time=end, column=obj.column,
                            offset_ms=(released if released is not None else when) - end,
                            judgement=grade, is_hold_tail=True)


def simulate_replay(beatmap: Beatmap, replay: ReplayData, *, calculate_pp: bool = True) -> SimulationResult:
    """Simulate an osu!mania replay against a beatmap with osu!stable accuracy."""
    mods = replay.mods
    if beatmap.mode == 0 and replay.mode == 3 and mods & (1 << 29):
        beatmap = convert_standard_to_mania(beatmap, mods)
    key_count = beatmap.key_count
    clock_rate = clock_rate_from_mods(mods)
    windows = compute_hit_windows(beatmap.overall_difficulty, mods)
    is_v2 = bool(mods & (1 << 29))
    is_autoplay = bool(mods & (1 << 11))

    eff_objects = _apply_column_mods(beatmap.hit_objects, key_count, mods, replay.random_seed)

    # If replay has Autoplay mod or no frames, synthesize perfect frames!
    if is_autoplay or not replay.frames:
        synth_events: List[Tuple[float, int, bool]] = []
        for obj in eff_objects:
            synth_events.append((obj.time, obj.column, True))
            rel_t = obj.end_time if obj.is_hold else (obj.time + 55.0)
            synth_events.append((rel_t, obj.column, False))
        synth_events.sort(key=lambda e: (e[0], 0 if not e[2] else 1))
        edges: List[List[Tuple[float, bool]]] = [[] for _ in range(key_count)]
        intervals: List[KeyPressInterval] = []
        kf_times: List[float] = []
        kf_masks: List[int] = []
        cur_mask = 0
        open_s: List[Optional[float]] = [None] * key_count
        for t, col, pressed in synth_events:
            edges[col].append((t, pressed))
            if pressed:
                cur_mask |= (1 << col)
                open_s[col] = t
            else:
                cur_mask &= ~(1 << col)
                if open_s[col] is not None:
                    intervals.append(KeyPressInterval(col, open_s[col], t))
                    open_s[col] = None
            kf_times.append(t)
            kf_masks.append(cur_mask)
        intervals.sort(key=lambda iv: (iv.start_time, iv.column))
    else:
        edges, intervals, kf_times, kf_masks = _extract_key_edges(replay, key_count)

    # Stable can record several input states within the same millisecond.
    # Only simultaneous changes in one frame follow beatmap object order.
    later_edges = {}
    for i in range(1, len(kf_times)):
        if kf_times[i] == kf_times[i - 1]:
            changed = kf_masks[i] ^ kf_masks[i - 1]
            while changed:
                bit = changed & -changed
                later_edges[kf_times[i], bit.bit_length() - 1, not (bit & kf_masks[i])] = i
                changed ^= bit

    max_gap = math.ceil(2 * 1000 / 60 * clock_rate)
    stall_limit = math.ceil(100 * clock_rate) if is_v2 else 0
    # Match key presses/releases per column to hit objects
    raw_events: List[HitEvent] = []
    drops = []
    gaps = []
    ticks = []
    timed_misses = set()
    release_delayed_heads = set()
    obj_states: Dict[int, ObjectRuntimeState] = {}

    objects_by_col: List[List[HitObject]] = [[] for _ in range(key_count)]
    for o in eff_objects:
        objects_by_col[o.column].append(o)

    # Matching is asymmetric. Stable replay data puts late expiry near
    # the 100 window, while early presses can still consume a miss.
    late_limit = windows.w_100
    for col in range(key_count):
        col_objs = objects_by_col[col]
        col_edges = edges[col]
        edge_idx = 0
        n_edges = len(col_edges)

        blocked_until = -math.inf
        for position, obj in enumerate(col_objs):
            st = ObjectRuntimeState(object_index=obj.index)
            obj_states[obj.index] = st

            # Advance edge pointer past presses that are too early (< obj.time - w_miss)
            while edge_idx < n_edges and col_edges[edge_idx][0] < max(blocked_until, obj.time - windows.w_miss):
                edge_idx += 1

            if not is_v2:
                if obj.is_hold:
                    edge_idx, tail = _v1_hold(
                        obj, st, windows, col_edges, edge_idx, drops, gaps, ticks,
                        later_edges, kf_times, max_gap,
                    )
                    raw_events.append(tail)
                    # An idle check postponed by a physically held key is a
                    # release, not an expiry. Preserve earlier tick deadlines.
                    if tail.judgement == JUDGEMENT_MISS and tail.time in (
                        obj.time + windows.w_50, obj.end_time - windows.w_50,
                        obj.end_time + windows.w_100,
                    ):
                        timed_misses.add(obj.index)
                    blocked_until = obj.time
                    continue
                blocked_until = obj.time

            # Expire before processing the boundary frame. A V2 press at the
            # next same-column note already belongs to that note.
            hit_press_time: Optional[float] = None
            scan = edge_idx
            deadline = obj.time + late_limit
            if is_v2:
                next_time = col_objs[position + 1].time if position + 1 < len(col_objs) else math.inf
                deadline = min(deadline, next_time)
            while scan < n_edges and col_edges[scan][0] < deadline:
                t_ev, is_down = col_edges[scan]
                if is_down:
                    hit_press_time = t_ev
                    edge_idx = scan + 1
                    break
                scan += 1

            if hit_press_time is None:
                # A held LN consumes the column's update until release or
                # timeout, even if the next note has already expired.
                expired = obj.time + late_limit
                if not is_v2:
                    timed_misses.add(obj.index)
                if is_v2 and position:
                    prior = col_objs[position - 1]
                    previous = obj_states[prior.index]
                    if previous.held_until is not None:
                        # A physical release may be on the second update at
                        # this timestamp. The blocked head cannot expire on
                        # the first update, before the column is available.
                        if expired <= previous.held_until < prior.end_time + 1.5 * windows.w_100:
                            release_delayed_heads.add(obj.index)
                        expired = max(expired, previous.held_until)
                if is_v2:
                    # A resumed frame can cross both the head expiry and
                    # the idle check, even in a series of stalled updates.
                    k = bisect.bisect_left(kf_times, expired)
                    if (1 < k < len(kf_times) - 1
                            and (obj.is_hold or kf_times[k] <= obj.time + windows.w_50)
                            and ((kf_times[k - 1] - kf_times[k - 2] <= max_gap
                                  and kf_times[k + 1] - kf_times[k] <= max_gap)
                                 or _within_stall(kf_times, k, max_gap, stall_limit))):
                        expired = kf_times[k]
                    if not obj.is_hold and scan < n_edges:
                        # Select the column target before expiring the tap.
                        # Only a later update can hit a future note.
                        t, down = col_edges[scan]
                        if (down and t <= obj.time + windows.w_50 and t < next_time
                                and (t, col, False) not in later_edges
                                and t == _frame_at_or_after(kf_times, expired, max_gap, stall_limit)):
                            edge_idx = scan + 1
                st.head_missed = True
                st.final_judgement = JUDGEMENT_MISS
                raw_events.append(HitEvent(
                    time=expired,
                    object_index=obj.index,
                    object_time=obj.time,
                    column=col,
                    offset_ms=expired - obj.time,
                    judgement=JUDGEMENT_MISS,
                    is_hold_head=obj.is_hold,
                ))
                if obj.is_hold and is_v2:
                    edge_idx, tail = _v2_tail(
                        obj, st, windows, col_edges, edge_idx, next_time, drops, gaps,
                        kf_times, later_edges, expired, press_on_update=(expired, col, False) not in later_edges,
                    )
                    raw_events.append(tail)
                continue

            head_err = hit_press_time - obj.time
            st.head_hit_time = hit_press_time

            if not obj.is_hold:
                j = windows.judge(abs(head_err))
                st.final_judgement = j
                raw_events.append(HitEvent(
                    time=hit_press_time,
                    object_index=obj.index,
                    object_time=obj.time,
                    column=col,
                    offset_ms=head_err,
                    judgement=j,
                ))
            else:
                if is_v2:
                    # ScoreV2 judges head and tail independently
                    jh = windows.judge(abs(head_err))
                    raw_events.append(HitEvent(
                        time=hit_press_time,
                        object_index=obj.index,
                        object_time=obj.time,
                        column=col,
                        offset_ms=head_err,
                        judgement=jh,
                        is_hold_head=True,
                    ))

                    edge_idx, tail = _v2_tail(
                        obj, st, windows, col_edges, edge_idx, next_time, drops, gaps, kf_times, later_edges,
                    )
                    raw_events.append(tail)
                    continue

    # Expiry and idle tail judgements run on an update, before input
    # for that object. Keep nominal timing across gaps in the replay
    # (intro skips, incomplete plays or sparse synthetic test frames).
    for ev in raw_events:
        if ev.is_hold_tail and not is_v2:
            # Holding past the end also produces an automatic judgement,
            # even when the combined result is a hit.
            automatic = (ev.judgement == JUDGEMENT_MISS
                         or ev.time == ev.object_time + windows.w_50)
        elif ev.is_hold_tail:
            automatic = (ev.time >= ev.object_time + 1.5 * windows.w_100
                         or ev.time != ev.object_time + ev.offset_ms)
        else:
            automatic = obj_states[ev.object_index].head_missed
        if not automatic:
            continue
        ev.time = _frame_at_or_after(kf_times, ev.time, max_gap, stall_limit)
        if not ev.is_hold_tail:
            ev.offset_ms = ev.time - ev.object_time
        else:
            obj_states[ev.object_index].tail_end_time = ev.time

    def event_order(e):
        on_release = e.is_hold_tail or e.object_index in release_delayed_heads
        rank = later_edges.get((e.time, e.column, on_release), 0)
        return e.time, rank, e.object_index

    raw_events.sort(key=event_order)

    # Score, accuracy, combo, HP, UR accumulation
    total_judgements = max(1, len(raw_events))
    mod_mult = score_multiplier_from_mods(mods)
    max_score = 1_000_000.0
    bonus = 100.0
    score_acc = 0.0
    segments = []
    drops.sort()
    reset_after = set()
    resets = set()
    if drops or (ticks and timed_misses):
        event_keys = [event_order(ev) for ev in raw_events]
    if drops:
        # A release and an unrelated hit may share a frame. Apply the drop
        # between objects in stable traversal order, not before every hit.
        reset_keys = {(t, later_edges.get((t, col, True), 0), index)
                      for t, col, index in drops}
        idle_step = _v2_idle_step(kf_times) if is_v2 and gaps else 1
        for start, end, col, index, stop in gaps:
            if idle_step > 1 and end < stop:
                # A slower update may be the first one past the head
                # window. Never add a second idle update after expiry.
                k = bisect.bisect_left(kf_times, end)
                if k < len(kf_times) and kf_times[k] == end + 1 < stop:
                    end += 1
            first = bisect.bisect_left(event_keys, (start, later_edges.get((start, col, True), 0)))
            stop_frame = later_edges.get((stop, col, False), 0) if is_v2 and stop <= end else 0
            last = bisect.bisect_left(event_keys, min((end + 1, 0), (stop, stop_frame)))
            for j in range(first, last):
                t, frame, _ = event_keys[j]
                reset_keys.add((t, frame, index))
                # An idle hold is checked again on the following replay
                # frame. That frame may share the timestamp of this hit,
                # or already contain a re-grab / enter the tail window.
                current = frame or bisect.bisect_left(kf_times, t)
                following = current + 1 if current < len(kf_times) and kf_times[current] == t else current
                if (following < len(kf_times) and (kf_times[following], following) < (stop, stop_frame)
                        and (t < end or (is_v2 and kf_times[following] == t))):
                    # The idle state expires at the end of the head
                    # window. Never carry its reset into a later chord.
                    update = min(end, kf_times[following])
                    reset_keys.add((update, following if update == t else 0, index))
        for key in reset_keys:
            t = key[0]
            pos = bisect.bisect_left(event_keys, key)
            if pos and raw_events[pos - 1].time == t:
                reset_after.add(pos - 1)
            else:
                resets.add(t)
        drops = [(t, col) for t, col, index in drops]
    # A tick belongs to its LN's turn on the update. A preceding expiry
    # in the same frame starts a new combo before this tick is awarded.
    ticks_after = {}
    deferred = []
    first_expiry = {}
    if ticks and timed_misses:
        for t, frame, index in event_keys:
            if frame == 0 and index in timed_misses:
                first_expiry.setdefault(t, index)
    pending_ticks, ticks = ticks, []
    for due, update, index in pending_ticks:
        if first_expiry.get(update, index) < index:
            # Other columns may score between the expiry and this LN.
            pos = bisect.bisect_left(event_keys, (update, 0, index)) - 1
            ticks_after[pos] = ticks_after.get(pos, 0) + 1
            deferred.append(update)
        else:
            ticks.append(due)
    ticks.sort()
    if ticks and gaps:
        times = ticks
        for start, end, *_ in gaps:
            for j in range(bisect.bisect_left(times, start), bisect.bisect_left(times, end)):
                resets.add(times[j] + 1)
    resets = sorted(resets)
    peak_at_reset = []
    drop_index = 0
    weighted_hits = 0.0
    combo_points = 0.0
    if is_v2:
        mod_mult = score_multiplier_from_mods(mods & ~1)  # NF has no V2 penalty
        max_weight = _maximum_weight(total_judgements)
    tick_index = 0
    combo = 0
    max_combo = 0
    hp = 1.0
    c_geki = c_300 = c_katu = c_100 = c_50 = c_miss = 0

    offsets_sq_sum = 0.0
    offsets_sum = 0.0
    offsets_n = 0

    hit_error_points: List[Dict[str, Any]] = []
    hp_curve: List[Tuple[float, float]] = [(max(0.0, beatmap.first_object_time - 500.0), 1.0)]

    # Prepare rosu-pp-py difficulty & gradual performance for exact official SR & live PP
    star_rating = 0.0
    ss_pp = 0.0
    gradual_perf = None
    rosu_beatmap = None
    if calculate_pp and rosu is not None:
        try:
            rosu_beatmap = rosu.Beatmap(path=beatmap.path)
            if beatmap.mode == 3 and rosu_beatmap.mode == rosu.GameMode.Osu:
                rosu_beatmap.convert(rosu.GameMode.Mania, mods)
            diff_calc = rosu.Difficulty(mods=mods, lazer=False)
            diff_attrs = diff_calc.calculate(rosu_beatmap)
            star_rating = float(getattr(diff_attrs, "stars", 0.0) or 0.0)
            perf_ss = rosu.Performance(mods=mods, lazer=False, accuracy=100.0)
            ss_attrs = perf_ss.calculate(rosu_beatmap)
            ss_pp = float(getattr(ss_attrs, "pp", 0.0) or 0.0)
            gradual_perf = diff_calc.gradual_performance(rosu_beatmap)
        except Exception:
            rosu_beatmap = None
            gradual_perf = None

    # Pre-calculate HP drain scale
    hp_drain = beatmap.hp_drain_rate

    for idx_ev, ev in enumerate(raw_events):
        while drop_index < len(resets) and resets[drop_index] <= ev.time:
            stop = bisect.bisect_right(ticks, resets[drop_index], tick_index)
            combo += stop - tick_index
            tick_index = stop
            max_combo = max(max_combo, combo)
            peak_at_reset.append(max_combo)
            if combo:
                segments.append(combo)
            combo = 0
            drop_index += 1
        if tick_index < len(ticks):
            stop = bisect.bisect_right(ticks, ev.time, tick_index)
            combo += stop - tick_index
            tick_index = stop
            max_combo = max(max_combo, combo)
        j = ev.judgement
        previous_combo = combo
        ev.combo_break = j == JUDGEMENT_MISS
        if ev.combo_break:
            if combo:
                segments.append(combo)
            combo = 0
        if j == JUDGEMENT_MAX:
            c_geki += 1
            combo += 1
            hp = min(1.0, hp + 0.015)
        elif j == JUDGEMENT_300:
            c_300 += 1
            combo += 1
            hp = min(1.0, hp + 0.012)
        elif j == JUDGEMENT_200:
            c_katu += 1
            combo += 1
            hp = min(1.0, hp + 0.005)
        elif j == JUDGEMENT_100:
            c_100 += 1
            combo += 1
            hp = max(0.0, hp - 0.01 * (1.0 + hp_drain * 0.05))
        elif j == JUDGEMENT_50:
            c_50 += 1
            combo += 1
            hp = max(0.0, hp - 0.03 * (1.0 + hp_drain * 0.08))
        else:
            c_miss += 1
            combo = 0
            hp = max(0.0, hp - 0.07 * (1.0 + hp_drain * 0.1))

        if combo > max_combo:
            max_combo = combo

        total_so_far = c_geki + c_300 + c_katu + c_100 + c_50 + c_miss
        if is_v2:
            acc = 100.0 * (c_geki * 305 + c_300 * 300 + c_katu * 200 + c_100 * 100 + c_50 * 50) / (305.0 * total_so_far)
        else:
            acc = 100.0 * ((c_geki + c_300) * 300 + c_katu * 200 + c_100 * 100 + c_50 * 50) / (300.0 * total_so_far)

        if is_v2:
            weighted_hits += min(300, SCOREV1_HIT_VALUE[j]) * _combo_weight(combo)
            ratio = weighted_hits / (300 * max_weight)
            combo_points = 200_000 * mod_mult * ratio
            accuracy_points = _accuracy_points(acc) * total_so_far / total_judgements
            score_acc = combo_points + mod_mult * accuracy_points
        else:
            # osu!mania ScoreV1 formula
            hv = SCOREV1_HIT_VALUE[j]
            hbv = SCOREV1_HIT_BONUS_VALUE[j]
            bonus = max(0.0, min(100.0, bonus + SCOREV1_HIT_BONUS[j]))
            if previous_combo and previous_combo % 384 == 0:
                bonus = 100.0
            base_part = (max_score * mod_mult * 0.5 / total_judgements) * (hv / 320.0)
            bonus_part = (max_score * mod_mult * 0.5 / total_judgements) * (hbv * math.sqrt(bonus) / 320.0)
            score_acc += base_part + bonus_part

        if j != JUDGEMENT_MISS:
            offsets_n += 1
            offsets_sum += ev.offset_ms
            offsets_sq_sum += ev.offset_ms * ev.offset_ms
            mean_off = offsets_sum / offsets_n
            var = max(0.0, (offsets_sq_sum / offsets_n) - (mean_off * mean_off))
            ur = math.sqrt(var) * 10.0
            hit_error_points.append({
                "t": round(ev.time, 1),
                "err": round(ev.offset_ms, 2),
                "j": j,
                "col": ev.column,
            })
        else:
            mean_off = (offsets_sum / offsets_n) if offsets_n > 0 else 0.0
            var = max(0.0, (offsets_sq_sum / offsets_n) - (mean_off * mean_off)) if offsets_n > 0 else 0.0
            ur = math.sqrt(var) * 10.0

        ev.combo_at_judgement = combo
        if idx_ev in reset_after and combo:
            segments.append(combo)
            combo = 0
        if idx_ev in ticks_after:
            combo += ticks_after[idx_ev]
            max_combo = max(max_combo, combo)
        ev.score = int(round(score_acc))
        ev.combo = combo
        ev.max_combo = max_combo
        ev.accuracy = acc
        ev.hp = hp
        ev.counts = (c_geki, c_300, c_katu, c_100, c_50, c_miss)
        ev.ur = ur
        ev.mean_offset = mean_off

        if idx_ev % max(1, total_judgements // 200) == 0 or idx_ev == total_judgements - 1:
            hp_curve.append((ev.time, hp))

        # Live PP calculation (step gradual_perf if available)
        if gradual_perf is not None and rosu is not None:
            try:
                state = rosu.ScoreState(
                    max_combo=max_combo,
                    n_geki=c_geki,
                    n300=c_300,
                    n_katu=c_katu,
                    n100=c_100,
                    n50=c_50,
                    misses=c_miss,
                )
                pa = gradual_perf.next(state)
                if pa is not None:
                    ev.pp_current = float(getattr(pa, "pp", 0.0) or 0.0)
                else:
                    ev.pp_current = raw_events[idx_ev - 1].pp_current if idx_ev > 0 else 0.0
            except Exception:
                ev.pp_current = raw_events[idx_ev - 1].pp_current if idx_ev > 0 else 0.0
        else:
            # Fallback smooth PP estimate scaled by progress & accuracy
            prog = total_so_far / total_judgements
            ev.pp_current = ss_pp * prog * ((acc / 100.0) ** 4)

        # Estimate live FC PP smoothly (compute exact every ~25 hits or at end)
        if rosu_beatmap is not None and rosu is not None and (idx_ev % 25 == 0 or idx_ev == total_judgements - 1):
            try:
                rem = max(0, total_judgements - total_so_far)
                p_fc = rosu.Performance(
                    mods=mods,
                    lazer=False,
                    n_geki=c_geki + rem,
                    n300=c_300,
                    n_katu=c_katu,
                    n100=c_100,
                    n50=c_50,
                    misses=0,
                )
                ev.pp_fc = float(getattr(p_fc.calculate(rosu_beatmap), "pp", ss_pp) or ss_pp)
            except Exception:
                ev.pp_fc = ss_pp
        elif idx_ev > 0:
            ev.pp_fc = raw_events[idx_ev - 1].pp_fc
        else:
            ev.pp_fc = ss_pp

    # Calibrate final score/pp cleanly against replay header when replay has authentic stats
    final_counts = {
        "geki": c_geki,
        "300": c_300,
        "katu": c_katu,
        "100": c_100,
        "50": c_50,
        "miss": c_miss,
    }
    final_score = raw_events[-1].score if raw_events else replay.score
    final_acc = raw_events[-1].accuracy if raw_events else replay.accuracy
    final_max_combo = raw_events[-1].max_combo if raw_events else replay.max_combo
    final_ur = raw_events[-1].ur if raw_events else 0.0
    final_pp = raw_events[-1].pp_current if raw_events else 0.0

    # Compute exact final PP using replay's official hit counts if available
    if rosu_beatmap is not None and rosu is not None and (replay.count_geki + replay.count_300 + replay.count_katu + replay.count_100 + replay.count_50 + replay.count_miss) > 0:
        try:
            p_fin = rosu.Performance(
                mods=mods,
                lazer=False,
                n_geki=replay.count_geki,
                n300=replay.count_300,
                n_katu=replay.count_katu,
                n100=replay.count_100,
                n50=replay.count_50,
                misses=replay.count_miss,
            )
            final_pp = float(getattr(p_fin.calculate(rosu_beatmap), "pp", final_pp) or final_pp)
        except Exception:
            pass

    final_grade = compute_mania_grade(
        c_geki, c_300, c_katu, c_100, c_50, c_miss, mods, is_v2=is_v2
    )

    return SimulationResult(
        beatmap=beatmap,
        replay=replay,
        windows=windows,
        clock_rate=clock_rate,
        effective_objects=eff_objects,
        hit_events=raw_events,
        hit_event_times=[e.time for e in raw_events],
        key_intervals=intervals,
        key_frame_times=kf_times,
        key_frame_masks=kf_masks,
        object_states=obj_states,
        star_rating=star_rating,
        ss_pp=ss_pp,
        final_pp=final_pp,
        final_score=final_score,
        final_accuracy=final_acc,
        final_max_combo=final_max_combo,
        final_counts=final_counts,
        peak_at_reset=peak_at_reset,
        combo_ticks=sorted(ticks + deferred),
        hold_drops=drops,
        combo_resets=resets,
        combo_segments=segments + ([combo] if combo else []),
        combo_score=round(combo_points) if is_v2 else None,
        combo_score_max=round(200_000 * mod_mult) if is_v2 else None,
        final_grade=final_grade,
        final_ur=final_ur,
        hit_error_points=hit_error_points,
        hp_curve=hp_curve,
    )
