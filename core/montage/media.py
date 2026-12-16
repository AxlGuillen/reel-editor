"""What the engine needs to know of an input file (ffprobe, remembered while the process lives)."""
from __future__ import annotations

import functools
import json
import os
from dataclasses import dataclass

import config
from core import ffmpeg_runner
from core.montage.timeline import SpecError

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
AUDIOS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}


@dataclass(frozen=True)
class Media:
    w: int
    h: int
    fps: float
    dur: float              # of the picture if there is one
    audio: bool
    full_range: bool = False


def kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return "imagen" if ext in IMAGES else "audio" if ext in AUDIOS else "video"


@functools.lru_cache(maxsize=None)
def probe(path: str) -> Media:
    try:
        raw = ffmpeg_runner.capture([config.FFPROBE_PATH, "-v", "error", "-print_format", "json", "-show_entries",
                                     "stream=codec_type,width,height,r_frame_rate,duration,color_range:format=duration", path])
        data = json.loads(raw)
        streams = data.get("streams", [])
        video = next((s for s in streams if s["codec_type"] == "video"), {})
        num, _, den = video.get("r_frame_rate", "0/1").partition("/")
        dur = float(video.get("duration") or data["format"].get("duration") or 0)
        return Media(int(video.get("width", 0)), int(video.get("height", 0)), float(num) / float(den or 1),
                     dur, any(s["codec_type"] == "audio" for s in streams),
                     video.get("color_range") == "pc")
    except (RuntimeError, ValueError, KeyError, ZeroDivisionError) as exc:
        raise SpecError(f"No pude leer {path}: {exc}")


def stamp(path: str) -> list:
    """Identity of a file for the caches."""
    s = os.stat(path)
    return [os.path.normcase(os.path.abspath(path)), s.st_size, s.st_mtime_ns]
