"""Shared render pieces of the fixed formats: encoder flags, the step runner (progress
into the job), concat lists, tempo chains and the background music chain.
Every FFmpeg goes through core/ffmpeg_runner."""
from __future__ import annotations

import os

import config
from core import ffmpeg_runner, job_manager
from modules.formats import timeline


def venc(fps: int, crf: int = 17) -> list[str]:
    return [*ffmpeg_runner.video_encode_flags(crf), "-pix_fmt", "yuv420p", "-r", str(fps)]


AAC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


class Steps:
    """Runs FFmpeg steps reporting a stage and the progress of the whole render."""

    def __init__(self, job_id: str, verbose: bool = False):
        self.job_id, self.verbose = job_id, verbose
        self.lo, self.hi = 0, 100

    def stage(self, text: str, lo: int, hi: int) -> None:
        self.lo, self.hi = lo, hi
        job_manager.update_job(self.job_id, status="processing", stage=text, progress=lo)
        if self.verbose:
            print(f"[{lo:3d}%] {text}", flush=True)

    def run(self, cmd: list[str], duration: float | None = None, part: tuple[int, int] | None = None) -> None:
        """One FFmpeg; `part` = (k, n): this is the k-th of n commands of the current stage."""
        lo, hi = self.lo, self.hi
        if part:
            k, n = part
            lo, hi = lo + (hi - lo) * k // n, lo + (hi - lo) * (k + 1) // n
        ffmpeg_runner.run(cmd, self.job_id, total_duration=duration, progress_range=(lo, max(lo, hi)))

    def log(self, text: str) -> None:
        if self.verbose:
            print("       " + text, flush=True)


def concat_list(paths: list[str], path: str) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(f"file '{p.replace(os.sep, '/')}'\n" for p in paths))
    return path


def concat_copy(paths: list[str], out: str, list_path: str) -> list[str]:
    concat_list(paths, list_path)
    return [config.FFMPEG_PATH, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out]


def tempo_chain(speed: float) -> str:
    """atempo for a speed-up, in steps of at most 2× (3× = 2.0 then 1.5, as the scripts did)."""
    if abs(speed - 1.0) < 1e-6:
        return "anull"
    parts, s = [], float(speed)
    while s > 2.0 + 1e-9:
        parts.append(2.0)
        s /= 2.0
    parts.append(s)
    return ",".join(f"atempo={p:g}" for p in parts)


def music_inputs(path: str, start: float) -> list[str]:
    return ["-stream_loop", "-1", "-ss", f"{start:g}", "-i", path]


def music_chain(idx: int, total: float, music: dict, recipe_music: dict, windows: list[tuple[float, float]]) -> str:
    """The background track ready in [mus]: normalized to the recipe's LUFS, at `vol`, off
    (with ramps) inside the windows of clips with audio, faded in and out."""
    vol = float(music.get("vol", recipe_music.get("vol", 0.12)))
    ramp = float(recipe_music.get("rampa", 0.4))
    expr = timeline.duck_expr(vol, windows, ramp)
    fin, fout = recipe_music.get("fade_in", 1.0), recipe_music.get("fade_out", 1.5)
    return (f"[{idx}:a]atrim=0:{total},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
            f"loudnorm=I={recipe_music.get('lufs', -14)}:TP=-1.5:LRA=11,aresample=48000,volume='{expr}':eval=frame,"
            f"afade=t=in:st=0:d={fin},afade=t=out:st={max(0, total - fout):.2f}:d={fout}[mus]")


def music_record(music: dict | None, path: str | None, recipe_music: dict) -> dict | None:
    if not music:
        return None
    return {"pista": os.path.basename(path or music["archivo"]), "archivo": path,
            "vol": music.get("vol", recipe_music.get("vol", 0.12)), "desde": music.get("desde", 0),
            "ducking_en": recipe_music.get("ducking_en", [])}


def hex_ffmpeg(color: str) -> str:
    return "0x" + color.lstrip("#").upper()
