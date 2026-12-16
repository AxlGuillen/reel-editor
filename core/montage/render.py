"""Renders a resolved Video: the picture piece by piece, the audio in ONE separate
FFmpeg pass, and the final mux with -c:v copy.

Audio and video never share a filter_complex: on long videos that cut the voice.
"""
from __future__ import annotations

import os
import shutil

import config
from core import ffmpeg_runner
from core.montage import timeline as T
from modules.formats import audio as measure
from modules.formats.render import concat_copy, venc
from modules.formats.timeline import duck_expr

FFMPEG = [config.FFMPEG_PATH, "-nostdin", "-v", "error", "-y"]
TIMEOUT = 3600
AFMT = "aresample=48000,aformat=channel_layouts=stereo"
PREVIEW_MB = 30


def ffrun(cmd: list[str], cwd: str | None = None) -> None:
    ffmpeg_runner.capture(cmd, timeout=TIMEOUT, cwd=cwd)


def _seek(second: float, fps: int) -> str:
    """-ss a quarter of a frame early, so rounding never skips the wanted frame."""
    return f"{max(0.0, second - 0.25 / fps):.5f}"


def source_filter(src: dict, w: int, h: int) -> str:
    """`filtro` (raw FFmpeg chain) wins; else `recorte` [w,h,x,y] and then cover w×h."""
    if src.get("filtro"):
        return src["filtro"]
    crop = f"crop={':'.join(str(int(v)) for v in src['recorte'])}," if src.get("recorte") else ""
    return f"{crop}scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"


def _credit_font(work: str) -> str:
    """Copies the credit font into the work folder: a relative name needs no filter escaping."""
    target = os.path.join(work, "credito.ttf")
    if not os.path.isfile(target):
        font = r"C:\Windows\Fonts\arialbd.ttf"
        shutil.copyfile(font if os.path.isfile(font) else config.resolve_font_path(), target)
    return "credito.ttf"


def credit_filter(text: str, index: int, work: str) -> str:
    name = f"credito{index}.txt"
    with open(os.path.join(work, name), "w", encoding="utf-8") as fh:
        fh.write(text)
    return (f",drawbox=x=24:y={T.BOTTOM - 70}:w={20 + 17 * len(text)}:h=44:color=0x0f1923@0.85:t=fill,"
            f"drawtext=fontfile={_credit_font(work)}:textfile={name}:expansion=none:fontcolor=white:"
            f"fontsize=28:x=36:y={T.BOTTOM - 61}")


def piece_command(video, piece: T.Piece, out: str, still: str | None = None) -> list[str]:
    fps, n = video.fps, piece.frames
    moment_full = piece.full and piece.moment is not None
    slide_h = T.HEIGHT if piece.full else T.BAND
    cmd, graph, k = list(FFMPEG), [], 0

    if not moment_full:
        cmd += ["-i", video.slide_files[piece.slide]]
        a, b = piece.slide_offset, piece.slide_offset + n
        graph.append(f"[0:v]fps={fps},scale={T.WIDTH}:{slide_h},setsar=1,"
                     f"tpad=stop_mode=clone:stop_duration={b / fps + 2:.3f},"
                     f"trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS[top]")
        k = 1
    if piece.source is not None:
        extra = ""
        if piece.moment is not None:
            src = {"path": piece.source}
        else:
            src = video.sources[piece.source]
            if src.get("credito"):
                extra = credit_filter(src["credito"], list(video.sources).index(piece.source), video.work)
        h = T.HEIGHT if moment_full else T.BOTTOM
        cmd += ["-ss", _seek(piece.src, fps), "-i", src["path"]]
        graph.append(f"[{k}:v]fps={fps},{source_filter(src, T.WIDTH, h)},setsar=1,"
                     f"tpad=stop_mode=clone:stop_duration=2,trim=end_frame={n},setpts=PTS-STARTPTS{extra}"
                     f"[{'top' if moment_full else 'bottom'}]")
        k += 1

    if piece.source is not None and not moment_full:
        graph.append("[top][bottom]vstack=inputs=2,format=yuv420p[base]")
    else:
        graph.append("[top]format=yuv420p[base]")

    last = "base"
    if still:
        # The new block comes in over the frozen last frame of the previous one.
        d = min(n, int(round(video.transition["dur"] * fps)))
        cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{d / fps:.4f}", "-i", still]
        graph.append(f"[{k}:v]fps={fps},format=yuv420p,setsar=1,settb=AVTB[still]")
        graph.append(f"[base]settb=AVTB[next];[still][next]xfade=transition={piece.transition}:"
                     f"duration={d / fps:.4f}:offset=0,trim=end_frame={n}[v]")
        last = "v"
    return cmd + ["-filter_complex", ";".join(graph), "-map", f"[{last}]", "-frames:v", str(n), "-an",
                  *venc(fps, 18), out]


def render_video(video, log=print) -> str:
    tl, work = video.timeline, video.work
    pieces_dir = os.path.join(work, "piezas")
    os.makedirs(pieces_dir, exist_ok=True)
    out: list[str] = []
    for i, p in enumerate(tl.pieces):
        path = os.path.join(pieces_dir, f"p{i:03d}.mp4")
        still = None
        if p.transition and out:
            still = os.path.join(pieces_dir, f"quieto{i:03d}.png")
            # -update 1 keeps overwriting the image: what stays is the very last frame.
            ffrun([*FFMPEG, "-sseof", "-0.5", "-i", out[-1], "-update", "1", still])
        ffrun(piece_command(video, p, path, still), cwd=work)
        out.append(path)
        log(f"  pieza {i + 1}/{len(tl.pieces)}  {p.f0 / tl.fps:7.2f}-{p.f1 / tl.fps:7.2f}  {p.slide}")
    silent = os.path.join(work, "video.mp4")
    ffrun(concat_copy(out, silent, os.path.join(work, "video.txt")))
    return silent


def _gain(path: str, target: float, start: float | None = None, length: float | None = None) -> float:
    return measure.gain_to(target, measure.loudness(path, start, length)["lufs"], -30.0, 30.0)


def audio_command(video, out: str, gains: dict) -> list[str]:
    """The whole mix in one pass: voice pieces + moments + music → loudnorm to the target.
    gains: {voice path or ("momento", i): dB}."""
    tl = video.timeline
    total, fps = tl.total, tl.fps
    cmd, graph, labels, k = list(FFMPEG), [], [], 0

    def delay(seconds: float) -> str:
        return f"adelay={int(round(seconds * 1000))}:all=1"

    for i, v in enumerate(tl.voice):
        cmd += ["-i", v["path"]]
        graph.append(f"[{k}:a]{AFMT},atrim={v['src0']:.4f}:{v['src1']:.4f},asetpts=PTS-STARTPTS,"
                     f"volume={gains.get(v['path'], 0.0):.2f}dB,{delay(v['at'])}[v{i}]")
        labels.append(f"[v{i}]")
        k += 1
    for i, m in enumerate(tl.moments):
        cmd += ["-ss", f"{m.src:.4f}", "-t", f"{m.dur:.4f}", "-i", m.path]
        graph.append(f"[{k}:a]{AFMT},apad=whole_dur={m.dur:.4f},atrim=0:{m.dur:.4f},"
                     f"volume={gains.get(('momento', i), 0.0):.2f}dB,afade=t=in:d=0.08,"
                     f"afade=t=out:st={max(0.0, m.dur - 0.12):.3f}:d=0.12,{delay(m.f0 / fps)}[m{i}]")
        labels.append(f"[m{i}]")
        k += 1

    mus = video.music
    if mus:
        prev = None
        plan = T.music_plan([t["dur"] for t in mus["pistas"]], total, mus["cruce"], mus["bucle"])
        for j, idx in enumerate(plan):
            t = mus["pistas"][idx]
            cmd += ["-ss", f"{t['desde']:g}", "-i", t["path"]]
            graph.append(f"[{k}:a]{AFMT},loudnorm=I={mus['lufs']:g}:TP=-1.5:LRA=11,aresample=48000[t{j}]")
            k += 1
            if prev is None:
                prev = f"[t{j}]"
            else:
                graph.append(f"{prev}[t{j}]acrossfade=d={mus['cruce']:g}:c1=tri:c2=tri[x{j}]")
                prev = f"[x{j}]"
        vol = duck_expr(mus["volumen"], tl.duck, video.duck_ramp, factor=video.duck_factor)
        graph.append(f"{prev}atrim=0:{total:.4f},asetpts=PTS-STARTPTS,volume='{vol}':eval=frame,"
                     f"afade=t=in:st=0:d={mus['fade_in']:g},"
                     f"afade=t=out:st={max(0.0, total - mus['fade_out']):.3f}:d={mus['fade_out']:g}[mus]")
        labels.append("[mus]")

    graph.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=longest,"
                 f"apad=whole_dur={total:.4f},atrim=0:{total:.4f},loudnorm=I={video.lufs:g}:TP=-1.5:LRA=11,"
                 f"aresample=48000,atrim=0:{total:.4f}[a]")
    return cmd + ["-filter_complex", ";".join(graph), "-map", "[a]", "-ac", "2", out]


def render_audio(video) -> str:
    gains = {p: _gain(p, video.lufs) for p in {v["path"] for v in video.timeline.voice}}
    for i, m in enumerate(video.timeline.moments):
        gains[("momento", i)] = _gain(m.path, video.lufs, m.src, m.dur)
    out = os.path.join(video.work, "audio.wav")
    ffrun(audio_command(video, out, gains))
    return out


def mux(video, picture: str, sound: str) -> None:
    os.makedirs(os.path.dirname(video.out), exist_ok=True)
    ffrun([*FFMPEG, "-i", picture, "-i", sound, "-map", "0:v", "-map", "1:a", "-t", f"{video.timeline.total:.4f}",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", video.out])


def make_preview(video) -> None:
    """540x960, 30 fps, with a bitrate cap that keeps it under 30 MB at any length."""
    os.makedirs(os.path.dirname(video.preview), exist_ok=True)
    rate = max(150, int((PREVIEW_MB - 3) * 8000 / getattr(video, "timeline", video).total) - 96)
    ffrun([*FFMPEG, "-i", video.out, "-vf", "scale=540:960", "-r", str(getattr(video, "preview_fps", 30)), "-c:v", "libx264", "-crf", "27",
           "-maxrate", f"{rate}k", "-bufsize", f"{rate * 2}k", "-preset", "veryfast", "-c:a", "aac", "-b:a", "96k",
           "-movflags", "+faststart", video.preview])
