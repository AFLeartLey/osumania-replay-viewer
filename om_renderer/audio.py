"""Audio decoding, DT/HT/NC time-stretch/pitch-shift, and hitsound mixing for osu!mania replays."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from threading import Event
from typing import Dict, Optional

import numpy as np

from .beatmap import Beatmap
from .process_cleanup import close_pipes, stop_process
from .replay import ReplayData
from .simulator import JUDGEMENT_MISS, SimulationResult
from .skin import Skin

SAMPLE_RATE = 44100


def _decode_audio_to_float32(
    ffmpeg_path: str, audio_path: Path, extra_af: Optional[str] = None, cancel: Optional[Event] = None,
) -> Optional[np.ndarray]:
    """Decode any audio file (mp3/ogg/wav) to stereo float32 PCM (shape: [N, 2]) at 44100 Hz."""
    if not audio_path or not audio_path.is_file():
        return None
    cmd = [ffmpeg_path, "-v", "error", "-i", str(audio_path)]
    if extra_af:
        cmd.extend(["-af", extra_af])
    cmd.extend(["-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "pipe:1"])
    try:
        proc = subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            while True:
                if cancel and cancel.is_set():
                    raise InterruptedError()
                try:
                    pcm, _ = proc.communicate(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            try:
                stop_process(proc)
            finally:
                close_pipes(proc)
        if proc.returncode != 0 or not pcm:
            return None
        arr = np.frombuffer(pcm, dtype=np.float32)
        if len(arr) < 2:
            return None
        n = len(arr) // 2
        return arr[: n * 2].reshape(n, 2).copy()
    except InterruptedError:
        raise
    except Exception:
        return None


def _synth_default_hitsound(kind: str = "normal") -> np.ndarray:
    """Synthesize a crisp, pleasant osu!stable-inspired default hitsound (44.1kHz stereo float32)."""
    dur = 0.065 if kind == "normal" else 0.09
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    if kind == "whistle":
        wave = np.sin(2 * np.pi * 1950 * t) * np.exp(-t * 48.0) * 0.28
    elif kind == "finish":
        rng = np.random.default_rng(42)
        noise = rng.standard_normal(n).astype(np.float32)
        wave = (noise * 0.22 + np.sin(2 * np.pi * 160 * t) * 0.35) * np.exp(-t * 28.0)
    elif kind == "clap":
        rng = np.random.default_rng(7)
        noise = rng.standard_normal(n).astype(np.float32)
        wave = noise * np.exp(-t * 70.0) * 0.32
    else:
        # Clean percussive click-tick
        tick = np.sin(2 * np.pi * (820 * np.exp(-t * 35.0) + 180) * t) * np.exp(-t * 68.0)
        transient = np.sin(2 * np.pi * 2400 * t) * np.exp(-t * 180.0) * 0.35
        wave = (tick * 0.42 + transient) * 0.65
    stereo = np.stack([wave, wave], axis=1).astype(np.float32)
    return stereo


def _write_wav_16bit(path: Path, pcm_stereo: np.ndarray, sr: int = SAMPLE_RATE) -> None:
    import wave

    clipped = np.clip(pcm_stereo, -1.0, 1.0)
    int16 = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(int16.tobytes())


def mix_replay_audio(
    ffmpeg_path: str,
    beatmap: Beatmap,
    replay: ReplayData,
    sim: SimulationResult,
    skin: Skin,
    start_map_ms: float,
    total_real_sec: float,
    music_volume: float,
    sfx_volume: float,
    enable_hitsounds: bool,
    out_wav_path: Path,
    cancel: Optional[Event] = None,
) -> Path:
    """Mix beatmap audio (with DT/HT/NC rate & pitch) and hitsounds into a stereo WAV file."""
    total_samples = max(SAMPLE_RATE, int(math.ceil(total_real_sec * SAMPLE_RATE)))
    mix = np.zeros((total_samples, 2), dtype=np.float32)

    clock_rate = sim.clock_rate
    has_nc = bool(replay.mods & (1 << 9))
    has_dt = bool(replay.mods & (1 << 6))
    has_ht = bool(replay.mods & (1 << 8))

    # 1. Music track
    music_gain = max(0.0, min(1.5, float(music_volume) / 100.0))
    if music_gain > 0.001 and beatmap.audio_path is not None:
        af = None
        if has_nc:
            # Nightcore: 1.5x speed + pitch shift!
            af = f"asetrate={int(SAMPLE_RATE * 1.5)},aresample={SAMPLE_RATE}"
        elif has_dt:
            af = "atempo=1.5"
        elif has_ht:
            af = "atempo=0.75"
        music_pcm = _decode_audio_to_float32(ffmpeg_path, beatmap.audio_path, extra_af=af, cancel=cancel)
        if music_pcm is not None:
            # Map t=0 in audio corresponds to map_time = 0ms -> real_time = (0 - start_map_ms) / clock_rate
            audio_offset_sec = (-start_map_ms / 1000.0) / clock_rate
            offset_samples = int(round(audio_offset_sec * SAMPLE_RATE))
            if offset_samples >= 0:
                dst_start = offset_samples
                src_start = 0
            else:
                dst_start = 0
                src_start = -offset_samples
            copy_len = min(total_samples - dst_start, len(music_pcm) - src_start)
            if copy_len > 0:
                mix[dst_start : dst_start + copy_len] += music_pcm[src_start : src_start + copy_len] * music_gain

    # 2. Hitsounds
    sfx_gain = max(0.0, min(1.5, float(sfx_volume) / 100.0))
    if enable_hitsounds and sfx_gain > 0.001:
        hs_cache: Dict[str, np.ndarray] = {}

        def _get_hs(name: str, fallback_kind: str = "normal") -> np.ndarray:
            if name in hs_cache:
                return hs_cache[name]
            pcm = None
            # Check beatmap folder first (for custom/keysounded maps), then skin folder
            if name:
                bm_f = beatmap.folder / name
                if bm_f.is_file():
                    pcm = _decode_audio_to_float32(ffmpeg_path, bm_f, cancel=cancel)
                if pcm is None:
                    sk_f = skin.get_hitsound_path(name)
                    if sk_f is not None:
                        pcm = _decode_audio_to_float32(ffmpeg_path, sk_f, cancel=cancel)
            if pcm is None:
                pcm = _synth_default_hitsound(fallback_kind)
            hs_cache[name] = pcm
            return pcm

        obj_by_idx = {o.index: o for o in sim.effective_objects}
        set_names = {0: "normal", 1: "normal", 2: "soft", 3: "drum"}

        for ev in sim.hit_events:
            if cancel and cancel.is_set():
                raise InterruptedError()
            if ev.judgement == JUDGEMENT_MISS or ev.is_hold_tail:
                continue
            real_sec = ((ev.time - start_map_ms) / 1000.0) / clock_rate
            if real_sec < 0.0 or real_sec >= total_real_sec:
                continue
            pos = int(round(real_sec * SAMPLE_RATE))
            obj = obj_by_idx.get(ev.object_index)
            vol = (obj.volume / 100.0) if (obj and obj.volume > 0) else 0.75
            gain = sfx_gain * vol * 0.65

            if obj and obj.filename:
                pcm = _get_hs(obj.filename, "normal")
                n = min(len(pcm), total_samples - pos)
                if n > 0:
                    mix[pos : pos + n] += pcm[:n] * gain
                continue

            ss = set_names.get(obj.normal_set if obj else 0, "normal")
            base_pcm = _get_hs(f"{ss}-hitnormal", "normal")
            n = min(len(base_pcm), total_samples - pos)
            if n > 0:
                mix[pos : pos + n] += base_pcm[:n] * gain

            hs_bits = obj.hit_sound if obj else 0
            for bit, suffix in ((2, "whistle"), (4, "finish"), (8, "clap")):
                if hs_bits & bit:
                    add_pcm = _get_hs(f"{ss}-hit{suffix}", suffix)
                    na = min(len(add_pcm), total_samples - pos)
                    if na > 0:
                        mix[pos : pos + na] += add_pcm[:na] * (gain * 0.85)

    # Gentle soft limiter to avoid clipping distortion
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.98:
        mix = np.tanh(mix / max(1.0, peak * 0.92)) * 0.96

    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    _write_wav_16bit(out_wav_path, mix, SAMPLE_RATE)
    return out_wav_path
