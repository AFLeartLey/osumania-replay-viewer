"""Read-only reconciliation against an existing osu_index_*.json scan cache."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from om_renderer import simulator
from om_renderer.beatmap import parse_beatmap
from om_renderer.replay import parse_replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("--limit", type=int, default=20, help="Replays per mod set")
    parser.add_argument("--mods", nargs="+", default=["NM", "V2"])
    args = parser.parse_args()
    data = json.loads(args.index.read_text(encoding="utf-8"))
    simulator.rosu = None  # PP is unrelated to judgement / score checks.
    for mod in args.mods:
        counts = Counter()
        for entry in data["replays_files"].values():
            row = entry.get("d")
            if not row or row["mods_text"] != mod:
                continue
            beatmap = data["db_beatmaps"].get(row["beatmap_hash"])
            if not beatmap:
                continue
            try:
                chart = parse_beatmap(beatmap["path"])
                replay = parse_replay(row["path"])
            except (OSError, ValueError):
                counts["unreadable"] += 1
                continue
            if not replay.frames or chart.md5 != replay.beatmap_hash:
                counts["skipped"] += 1
                continue
            result = simulator.simulate_replay(chart, replay)
            hits = replay.to_summary()["hits"]
            counts["tested"] += 1
            counts["hits_exact"] += result.final_counts == hits
            counts["combo_exact"] += result.final_max_combo == replay.max_combo
            counts["score_exact"] += result.final_score == replay.score
            counts["abs_score_error"] += abs(result.final_score - replay.score)
            counts["hit_differences"] += sum(abs(v - hits[k]) for k, v in result.final_counts.items())
            if counts["tested"] >= args.limit:
                break
        print(mod, dict(counts), flush=True)
        if not counts["tested"]:
            raise SystemExit("No matching replays")


if __name__ == "__main__":
    main()
