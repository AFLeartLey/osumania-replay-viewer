"""Read-only reconciliation against an existing osu_index_*.json scan cache.

Deltas are simulated minus recorded. The .osr header supplies totals, not
per-object results. Candidate events are investigation leads, never labels.
"""
import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import islice
from multiprocessing import Pool
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from om_renderer import simulator
from om_renderer.beatmap import parse_beatmap
from om_renderer.replay import parse_replay
from om_renderer.stall_probe import probe_stalls
from om_renderer.life_recovery import simulate_with_recovery, without_statistics
from tests.mania_score_reference import compare_v2


V2 = 1 << 29
cached_map = lru_cache(maxsize=8)(parse_beatmap)


def recording_year(timestamp):
    """Replay headers are UTC. Reports group recordings by Beijing time."""
    try:
        return (datetime.fromisoformat(timestamp) + timedelta(hours=8)).year
    except (TypeError, ValueError, OverflowError):
        return None


def add_charts(charts, folder):
    for source in folder.rglob("*.osu"):
        digest = hashlib.md5(source.read_bytes()).hexdigest()
        if digest not in charts or not Path(charts[digest]["path"]).is_file():
            charts[digest] = {"path": str(source.resolve())}


def candidates(result, delta, limit):
    """Rank by observed break, excess judgement type and timing boundary."""
    windows = result.windows
    edges = (windows.w_max, windows.w_300, windows.w_200, windows.w_100, windows.w_50)
    leads = []
    for ev in result.hit_events:
        key = {"300g": "geki", "200": "katu"}.get(ev.judgement, ev.judgement)
        reasons = []
        if ev.combo_break:
            reasons.append("simulated_break")
        if ev.is_hold_tail and result.object_states[ev.object_index].dropped_early:
            reasons.append("early_release")
        if delta.get(key, 0) > 0:
            reasons.append("excess_category")
        if not ev.is_hold_tail or result.replay.mods & V2:
            scale = 1.5 if ev.is_hold_tail else 1
            if any(abs(abs(ev.offset_ms) - edge * scale) <= 1 for edge in edges):
                reasons.append("within_1ms_of_window")
        if not reasons or reasons == ["excess_category"]:
            continue
        leads.append((len(reasons) + 2 * ev.combo_break, {
            "time_ms": ev.time, "object_ms": ev.object_time, "column": ev.column + 1,
            "object_index": ev.object_index, "offset_ms": ev.offset_ms, "judgement": key,
            "part": "tail" if ev.is_hold_tail else "head" if ev.is_hold_head else "tap",
            "combo": ev.combo, "reasons": reasons,
        }))
    leads.sort(key=lambda pair: -pair[0])
    return [event for _, event in leads[:limit]]


def probe_tail_timing(result):
    """Move one V2 tail judgement per trial, keeping ownership and grades fixed.

    Run inside an audit worker only. Replay the whole combo calculation so a
    changed break can affect subsequent chords, drops and the maximum combo.
    """
    trials = []
    original = simulator._v2_tail
    windows = result.windows
    times = Counter(e.time for e in result.hit_events)
    for event in result.hit_events:
        if not event.is_hold_tail:
            continue
        timeout = math.ceil(event.object_time + 1.5 * windows.w_100)
        if event.time < timeout:
            continue
        state = result.object_states[event.object_index]
        if state.dropped_early and event.judgement == "50" and event.offset_ms < -windows.w_50:
            target = event.object_time - windows.w_50
            kind = "early_release_at_window"
        elif event.time == timeout and times[timeout] > 1 and state.held_until == timeout:
            target = timeout + 1
            kind = "defer_shared_timeout"
        else:
            continue

        def retime(obj, *args, **kwargs):
            cursor, tail = original(obj, *args, **kwargs)
            if obj.index == event.object_index:
                tail.time = target
            return cursor, tail

        with patch.object(simulator, "_v2_tail", retime):
            trial = simulator.simulate_replay(result.beatmap, result.replay, calculate_pp=False)
        moved = trial.object_states[event.object_index]
        trials.append(dict(kind=kind, object_index=event.object_index, before_ms=event.time,
                           after_ms=moved.tail_end_time, score_delta=trial.final_score - result.replay.score,
                           combo_delta=trial.final_max_combo - result.replay.max_combo,
                           unchanged_counts=trial.final_counts == result.final_counts))
    return trials


def check(task):
    path, row, map_path, limit, compare, *options = task
    simulator.rosu = None  # PP is unrelated to judgement / score checks.
    record = dict(path=path, beatmap_hash=row["beatmap_hash"], mods=row["mods_text"])
    local_only = len(options) > 1 and options[1]
    if local_only and (not map_path or not Path(map_path).is_file()):
        return dict(record, skip="no_local_map")
    if not map_path:
        return dict(record, skip="map_not_indexed")
    try:
        chart = cached_map(map_path)
        if local_only and not chart.audio_path:
            return dict(record, skip="no_local_audio")
        replay = parse_replay(path)
    except Exception as exc:
        return dict(record, skip="unreadable", error=str(exc))
    record.update(replay_hash=replay.replay_hash, version=replay.game_version)
    if chart.md5 != replay.beatmap_hash:
        return dict(record, skip="hash_mismatch")
    if not replay.frames:
        return dict(record, skip="empty_frames")
    if replay.mods != row["mods"] or replay.mode != 3:
        return dict(record, skip="stale_header")
    blind = len(options) > 3 and options[3] and replay.mods & V2
    if blind:
        result, raw, recovery = simulate_with_recovery(chart, without_statistics(replay), calculate_pp=False)
        if recovery:
            record["life_recovery"] = recovery
            record["raw"] = dict(hits=raw.final_counts, max_combo=raw.final_max_combo,
                                 score=raw.final_score)
    else:
        result = simulator.simulate_replay(chart, replay)
    hits = replay.to_summary()["hits"]
    delta = {k: result.final_counts[k] - v for k, v in hits.items()}
    combo = result.final_max_combo - replay.max_combo
    score = result.final_score - replay.score
    exact = not (any(delta.values()) or combo or score)
    record.update(hits=hits, hit_delta=delta, max_combo=replay.max_combo, combo_delta=combo,
                  score=replay.score, score_delta=score, exact=exact)
    if options and options[0] and any(delta.values()) and replay.mods & V2:
        record["stall_probe"] = probe_stalls(result)
    if len(options) > 2 and options[2] and replay.mods & V2 and not any(delta.values()) and not combo:
        record["tail_trials"] = probe_tail_timing(result)
    if compare and replay.mods & V2:
        record["reference_delta"] = {
            name: score - replay.score
            for name, score in compare_v2(result.hit_events, replay.mods).items()
        }
    if not exact and limit:
        record.update(od=chart.overall_difficulty, windows=vars(result.windows),
                      candidates=candidates(result, delta, limit))
    return record


def summarize(counts, record):
    if "skip" in record:
        counts["skipped"] += 1
        counts[record["skip"]] += 1
        return
    delta = record["hit_delta"]
    counts["tested"] += 1
    counts["hits_exact"] += not any(delta.values())
    counts["combo_exact"] += record["combo_delta"] == 0
    counts["score_exact"] += record["score_delta"] == 0
    counts["all_exact"] += record["exact"]
    if "life_recovery" in record:
        counts["life_inferred"] += 1
        counts["life_inferred_exact"] += record["exact"]
        counts["life_multiple_lanes"] += len(record["life_recovery"]["hypotheses"]) > 1
    if "stall_probe" in record:
        prediction = record["stall_probe"]["prediction"]
        counts["stall_predictions"] += prediction is not None
        if prediction is not None:
            counts["stall_predictions_exact"] += (
                prediction["score"] == record["score"]
                and prediction["max_combo"] == record["max_combo"])
        matches = sum(not (h["combo_delta"] or h["score_delta"])
                      for h in record["stall_probe"]["hypotheses"])
        counts["stall_hypothesis_matches"] += matches > 0
        counts["ambiguous_stalls"] += matches > 1
    counts["abs_score_error"] += abs(record["score_delta"])
    for name, difference in record.get("reference_delta", {}).items():
        counts[name + "_exact"] += difference == 0
        counts[name + "_abs_error"] += abs(difference)
    counts["hit_differences"] += sum(map(abs, delta.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("--limit", type=int, help="Per mod set, default 20 or unlimited with --all-*")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mods", nargs="+")
    mode.add_argument("--all-v2", action="store_true")
    mode.add_argument("--all-v1", action="store_true")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--local-songs", action="store_true",
                        help="Only simulate charts with a local .osu and its audio file")
    parser.add_argument("--probe-stalls", action="store_true",
                        help="Test missing-tap hypotheses separately from exact V2 matches")
    parser.add_argument("--blind-life", action="store_true",
                        help="Mask all V2 score statistics and infer lost input from life and frame times")
    parser.add_argument("--probe-tails", action="store_true",
                        help="Test individual V2 tail timings on score discrepancies and matched controls")
    parser.add_argument("--year", type=int, help="Recording year in Beijing time (UTC+8)")
    parser.add_argument("--extra-charts", type=Path, action="append", default=[],
                        help="Read additional .osu files by content hash without modifying the index")
    parser.add_argument("--compare-ppy", action="store_true",
                        help="Rescore V2 events with ppy/osu mania formulas")
    parser.add_argument("--report", type=Path, help="New local JSONL file, never overwrites")
    parser.add_argument("--candidates", type=int, default=8, help="Event leads per mismatch")
    args = parser.parse_args()
    if args.blind_life and (args.probe_stalls or args.probe_tails or args.all_v1):
        parser.error("--blind-life requires V2 and cannot be combined with header-based probes")
    if args.jobs < 1 or args.candidates < 0 or (args.limit is not None and args.limit < 1):
        parser.error("jobs and limit must be positive, candidates must be nonnegative")
    if args.report and args.report.resolve().is_relative_to(Path(r"G:\#osu").resolve()):
        parser.error("Choose a report path outside the osu! library")
    full = args.all_v1 or args.all_v2
    limit = args.limit if args.limit else (None if full else 20)
    data = json.loads(args.index.read_text(encoding="utf-8"))
    charts = dict(data["db_beatmaps"])
    for entry in data.get("songs_files", {}).values():
        if entry.get("d"):
            charts.setdefault(entry["d"]["md5"], entry["d"])
    charts.update(data.get("exported_beatmaps", {}))
    for folder in args.extra_charts:
        if not folder.is_dir():
            parser.error(f"Chart directory not found: {folder}")
        add_charts(charts, folder)
    groups = defaultdict(list)
    missing = 0
    undated = 0
    for path, entry in data["replays_files"].items():
        row = entry.get("d")
        if not row:
            missing += 1
            continue
        if full and bool(row["mods"] & V2) != args.all_v2:
            continue
        if args.year is not None:
            year = recording_year(row.get("timestamp"))
            if year is None:
                undated += 1
            if year != args.year:
                continue
        chart = charts.get(row["beatmap_hash"])
        groups[row["mods_text"]].append((path, row, chart and chart["path"],
                                         args.candidates if args.report else 0, args.compare_ppy,
                                         args.probe_stalls, args.local_songs, args.probe_tails,
                                         args.blind_life))
    print("Unclassified index entries without headers:", missing, flush=True)
    if args.year is not None:
        print("Undated entries excluded:", undated, flush=True)
    total = Counter()
    with ExitStack() as stack:
        report = stack.enter_context(args.report.open("x", encoding="utf-8")) if args.report else None
        pool = stack.enter_context(Pool(args.jobs)) if args.jobs > 1 else None
        for mod in (list(groups) if full else args.mods or ["NM", "V2"]):
            counts = Counter()
            tasks = iter(groups[mod])
            while limit is None or counts["tested"] < limit:
                batch = list(islice(tasks, limit - counts["tested"] if limit else 512))
                if not batch:
                    break
                results = pool.imap(check, batch, chunksize=2) if pool else map(check, batch)
                for record in results:
                    summarize(counts, record)
                    if report:
                        report.write(json.dumps(record, ensure_ascii=False) + "\n")
                if report:
                    report.flush()
                if limit is None and len(batch) == 512:
                    print(mod, "processed", counts["tested"] + counts["skipped"], flush=True)
            print(mod, dict(counts), flush=True)
            total.update(counts)
            if not counts["tested"] and not full:
                raise SystemExit("No matching replays")
    print("Total", dict(total), flush=True)
    if not total["tested"]:
        raise SystemExit("No matching replays")


if __name__ == "__main__":
    main()
