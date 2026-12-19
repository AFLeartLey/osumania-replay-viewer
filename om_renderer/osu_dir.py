"""High-speed osu! directory scanner with buffered osu!.db parser, parallel os.scandir,
incremental mtime/size disk cache, header-only .osr parsing, and live progress reporting."""

from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .beatmap import parse_beatmap_metadata_fast
from .config import CACHE_DIR
from .replay import parse_replay_header_fast

ProgressCallback = Optional[Callable[[str, float, int, int], None]]

CACHE_SCHEMA_VERSION = 2


class _FastBufReader:
    """Zero-syscall in-memory binary reader for osu!.db."""

    __slots__ = ("data", "pos", "length")

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.length = len(data)

    def byte(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def short(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def int(self) -> int:
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def long(self) -> int:
        v = struct.unpack_from("<Q", self.data, self.pos)[0]
        self.pos += 8
        return v

    def single(self) -> float:
        v = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return v

    def double(self) -> float:
        v = struct.unpack_from("<d", self.data, self.pos)[0]
        self.pos += 8
        return v

    def skip(self, n: int) -> None:
        self.pos += n

    def string(self) -> str:
        flag = self.data[self.pos]
        self.pos += 1
        if flag == 0x00 or flag != 0x0B:
            return ""
        length = 0
        shift = 0
        while True:
            b = self.data[self.pos]
            self.pos += 1
            length |= (b & 0x7F) << shift
            if (b & 0x80) == 0:
                break
            shift += 7
        s = self.data[self.pos : self.pos + length].decode("utf-8", errors="replace")
        self.pos += length
        return s

    def skip_string(self) -> None:
        flag = self.data[self.pos]
        self.pos += 1
        if flag != 0x0B:
            return
        length = 0
        shift = 0
        while True:
            b = self.data[self.pos]
            self.pos += 1
            length |= (b & 0x7F) << shift
            if (b & 0x80) == 0:
                break
            shift += 7
        self.pos += length


def parse_osu_db(
    db_path: Path,
    songs_dir: Path,
    progress_cb: ProgressCallback = None,
) -> Dict[str, Dict[str, Any]]:
    """High-speed in-memory parser for osu!.db with progress reporting."""
    index: Dict[str, Dict[str, Any]] = {}
    if not db_path.is_file():
        return index
    try:
        raw = db_path.read_bytes()
        r = _FastBufReader(raw)
        version = r.int()
        r.skip(13)  # folder_count(4) + account_unlocked(1) + unlock_date(8)
        r.skip_string()  # player_name
        num_beatmaps = r.int()

        songs_prefix = str(songs_dir)
        pair_size = 10 if version >= 20250107 else 14
        report_step = max(1, num_beatmaps // 40)

        for i in range(num_beatmaps):
            if version < 20191106:
                r.skip(4)  # entry_size
            artist = r.string()
            artist_u = r.string()
            title = r.string()
            title_u = r.string()
            creator = r.string()
            difficulty = r.string()
            r.skip_string()  # audio_file
            md5 = r.string().lower()
            osu_filename = r.string()
            r.skip(15)  # ranked_status(1) + circles(2) + sliders(2) + spinners(2) + last_mod(8)
            if version < 20140609:
                r.skip(1)  # ar
                cs = float(r.byte())
                r.skip(1)  # hp
                od = float(r.byte())
            else:
                r.skip(4)  # ar
                cs = r.single()
                r.skip(4)  # hp
                od = r.single()
            r.skip(8)  # slider_vel

            if version >= 20140609:
                for _ in range(4):
                    pair_count = r.int()
                    r.skip(pair_count * pair_size)

            r.skip(12)  # drain_time(4) + total_time(4) + preview_time(4)
            timing_count = r.int()
            r.skip(timing_count * 17)
            r.skip(22)  # beatmap_id(4)+set_id(4)+thread_id(4)+grades(4)+local_off(2)+stack(4)
            mode = r.byte()
            r.skip_string()  # source
            r.skip_string()  # tags
            r.skip(2)  # online_offset
            r.skip_string()  # title_font
            r.skip(10)  # unplayed(1) + last_played(8) + is_osz2(1)
            folder_name = r.string()
            r.skip(13)  # last_checked(8) + 5 ignore flags
            if version < 20140609:
                r.skip(2)
            r.skip(5)  # last_mod_time(4) + mania_scroll_speed(1)

            if md5 and folder_name and osu_filename:
                index[md5] = {
                    "path": os.path.join(songs_prefix, folder_name, osu_filename),
                    "md5": md5,
                    "mode": mode,
                    "title": title,
                    "title_unicode": title_u,
                    "artist": artist,
                    "artist_unicode": artist_u,
                    "creator": creator,
                    "version": difficulty,
                    "key_count": int(round(cs)) if mode == 3 else 4,
                    "od": round(od, 2),
                    "exists": True,
                }

            if progress_cb and (i % report_step == 0 or i == num_beatmaps - 1):
                pct = 5.0 + (i + 1) / max(1, num_beatmaps) * 48.0
                progress_cb("beatmaps", pct, i + 1, num_beatmaps)
    except Exception:
        return index
    return index


def _fast_collect_osu_files(songs_dir: Path, indexed: Optional[set] = None) -> List[Tuple[str, int, int]]:
    """Fast os.scandir collection of .osu files (Songs/<set>/*.osu + nested fallback)."""
    found: List[Tuple[str, int, int]] = []

    def _scan(dir_path: str, depth: int) -> None:
        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False):
                        if entry.name.lower().endswith(".osu") and not (indexed and entry.path in indexed):
                            try:
                                st = entry.stat(follow_symlinks=False)
                                found.append((entry.path, st.st_mtime_ns, st.st_size))
                            except OSError:
                                pass
                    elif entry.is_dir(follow_symlinks=False) and depth < 3:
                        _scan(entry.path, depth + 1)
        except OSError:
            pass

    _scan(str(songs_dir), 0)
    return found


def _exported_charts(exports: Path, missing: set) -> Dict[str, Dict[str, Any]]:
    """Recover exact chart versions from local exports, never unpack member paths."""
    found = {}
    if not missing or not exports.is_dir():
        return found
    for archive in exports.glob("*.osz"):
        try:
            with zipfile.ZipFile(archive) as pack:
                for entry in pack.infolist():
                    if not entry.filename.lower().endswith(".osu") or entry.file_size > 32 * 1024**2:
                        continue
                    raw = pack.read(entry)
                    digest = hashlib.md5(raw).hexdigest()
                    if digest not in missing or digest in found:
                        continue
                    target = CACHE_DIR / "exported-charts" / (digest + ".osu")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.is_file() or target.read_bytes() != raw:
                        target.write_bytes(raw)
                    meta = parse_beatmap_metadata_fast(target)
                    if meta and meta["md5"] == digest:
                        found[digest] = dict(meta, exists=True)
        except (OSError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error):
            continue
    return found


def _fast_collect_osr_files(osu_dir: Path) -> List[Tuple[str, int, int, str]]:
    """Fast os.scandir collection of .osr replay files from Replays/ and Data/r/."""
    found: List[Tuple[str, int, int, str]] = []
    seen = set()
    for sub_name, sub_dir in (("Replays", osu_dir / "Replays"), ("r", osu_dir / "Data" / "r")):
        if not sub_dir.is_dir():
            continue
        try:
            with os.scandir(str(sub_dir)) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".osr"):
                        p = entry.path
                        if p in seen:
                            continue
                        seen.add(p)
                        try:
                            st = entry.stat(follow_symlinks=False)
                            found.append((p, st.st_mtime_ns, st.st_size, sub_name))
                        except OSError:
                            pass
        except OSError:
            pass
    # Newest replays first
    found.sort(key=lambda x: x[1], reverse=True)
    return found


class OsuDirectoryIndex:
    """Manages high-speed scanning, incremental caching, and searching of an osu! directory."""

    def __init__(self) -> None:
        self.osu_dir: Optional[Path] = None
        self.beatmaps_by_md5: Dict[str, Dict[str, Any]] = {}
        self.beatmaps_list: List[Dict[str, Any]] = []
        self.replays: List[Dict[str, Any]] = []
        self.skins: List[Dict[str, Any]] = [{"id": "__default__", "name": "osu!stable Default", "path": ""}]
        self.used_osu_db: bool = False
        self.last_scan_sec: float = 0.0

    def _cache_file(self, osu_dir: Path) -> Path:
        h = hashlib.md5(str(osu_dir.resolve()).lower().encode("utf-8")).hexdigest()[:12]
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        return CACHE_DIR / f"osu_index_{h}.json"

    def _load_cache(self, osu_dir: Path) -> Dict[str, Any]:
        cf = self._cache_file(osu_dir)
        if not cf.is_file():
            return {}
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            if data.get("version") == CACHE_SCHEMA_VERSION:
                return data
        except Exception:
            pass
        return {}

    def _save_cache(self, osu_dir: Path, cache_obj: Dict[str, Any]) -> None:
        cf = self._cache_file(osu_dir)
        try:
            tmp = cf.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cache_obj, ensure_ascii=False), encoding="utf-8")
            tmp.replace(cf)
        except Exception:
            pass

    def scan(
        self,
        osu_dir_str: str,
        force_songs_scan: bool = False,
        progress_cb: ProgressCallback = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        osu_dir = Path(osu_dir_str)
        self.osu_dir = osu_dir
        self.beatmaps_by_md5 = {}
        self.beatmaps_list = []
        self.replays = []
        self.skins = [{"id": "__default__", "name": "osu!stable Default", "path": ""}]
        self.used_osu_db = False

        if not osu_dir.is_dir():
            if progress_cb:
                progress_cb("done", 100.0, 0, 0)
            return self.summary()

        cache = self._load_cache(osu_dir)
        songs_dir = osu_dir / "Songs"
        db_path = osu_dir / "osu!.db"

        def emit(phase: str, pct: float, cur: int = 0, tot: int = 0) -> None:
            if progress_cb:
                progress_cb(phase, round(min(100.0, max(0.0, pct)), 1), cur, tot)

        emit("beatmaps", 2.0, 0, 0)

        new_cache: Dict[str, Any] = {
            "version": CACHE_SCHEMA_VERSION,
            "db_sig": None,
            "db_beatmaps": {},
            "songs_files": {},
            "replays_files": {},
        }

        # 1. Beatmap indexing: osu!.db (cached by mtime+size) OR incremental parallel Songs/ scan
        if db_path.is_file() and not force_songs_scan:
            st = db_path.stat()
            db_sig = [st.st_mtime_ns, st.st_size]
            if cache.get("db_sig") == db_sig and isinstance(cache.get("db_beatmaps"), dict) and cache["db_beatmaps"]:
                self.beatmaps_by_md5 = dict(cache["db_beatmaps"])
                self.used_osu_db = True
                new_cache["db_sig"] = db_sig
                new_cache["db_beatmaps"] = self.beatmaps_by_md5
                emit("beatmaps", 54.0, len(self.beatmaps_by_md5), len(self.beatmaps_by_md5))
            else:
                db_idx = parse_osu_db(db_path, songs_dir, progress_cb=emit)
                if db_idx:
                    self.beatmaps_by_md5 = db_idx
                    self.used_osu_db = True
                    new_cache["db_sig"] = db_sig
                    new_cache["db_beatmaps"] = db_idx

        # Carry forward cached Songs/ entries in case we need them
        cached_songs: Dict[str, Any] = cache.get("songs_files") if isinstance(cache.get("songs_files"), dict) else {}

        if songs_dir.is_dir():
            # Keep the database snapshot separate so deleted loose files
            # cannot survive in the cache under an unchanged osu!.db signature.
            indexed = {m["path"] for m in self.beatmaps_by_md5.values()}
            self.beatmaps_by_md5 = self.beatmaps_by_md5.copy()
            osu_entries = _fast_collect_osu_files(songs_dir, indexed)
            total_osu = len(osu_entries)
            start_pct = 54.0 if indexed else 8.0
            emit("beatmaps", start_pct, 0, total_osu)

            to_parse: List[Tuple[str, int, int]] = []
            reused = 0
            for p_str, mtime_ns, size in osu_entries:
                c_ent = cached_songs.get(p_str)
                if c_ent and c_ent.get("m") == mtime_ns and c_ent.get("s") == size and c_ent.get("d"):
                    meta = c_ent["d"]
                    self.beatmaps_by_md5.setdefault(meta["md5"], meta)
                    new_cache["songs_files"][p_str] = c_ent
                    reused += 1
                else:
                    to_parse.append((p_str, mtime_ns, size))

            done_cnt = reused
            if reused and total_osu:
                emit("beatmaps", start_pct + (done_cnt / total_osu) * (55 - start_pct), done_cnt, total_osu)

            if to_parse:
                workers = min(8, max(2, os.cpu_count() or 4))
                report_step = max(1, len(to_parse) // 40)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {pool.submit(parse_beatmap_metadata_fast, Path(p)): (p, mt, sz) for p, mt, sz in to_parse}
                    for fut in as_completed(futs):
                        p_str, mtime_ns, size = futs[fut]
                        done_cnt += 1
                        try:
                            meta = fut.result()
                            if meta:
                                meta["exists"] = True
                                self.beatmaps_by_md5.setdefault(meta["md5"], meta)
                                new_cache["songs_files"][p_str] = {"m": mtime_ns, "s": size, "d": meta}
                        except Exception:
                            pass
                        if done_cnt % report_step == 0 or done_cnt == total_osu:
                            emit("beatmaps", start_pct + (done_cnt / total_osu) * (55 - start_pct), done_cnt, total_osu)

        # 2. Scan Skins/ (fast os.scandir)
        emit("skins", 56.0, 0, 0)
        skins_dir = osu_dir / "Skins"
        if skins_dir.is_dir():
            skin_entries = []
            try:
                with os.scandir(str(skins_dir)) as it:
                    for entry in it:
                        if entry.is_dir(follow_symlinks=False):
                            skin_entries.append(entry)
            except OSError:
                pass
            skin_entries.sort(key=lambda e: e.name.lower())
            for entry in skin_entries:
                self.skins.append({
                    "id": entry.name,
                    "name": entry.name,
                    "path": entry.path,
                    "has_skin_ini": os.path.isfile(os.path.join(entry.path, "skin.ini")),
                })
        emit("skins", 62.0, len(self.skins), len(self.skins))

        # 3. Scan Replays/ and Data/r/ (header-only binary parser + mtime cache + ThreadPool)
        osr_entries = _fast_collect_osr_files(osu_dir)
        total_osr = len(osr_entries)
        emit("replays", 64.0, 0, total_osr)

        cached_reps: Dict[str, Any] = cache.get("replays_files") if isinstance(cache.get("replays_files"), dict) else {}
        parsed_by_path: Dict[str, Optional[Dict[str, Any]]] = {}
        to_parse_osr: List[Tuple[str, int, int, str]] = []

        for p_str, mtime_ns, size, src_dir in osr_entries:
            c_ent = cached_reps.get(p_str)
            if c_ent and c_ent.get("m") == mtime_ns and c_ent.get("s") == size:
                parsed_by_path[p_str] = c_ent.get("d")  # None means non-mania replay (cached skip!)
                new_cache["replays_files"][p_str] = c_ent
            else:
                to_parse_osr.append((p_str, mtime_ns, size, src_dir))

        done_osr = total_osr - len(to_parse_osr)
        if done_osr and total_osr:
            emit("replays", 64.0 + (done_osr / total_osr) * 30.0, done_osr, total_osr)

        if to_parse_osr:
            workers = min(8, max(2, os.cpu_count() or 4))
            report_step = max(1, len(to_parse_osr) // 35)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(parse_replay_header_fast, p, True): (p, mt, sz, sd) for p, mt, sz, sd in to_parse_osr}
                for fut in as_completed(futs):
                    p_str, mtime_ns, size, src_dir = futs[fut]
                    done_osr += 1
                    try:
                        item = fut.result()
                        if item is not None:
                            item["source_dir"] = src_dir
                        parsed_by_path[p_str] = item
                        new_cache["replays_files"][p_str] = {"m": mtime_ns, "s": size, "d": item}
                    except Exception:
                        parsed_by_path[p_str] = None
                    if done_osr % report_step == 0 or done_osr == total_osr:
                        emit("replays", 64.0 + (done_osr / max(1, total_osr)) * 30.0, done_osr, total_osr)

        missing = {r["beatmap_hash"] for r in parsed_by_path.values() if r} - self.beatmaps_by_md5.keys()
        exported = _exported_charts(osu_dir / "Exports", missing)
        self.beatmaps_by_md5 = {**self.beatmaps_by_md5, **exported}
        new_cache["exported_beatmaps"] = exported
        self.beatmaps_list = sorted(
            self.beatmaps_by_md5.values(),
            key=lambda b: (0 if b.get("mode") == 3 else 1, (b.get("artist") or "").lower(), (b.get("title") or "").lower(), (b.get("version") or "").lower())
        )

        # Assemble replays in mtime-descending order and attach matched beatmap
        for p_str, _mt, _sz, _sd in osr_entries:
            item = parsed_by_path.get(p_str)
            if not item:
                continue
            item_copy = dict(item)
            matched = self.beatmaps_by_md5.get(item_copy["beatmap_hash"])
            if matched and os.path.isfile(matched["path"]):
                item_copy["matched_beatmap"] = matched
            else:
                item_copy["matched_beatmap"] = None
            self.replays.append(item_copy)

        # Save incremental disk cache for ultra-fast next scan
        emit("saving_cache", 97.0, total_osr, total_osr)
        self._save_cache(osu_dir, new_cache)

        self.last_scan_sec = round(time.perf_counter() - t0, 2)
        emit("done", 100.0, total_osr, total_osr)
        return self.summary()

    def search_replays(self, query: str = "") -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        if not q:
            return self.replays
        out = []
        for r in self.replays:
            bm = r.get("matched_beatmap") or {}
            haystack = " ".join([
                r.get("filename", ""),
                r.get("username", ""),
                r.get("mods_text", ""),
                r.get("grade", ""),
                bm.get("title", ""),
                bm.get("title_unicode", ""),
                bm.get("artist", ""),
                bm.get("artist_unicode", ""),
                bm.get("version", ""),
                bm.get("creator", ""),
            ]).lower()
            if all(tok in haystack for tok in q.split()):
                out.append(r)
        return out

    def search_beatmaps(self, query: str = "", mania_only: bool = True, limit: int = 100) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        out = []
        for bm in self.beatmaps_list:
            if mania_only and bm.get("mode") != 3:
                continue
            if q:
                hay = " ".join([
                    bm.get("title", ""),
                    bm.get("title_unicode", ""),
                    bm.get("artist", ""),
                    bm.get("artist_unicode", ""),
                    bm.get("version", ""),
                    bm.get("creator", ""),
                    f"{bm.get('key_count', 4)}k",
                ]).lower()
                if not all(tok in hay for tok in q.split()):
                    continue
            out.append(bm)
            if len(out) >= limit:
                break
        return out

    def resolve_skin_path(self, skin_id: str) -> Optional[Path]:
        if not skin_id or skin_id == "__default__":
            return None
        for s in self.skins:
            if s["id"] == skin_id and s["path"]:
                p = Path(s["path"])
                if p.is_dir():
                    return p
        p = Path(skin_id)
        if p.is_dir():
            return p
        return None

    def summary(self) -> Dict[str, Any]:
        return {
            "osu_dir": str(self.osu_dir) if self.osu_dir else "",
            "valid": bool(self.osu_dir and self.osu_dir.is_dir()),
            "used_osu_db": self.used_osu_db,
            "beatmap_count": len(self.beatmaps_by_md5),
            "mania_beatmap_count": sum(1 for b in self.beatmaps_by_md5.values() if b.get("mode") == 3),
            "replay_count": len(self.replays),
            "skin_count": len(self.skins),
            "skins": self.skins,
            "scan_sec": self.last_scan_sec,
        }
