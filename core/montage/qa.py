"""Automatic checks of a finished montage. The judgement is pure (tested without
FFmpeg); `measure` reads the file."""
from __future__ import annotations

import json
import os
import re

import config
from core import ffmpeg_runner
from core.montage.model import Project
from modules.formats import audio

FREEZE_MIN_S = 2.0
RMS_MIN_DB = -35.0
ANIME_FREEZE_MIN_S = 3.0      # anime holds a drawing for ~2.6 s on purpose
RMS_STEP_S = 5.0
DUR_TOLERANCE_S = 0.1
MARGIN_S = 0.75               # transitions and the still tail of a full-screen slide


def parse_freezes(log: str, total: float) -> list[tuple[float, float]]:
    starts = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", log)]
    return [(a, ends[i] if i < len(ends) else total) for i, a in enumerate(starts)]


def unexpected(freezes: list[tuple[float, float]], allowed: list[tuple[float, float]],
               min_s: float = FREEZE_MIN_S, margin: float = MARGIN_S) -> list[tuple[float, float]]:
    """The parts of each freeze outside the allowed intervals that last at least min_s."""
    wide = sorted((a - margin, b + margin) for a, b in allowed)
    out = []
    for a, b in freezes:
        t = a
        for x, y in wide:
            if y <= t or x >= b:
                continue
            if x - t >= min_s:
                out.append((round(t, 2), round(x, 2)))
            t = max(t, y)
        if b - t >= min_s:
            out.append((round(t, 2), round(b, 2)))
    return out


def evaluate(m: dict, *, total: float, frames: int, allowed: list[tuple[float, float]],
             freeze_min: float = FREEZE_MIN_S, rms_min: float = RMS_MIN_DB, tolerance: float = DUR_TOLERANCE_S,
             margin: float = MARGIN_S, preview_mb: float = 30.0) -> dict:
    """m: {video_dur, audio_dur, frames, freezes, rms (dB every RMS_STEP_S), preview_mb}."""
    checks = {}
    checks["duracion"] = {
        "ok": abs(m["video_dur"] - total) <= tolerance and abs(m["audio_dur"] - total) <= tolerance
        and abs(m["video_dur"] - m["audio_dur"]) <= tolerance,
        "esperada": round(total, 3), "video": round(m["video_dur"], 3), "audio": round(m["audio_dur"], 3)}
    checks["cuadros"] = {"ok": m["frames"] == frames, "esperados": frames, "medidos": m["frames"]}
    bad = unexpected(m["freezes"], allowed, freeze_min, margin)
    checks["congelados"] = {"ok": not bad, "inesperados": bad,
                            "detectados": [(round(a, 2), round(b, 2)) for a, b in m["freezes"]]}
    rms = [float(v) for v in m["rms"]]
    low = [{"s": round(i * m.get("rms_step", RMS_STEP_S), 1), "db": round(v, 1)} for i, v in enumerate(rms) if v < rms_min]
    checks["rms"] = {"ok": bool(rms) and not low, "bajo_umbral": low, "umbral_db": rms_min,
                     "minimo_db": round(min(rms), 1) if rms else None}
    if m.get("preview_mb") is not None:
        checks["preview"] = {"ok": m["preview_mb"] < preview_mb, "mb": round(m["preview_mb"], 1)}
    return {"ok": all(c["ok"] for c in checks.values()), "checks": checks}


def _probe(path: str, stream: str, entry: str, extra: tuple[str, ...] = ()) -> str:
    out = ffmpeg_runner.capture([config.FFPROBE_PATH, "-v", "error", "-select_streams", stream, *extra,
                                 "-show_entries", f"stream={entry}", "-of", "default=nw=1:nk=1", path],
                                timeout=1800)
    return out.decode("utf-8", "replace").split()[0]


def measure(path: str, preview: str | None, freeze: str, total: float, memory: str = "", key: str = "") -> dict:
    """freeze: the filter that finds what does not move. By default only where the video is: a
    moving slide must not hide a frozen gameplay."""
    log, know = None, [key, freeze]
    step = min(RMS_STEP_S, total / 2)            # a very short video still gets two windows
    if key and os.path.isfile(memory):
        with open(memory, encoding="utf-8") as fh:
            saved = json.load(fh)
        log = saved["log"] if saved["de"] == know else None
    if log is None:
        log = ffmpeg_runner.capture(
            [config.FFMPEG_PATH, "-nostats", "-hide_banner", "-i", path, "-an", "-vf", freeze, "-f", "null", "-"],
            timeout=3600, stderr=True).decode("utf-8", "replace")
        log = "\n".join(line for line in log.splitlines() if "freeze_" in line)
        if key:
            with open(memory, "w", encoding="utf-8") as fh:
                json.dump({"de": know, "log": log}, fh)
    return {"video_dur": float(_probe(path, "v:0", "duration")),
            "audio_dur": float(_probe(path, "a:0", "duration")),
            "frames": int(_probe(path, "v:0", "nb_read_packets", ("-count_packets",))),
            "freezes": parse_freezes(log, total), "rms": audio.envelope(path, step=step), "rms_step": step,
            "preview_mb": os.path.getsize(preview) / 1e6 if preview else None}


def check(p: Project, key: str = "", repeated: list[str] | None = None) -> dict:
    """The finished video against what the project says. `key`: of its picture, whose frozen parts are
    measured only once. repeated: scenes used twice (anime); they fail unless «repetidos_ok»."""
    q = p.qa
    freeze_min = float(q.get("congelado_min", FREEZE_MIN_S if repeated is None else ANIME_FREEZE_MIN_S))
    zone = q.get("zona") or p.qa_zone
    crop = f"crop={':'.join(str(int(v)) for v in zone)}," if zone else ""
    w, h = zone[:2] if zone else (p.width, p.height)
    freeze = f"{crop}scale=270:{round(270 * h / w / 2) * 2},freezedetect=n={q.get('congelado_ruido', -60)}dB:d={freeze_min}"
    path = p.preview if os.path.isfile(p.preview) else None
    m = measure(p.out, path, freeze, p.total, os.path.join(p.work, "congelados.json"), key)
    report = evaluate(m, total=p.total, frames=p.total_frames, allowed=p.frozen_ok, freeze_min=freeze_min,
                      rms_min=float(q.get("rms_min", RMS_MIN_DB)), tolerance=float(q.get("tolerancia", DUR_TOLERANCE_S)),
                      margin=float(q.get("margen", MARGIN_S)), preview_mb=float(p.preview_cfg["mb"]))
    if repeated is not None:
        ok = not repeated or bool(q.get("repetidos_ok"))
        report["checks"]["planos_repetidos"] = {"ok": ok, "repetidos": repeated}
        report["ok"] = report["ok"] and ok
    return report
