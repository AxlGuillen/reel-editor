"""Automatic checks of a finished montage. The judgement is pure (tested without
FFmpeg); `measure` reads the file."""
from __future__ import annotations

import os
import re

import config
from core import ffmpeg_runner
from core.montage import timeline as T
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
             freeze_min: float = FREEZE_MIN_S, rms_min: float = RMS_MIN_DB) -> dict:
    """m: {video_dur, audio_dur, frames, freezes, rms (dB every RMS_STEP_S), preview_mb}."""
    checks = {}
    checks["duracion"] = {
        "ok": abs(m["video_dur"] - total) <= DUR_TOLERANCE_S and abs(m["audio_dur"] - total) <= DUR_TOLERANCE_S
        and abs(m["video_dur"] - m["audio_dur"]) <= DUR_TOLERANCE_S,
        "esperada": round(total, 3), "video": round(m["video_dur"], 3), "audio": round(m["audio_dur"], 3)}
    checks["cuadros"] = {"ok": m["frames"] == frames, "esperados": frames, "medidos": m["frames"]}
    bad = unexpected(m["freezes"], allowed, freeze_min)
    checks["congelados"] = {"ok": not bad, "inesperados": bad,
                            "detectados": [(round(a, 2), round(b, 2)) for a, b in m["freezes"]]}
    rms = [float(v) for v in m["rms"]]
    low = [{"s": round(i * RMS_STEP_S, 1), "db": round(v, 1)} for i, v in enumerate(rms) if v < rms_min]
    checks["rms"] = {"ok": bool(rms) and not low, "bajo_umbral": low, "umbral_db": rms_min,
                     "minimo_db": round(min(rms), 1) if rms else None}
    if m.get("preview_mb") is not None:
        checks["preview"] = {"ok": m["preview_mb"] < 30, "mb": round(m["preview_mb"], 1)}
    return {"ok": all(c["ok"] for c in checks.values()), "checks": checks}


def _probe(path: str, stream: str, entry: str, extra: tuple[str, ...] = ()) -> str:
    out = ffmpeg_runner.capture([config.FFPROBE_PATH, "-v", "error", "-select_streams", stream, *extra,
                                 "-show_entries", f"stream={entry}", "-of", "default=nw=1:nk=1", path],
                                timeout=1800)
    return out.decode("utf-8", "replace").split()[0]


BOTTOM_ZONE = f"crop={T.WIDTH}:{T.BOTTOM}:0:{T.BAND},scale=270:310"


def measure(path: str, preview: str | None, freeze_min: float, total: float,
            zone: str = BOTTOM_ZONE) -> dict:
    # By default only the bottom area: a moving band must not hide a frozen gameplay.
    log = ffmpeg_runner.capture(
        [config.FFMPEG_PATH, "-nostats", "-hide_banner", "-i", path, "-an", "-vf",
         f"{zone},freezedetect=n=-60dB:d={freeze_min}",
         "-f", "null", "-"], timeout=3600, stderr=True).decode("utf-8", "replace")
    return {"video_dur": float(_probe(path, "v:0", "duration")),
            "audio_dur": float(_probe(path, "a:0", "duration")),
            "frames": int(_probe(path, "v:0", "nb_read_packets", ("-count_packets",))),
            "freezes": parse_freezes(log, total), "rms": audio.envelope(path, step=RMS_STEP_S),
            "preview_mb": os.path.getsize(preview) / 1e6 if preview else None}


def check(video) -> dict:
    tl = video.timeline
    freeze_min = float(video.qa.get("congelado_min", FREEZE_MIN_S))
    allowed = tl.full_ranges() + [tuple(r) for r in video.qa.get("congelados_ok", [])]
    m = measure(video.out, video.preview if os.path.isfile(video.preview) else None, freeze_min, tl.total)
    return evaluate(m, total=tl.total, frames=tl.total_frames, allowed=allowed, freeze_min=freeze_min,
                    rms_min=float(video.qa.get("rms_min", RMS_MIN_DB)))


def check_anime(video) -> dict:
    """Whole canvas; the closing slide may hold still. Repeated scenes fail unless «repetidos_ok»."""
    total = video.total
    freeze_min = float(video.qa.get("congelado_min", ANIME_FREEZE_MIN_S))
    allowed = [tuple(r) for r in video.qa.get("congelados_ok", [])]
    if video.closing:
        allowed.append((video.cut.total, total))
    m = measure(video.out, video.preview if os.path.isfile(video.preview) else None, freeze_min, total,
                zone="scale=270:480")
    report = evaluate(m, total=total, frames=video.total_frames, allowed=allowed, freeze_min=freeze_min,
                      rms_min=float(video.qa.get("rms_min", RMS_MIN_DB)))
    ok = not video.repeated or bool(video.qa.get("repetidos_ok"))
    report["checks"]["planos_repetidos"] = {"ok": ok, "repetidos": video.repeated}
    report["ok"] = report["ok"] and ok
    return report
