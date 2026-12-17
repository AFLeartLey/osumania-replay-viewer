"""Faithful Python/NumPy port of Sunny Rework (Sunny Algorithm) from LeoBlackMT/osumania_map_analyser.

Matches sunnyAlgorithm.js + sunnyCore.js + reworkMathCore.js semantics for accurate
Sunny SR and smoothed difficulty graph generation used to estimate osu!mania Dan grades.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from typing import Any, Dict, List, Tuple

import numpy as np

from .beatmap import Beatmap
from .replay import clock_rate_from_mods

# Key count K -> adjacent column cross coefficients (0..K)
CROSS_MATRIX: List[List[float]] = [
    [-1.0],
    [0.075, 0.075],
    [0.125, 0.05, 0.125],
    [0.125, 0.125, 0.125, 0.125],
    [0.175, 0.25, 0.05, 0.25, 0.175],
    [0.175, 0.25, 0.175, 0.175, 0.25, 0.175],
    [0.225, 0.35, 0.25, 0.05, 0.25, 0.35, 0.225],
    [0.225, 0.35, 0.25, 0.225, 0.225, 0.25, 0.35, 0.225],
    [0.275, 0.45, 0.35, 0.25, 0.05, 0.25, 0.35, 0.45, 0.275],
    [0.275, 0.45, 0.35, 0.25, 0.275, 0.275, 0.25, 0.35, 0.45, 0.275],
    [0.325, 0.55, 0.45, 0.35, 0.25, 0.05, 0.25, 0.35, 0.45, 0.55, 0.325],
]

TARGET_PERCENTILES = [0.945, 0.935, 0.925, 0.915, 0.845, 0.835, 0.825, 0.815]

BREAK_ZERO_THRESHOLD_MS = 400.0
GRAPH_RESAMPLE_INTERVAL_MS = 100.0
SMOOTH_SIGMA_MS = 800.0


def _smooth_on_corners(x: np.ndarray, f: np.ndarray, window: float, scale: float = 1.0, mode: str = "sum") -> np.ndarray:
    """Vectorized exact cumulative-sum sliding integral matching reworkMathCore.smoothOnCorners."""
    n = len(x)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    F = np.zeros(n, dtype=np.float64)
    if n > 1:
        F[1:] = np.cumsum(f[:-1] * np.diff(x))

    a = np.maximum(x - window, x[0])
    b = np.minimum(x + window, x[-1])

    ia = np.clip(np.searchsorted(x, a, side="right") - 1, 0, n - 1)
    ib = np.clip(np.searchsorted(x, b, side="right") - 1, 0, n - 1)

    qa = np.where(a <= x[0], 0.0, np.where(a >= x[-1], F[-1], F[ia] + f[ia] * (a - x[ia])))
    qb = np.where(b <= x[0], 0.0, np.where(b >= x[-1], F[-1], F[ib] + f[ib] * (b - x[ib])))
    val = qb - qa

    if mode == "avg":
        span = b - a
        return np.where(span > 0.0, val / np.maximum(1e-12, span), 0.0)
    return scale * val


def _step_interp(new_x: np.ndarray, old_x: np.ndarray, old_vals: np.ndarray) -> np.ndarray:
    """Exact Sunny D1 stepInterp (`oldX[idx+1] < x` strict inequality)."""
    if len(old_x) == 0:
        return np.zeros(len(new_x), dtype=np.float64)
    idx = np.searchsorted(old_x, new_x, side="left") - 1
    idx = np.clip(idx, 0, len(old_vals) - 1)
    return old_vals[idx]


def _gaussian_filter_1d(data: np.ndarray, sigma_samples: float) -> np.ndarray:
    if len(data) == 0 or not math.isfinite(sigma_samples) or sigma_samples <= 0:
        return data.copy()
    radius = max(1, int(4.0 * sigma_samples + 0.5))
    ks = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * ((ks / sigma_samples) ** 2))
    kernel /= kernel.sum()
    padded = np.pad(data, (radius, radius), mode="constant", constant_values=0.0)
    return np.convolve(padded, kernel, mode="valid")


def _rescale_high(sr: float) -> float:
    return sr if sr <= 9.0 else 9.0 + (sr - 9.0) * (1.0 / 1.2)


def _build_ln_sparse(ln_seq: List[Tuple[int, int, int]], T: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    diff: Dict[int, float] = {}
    for _k, h, t in ln_seq:
        t0 = min(h + 60, t)
        t1 = min(h + 120, t)
        diff[t0] = diff.get(t0, 0.0) + 1.3
        diff[t1] = diff.get(t1, 0.0) - 0.3
        diff[t] = diff.get(t, 0.0) - 1.0

    points_set = {0, T}
    points_set.update(diff.keys())
    points = np.array(sorted(points_set), dtype=np.float64)
    if len(points) < 2:
        return np.array([0.0, float(T)]), np.array([0.0]), np.array([0.0, 0.0])

    values = np.zeros(len(points) - 1, dtype=np.float64)
    cumsum = np.zeros(len(points), dtype=np.float64)
    curr = 0.0
    for i in range(len(points) - 1):
        pt = int(points[i])
        if pt in diff:
            curr += diff[pt]
        v = min(curr, 2.5 + 0.5 * curr)
        values[i] = v
        cumsum[i + 1] = cumsum[i] + (points[i + 1] - points[i]) * v
    return points, values, cumsum


def _ln_sum(t_start: float, t_end: float, points: np.ndarray, values: np.ndarray, cumsum: np.ndarray) -> float:
    if t_end <= t_start or len(points) < 2:
        return 0.0
    if t_end <= points[0] or t_start >= points[-1]:
        return 0.0
    s = max(t_start, points[0])
    e = min(t_end, points[-1])
    i = max(0, min(len(values) - 1, int(np.searchsorted(points, s, side="right")) - 1))
    j = max(0, min(len(values) - 1, int(np.searchsorted(points, e, side="right")) - 1))
    if i == j:
        return (e - s) * values[i]
    total = (points[i + 1] - s) * values[i]
    total += float(cumsum[j] - cumsum[i + 1])
    total += (e - points[j]) * values[j]
    return total


def calculate_sunny(beatmap: Beatmap, mods: int = 0) -> Dict[str, Any]:
    """Compute Sunny Rework SR & smoothed difficulty graph matching osumania_map_analyser."""
    K = beatmap.key_count
    objs = beatmap.hit_objects
    if not objs or K <= 0:
        return {"sunny_sr": 0.0, "ln_ratio": 0.0, "graph": []}

    speed_rate = clock_rate_from_mods(mods)
    time_scale = 1.0 / speed_rate if speed_rate > 0 else 1.0

    # OD adjustment matching sunnyAlgorithm.js
    od = beatmap.overall_difficulty
    if mods & (1 << 4):  # HR
        od = 6.462 + 0.715 * od
    elif mods & (1 << 1):  # EZ
        od = -20.761 + 2.566 * od

    raw_ln_count = sum(1 for o in objs if o.is_hold)
    ln_ratio = raw_ln_count / max(1, len(objs))

    note_seq: List[Tuple[int, int, int]] = []
    for o in objs:
        h = int(math.floor(o.time * time_scale))
        t = int(math.floor(o.end_time * time_scale)) if o.is_hold else -1
        note_seq.append((o.column, h, t))

    x = 0.3 * math.sqrt(max(1.0, 64.5 - math.ceil(od * 3.0)) / 500.0)
    x = min(x, 0.6 * (x - 0.09) + 0.09)

    note_seq.sort(key=lambda n: (n[1], n[0]))
    if len(note_seq) <= 2:
        return {"sunny_sr": 0.0, "ln_ratio": ln_ratio, "graph": []}
    # D3: drop earliest note matching ManiaDifficultyCalculator
    note_seq.pop(0)

    note_seq_by_col: List[List[Tuple[int, int, int]]] = [[] for _ in range(K)]
    for n in note_seq:
        if 0 <= n[0] < K:
            note_seq_by_col[n[0]].append(n)

    ln_seq = [n for n in note_seq if n[2] >= 0]
    tail_seq = sorted(ln_seq, key=lambda n: n[2])

    max_head = max(n[1] for n in note_seq)
    max_tail = max((n[2] for n in note_seq), default=0)
    T = max(max_head, max_tail) + 1

    # Corners
    corners_base = {0, T}
    corners_a = {0, T}
    for _k, h, t in note_seq:
        corners_base.add(h)
        corners_base.add(h + 501)
        corners_base.add(h - 499)
        corners_base.add(h + 1)
        corners_a.add(h)
        corners_a.add(h + 1000)
        corners_a.add(h - 1000)
        if t >= 0:
            corners_base.add(t)
            corners_base.add(t + 501)
            corners_base.add(t - 499)
            corners_base.add(t + 1)
            corners_a.add(t)
            corners_a.add(t + 1000)
            corners_a.add(t - 1000)

    base_corners = np.array(sorted(s for s in corners_base if 0 <= s <= T), dtype=np.float64)
    a_corners = np.array(sorted(s for s in corners_a if 0 <= s <= T), dtype=np.float64)
    all_corners = np.unique(np.concatenate([base_corners, a_corners]))

    n_base = len(base_corners)
    n_a = len(a_corners)
    n_all = len(all_corners)
    if n_base < 2 or n_all < 2:
        return {"sunny_sr": 0.0, "ln_ratio": ln_ratio, "graph": []}

    # keyUsage & keyUsage400 (vectorized via difference arrays & searchsorted!)
    key_usage = np.zeros((K, n_base), dtype=bool)
    key_usage_400 = np.zeros((K, n_base), dtype=np.float64)
    corner_coeff = 3.75 / (400.0 ** 2)

    for k, h, t in note_seq:
        if not (0 <= k < K):
            continue
        s1 = max(h - 150, 0)
        e1 = h + 150 if t < 0 else min(t + 150, T - 1)
        l1 = int(np.searchsorted(base_corners, s1, side="left"))
        r1 = int(np.searchsorted(base_corners, e1, side="left"))
        if l1 < r1:
            key_usage[k, l1:r1] = True

        st = max(h, 0)
        en = h if t < 0 else min(t, T - 1)
        l400 = int(np.searchsorted(base_corners, st - 400, side="left"))
        l0 = int(np.searchsorted(base_corners, st, side="left"))
        r0 = int(np.searchsorted(base_corners, en, side="left"))
        r400 = int(np.searchsorted(base_corners, en + 400, side="left"))
        if l0 < r0:
            key_usage_400[k, l0:r0] += 3.75 + min(en - st, 1500) / 150.0
        if l400 < l0:
            key_usage_400[k, l400:l0] += 3.75 - corner_coeff * ((base_corners[l400:l0] - st) ** 2)
        if r0 < r400:
            key_usage_400[k, r0:r400] += 3.75 - corner_coeff * (np.abs(base_corners[r0:r400] - en) ** 2)

    # computeAnchor (vectorized over base_corners!)
    sorted_u400 = np.sort(key_usage_400, axis=0)[::-1]  # descending shape (K, n_base)
    if K > 1:
        c0 = sorted_u400[:-1]
        c1 = sorted_u400[1:]
        mask = c1 > 0.0
        ratio = np.where(mask, c1 / np.maximum(1e-12, c0), 0.0)
        term = np.where(mask, c0 * (1.0 - 4.0 * ((0.5 - ratio) ** 2)), 0.0)
        walk = term.sum(axis=0)
        # maxWalk sums all nonZeroCounts except the last nonzero count (matching loop i < nonZeroCounts.length - 1)
        max_walk = np.where(mask, c0, 0.0).sum(axis=0)
        anc_raw = np.where(max_walk > 0.0, walk / np.maximum(1e-12, max_walk), 0.0)
    else:
        anc_raw = np.zeros(n_base, dtype=np.float64)
    anchor = 1.0 + np.minimum(anc_raw - 0.18, 5.0 * ((anc_raw - 0.22) ** 3))

    # computeJbar
    jks = np.zeros((K, n_base), dtype=np.float64)
    delta_ks = np.full((K, n_base), 1e9, dtype=np.float64)
    for k in range(K):
        notes_k = note_seq_by_col[k]
        for i in range(len(notes_k) - 1):
            st_n = notes_k[i][1]
            en_n = notes_k[i + 1][1]
            li = int(np.searchsorted(base_corners, st_n, side="left"))
            ri = int(np.searchsorted(base_corners, en_n, side="left"))
            if li >= ri:
                continue
            delta = 0.001 * (en_n - st_n)
            if delta <= 0.0:
                continue
            val = (delta ** -1.0) * ((delta + 0.11 * (x ** 0.25)) ** -1.0)
            nerf = 1.0 - 7e-5 * ((0.15 + abs(delta - 0.08)) ** -4.0)
            jks[k, li:ri] = val * nerf
            delta_ks[k, li:ri] = delta

    jbar_ks = np.zeros((K, n_base), dtype=np.float64)
    for k in range(K):
        jbar_ks[k] = _smooth_on_corners(base_corners, jks[k], 500.0, 0.001, "sum")

    w_ks = 1.0 / np.maximum(1e-9, delta_ks)
    jbar_num = (np.maximum(jbar_ks, 0.0) ** 5 * w_ks).sum(axis=0)
    jbar_den = np.maximum(1e-9, w_ks.sum(axis=0))
    jbar_base = (jbar_num / jbar_den) ** 0.2
    jbar = np.interp(all_corners, base_corners, jbar_base)

    # computeXbar
    if 1 <= K <= 10:
        cross_coeff = CROSS_MATRIX[K]
        xks = np.zeros((K + 1, n_base), dtype=np.float64)
        fast_cross = np.zeros((K + 1, n_base), dtype=np.float64)
        for k in range(K + 1):
            if k == 0:
                pair_notes = note_seq_by_col[0]
            elif k == K:
                pair_notes = note_seq_by_col[K - 1]
            else:
                pair_notes = sorted(note_seq_by_col[k - 1] + note_seq_by_col[k], key=lambda n: n[1])

            for i in range(1, len(pair_notes)):
                st_n = pair_notes[i - 1][1]
                en_n = pair_notes[i][1]
                li = int(np.searchsorted(base_corners, st_n, side="left"))
                ri = int(np.searchsorted(base_corners, en_n, side="left"))
                if li >= ri:
                    continue
                delta = 0.001 * (en_n - st_n)
                val = 0.16 * (max(x, delta) ** -2.0)

                idx_l = min(li, n_base - 1)
                idx_r = min(ri, n_base - 1)
                l_km1 = key_usage[k - 1, idx_l] if (k - 1) >= 0 else False
                r_km1 = key_usage[k - 1, idx_r] if (k - 1) >= 0 else False
                l_k = key_usage[k, idx_l] if k < K else False
                r_k = key_usage[k, idx_r] if k < K else False
                if ((not l_km1) and (not r_km1)) or ((not l_k) and (not r_k)):
                    val *= 1.0 - cross_coeff[k]

                fast = max(0.0, 0.4 * (max(delta, 0.06, 0.75 * x) ** -2.0) - 80.0)
                xks[k, li:ri] = val
                fast_cross[k, li:ri] = fast

        cc = np.array(cross_coeff, dtype=np.float64)[:, None]
        sum1 = (xks * cc).sum(axis=0)
        fc_weighted = fast_cross * cc
        sum2 = np.sqrt(np.maximum(0.0, fc_weighted[:-1] * fc_weighted[1:])).sum(axis=0)
        xbar_base = _smooth_on_corners(base_corners, sum1 + sum2, 500.0, 0.001, "sum")
    else:
        xbar_base = np.zeros(n_base, dtype=np.float64)
    xbar = np.interp(all_corners, base_corners, xbar_base)

    # computePbar
    ln_pts, ln_vals, ln_cumsum = _build_ln_sparse(ln_seq, T)
    p_step = np.zeros(n_base, dtype=np.float64)
    for i in range(len(note_seq) - 1):
        hL = note_seq[i][1]
        hR = note_seq[i + 1][1]
        dt = hR - hL
        if dt < 1e-9:
            li = int(np.searchsorted(base_corners, hL, side="left"))
            ri = int(np.searchsorted(base_corners, hL, side="right"))
            if li < ri:
                spike = 1000.0 * ((max(1e-9, 0.02 * (4.0 / x - 24.0))) ** 0.25)
                p_step[li:ri] += spike
            continue
        li = int(np.searchsorted(base_corners, hL, side="left"))
        ri = int(np.searchsorted(base_corners, hR, side="left"))
        if li >= ri:
            continue
        delta = 0.001 * dt
        v = 1.0 + 6.0 * 0.001 * _ln_sum(hL, hR, ln_pts, ln_vals, ln_cumsum)
        expr = 7.5 / delta
        b_val = (1.0 + 1.7e-7 * (expr - 160.0) * ((expr - 360.0) ** 2)) if (160.0 < expr < 360.0) else 1.0
        if delta < (2.0 * x) / 3.0:
            inner = max(1e-12, 0.08 * (x ** -1.0) * (1.0 - 24.0 * (x ** -1.0) * ((delta - x / 2.0) ** 2)))
        else:
            inner = max(1e-12, 0.08 * (x ** -1.0) * (1.0 - 24.0 * (x ** -1.0) * ((x / 6.0) ** 2)))
        inc = (delta ** -1.0) * (inner ** 0.25) * max(b_val, v)
        inc_max = max(inc, inc * 2.0 - 10.0)
        p_step[li:ri] += np.minimum(inc * anchor[li:ri], inc_max)

    pbar_base = _smooth_on_corners(base_corners, p_step, 500.0, 0.001, "sum")
    pbar = np.interp(all_corners, base_corners, pbar_base)

    # computeAbar
    a_step = np.ones(n_a, dtype=np.float64)
    map_idx = np.clip(np.searchsorted(base_corners, a_corners, side="left"), 0, n_base - 1)
    for i in range(n_a):
        idx = int(map_idx[i])
        cols = [k for k in range(K) if key_usage[k, idx]]
        for j in range(len(cols) - 1):
            k0, k1 = cols[j], cols[j + 1]
            dk0 = delta_ks[k0, idx]
            dk1 = delta_ks[k1, idx]
            dmax = max(dk0, dk1)
            d_val = abs(dk0 - dk1) + 0.4 * max(0.0, dmax - 0.11)
            if d_val < 0.02:
                a_step[i] *= min(0.75 + 0.5 * dmax, 1.0)
            elif d_val < 0.07:
                a_step[i] *= min(0.65 + 5.0 * d_val + 0.5 * dmax, 1.0)

    abar_base = _smooth_on_corners(a_corners, a_step, 250.0, 1.0, "avg")
    abar = np.interp(all_corners, a_corners, abar_base)

    # computeRbar
    times_by_col = [[n[1] for n in note_seq_by_col[k]] for k in range(K)]
    i_list: List[float] = []
    for k, h_i, t_i in tail_seq:
        tcol = times_by_col[k] if 0 <= k < K else []
        pos = bisect_left(tcol, h_i)
        h_j = note_seq_by_col[k][pos + 1][1] if (0 <= k < K and pos + 1 < len(note_seq_by_col[k])) else 1e9
        ih = 0.001 * abs(t_i - h_i - 80.0) / x
        it = 0.001 * abs(h_j - t_i - 80.0) / x
        i_list.append(2.0 / (2.0 + math.exp(-5.0 * (ih - 0.75)) + math.exp(-5.0 * (it - 0.75))))

    r_step = np.zeros(n_base, dtype=np.float64)
    for i in range(len(tail_seq) - 1):
        t_st = tail_seq[i][2]
        t_en = tail_seq[i + 1][2]
        li = int(np.searchsorted(base_corners, t_st, side="left"))
        ri = int(np.searchsorted(base_corners, t_en, side="left"))
        if li >= ri or t_en <= t_st:
            continue
        delta_r = 0.001 * (t_en - t_st)
        r_val = 0.08 * (delta_r ** -0.5) * (x ** -1.0) * (1.0 + 0.8 * (i_list[i] + i_list[i + 1]))
        r_step[li:ri] = r_val

    rbar_base = _smooth_on_corners(base_corners, r_step, 500.0, 0.001, "sum")
    rbar = np.interp(all_corners, base_corners, rbar_base)

    # computeCAndKs
    note_hit_times = np.sort(np.array([n[1] for n in note_seq], dtype=np.float64))
    note_hit_times_v2 = np.sort(
        np.array([v for n in note_seq for v in ((n[1], n[2]) if n[2] >= 0 else (n[1],))], dtype=np.float64)
    )
    c_step = np.searchsorted(note_hit_times, base_corners + 500.0, side="left") - np.searchsorted(note_hit_times, base_corners - 500.0, side="left")
    c_step_v2 = np.searchsorted(note_hit_times_v2, base_corners + 500.0, side="left") - np.searchsorted(note_hit_times_v2, base_corners - 500.0, side="left")
    ks_step = np.maximum(1.0, key_usage.sum(axis=0).astype(np.float64))

    c_arr = _step_interp(all_corners, base_corners, c_step.astype(np.float64))
    c_arr_v2 = _step_interp(all_corners, base_corners, c_step_v2.astype(np.float64))
    ks_arr = _step_interp(all_corners, base_corners, ks_step)

    # Combine DAll (vectorized)
    left_part = (np.power(np.maximum(0.0, abar), 3.0 / ks_arr) * np.minimum(jbar, 8.0 + 0.85 * jbar)) ** 1.5
    right_part = (np.power(np.maximum(0.0, abar), 2.0 / 3.0) * (0.8 * pbar + rbar * 35.0 / (c_arr + 8.0))) ** 1.5
    s_all = np.power(0.4 * left_part + 0.6 * right_part, 2.0 / 3.0)
    t_all = (np.power(np.maximum(0.0, abar), 3.0 / ks_arr) * xbar) / (xbar + s_all + 1.0)
    d_all = 2.7 * np.sqrt(np.maximum(0.0, s_all)) * np.power(np.maximum(0.0, t_all), 1.5) + s_all * 0.27

    gaps = np.zeros(n_all, dtype=np.float64)
    gaps[0] = (all_corners[1] - all_corners[0]) / 2.0
    gaps[-1] = (all_corners[-1] - all_corners[-2]) / 2.0
    if n_all > 2:
        gaps[1:-1] = (all_corners[2:] - all_corners[:-2]) / 2.0

    eff_weights = c_arr_v2 * gaps
    order = np.argsort(d_all, kind="mergesort")
    d_sorted = d_all[order]
    w_sorted = eff_weights[order]

    cum_w = np.cumsum(w_sorted)
    total_w = float(cum_w[-1]) if len(cum_w) and cum_w[-1] > 0 else 1.0
    norm_cum_w = cum_w / total_w

    p_idxs = [min(len(d_sorted) - 1, int(np.searchsorted(norm_cum_w, p, side="left"))) for p in TARGET_PERCENTILES]
    p93 = float(np.mean(d_sorted[p_idxs[:4]]))
    p83 = float(np.mean(d_sorted[p_idxs[4:]]))

    den = float(w_sorted.sum())
    weighted_mean = float((np.sum((d_sorted ** 5) * w_sorted) / max(1e-12, den)) ** 0.2)

    sr = (0.88 * p93) * 0.25 + (0.94 * p83) * 0.20 + weighted_mean * 0.55

    ln_len_term = sum(min(t - h, 1000) / 200.0 for _k, h, t in ln_seq)
    total_notes = len(note_seq) + 0.5 * ln_len_term
    sr *= total_notes / (total_notes + 60.0)
    sr = _rescale_high(sr) * 0.975

    # Smoothed difficulty graph (applyProximityEnvelope + smoothDForGraph)
    t_start, t_end = float(all_corners[0]), float(all_corners[-1])
    uniform_times = np.arange(t_start, t_end + GRAPH_RESAMPLE_INTERVAL_MS, GRAPH_RESAMPLE_INTERVAL_MS, dtype=np.float64)
    if len(uniform_times) > 2:
        idx_u = np.searchsorted(note_hit_times, uniform_times, side="left")
        after_d = np.where(idx_u < len(note_hit_times), np.abs(note_hit_times[np.minimum(idx_u, len(note_hit_times) - 1)] - uniform_times), np.inf)
        before_d = np.where(idx_u > 0, np.abs(note_hit_times[np.maximum(idx_u - 1, 0)] - uniform_times), np.inf)
        dist_u = np.minimum(after_d, before_d)

        # Proximity envelope on all_corners
        idx_c = np.searchsorted(note_hit_times, all_corners, side="left")
        aft_c = np.where(idx_c < len(note_hit_times), np.abs(note_hit_times[np.minimum(idx_c, len(note_hit_times) - 1)] - all_corners), np.inf)
        bef_c = np.where(idx_c > 0, np.abs(note_hit_times[np.maximum(idx_c - 1, 0)] - all_corners), np.inf)
        dist_c = np.minimum(aft_c, bef_c)
        env = 0.5 * (1.0 + np.cos(math.pi * np.clip(dist_c / 500.0, 0.0, 1.0)))
        d_pre = d_all * env

        uniform_d = np.interp(uniform_times, all_corners, d_pre)
        uniform_d = np.where(dist_u > BREAK_ZERO_THRESHOLD_MS, 0.0, uniform_d)
        smoothed = _gaussian_filter_1d(uniform_d, SMOOTH_SIGMA_MS / GRAPH_RESAMPLE_INTERVAL_MS)
        smoothed = np.where(dist_u > BREAK_ZERO_THRESHOLD_MS, 0.0, smoothed)

        # Downsample graph to <= 160 points, converting time back to original beatmap ms
        step = max(1, len(uniform_times) // 160)
        g_times = uniform_times[::step] * speed_rate
        g_vals = smoothed[::step]
        graph = [{"t": round(float(t_v), 1), "v": round(float(v_v), 3)} for t_v, v_v in zip(g_times, g_vals)]
    else:
        graph = []

    return {
        "sunny_sr": round(float(sr), 2),
        "ln_ratio": round(float(ln_ratio), 4),
        "graph": graph,
    }
