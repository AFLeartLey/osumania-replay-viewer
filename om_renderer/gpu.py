"""GPU hardware detection and FFmpeg CPU/GPU encoder resolution."""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import cv2

_GPU_CACHE: Dict[str, Dict[str, Any]] = {}


def _probe_encoder(ffmpeg_path: str, encoder: str, pix_fmt: str = "nv12") -> bool:
    """Test whether an FFmpeg hardware encoder actually initializes on this machine."""
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-v", "error",
        "-f", "lavfi",
        "-i", "color=c=black:s=640x360:d=0.05",
        "-frames:v", "2",
        "-c:v", encoder,
        "-pix_fmt", pix_fmt,
        "-f", "null",
        "-",
    ]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=6.0)
        return r.returncode == 0
    except Exception:
        return False


def _detect_gpu_name() -> str:
    """Detect primary GPU adapter name via OpenCL or Windows CIM."""
    try:
        # Creating a default OpenCL device solely for its name can crash
        # clReleaseDevice at WebView2 shutdown on Intel drivers.
        if sys.platform != "win32" and cv2.ocl.haveOpenCL():
            dev = cv2.ocl.Device.getDefault()
            name = (dev.name() or "").strip()
            if name:
                return name
    except Exception:
        pass
    try:
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -notmatch 'Virtual|Basic' } | Select-Object -First 1 -ExpandProperty Name)",
            ],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            timeout=3.0,
        )
        name = (r.stdout or "").strip()
        if name:
            return name
    except Exception:
        pass
    return ""


def detect_render_devices(ffmpeg_path: Optional[str], force: bool = False) -> Dict[str, Any]:
    """Probe working GPU encoders (NVENC / AMF / QSV / MF) and OpenCL support."""
    cache_key = ffmpeg_path or ""
    if not force and cache_key in _GPU_CACHE:
        return _GPU_CACHE[cache_key]

    has_opencl = False
    try:
        has_opencl = bool(cv2.ocl.haveOpenCL())
    except Exception:
        pass

    gpu_name = _detect_gpu_name()
    working: Dict[str, str] = {}
    vendor = "none"

    if ffmpeg_path:
        # Priority order: NVENC -> AMF -> QSV -> MF
        candidates: List[Tuple[str, str, str, str]] = [
            # (vendor, family, encoder, pix_fmt)
            ("nvenc", "h264", "h264_nvenc", "yuv420p"),
            ("nvenc", "hevc", "hevc_nvenc", "yuv420p"),
            ("amf", "h264", "h264_amf", "nv12"),
            ("amf", "hevc", "hevc_amf", "nv12"),
            ("qsv", "h264", "h264_qsv", "nv12"),
            ("qsv", "hevc", "hevc_qsv", "nv12"),
            ("qsv", "vp9", "vp9_qsv", "nv12"),
            ("mf", "h264", "h264_mf", "nv12"),
            ("mf", "hevc", "hevc_mf", "nv12"),
        ]
        results: Dict[str, bool] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(_probe_encoder, ffmpeg_path, enc, pf): enc for _, _, enc, pf in candidates}
            for fut, enc in futs.items():
                try:
                    results[enc] = bool(fut.result())
                except Exception:
                    results[enc] = False

        for v, fam, enc, _ in candidates:
            if results.get(enc) and fam not in working:
                working[fam] = enc
                if vendor == "none":
                    vendor = v

    info = {
        "gpu_available": bool(working),
        "gpu_name": gpu_name or ("GPU" if working else ""),
        "vendor": vendor,
        "opencl": has_opencl,
        "encoders": working,
    }
    _GPU_CACHE[cache_key] = info
    return info


def resolve_ffmpeg_video_args(
    render_device: str,
    codec: str,
    container: str,
    quality_mode: str,
    crf: int,
    bitrate: str,
    preset: str,
    gpu_info: Dict[str, Any],
) -> Tuple[List[str], str, bool]:
    """Return (ffmpeg_video_args, actual_encoder, used_gpu)."""
    use_gpu = (render_device == "gpu") and bool(gpu_info.get("gpu_available"))
    encoders = gpu_info.get("encoders") or {}

    # Normalize codec to container
    if container == "webm" and codec not in ("libvpx-vp9", "libvpx", "libaom-av1"):
        codec = "libvpx-vp9"

    if use_gpu:
        fam = "h264"
        if codec == "libx265":
            fam = "hevc"
        elif codec == "libvpx-vp9":
            fam = "vp9"

        hw_enc = encoders.get(fam) or (encoders.get("h264") if container != "webm" else None)
        if hw_enc:
            args = ["-c:v", hw_enc]
            if hw_enc.endswith("_nvenc"):
                p_map = {"ultrafast": "p1", "veryfast": "p2", "fast": "p3", "medium": "p4", "slow": "p6"}
                args.extend(["-preset", p_map.get(preset, "p4")])
                if quality_mode == "bitrate":
                    args.extend(["-b:v", bitrate])
                else:
                    args.extend(["-rc", "vbr", "-cq", str(crf), "-b:v", "0"])
                args.extend(["-pix_fmt", "yuv420p"])
            elif hw_enc.endswith("_qsv"):
                p_map = {"ultrafast": "veryfast", "veryfast": "veryfast", "fast": "fast", "medium": "medium", "slow": "slow"}
                args.extend(["-preset", p_map.get(preset, "medium")])
                if quality_mode == "bitrate":
                    args.extend(["-b:v", bitrate])
                else:
                    args.extend(["-global_quality", str(max(1, crf))])
                args.extend(["-pix_fmt", "nv12"])
            elif hw_enc.endswith("_amf"):
                q_map = {"ultrafast": "speed", "veryfast": "speed", "fast": "speed", "medium": "balanced", "slow": "quality"}
                args.extend(["-quality", q_map.get(preset, "balanced")])
                if quality_mode == "bitrate":
                    args.extend(["-b:v", bitrate])
                else:
                    args.extend(["-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf)])
                args.extend(["-pix_fmt", "nv12"])
            else:
                # MediaFoundation
                args.extend(["-b:v", bitrate if quality_mode == "bitrate" else "16M", "-pix_fmt", "nv12"])
            return args, hw_enc, True

    # CPU software encoding
    args = ["-c:v", codec]
    if codec in ("libx264", "libx265"):
        args.extend(["-preset", preset])
        if quality_mode == "bitrate":
            args.extend(["-b:v", bitrate])
        else:
            args.extend(["-crf", str(crf)])
        args.extend(["-pix_fmt", "yuv420p"])
    elif codec == "libvpx-vp9":
        if quality_mode == "bitrate":
            args.extend(["-b:v", bitrate])
        else:
            args.extend(["-b:v", "0", "-crf", str(crf)])
        args.extend(["-pix_fmt", "yuv420p"])
    else:
        args.extend(["-b:v", bitrate, "-pix_fmt", "yuv420p"])
    return args, codec, False
