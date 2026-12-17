"""Tosu WebSocket v2, v2/precise, and legacy gosumemory (/ws) data payload builders."""

from __future__ import annotations

import bisect
from typing import Any, Dict, List, Optional

from .beatmap import Beatmap
from .replay import ReplayData, decode_mods, mods_short_string
from .simulator import SimulationResult


def build_tosu_v2_payload(
    beatmap: Beatmap,
    replay: ReplayData,
    sim: SimulationResult,
    analysis: Dict[str, Any],
    time_ms: float,
    is_results: bool = False,
    skin_name: str = "osu!stable Default",
    skin_id: str = "__default__",
    theme: Optional[Dict[str, Any]] = None,
    scroll_speed: float = 26.0,
    include_static_analysis: bool = True,
) -> Dict[str, Any]:
    """Build a full tosu `/websocket/v2` compatible JSON payload for a given frame timestamp."""
    st = sim.state_at(time_ms)
    counts = st["counts"]
    mods_num = replay.mods
    mods_str = mods_short_string(mods_num)
    mods_arr = decode_mods(mods_num)

    # State 2 = Playing, State 7 = ResultScreen (tosu / osu! game state enum)
    state_num = 7 if is_results else 2
    state_name = "resultScreen" if is_results else "play"

    # Fast O(log N) bisect slices instead of full scans
    visible_errors = sim.query_hit_errors(time_ms)
    lookback = 3500.0
    recent_intervals = [
        {
            "col": iv.column,
            "start": round(iv.start_time, 1),
            "end": round(min(iv.end_time, time_ms), 1),
            "active": iv.end_time >= time_ms,
        }
        for iv in sim.query_key_intervals(time_ms - lookback, time_ms)
    ]

    recent_hit_markers = [
        {
            "col": p["col"],
            "t": p["t"],
            "err": p["err"],
            "j": p["j"],
        }
        for p in sim.query_hit_errors(time_ms, time_ms - lookback)
    ]

    final_counts = {
        "geki": replay.count_geki if replay.score > 0 else sim.final_counts["geki"],
        "300": replay.count_300 if replay.score > 0 else sim.final_counts["300"],
        "katu": replay.count_katu if replay.score > 0 else sim.final_counts["katu"],
        "100": replay.count_100 if replay.score > 0 else sim.final_counts["100"],
        "50": replay.count_50 if replay.score > 0 else sim.final_counts["50"],
        "0": replay.count_miss if replay.score > 0 else sim.final_counts["miss"],
    }

    # If on result screen, show final stats in play/resultsScreen
    active_counts = {
        "geki": final_counts["geki"] if is_results else counts["geki"],
        "300": final_counts["300"] if is_results else counts["300"],
        "katu": final_counts["katu"] if is_results else counts["katu"],
        "100": final_counts["100"] if is_results else counts["100"],
        "50": final_counts["50"] if is_results else counts["50"],
        "0": final_counts["0"] if is_results else counts["miss"],
    }

    pp_cur = round(sim.final_pp if is_results else st["pp_current"], 2)
    pp_fc = round(st["pp_fc"], 2)
    pp_ss = round(sim.ss_pp, 2)

    return {
        "client": "stable",
        "state": {
            "number": state_num,
            "name": state_name,
        },
        "settings": {
            "interfaceVisible": True,
            "replayUIVisible": True,
            "skin": {
                "name": skin_name,
                "id": skin_id,
            },
        },
        "beatmap": {
            "id": beatmap.beatmap_id,
            "set": beatmap.beatmap_set_id,
            "checksum": beatmap.md5,
            "artist": beatmap.artist,
            "artistUnicode": beatmap.artist_unicode or beatmap.artist,
            "title": beatmap.title,
            "titleUnicode": beatmap.title_unicode or beatmap.title,
            "mapper": beatmap.creator,
            "version": beatmap.version,
            "mode": {
                "number": 3,
                "name": "mania",
            },
            "time": {
                "live": round(time_ms, 1),
                "firstObject": round(beatmap.first_object_time, 1),
                "lastObject": round(beatmap.last_object_time, 1),
                "mp3Length": round(beatmap.last_object_time + 2000.0, 1),
            },
            "stats": {
                "stars": {
                    "live": round(sim.star_rating, 2),
                    "total": round(sim.star_rating, 2),
                },
                "ar": {"original": beatmap.approach_rate, "converted": beatmap.approach_rate},
                "cs": {"original": beatmap.key_count, "converted": beatmap.key_count},
                "od": {"original": beatmap.overall_difficulty, "converted": beatmap.overall_difficulty},
                "hp": {"original": beatmap.hp_drain_rate, "converted": beatmap.hp_drain_rate},
                "bpm": {
                    "common": round(beatmap.base_bpm * sim.clock_rate, 1),
                    "min": round(beatmap.min_bpm * sim.clock_rate, 1),
                    "max": round(beatmap.max_bpm * sim.clock_rate, 1),
                    "realtime": round(beatmap.base_bpm * sim.clock_rate, 1),
                },
                "objects": {
                    "circles": analysis.get("rc_count", 0),
                    "sliders": analysis.get("ln_count", 0),
                    "spinners": 0,
                    "holds": analysis.get("ln_count", 0),
                    "total": len(beatmap.hit_objects),
                },
            },
        },
        "play": {
            "playerName": replay.username,
            "mode": {"number": 3, "name": "mania"},
            "score": replay.score if (is_results and replay.score > 0) else st["score"],
            "accuracy": round(replay.accuracy if (is_results and replay.score > 0) else st["accuracy"], 2),
            "healthBar": {
                "normal": round(st["hp"] * 200.0, 2),
                "smooth": round(st["hp"] * 200.0, 2),
            },
            "hits": active_counts,
            "combo": {
                "current": 0 if is_results else st["combo"],
                "max": replay.max_combo if (is_results and replay.max_combo > 0) else st["max_combo"],
            },
            "mods": {
                "number": mods_num,
                "name": mods_str,
                "array": mods_arr,
            },
            "rank": {
                "current": replay.grade if (is_results and replay.score > 0) else st["grade"],
                "maxThisPlay": st["grade"],
            },
            "pp": {
                "current": pp_cur,
                "fc": pp_fc,
                "maxAchievedThisPlay": max(pp_cur, pp_fc),
                "detailed": {
                    "current": {"total": pp_cur},
                    "fc": {"total": pp_fc},
                },
            },
            "unstableRate": round(sim.final_ur if is_results else st["ur"], 2),
        },
        # Alias `gameplay` for overlays expecting v2-draft / hybrid schema
        "gameplay": {
            "name": replay.username,
            "gameMode": 3,
            "score": replay.score if (is_results and replay.score > 0) else st["score"],
            "accuracy": round(replay.accuracy if (is_results and replay.score > 0) else st["accuracy"], 2),
            "combo": {
                "current": 0 if is_results else st["combo"],
                "max": replay.max_combo if (is_results and replay.max_combo > 0) else st["max_combo"],
            },
            "hits": {
                "geki": active_counts["geki"],
                "300": active_counts["300"],
                "katu": active_counts["katu"],
                "100": active_counts["100"],
                "50": active_counts["50"],
                "0": active_counts["0"],
                "miss": active_counts["0"],
                "unstableRate": round(sim.final_ur if is_results else st["ur"], 2),
                "hitErrorArray": [p["err"] for p in visible_errors[-120:]],
            },
            "pp": {
                "current": pp_cur,
                "fc": pp_fc,
                "maxThisPlay": pp_ss,
            },
            "unstabledRate": round(sim.final_ur if is_results else st["ur"], 2),
        },
        "performance": {
            "accuracy": {
                "100": pp_ss,
                "99": round(pp_ss * 0.94, 1),
                "98": round(pp_ss * 0.87, 1),
                "95": round(pp_ss * 0.72, 1),
            },
        },
        "resultsScreen": {
            "name": replay.username,
            "score": replay.score if replay.score > 0 else sim.final_score,
            "maxCombo": replay.max_combo if replay.max_combo > 0 else sim.final_max_combo,
            "accuracy": round(replay.accuracy if replay.score > 0 else sim.final_accuracy, 2),
            "rank": replay.grade if replay.score > 0 else sim.final_grade,
            "hits": final_counts,
            "mods": {
                "number": mods_num,
                "name": mods_str,
            },
            "pp": {
                "current": round(sim.final_pp, 2),
                "fc": round(sim.ss_pp, 2),
            },
        },
        # Extended namespace for OM Replay Renderer built-in & custom plugins
        "om": {
            "isResultsScreen": is_results,
            "timeMs": round(time_ms, 1),
            "clockRate": sim.clock_rate,
            "scrollSpeed": scroll_speed,
            "keyCount": beatmap.key_count,
            "keyMask": st["key_mask"],
            "kps": st["kps"],
            "meanOffset": round(st["mean_offset"], 2),
            "ur": round(sim.final_ur if is_results else st["ur"], 2),
            "skinId": skin_id,
            "theme": theme or {"seed_color": "#6750A4", "mode": "dark"},
            "windows": {
                "w_max": round(sim.windows.w_max, 1),
                "w_300": round(sim.windows.w_300, 1),
                "w_200": round(sim.windows.w_200, 1),
                "w_100": round(sim.windows.w_100, 1),
                "w_50": round(sim.windows.w_50, 1),
            },
            "mods": mods_arr,
            "hitErrorPoints": visible_errors,
            "analysis": analysis if include_static_analysis else {
                "star_rating": analysis.get("star_rating", 0),
                "sunny_sr": analysis.get("sunny_sr", 0),
                "dan": analysis.get("dan", {}),
            },
            "keyIntervals": recent_intervals,
            "recentHitMarkers": recent_hit_markers,
        },
    }


def build_tosu_precise_payload(
    beatmap: Beatmap,
    sim: SimulationResult,
    time_ms: float,
) -> Dict[str, Any]:
    """Build tosu `/websocket/v2/precise` payload in O(log N)."""
    st = sim.state_at(time_ms)
    mask = st["key_mask"]
    keys_dict = {}
    hi = bisect.bisect_right(sim.key_interval_starts, time_ms)
    col_counts = [0] * beatmap.key_count
    for iv in sim.key_intervals[:hi]:
        if 0 <= iv.column < beatmap.key_count:
            col_counts[iv.column] += 1
    for col in range(beatmap.key_count):
        keys_dict[f"k{col + 1}"] = {
            "isPressed": bool(mask & (1 << col)),
            "count": col_counts[col],
        }
    return {
        "currentTime": round(time_ms, 1),
        "keys": keys_dict,
        "hitErrors": [e["offset"] for e in st["recent_errors"]],
        "kps": st["kps"],
    }


def build_gosumemory_payload(v2: Dict[str, Any]) -> Dict[str, Any]:
    """Build legacy gosumemory `/ws` payload from a v2 payload for full backwards compatibility."""
    play = v2["play"]
    bm = v2["beatmap"]
    return {
        "settings": {"showInterface": True},
        "menu": {
            "state": v2["state"]["number"],
            "gameMode": 3,
            "bm": {
                "time": {
                    "firstObj": bm["time"]["firstObject"],
                    "current": bm["time"]["live"],
                    "full": bm["time"]["lastObject"],
                    "mp3": bm["time"]["mp3Length"],
                },
                "id": bm["id"],
                "set": bm["set"],
                "md5": bm["checksum"],
                "metadata": {
                    "artist": bm["artist"],
                    "artistOriginal": bm["artistUnicode"],
                    "title": bm["title"],
                    "titleOriginal": bm["titleUnicode"],
                    "mapper": bm["mapper"],
                    "difficulty": bm["version"],
                },
                "stats": {
                    "AR": bm["stats"]["ar"]["original"],
                    "CS": bm["stats"]["cs"]["original"],
                    "OD": bm["stats"]["od"]["original"],
                    "HP": bm["stats"]["hp"]["original"],
                    "SR": bm["stats"]["stars"]["total"],
                    "BPM": {
                        "min": bm["stats"]["bpm"]["min"],
                        "max": bm["stats"]["bpm"]["max"],
                    },
                },
            },
            "mods": {
                "num": play["mods"]["number"],
                "str": play["mods"]["name"],
            },
            "pp": v2["performance"]["accuracy"],
        },
        "gameplay": {
            "gameMode": 3,
            "name": play["playerName"],
            "score": play["score"],
            "accuracy": play["accuracy"],
            "combo": play["combo"],
            "hp": play["healthBar"],
            "hits": {
                "300": play["hits"]["300"],
                "geki": play["hits"]["geki"],
                "100": play["hits"]["100"],
                "katu": play["hits"]["katu"],
                "50": play["hits"]["50"],
                "0": play["hits"]["0"],
                "unstableRate": play["unstableRate"],
                "hitErrorArray": v2["gameplay"]["hits"]["hitErrorArray"],
            },
            "pp": {
                "current": play["pp"]["current"],
                "fc": play["pp"]["fc"],
                "maxThisPlay": v2["performance"]["accuracy"]["100"],
            },
        },
        "resultsScreen": v2["resultsScreen"],
    }
