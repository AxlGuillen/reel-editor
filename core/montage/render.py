"""Puts a Project together: picture (pieces, cached), sound (its own pass), the mux with
-c:v copy and the preview, whose picture is kept too."""
from __future__ import annotations

import glob
import os

from core.montage import picture, sound
from core.montage.model import Project
from core.montage.picture import FFMPEG, ffrun


def mux(p: Project, video: str, audio: str, out: str, bitrate: str) -> None:
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ffrun([*FFMPEG, "-i", video, "-i", audio, "-map", "0:v", "-map", "1:a", "-t", f"{p.total:.4f}",
           "-c:v", "copy", "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", out])


def preview_picture(p: Project, silent: str, key: str) -> str:
    """Small, with a bitrate cap that keeps it under the limit at any length."""
    c = p.preview_cfg
    out = os.path.join(p.work, f"previa_{picture.digest([key, c])}.mp4")
    if not os.path.isfile(out):
        for old in glob.glob(os.path.join(glob.escape(p.work), "previa_*.mp4")):
            os.remove(old)
        rate = max(150, int((c["mb"] - 3) * 8000 / p.total) - 96)
        ffrun([*FFMPEG, "-i", silent, "-vf", f"scale={c['ancho']}:-2", "-r", str(c["fps"]), "-c:v", "libx264",
               "-crf", str(c["crf"]), "-maxrate", f"{rate}k", "-bufsize", f"{rate * 2}k", "-preset", "veryfast",
               "-an", out[:-4] + ".part.mp4"])
        os.replace(out[:-4] + ".part.mp4", out)
    return out


def render(p: Project, log=print) -> str:
    """The whole video. Returns the key of its picture."""
    os.makedirs(p.work, exist_ok=True)
    silent, key = picture.render_video(p, log)
    log("  audio…")
    audio = sound.render_audio(p)
    mux(p, silent, audio, p.out, p.master["bitrate"])
    mux(p, preview_picture(p, silent, key), audio, p.preview, "96k")
    return key
