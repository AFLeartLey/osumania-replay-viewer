"""Counterfactual ScoreV2 input checks, independent of normal simulation."""
import math
from bisect import bisect_left
from dataclasses import replace

from .replay import ReplayFrame
from .simulator import simulate_replay


def with_tap(replay, frame_index, column):
    """Copy a replay and insert a single hypothetical press (1-based column)."""
    frames = replay.frames
    current = frames[frame_index]
    bit = 1 << (column - 1)
    down = ReplayFrame(current.time, current.key_mask | bit)
    return replace(replay, frames=frames[:frame_index] + [down] + frames[frame_index:])


def _press_window(presses, spacing, start, resume):
    """Possible physical press times, using this lane's fastest recorded repeat.

    The last sampled key-up excludes start. The game can first observe the
    press at resume. This empirical bound is not a hard limit on the player.
    """
    index = bisect_left(presses, resume)
    earliest, latest = start + 1, resume
    if index:
        earliest = max(earliest, presses[index - 1] + spacing)
    if index < len(presses):
        latest = min(latest, presses[index] - spacing)
    return [earliest, latest] if earliest <= latest else None


def predict_stalls(result, max_attempts=None):
    """Infer a scoring timeline from recorded judgements and key timing only.

    Keep all counts-compatible alternatives. Use repeat timing only to
    resolve competing alternatives, never to reject a unique solution.
    Matching timelines need not identify the physical lane.
    """
    replay = replace(result.replay, score=0, max_combo=0)
    frames = replay.frames
    hits = replay.to_summary()["hits"]
    presses = [[] for _ in range(result.beatmap.key_count)]
    for interval in result.key_intervals:
        presses[interval.column].append(interval.start_time)
    spacing = [min((y - x for x, y in zip(lane, lane[1:])), default=0) for lane in presses]
    gap_limit = math.ceil(2 * 1000 / 60 * result.clock_rate)
    attempts = 0
    hypotheses = []
    timeline = prediction = None
    conflict = False
    for j in range(1, len(frames) - 1):
        prev, current, following = frames[j - 1:j + 2]
        gap = current.time - prev.time
        if not gap_limit < gap <= 100 * result.clock_rate:
            continue
        if following.time - current.time > gap_limit:
            continue
        for column in range(result.beatmap.key_count):
            bit = 1 << column
            if (prev.key_mask | current.key_mask) & bit:
                continue
            # The original frame releases this hypothetical key, preserving
            # every recorded state and timestamp, including same-ms frames.
            if max_attempts is not None and attempts >= max_attempts:
                return dict(attempts=attempts, hypotheses=hypotheses, truncated=True, prediction=None)
            trial = with_tap(replay, j, column + 1)
            attempts += 1
            simulated = simulate_replay(result.beatmap, trial, calculate_pp=False)
            if simulated.final_counts == hits:
                window = _press_window(presses[column], spacing[column], prev.time, current.time)
                hypotheses.append(dict(start_ms=prev.time, resume_ms=current.time,
                                       frame_index=j, column=column + 1,
                                       min_repeat_ms=spacing[column], press_window_ms=window,
                                       max_combo=simulated.final_max_combo, score=simulated.final_score))
                if window is None or conflict:
                    continue
                events = [(e.time, e.judgement, e.combo_at_judgement, e.combo, e.score)
                          for e in simulated.hit_events]
                signature = (events, simulated.combo_resets)
                if timeline is None:
                    timeline = signature
                    prediction = dict(score=simulated.final_score, max_combo=simulated.final_max_combo,
                                      alternatives=1)
                elif signature != timeline:
                    conflict = True
                    prediction = None
                else:
                    prediction["alternatives"] += 1
    if len(hypotheses) == 1:
        # Losing a key press may itself increase the observed minimum interval.
        only = hypotheses[0]
        prediction = dict(score=only["score"], max_combo=only["max_combo"], alternatives=1)
    return dict(attempts=attempts, hypotheses=hypotheses, prediction=prediction)


def probe_stalls(result, max_attempts=None):
    """Compare against withheld totals only after making the prediction."""
    report = predict_stalls(result, max_attempts)
    for candidate in report["hypotheses"]:
        candidate["score_delta"] = candidate["score"] - result.replay.score
        candidate["combo_delta"] = candidate["max_combo"] - result.replay.max_combo
    return report
