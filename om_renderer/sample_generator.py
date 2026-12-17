"""Generates a complete demo osu! directory (4K mania beatmap, music, background, skin, and .osr replay)
for instant out-of-the-box testing and end-to-end verification."""

from __future__ import annotations

import datetime
import hashlib
import lzma
import math
import struct
import wave
from pathlib import Path
from typing import List, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def _pack_osu_string(s: str) -> bytes:
    if not s:
        return b"\x00"
    b = s.encode("utf-8")
    n = len(b)
    uleb = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            byte |= 0x80
        uleb.append(byte)
        if not n:
            break
    return b"\x0b" + bytes(uleb) + b


def _generate_demo_music(wav_path: Path, duration_sec: float = 16.0, bpm: float = 172.0) -> None:
    sr = 44100
    n = int(sr * duration_sec)
    t = np.linspace(0.0, duration_sec, n, endpoint=False, dtype=np.float32)
    beat_sec = 60.0 / bpm

    # Driving electronic synth melody + bass + kick drum
    beat_phase = (t % beat_sec) / beat_sec
    kick = np.sin(2 * np.pi * (120.0 * np.exp(-beat_phase * 14.0) + 42.0) * t) * np.exp(-beat_phase * 10.0) * 0.35

    chord_freqs = [220.0, 261.63, 329.63, 392.0, 293.66, 349.23, 440.0, 523.25]
    step = (t / (beat_sec * 0.5)).astype(np.int32)
    freq = np.array([chord_freqs[i % len(chord_freqs)] for i in step], dtype=np.float32)
    sub_phase = (t % (beat_sec * 0.5)) / (beat_sec * 0.5)
    lead = (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * freq * 2 * t)) * np.exp(-sub_phase * 3.5) * 0.22
    bass = np.sin(2 * np.pi * (freq * 0.5) * t) * 0.18

    mix = np.clip(kick + lead + bass, -0.95, 0.95)
    # Fade in & out cleanly
    fade = np.ones(n, dtype=np.float32)
    fade[: int(sr * 0.3)] = np.linspace(0, 1, int(sr * 0.3))
    fade[-int(sr * 1.0) :] = np.linspace(1, 0, int(sr * 1.0))
    mix *= fade

    stereo = np.stack([mix, mix], axis=1)
    pcm16 = (stereo * 32767.0).astype("<i2")
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def _generate_demo_bg(bg_path: Path) -> None:
    w, h = 1920, 1080
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / w
    ny = yy / h
    r = np.clip(28 + 90 * (1 - ny) + 75 * np.sin(nx * 3.14) * np.exp(-((ny - 0.35) ** 2) * 8), 0, 255)
    g = np.clip(22 + 50 * ny + 95 * np.exp(-((nx - 0.5) ** 2 + (ny - 0.45) ** 2) * 5), 0, 255)
    b = np.clip(58 + 145 * (1 - ny * 0.6) + 60 * np.cos(nx * 4.5), 0, 255)
    arr = np.stack([r, g, b], axis=2).astype(np.uint8)
    img = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    # Abstract neon geometric horizon
    for i in range(18):
        y_line = int(h * (0.55 + 0.45 * (i / 18.0) ** 1.6))
        draw.line([(0, y_line), (w, y_line)], fill=(120, 210, 255, 45), width=2)
    draw.ellipse([w // 2 - 260, h // 2 - 290, w // 2 + 260, h // 2 + 230], fill=(255, 110, 195, 65))
    img = img.filter(ImageFilter.GaussianBlur(2))
    img.save(bg_path, quality=92)


def create_demo_workspace(demo_root: Path) -> dict:
    """Create a ready-to-render demo osu! workspace with 4K map, audio, BG, and realistic .osr replay."""
    song_dir = demo_root / "Songs" / "999999 Demo Artist - Neon Pulse"
    replays_dir = demo_root / "Replays"
    skins_dir = demo_root / "Skins" / "NeonClean4K"
    song_dir.mkdir(parents=True, exist_ok=True)
    replays_dir.mkdir(parents=True, exist_ok=True)
    skins_dir.mkdir(parents=True, exist_ok=True)

    audio_file = song_dir / "audio.wav"
    bg_file = song_dir / "bg.jpg"
    osu_file = song_dir / "Demo Artist - Neon Pulse (Antigravity) [4K Showcase].osu"
    osr_file = replays_dir / "DemoPlayer - Neon Pulse [4K Showcase].osr"

    _generate_demo_music(audio_file, duration_sec=16.0, bpm=172.0)
    _generate_demo_bg(bg_file)

    bpm = 172.0
    beat_ms = 60000.0 / bpm
    step_ms = beat_ms / 4.0  # 1/4 sixteenth notes

    # Craft varied mania patterns: streams, jumps, chordjacks, mini-jacks, and LNs!
    notes: List[Tuple[int, int, int]] = []  # (col, start_ms, end_ms_or_0)
    t = 1500.0
    pattern_idx = 0
    while t < 13200.0:
        if t < 4200.0:
            # Smooth stream + occasional jumps
            col = [0, 1, 2, 3, 2, 1, 0, 3][pattern_idx % 8]
            notes.append((col, int(round(t)), 0))
            if pattern_idx % 4 == 0:
                notes.append(((col + 2) % 4, int(round(t)), 0))
            t += step_ms * 1.5
        elif t < 7400.0:
            # LN + rice hybrid section
            col = pattern_idx % 4
            if pattern_idx % 3 == 0:
                notes.append((col, int(round(t)), int(round(t + beat_ms * 1.0))))
                notes.append(((col + 2) % 4, int(round(t + step_ms * 2)), 0))
                t += beat_ms * 1.25
            else:
                notes.append((col, int(round(t)), 0))
                notes.append(((col + 1) % 4, int(round(t)), 0))
                t += step_ms * 2.0
        elif t < 10400.0:
            # High-density jumpstream + mini-jacks
            c1 = [0, 1, 2, 3, 3, 2, 1, 0][pattern_idx % 8]
            notes.append((c1, int(round(t)), 0))
            if pattern_idx % 2 == 0:
                notes.append(((c1 + 2) % 4, int(round(t)), 0))
            t += step_ms
        else:
            # Dramatic LN chord finale
            c1 = pattern_idx % 2
            notes.append((c1, int(round(t)), int(round(t + beat_ms * 0.75))))
            notes.append((c1 + 2, int(round(t)), int(round(t + beat_ms * 0.75))))
            t += beat_ms * 1.25
        pattern_idx += 1

    # Deduplicate overlapping objects in the same column
    notes.sort(key=lambda x: (x[1], x[0]))
    clean_notes: List[Tuple[int, int, int]] = []
    last_col_end = [-1000] * 4
    for col, st, en in notes:
        if st <= last_col_end[col] + 55:
            continue
        clean_notes.append((col, st, en))
        last_col_end[col] = en if en > st else st

    col_xs = [64, 192, 320, 448]
    hit_lines = []
    for col, st, en in clean_notes:
        x = col_xs[col]
        if en > st:
            hit_lines.append(f"{x},192,{st},128,0,{en}:0:0:0:80:")
        else:
            hit_lines.append(f"{x},192,{st},1,0,0:0:0:80:")

    osu_content = "\n".join([
        "osu file format v14",
        "",
        "[General]",
        "AudioFilename: audio.wav",
        "AudioLeadIn: 0",
        "PreviewTime: 3000",
        "SampleSet: Normal",
        "Mode: 3",
        "",
        "[Metadata]",
        "Title:Neon Pulse",
        "TitleUnicode:Neon Pulse (测试示范谱面)",
        "Artist:Demo Artist",
        "ArtistUnicode:Demo Artist",
        "Creator:Antigravity",
        "Version:4K Showcase",
        "BeatmapID:999999",
        "BeatmapSetID:999999",
        "",
        "[Difficulty]",
        "HPDrainRate:7.5",
        "CircleSize:4",
        "OverallDifficulty:8",
        "ApproachRate:9",
        "SliderMultiplier:1.4",
        "SliderTickRate:1",
        "",
        "[Events]",
        '0,0,"bg.jpg",0,0',
        "",
        "[TimingPoints]",
        f"0,{beat_ms:.6f},4,1,0,80,1,0",
        "5200,-80,4,1,0,80,0,0",
        "7400,-100,4,1,0,80,0,0",
        "",
        "[HitObjects]",
        *hit_lines,
        "",
    ])
    osu_file.write_text(osu_content, encoding="utf-8")
    bm_md5 = hashlib.md5(osu_file.read_bytes()).hexdigest().lower()

    # Generate a clean custom demo skin.ini to showcase skin parsing!
    (skins_dir / "skin.ini").write_text(
        "\n".join([
            "[General]",
            "Name: NeonClean4K",
            "Author: Antigravity",
            "Version: 2.5",
            "",
            "[Mania]",
            "Keys: 4",
            "ColumnStart: 208",
            "ColumnWidth: 56,56,56,56",
            "ColumnLineWidth: 2,1,1,1,2",
            "HitPosition: 405",
            "LightPosition: 412",
            "ScorePosition: 295",
            "ComboPosition: 135",
            "Colour1: 12,14,22,225",
            "Colour2: 18,22,34,225",
            "Colour3: 18,22,34,225",
            "Colour4: 12,14,22,225",
            "ColourLight1: 240,245,255,220",
            "ColourLight2: 64,210,255,230",
            "ColourLight3: 64,210,255,230",
            "ColourLight4: 240,245,255,220",
        ]),
        encoding="utf-8",
    )

    # Synthesize realistic human-like replay keystrokes (slightly jittered around notes + 1 intentional miss)
    rng = np.random.default_rng(2026)
    edges: List[Tuple[int, int, bool]] = []  # (time_ms, col, pressed)
    for idx, (col, st, en) in enumerate(clean_notes):
        if idx == len(clean_notes) // 2:
            # Leave one intentional miss so all judgements & combo break are visible
            continue
        jitter = int(round(rng.normal(0.0, 14.0)))
        jitter = max(-55, min(55, jitter))
        press_t = max(10, st + jitter)
        if en > st:
            rel_jitter = int(round(rng.normal(4.0, 16.0)))
            rel_t = max(press_t + 30, en + rel_jitter)
        else:
            rel_t = press_t + 48
        edges.append((press_t, col, True))
        edges.append((rel_t, col, False))

    edges.sort(key=lambda e: (e[0], 0 if not e[2] else 1))
    replay_lines: List[str] = ["0|0|0|0"]
    cur_t = 0
    cur_mask = 0
    for t_ev, col, pressed in edges:
        dt = max(0, t_ev - cur_t)
        if pressed:
            cur_mask |= (1 << col)
        else:
            cur_mask &= ~(1 << col)
        replay_lines.append(f"{dt}|{cur_mask}|0|0")
        cur_t = t_ev
    replay_lines.append("-12345|0|0|0")
    compressed = lzma.compress((",".join(replay_lines) + ",").encode("ascii"), format=lzma.FORMAT_ALONE)

    # Build binary .osr file
    # Windows ticks since 0001-01-01
    ticks = int((datetime.datetime.now(datetime.timezone.utc) - datetime.datetime(1, 1, 1, tzinfo=datetime.timezone.utc)).total_seconds() * 10_000_000)
    life_bar = "1500|1,5000|0.96,8000|0.88,11000|0.95,14000|1,"

    buf = bytearray()
    buf.extend(struct.pack("<B", 3))            # mode = 3 (osu!mania)
    buf.extend(struct.pack("<I", 20240501))     # game version
    buf.extend(_pack_osu_string(bm_md5))
    buf.extend(_pack_osu_string("DemoPlayer"))
    buf.extend(_pack_osu_string(hashlib.md5(compressed).hexdigest()))
    # Counts (placeholder realistic summary; simulator computes exact frame-by-frame)
    total_n = len(clean_notes)
    buf.extend(struct.pack("<HHHHHH", int(total_n * 0.25), int(total_n * 0.04), 1, int(total_n * 0.65), int(total_n * 0.05), 1))
    buf.extend(struct.pack("<I", 948620))       # score
    buf.extend(struct.pack("<H", max(1, total_n // 2)))  # max combo
    buf.extend(struct.pack("<B", 0))            # perfect
    buf.extend(struct.pack("<I", 0))            # mods = NM
    buf.extend(_pack_osu_string(life_bar))
    buf.extend(struct.pack("<Q", ticks))
    buf.extend(struct.pack("<I", len(compressed)))
    buf.extend(compressed)
    buf.extend(struct.pack("<Q", 0))            # online score id

    osr_file.write_bytes(bytes(buf))
    return {
        "osu_dir": str(demo_root),
        "beatmap_path": str(osu_file),
        "replay_path": str(osr_file),
        "skin_id": "NeonClean4K",
    }
