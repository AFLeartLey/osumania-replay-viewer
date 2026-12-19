"""Infer a single lost mania tap from life samples and replay frame cadence.

This is an estimate of the scoring timeline. Neither physical key duration
nor lane identity is necessarily recoverable. Never consult score statistics
to decide whether to infer a tap or to choose between candidates.
"""
from bisect import bisect_left
from dataclasses import replace
import math

import numpy as np

from .simulator import simulate_replay
from .stall_probe import _press_window, with_tap


def without_statistics(replay):
    return replace(replay, count_geki=0, count_300=0, count_katu=0, count_100=0,
                   count_50=0, count_miss=0, score=0, max_combo=0, perfect=False)


def _calibrate(objects, hp):
    """Estimate stable's recovery multiplier from a perfect play.

    Use cumulative HP changes minus their running peak to model the 200
    HP ceiling. Long notes award two judgements. The lead-in is approximate
    and breaks are not modelled, so check against the whole life trace.
    """
    starts = np.array([o.time for o in objects], dtype=float)
    ends = np.array([o.end_time for o in objects], dtype=float)
    holds = ends > starts
    before = np.arange(len(objects)) + np.cumsum(holds) - holds
    elapsed = starts - starts[0] + 1000
    minimum = np.interp(hp, [0, 5, 10], [195, 160, 60])
    finish = np.interp(hp, [0, 5, 10], [198, 180, 80])
    surplus = np.interp(hp, [0, 5, 10], [8, 4, 0])
    multiplier, drain = 1.0, 0.05
    for _ in range(512):
        gain = (1.1 - hp * 0.1) * multiplier
        pre = before * gain - elapsed * drain
        post = (before + holds + 1) * gain - (elapsed + ends - starts) * drain
        peak = np.maximum.accumulate(np.maximum(0, post))
        if pre[0] <= minimum - 200 or np.any(pre[1:] - peak[:-1] <= minimum - 200):
            drain *= 0.96
        elif post[-1] - peak[-1] < finish - 200:
            drain *= 0.94
            multiplier *= 1.01
        elif post[-1] / len(objects) < surplus:
            drain *= 0.96
            multiplier *= 1.01
        else:
            return multiplier, drain
    return None


def _life_errors(events, samples, hp, multiplier, drain):
    """Compare the first judgement at each sampled timestamp, in HP units."""
    values = {"300g": multiplier * (1.1 - hp * .1), "300": multiplier * (1 - hp * .1),
              "200": multiplier * (.8 - hp * .08), "100": 0,
              "50": -.32 * (hp + 1), "miss": -1.5 * (hp + 1)}
    life = 200.0
    previous = events[0].time
    errors = {}
    for event in events:
        change = values[event.judgement]
        if event.judgement == "miss" and (event.is_hold_head or event.is_hold_tail):
            change *= .5
        life = min(200., max(0., life + change - (event.time - previous) * drain))
        previous = event.time
        if previous in samples and previous not in errors:
            errors[previous] = samples[previous] * 200 - life
    return errors


def _consistent_frames(raw, trial):
    """An abandoned expiry frame must still be explainable by input or sampling."""
    forced = set(trial.hit_event_times).union(trial.combo_resets)
    removed = set(raw.hit_event_times) - forced
    if not removed:
        return True
    times, masks = raw.key_frame_times, raw.key_frame_masks
    # Periodic unchanged input is recorded at about 60 Hz. Two passive
    # frames less than half a period apart suggest a missing score event.
    passive = [times[i] for i in range(1, len(times))
               if masks[i] == masks[i - 1] and times[i] not in forced]
    half_period = 1000 / 120 * raw.clock_rate
    for a, b in zip(passive, passive[1:]):
        if b - a < half_period and (a in removed or b in removed):
            return False
    return True


def _timeline(sim):
    return ([(e.time, e.judgement, e.combo_at_judgement, e.combo, e.score)
             for e in sim.hit_events], sim.combo_resets)


def infer_from_life(raw, max_attempts=64):
    """Return candidate frame indices only when all survivors agree on scoring."""
    replay = raw.replay
    if (not replay.mods & (1 << 29) or not raw.hit_events or not replay.life_bar
            or raw.beatmap.md5 != replay.beatmap_hash):
        return None
    frames = replay.frames
    limit = math.ceil(2 * 1000 / 60 * raw.clock_rate)
    gaps = [i for i in range(1, len(frames) - 1)
            if limit < frames[i].time - frames[i - 1].time <= 100 * raw.clock_rate
            and frames[i + 1].time - frames[i].time <= limit]
    if not gaps:
        return None
    hp = float(np.float32(raw.beatmap.hp_drain_rate))
    if not 0 <= hp <= 10:
        return None
    calibration = _calibrate(raw.effective_objects, hp)
    if calibration is None:
        return None
    samples = dict(replay.life_bar)
    errors = _life_errors(raw.hit_events, samples, hp, *calibration)
    # Values are rounded to hundredths of a 200 HP bar.
    mismatch = next((t for t, error in errors.items() if abs(error) > 1 + 1e-8), None)
    if mismatch is None:
        return None
    previous = sorted(samples)
    index = bisect_left(previous, mismatch)
    start = previous[index - 1] if index else -math.inf
    masked = without_statistics(replay)
    presses = [[] for _ in range(raw.beatmap.key_count)]
    for interval in raw.key_intervals:
        presses[interval.column].append(interval.start_time)
    alternatives = []
    timeline = None
    attempts = 0
    for i in gaps:
        before, current = frames[i - 1], frames[i]
        if not start < current.time <= mismatch:
            continue
        for col in range(raw.beatmap.key_count):
            if (before.key_mask | current.key_mask) & (1 << col):
                continue
            attempts += 1
            if attempts > max_attempts:
                return None
            trial = simulate_replay(raw.beatmap, with_tap(masked, i, col + 1), calculate_pp=False)
            residual = _life_errors(trial.hit_events, samples, hp, *calibration)
            if not errors.keys() <= residual.keys() or any(abs(x) > 1 + 1e-8 for x in residual.values()):
                continue
            if not _consistent_frames(raw, trial):
                continue
            signature = _timeline(trial)
            if timeline is not None and signature != timeline:
                return None
            timeline = signature
            # Repeat spacing is only an empirical plausibility check. It
            # must never break a tie between conflicting scoring histories.
            lane = presses[col]
            minimum = min((b - a for a, b in zip(lane, lane[1:])), default=0)
            if _press_window(lane, minimum, before.time, current.time) is None:
                continue
            alternatives.append(dict(frame_index=i, column=col + 1, start_ms=before.time,
                                     resume_ms=current.time, life_error=residual[mismatch]))
    if not alternatives:
        return None
    return dict(hypotheses=alternatives, attempts=attempts, sample_ms=mismatch,
                raw_life_error=errors[mismatch], samples_checked=len(errors))


def simulate_with_recovery(beatmap, replay, *, calculate_pp=True):
    """Return selected simulation, untouched simulation and optional evidence."""
    raw = simulate_replay(beatmap, replay, calculate_pp=calculate_pp)
    report = infer_from_life(raw)
    if report is None:
        return raw, raw, None
    # Pick a representative for display only. Equivalent lanes remain
    # available to the viewer, together with the original input stream.
    first = report["hypotheses"][0]
    trial = with_tap(replay, first["frame_index"], first["column"])
    recovered = simulate_replay(raw.beatmap, trial, calculate_pp=calculate_pp)
    return recovered, raw, report
