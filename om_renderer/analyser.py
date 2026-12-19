"""Comprehensive osu!mania map difficulty, Dan & pattern analyser (inspired by LeoBlackMT/osumania_map_analyser).

Computes:
- Sunny Rework Star Rating & smoothed difficulty curve + official osu!mania Dan estimation
- Official osu!mania Star Rating & strain timeline via rosu-pp-py
- Top-5 Pattern Clusters (Stream / Jumpstream / Handstream / Chordjack / Jack / LN / Tech)
- Multi-dimensional skill ratings & RC/LN note density curves
"""

from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np

try:
    import rosu_pp_py as rosu
except ImportError:
    rosu = None

from .beatmap import Beatmap
from .dan_tables import estimate_dan
from .replay import clock_rate_from_mods
from .sunny_rework import calculate_sunny


def _compute_pattern_clusters(
    chords: List[Dict[str, Any]],
    beatmap: Beatmap,
    rate: float,
    key_count: int,
    ln_ratio: float,
) -> List[Dict[str, Any]]:
    """Classify note segments into YAVSRG/osumania_map_analyser pattern clusters with BPM & share%."""
    if len(chords) < 2:
        return []

    eff_bpm = round(beatmap.base_bpm * rate)
    counts: Dict[str, float] = {}
    colors = {
        "LN": "#FFD866",
        "Stream": "#56B6FF",
        "Jumpstream": "#69F0AE",
        "Handstream": "#38BDF8",
        "Chordjack": "#FF6E7A",
        "Jack": "#FB7185",
        "Tech": "#D09BFF",
    }

    last_col_time: Dict[int, float] = {}
    prev_t = chords[0]["time"]
    prev_cols = chords[0]["cols"]
    prev_ioi = None

    for ch in chords[1:]:
        t = ch["time"]
        cols = ch["cols"]
        sz = len(cols)
        ioi = max(15.0, (t - prev_t) / rate)
        overlap = len(cols & prev_cols)
        has_ln = ch["lns"] > 0

        # Detect single/chord jack
        is_fast_jack = any((c in last_col_time and (t - last_col_time[c]) / rate < 175.0) for c in cols)
        weight = float(sz + ch["lns"] * 0.4)

        if has_ln and ln_ratio >= 0.25:
            cat = "LN"
        elif sz >= 3:
            cat = "Chordjack" if (overlap >= 2 or is_fast_jack) else "Handstream"
        elif sz == 2:
            cat = "Chordjack" if (overlap >= 1 and is_fast_jack) else "Jumpstream"
        else:
            if is_fast_jack:
                cat = "Jack"
            elif prev_ioi is not None and abs(ioi - prev_ioi) / max(15.0, prev_ioi) > 0.35:
                cat = "Tech"
            else:
                cat = "Stream"

        counts[cat] = counts.get(cat, 0.0) + weight
        for c in cols:
            last_col_time[c] = t
        prev_ioi = ioi
        prev_t = t
        prev_cols = cols

    if not counts:
        return []
    total_w = max(1e-9, sum(counts.values()))
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
    return [
        {
            "name": name,
            "bpm": eff_bpm,
            "share": round((w / total_w) * 100.0, 1),
            "color": colors.get(name, "#94A3B8"),
        }
        for name, w in ranked
        if (w / total_w) >= 0.02
    ]


def analyse_beatmap(beatmap: Beatmap, mods: int = 0) -> Dict[str, Any]:
    """Perform full Sunny + Dan + pattern + multi-skill + timeline difficulty analysis."""
    rate = clock_rate_from_mods(mods)
    objs = beatmap.hit_objects
    key_count = beatmap.key_count

    if not objs:
        return {
            "star_rating": 0.0,
            "sunny_sr": 0.0,
            "ss_pp": 0.0,
            "overall": 0.0,
            "dan": estimate_dan(0.0, 0.0, key_count),
            "mode_tag": "RC",
            "has_sv": False,
            "pattern_clusters": [],
            "sunny_graph": [],
            "skills": {"stream": 0.0, "chord": 0.0, "jack": 0.0, "ln": 0.0, "tech": 0.0, "stamina": 0.0},
            "dominant_skill": "None",
            "avg_nps": 0.0,
            "peak_nps": 0.0,
            "rc_count": 0,
            "ln_count": 0,
            "ln_ratio": 0.0,
            "sv_count": 0,
            "bpm_effective": round(beatmap.base_bpm * rate, 1),
            "timeline": [],
        }

    # 1. Sunny Rework SR & Difficulty Graph + Official Dan Estimate
    sunny_res = calculate_sunny(beatmap, mods=mods)
    sunny_sr = float(sunny_res["sunny_sr"])

    # 2. Official rosu-pp-py SR, SS PP, and strain series
    star_rating = 0.0
    ss_pp = 0.0
    rosu_strains: List[float] = []
    rosu_section_len = 400.0
    if rosu is not None:
        try:
            rbm = rosu.Beatmap(path=beatmap.path)
            if beatmap.mode == 3 and rbm.mode == rosu.GameMode.Osu:
                rbm.convert(rosu.GameMode.Mania, mods)
            diff = rosu.Difficulty(mods=mods, lazer=False)
            da = diff.calculate(rbm)
            star_rating = float(getattr(da, "stars", 0.0) or 0.0)
            st = diff.strains(rbm)
            if hasattr(st, "strains"):
                rosu_strains = [float(x) for x in st.strains]
            if hasattr(st, "section_len"):
                rosu_section_len = float(st.section_len)
            pa = rosu.Performance(mods=mods, lazer=False, accuracy=100.0).calculate(rbm)
            ss_pp = float(getattr(pa, "pp", 0.0) or 0.0)
        except Exception:
            pass

    t_start = beatmap.first_object_time
    t_end = max(beatmap.last_object_time, t_start + 1000.0)
    duration_sec = max(1.0, (t_end - t_start) / (1000.0 * rate))

    rc_count = sum(1 for o in objs if not o.is_hold)
    ln_count = sum(1 for o in objs if o.is_hold)
    total_notes = len(objs)
    ln_ratio = ln_count / max(1, total_notes)

    sv_count = sum(1 for tp in beatmap.timing_points if not tp.uninherited and abs(tp.sv_multiplier - 1.0) > 0.02)
    dan_info = estimate_dan(sunny_sr if sunny_sr > 0 else star_rating, ln_ratio, key_count)
    mode_tag = "RC" if ln_ratio < 0.15 else ("LN" if ln_ratio >= 0.45 else "Mix")

    # Chord grouping
    chords: List[Dict[str, Any]] = []
    for o in objs:
        if chords and abs(o.time - chords[-1]["time"]) <= 12.0 * rate:
            chords[-1]["cols"].add(o.column)
            if o.is_hold:
                chords[-1]["lns"] += 1
            else:
                chords[-1]["rcs"] += 1
        else:
            chords.append({
                "time": o.time,
                "cols": {o.column},
                "lns": 1 if o.is_hold else 0,
                "rcs": 0 if o.is_hold else 1,
            })

    pattern_clusters = _compute_pattern_clusters(chords, beatmap, rate, key_count, ln_ratio)

    last_col_time: Dict[int, float] = {}
    jack_scores: List[float] = []
    stream_scores: List[float] = []
    chord_scores: List[float] = []
    tech_scores: List[float] = []

    prev_chord_time = None
    prev_chord_cols = set()
    prev_ioi = None

    for ch in chords:
        t = ch["time"]
        cols = ch["cols"]
        chord_size = len(cols)
        if prev_chord_time is not None:
            ioi_real = max(15.0, (t - prev_chord_time) / rate)
            cps = 1000.0 / ioi_real

            overlap = len(cols & prev_chord_cols)
            if chord_size <= 2 and overlap == 0:
                stream_scores.append(cps * (1.0 + 0.25 * (chord_size - 1)))
            else:
                stream_scores.append(cps * 0.4)

            if chord_size >= 2:
                chord_scores.append(cps * (chord_size ** 0.85))
            else:
                chord_scores.append(cps * 0.25)

            if prev_ioi is not None:
                ratio = max(ioi_real, prev_ioi) / max(10.0, min(ioi_real, prev_ioi))
                rhythm_var = min(2.5, abs(ratio - 1.0)) if ratio < 3.5 else 0.3
                tech_scores.append(cps * (0.4 + 0.65 * rhythm_var))
            prev_ioi = ioi_real

        for c in cols:
            if c in last_col_time:
                col_ioi_real = max(25.0, (t - last_col_time[c]) / rate)
                col_jps = 1000.0 / col_ioi_real
                if col_ioi_real < 260.0:
                    jack_scores.append(col_jps)
            last_col_time[c] = t

        prev_chord_time = t
        prev_chord_cols = cols

    def _p90(arr: List[float], scale: float) -> float:
        if not arr:
            return 0.0
        a = np.array(arr, dtype=np.float64)
        return round((0.65 * float(np.percentile(a, 90)) + 0.35 * float(np.percentile(a, 75))) * scale, 2)

    avg_nps = total_notes / duration_sec

    num_bins = 120
    bin_ms = max(250.0, (t_end - t_start) / num_bins)
    rc_bins = np.zeros(num_bins, dtype=np.float64)
    ln_bins = np.zeros(num_bins, dtype=np.float64)
    hold_active_bins = np.zeros(num_bins, dtype=np.float64)

    for o in objs:
        b = int(min(num_bins - 1, max(0, (o.time - t_start) / bin_ms)))
        if o.is_hold:
            ln_bins[b] += 1.0
            b_end = int(min(num_bins - 1, max(b, (o.end_time - t_start) / bin_ms)))
            hold_active_bins[b : b_end + 1] += 1.0
        else:
            rc_bins[b] += 1.0

    bin_real_sec = max(0.1, (bin_ms / 1000.0) / rate)
    rc_nps_arr = rc_bins / bin_real_sec
    ln_nps_arr = ln_bins / bin_real_sec
    total_nps_arr = rc_nps_arr + ln_nps_arr
    peak_nps = float(np.max(total_nps_arr)) if len(total_nps_arr) else 0.0

    ln_complexity = ln_nps_arr * (1.0 + 0.35 * np.minimum(key_count, hold_active_bins))
    ln_rating = round(float(np.percentile(ln_complexity, 92)) * 1.45, 2) if ln_count > 0 else 0.0

    k_norm = 1.0 if key_count <= 4 else (1.0 + 0.07 * (key_count - 4))
    stream_rating = round(_p90(stream_scores, 1.35 * k_norm), 2)
    chord_rating = round(_p90(chord_scores, 0.92 * k_norm), 2)
    jack_rating = round(_p90(jack_scores, 1.65), 2)
    tech_rating = round(_p90(tech_scores, 1.15 * k_norm), 2)
    length_factor = min(1.35, max(0.7, math.log10(max(10.0, duration_sec)) / 2.0))
    stamina_rating = round(float(np.percentile(total_nps_arr, 75)) * 1.15 * length_factor, 2)

    skills = {
        "stream": min(45.0, stream_rating),
        "chord": min(45.0, chord_rating),
        "jack": min(45.0, jack_rating),
        "ln": min(45.0, ln_rating),
        "tech": min(45.0, tech_rating),
        "stamina": min(45.0, stamina_rating),
    }

    sorted_skills = sorted(skills.values(), reverse=True)
    overall = round(sorted_skills[0] * 0.50 + sorted_skills[1] * 0.30 + sorted_skills[2] * 0.20, 2)
    dominant_skill = max(skills.items(), key=lambda kv: kv[1])[0].capitalize() if overall > 0 else "Balanced"

    timeline: List[Dict[str, float]] = []
    for i in range(num_bins):
        t_bin = t_start + (i + 0.5) * bin_ms
        if rosu_strains:
            s_idx = int(min(len(rosu_strains) - 1, max(0, t_bin / max(1.0, rosu_section_len))))
            strain_val = rosu_strains[s_idx]
        else:
            strain_val = float(total_nps_arr[i])
        timeline.append({
            "t": round(t_bin, 1),
            "nps": round(float(total_nps_arr[i]), 2),
            "rc_nps": round(float(rc_nps_arr[i]), 2),
            "ln_nps": round(float(ln_nps_arr[i]), 2),
            "strain": round(strain_val, 3),
        })

    return {
        "star_rating": round(star_rating, 2),
        "sunny_sr": sunny_sr,
        "ss_pp": round(ss_pp, 1),
        "overall": overall,
        "dan": dan_info,
        "mode_tag": mode_tag,
        "has_sv": sv_count > 0,
        "pattern_clusters": pattern_clusters,
        "sunny_graph": sunny_res["graph"],
        "skills": skills,
        "dominant_skill": dominant_skill,
        "avg_nps": round(avg_nps, 2),
        "peak_nps": round(peak_nps, 2),
        "rc_count": rc_count,
        "ln_count": ln_count,
        "ln_ratio": round(ln_ratio * 100.0, 1),
        "sv_count": sv_count,
        "bpm_effective": round(beatmap.base_bpm * rate, 1),
        "bpm_min": round(beatmap.min_bpm * rate, 1),
        "bpm_max": round(beatmap.max_bpm * rate, 1),
        "duration_sec": round(duration_sec, 1),
        "timeline": timeline,
    }
