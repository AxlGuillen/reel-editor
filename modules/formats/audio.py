"""What the fixed formats measure in the audio (through core/ffmpeg_runner, as always):
the loudness of a span, the RMS envelope of a span and the duration of a file."""
from __future__ import annotations

import re

import numpy as np

import config
from core import ffmpeg_runner

_LUFS = re.compile(r"^\s+I:\s+(-?[\d.]+|-inf) LUFS", re.M)
_PEAK = re.compile(r"^\s+Peak:\s+(-?[\d.]+|-inf) dBFS", re.M)
RATE = 8000


def duration(path: str) -> float:
    d = ffmpeg_runner.probe_duration(path)
    if d is None:
        raise ValueError(f"No pude leer la duración de {path}.")
    return d


def loudness(path: str, start: float | None = None, length: float | None = None) -> dict:
    """{"lufs", "peak"} (integrated loudness and true peak) of a file or of a span of it."""
    cmd = [config.FFMPEG_PATH, "-nostats", "-hide_banner"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]
    out = ffmpeg_runner.capture(cmd, stderr=True).decode("utf-8", "replace")
    lufs, peak = _LUFS.findall(out), _PEAK.findall(out)

    def num(v):
        return None if not v or v[-1] == "-inf" else float(v[-1])
    return {"lufs": num(lufs), "peak": num(peak)}


def envelope(path: str, start: float | None = None, length: float | None = None, step: float = 0.25) -> np.ndarray:
    """RMS in dBFS every `step` s (mono, 8 kHz), for peaks and fast/slow spans."""
    return envelope_and_length(path, start, length, step)[0]


def envelope_and_length(path: str, start: float | None = None, length: float | None = None,
                        step: float = 0.25) -> tuple[np.ndarray, float]:
    """The envelope and the length of the decoded audio (what the scripts used to clamp the
    peak window: the container's duration can differ by a few ms)."""
    cmd = [config.FFMPEG_PATH, "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    raw = ffmpeg_runner.capture(cmd)
    x = np.frombuffer(raw, np.int16).astype(np.float32)
    w = int(RATE * step)
    n = len(x) // w
    if n == 0:
        return np.zeros(0), len(x) / RATE
    rms = np.sqrt((x[: n * w].reshape(n, w) ** 2).mean(1) + 1e-9)
    return 20 * np.log10(rms / 32768), len(x) / RATE


def gain_to(target: float, measured: float | None, lo: float, hi: float) -> float:
    """Fixed gain (dB) that takes a clip from `measured` LUFS to `target`, clamped."""
    if measured is None:
        return 0.0
    return max(lo, min(hi, target - measured))
