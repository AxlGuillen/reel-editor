"""Renders an AnimeVideo. Picture: one file per segment (FFmpeg decodes and frames it, numpy
puts the text on with the Difference blend), joined with -c copy. Audio: its own pass."""
from __future__ import annotations

import os
import subprocess
import threading
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import config
from core import ffmpeg_runner, scheduler
from core.montage.anime import timeline as A
from core.montage.render import FFMPEG, ffrun
from modules.formats.render import concat_copy

W, H = 1080, 1920
VOICE_Y, SUB_Y = 960, 1590
WORKERS = 3
BG = "[a]scale=-2:1920,crop=1080:1920,scale=270:480,boxblur=12:2,scale=1080:1920,eq=brightness=-0.08[bg];"


def encoder() -> list[str]:
    if ffmpeg_runner._nvenc_available():
        codec = ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"]
    else:
        codec = ["-c:v", "libx264", "-crf", "18", "-preset", "medium"]
    return [*codec, "-pix_fmt", "yuv420p", "-video_track_timescale", "24000"]


def even(x: float) -> int:
    return int(round(x / 2)) * 2


def video_filter(framing: str, focus: float, size: tuple[int, int], crop: list | None, base_ratio: float) -> str:
    """size: (w, h) of the source. crop [w,h,x,y] takes burnt-in subtitles out first."""
    pre = f"fps={A.FPS_TEXT}"
    w, h = size
    if crop:
        w, h = int(crop[0]), int(crop[1])
        pre += f",crop={':'.join(str(int(v)) for v in crop)}"

    def x(cw):
        return int(min(max(focus * w - cw / 2, 0), w - cw)) // 2 * 2

    if framing == "A":
        cw = min(w, even(h * 9 / 16))
        return f"{pre},crop={cw}:{h}:{x(cw)}:0,scale={W}:{H}:flags=lanczos"
    if framing == "C":
        return f"{pre},split[a][b];{BG}[b]scale={W}:-2:flags=lanczos[fg];[bg][fg]overlay=0:(H-h)/2"
    cw = min(w, even(h * base_ratio))
    out_h = even(W * h / cw)
    y = 420 if out_h == W else max(0, (H - out_h) // 2)
    return (f"{pre},split[a][b];{BG}[b]crop={cw}:{h}:{x(cw)}:0,scale={W}:{out_h}:flags=lanczos[fg];"
            f"[bg][fg]overlay=0:{y}")


# -- text ---------------------------------------------------------------------
def _font(name: str, size: int):
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)


def wrap(text: str, font, width: int = 940) -> str:
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    if d.textbbox((0, 0), text, font=font)[2] <= width or " " not in text:
        return text
    words = text.split()
    best = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
    return " ".join(words[:best]) + "\n" + " ".join(words[best:])


def layer(text: str, font, center_y: int) -> np.ndarray:
    im = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(im)
    rows = text.split("\n")
    boxes = [d.textbbox((0, 0), r, font=font) for r in rows]
    y = center_y - (sum(b[3] - b[1] for b in boxes) + 14 * (len(rows) - 1)) / 2
    for r, b in zip(rows, boxes):
        d.text(((W - (b[2] - b[0])) / 2 - b[0], y - b[1]), r, font=font, fill=255)
        y += (b[3] - b[1]) + 14
    return np.asarray(im, dtype=np.float32) / 255.0


class Text:
    """The mask (and its soft shadow) of whatever is on screen at a second."""

    def __init__(self, voice_events, orig_events):
        self.voice, self.orig = voice_events, orig_events
        self.layers: dict = {}
        self.done: dict = {}
        self.lock = threading.Lock()

    def _layer(self, key):
        kind, text = key
        if key not in self.layers:
            if kind == "orig":
                f = _font("segoeuib.ttf", 54)
                self.layers[key] = layer("\n".join(wrap(t, f, 980) for t in text.split("\n")), f, SUB_Y)
            else:
                f = _font("seguibl.ttf", 70)
                self.layers[key] = layer(wrap(text, f), f, VOICE_Y)
        return self.layers[key]

    def at(self, second: float):
        """(rows, mask, shadow) cut to the rows that change, or None."""
        keys = tuple([("orig", t) for a, z, t in self.orig if a <= second < z]
                     + [("voice", t) for a, z, t in self.voice if a <= second < z])
        if not keys:
            return None
        with self.lock:
            if keys not in self.done:
                mask = self._layer(keys[0])
                for k in keys[1:]:
                    mask = np.maximum(mask, self._layer(k))
                soft = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(9))
                shadow = np.asarray(soft.filter(ImageFilter.GaussianBlur(12)), np.float32) / 255.0
                rows = np.nonzero((shadow > 0).any(axis=1) | (mask > 0).any(axis=1))[0]
                sl = slice(int(rows[0]), int(rows[-1]) + 1) if len(rows) else slice(0, 0)
                self.done[keys] = (sl, mask[sl][..., None], np.clip(shadow[sl][..., None] * 1.6, 0, 1))
            return self.done[keys]


def compose(frame: np.ndarray, text, bw: bool) -> np.ndarray:
    """Black and white, soft shadow and the Difference blend with white."""
    if not bw and text is None:
        return frame
    out = frame.copy()
    if bw:
        gray = out.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
        out = np.repeat(gray[..., None], 3, axis=2).astype(np.uint8)
    if text is not None:
        rows, mask, shadow = text
        img = out[rows].astype(np.float32)
        img *= 1 - 0.6 * shadow
        out[rows] = (img * (1 - mask) + np.abs(255.0 - img) * mask).astype(np.uint8)
    return out


# -- picture ------------------------------------------------------------------
def probe_size(path: str) -> tuple[int, int]:
    out = ffmpeg_runner.capture([config.FFPROBE_PATH, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=width,height", "-of", "csv=p=0", path]).decode().split()[0]
    w, h = out.rstrip(",").split(",")[:2]
    return int(w), int(h)


def render_segment(video, seg: A.Segment, out: str, text: Text, size) -> None:
    src = video.sources[seg.source]
    vf = video_filter(seg.framing, seg.focus, size, src["recorte"], video.base_ratio)
    n, frame_bytes = seg.frames, W * H * 3
    with scheduler.slot("nvenc"):
        dec = subprocess.Popen([*FFMPEG, "-ss", f"{seg.src:.3f}", "-i", src["path"], "-map", "0:v:0", "-vf", vf,
                                "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                               stdout=subprocess.PIPE)
        enc = subprocess.Popen([*FFMPEG, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", A.FPS_TEXT,
                                "-i", "-", "-an", *encoder(), out], stdin=subprocess.PIPE)
        got, last = 0, None
        while got < n:
            buf = dec.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            last = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            enc.stdin.write(compose(last, text.at((seg.f0 + got) / A.FPS), seg.bw).tobytes())
            got += 1
        dec.stdout.close()
        dec.wait()
        while got < n and last is not None:          # the decoder delivered less
            enc.stdin.write(compose(last, text.at((seg.f0 + got) / A.FPS), seg.bw).tobytes())
            got += 1
        enc.stdin.close()
        if enc.wait() != 0 or got < n:
            raise RuntimeError(f"Falló el segmento {seg.source} {A.clock(seg.src)} ({got}/{n} cuadros).")


def render_video(video, log=print) -> str:
    folder = os.path.join(video.work, "piezas")
    os.makedirs(folder, exist_ok=True)
    text = Text(video.voice_events, video.orig_events)
    sizes = {k: probe_size(s["path"]) for k, s in video.sources.items()}
    paths = [os.path.join(folder, f"s{i:03d}.mp4") for i in range(len(video.segments))]
    done = []

    def one(i):
        seg = video.segments[i]
        render_segment(video, seg, paths[i], text, sizes[seg.source])
        done.append(i)
        if len(done) % 20 == 0 or len(done) == len(paths):
            log(f"  segmentos {len(done)}/{len(paths)}")

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(one, range(len(paths))))
    if video.closing:
        path = os.path.join(folder, "cierre.mp4")
        n = video.closing_frames
        ffrun([*FFMPEG, "-i", video.closing["lamina"], "-vf",
               f"fps={A.FPS_TEXT},scale={W}:{H},setsar=1,tpad=stop_mode=clone:stop_duration=1,format=yuv420p",
               "-frames:v", str(n), "-an", *encoder(), path])
        paths.append(path)
    silent = os.path.join(video.work, "video.mp4")
    ffrun(concat_copy(paths, silent, os.path.join(video.work, "video.txt")))
    return silent


# -- audio --------------------------------------------------------------------
def _wav_read(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, 2).astype(np.float32), w.getframerate()


def _wav_write(path: str, data: np.ndarray, rate: int) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.clip(data, -32768, 32767).astype(np.int16).tobytes())


def _concat_wav(parts: list[str], out: str) -> None:
    ffrun(concat_copy(parts, out, os.path.splitext(out)[0] + ".txt"))


def bed(video, folder: str) -> str:
    """The original audio of the shots (silent under the voice)."""
    def one(item):
        i, shot = item
        d = shot.frames / A.FPS
        path = os.path.join(folder, f"a{i:03d}.wav")
        src = video.sources[shot.source]
        vol = 1.0 if shot.role == "orig" else 0.0
        # Seek 1 s early and trim: Opus loses ~80 ms (pre-skip) on every cut with -ss/-t.
        pre = min(1.0, shot.src)
        ffrun([*FFMPEG, "-ss", f"{shot.src - pre:.3f}", "-i", src["path"], "-map", src["pista"], "-af",
               f"atrim=start={pre:.4f}:duration={d:.4f},asetpts=PTS-STARTPTS,aresample=48000,volume={vol},"
               f"afade=t=in:d=0.04,afade=t=out:st={max(0, d - 0.04):.4f}:d=0.04,apad",
               "-t", f"{d:.4f}", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", path])
        return path

    with ThreadPoolExecutor(6) as pool:
        parts = list(pool.map(one, enumerate(video.cut.shots)))
    out = os.path.join(folder, "cama.wav")
    _concat_wav(parts, out)
    return out


def music_track(video, folder: str, log=print) -> str:
    cfg, total = video.music, video.cut.total
    raw_path = os.path.join(folder, "musica_raw.wav")
    ffrun([*FFMPEG, "-i", cfg["archivo"], "-af",
           f"loudnorm=I={cfg['lufs']:g}:TP=-1.5,aresample=48000,aformat=channel_layouts=stereo",
           "-c:a", "pcm_s16le", raw_path])
    raw, rate = _wav_read(raw_path)
    length = len(raw) / rate
    n = int(total * rate)
    track = np.zeros((n, 2), np.float32)
    ramp = cfg["rampa"]
    for h0, h1, pos in A.music_holes(video.cut.origs, total, length, bool(cfg["cubrir"])):
        size = h1 - h0
        i0, i1 = int(h0 * rate), int(h1 * rate)
        m0 = int(pos * rate)
        seg = raw[m0:m0 + (i1 - i0)]
        if cfg["cubrir"] and len(seg) < i1 - i0:          # a stretch longer than the whole piece
            seg = np.resize(raw[m0:], (i1 - i0, 2))
        if len(seg) < i1 - i0 - rate:
            log(f"  ojo: la música no alcanza en {A.clock(h0)}-{A.clock(h1)}")
        t = np.arange(len(seg)) / rate
        env = np.clip(np.minimum(t / ramp if h0 > 0 else 1.0, (size - t) / ramp), 0, 1)
        track[i0:i0 + len(seg)] = seg * env[:, None]
    t = np.arange(n) / rate
    env = cfg["volumen"] * np.clip((total - t) / cfg["fade_out"], 0, 1)
    out = os.path.join(folder, "musica.wav")
    _wav_write(out, track * env[:, None], rate)
    return out


def mix_command(video, bed_path: str, music_path: str | None, out: str) -> list[str]:
    inputs, graph = ["-i", bed_path], []
    labels = ["[0:a]"]
    k = 1
    if music_path:
        inputs += ["-i", music_path]
        labels.append("[1:a]")
        k = 2
    for name, start in video.cut.voices:
        inputs += ["-i", video.voice_files[name]]
        ms = int(round(start * 1000))
        graph.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[v{k}]")
        labels.append(f"[v{k}]")
        k += 1
    graph.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,"
                 f"loudnorm=I={video.lufs:g}:TP=-1.5:LRA=11,aresample=48000,"
                 f"apad=whole_dur={video.cut.total:.4f},atrim=0:{video.cut.total:.4f}[a]")
    return [*FFMPEG, *inputs, "-filter_complex", ";".join(graph), "-map", "[a]", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", out]


def closing_command(video, out: str) -> list[str]:
    """Call-to-action voice over the music, its own loudness pass (the recipe's cierre_tira.sh)."""
    c, length = video.closing, video.closing_frames / A.FPS
    inputs, graph, labels = [], [], []
    if video.music:
        inputs += ["-i", video.music["archivo"]]
        graph.append(f"[0:a]loudnorm=I={video.music['lufs']:g}:TP=-1.5,aresample=48000,"
                     f"aformat=channel_layouts=stereo,volume={c['volumen']},afade=t=in:d=0.5,"
                     f"afade=t=out:st={max(0, length - 1.5):.4f}:d=1.5[m]")
        labels.append("[m]")
    if c.get("voz"):
        k = len(labels)
        inputs += ["-i", c["voz"]]
        ms = int(round(c["voz_en"] * 1000))
        graph.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[c]")
        labels.append("[c]")
    if not labels:
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        labels.append("[0:a]")
    graph.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=longest,atrim=0:{length:.4f},"
                 f"loudnorm=I={video.lufs:g}:TP=-1.5,aresample=48000,apad=whole_dur={length:.4f},"
                 f"atrim=0:{length:.4f}[a]")
    return [*FFMPEG, *inputs, "-filter_complex", ";".join(graph), "-map", "[a]", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", out]


def render_audio(video, log=print) -> str:
    folder = os.path.join(video.work, "audio")
    os.makedirs(folder, exist_ok=True)
    cama = bed(video, folder)
    music = music_track(video, folder, log) if video.music else None
    out = os.path.join(video.work, "audio.wav")
    body = os.path.join(folder, "cuerpo.wav") if video.closing else out
    ffrun(mix_command(video, cama, music, body))
    if video.closing:
        end = os.path.join(folder, "cierre.wav")
        ffrun(closing_command(video, end))
        _concat_wav([body, end], out)
    return out


def mux(video, picture: str, sound: str) -> None:
    os.makedirs(os.path.dirname(video.out), exist_ok=True)
    ffrun([*FFMPEG, "-i", picture, "-i", sound, "-map", "0:v", "-map", "1:a", "-t", f"{video.total:.4f}",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", video.out])
