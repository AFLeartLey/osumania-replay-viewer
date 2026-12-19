"""Counterfactual ScoreV2 input checks, independent of normal simulation."""
import math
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


def probe_stalls(result, max_attempts=None):
    """Try one unrecorded tap on resumption. Never change the measured result.

    Enumerate by input timing alone. Keep every counts-compatible hypothesis,
    including counterexamples whose score or maximum combo still differs.
    """
    replay = result.replay
    frames = replay.frames
    hits = replay.to_summary()["hits"]
    gap_limit = math.ceil(2 * 1000 / 60 * result.clock_rate)
    attempts = 0
    hypotheses = []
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
                return dict(attempts=attempts, hypotheses=hypotheses, truncated=True)
            trial = with_tap(replay, j, column + 1)
            attempts += 1
            simulated = simulate_replay(result.beatmap, trial, calculate_pp=False)
            if simulated.final_counts == hits:
                hypotheses.append(dict(start_ms=prev.time, resume_ms=current.time,
                                       frame_index=j, column=column + 1,
                                       combo_delta=simulated.final_max_combo - replay.max_combo,
                                       score_delta=simulated.final_score - replay.score))
    return dict(attempts=attempts, hypotheses=hypotheses)
