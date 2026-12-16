"""Helpers around the edit: scene lists, contact sheets to choose shots, the cover and the
word times of the voice. The choice stays with the person; this only shows and measures."""
from __future__ import annotations

import glob
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import config
from core import ffmpeg_runner
from core.montage.anime import timeline as A
from core.montage.picture import FFMPEG, ffrun
from core.montage.timeline import SpecError

W, H = 1080, 1920


def _font(name, size):
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)


def frame(path: str, second: float, out: str, crop: list | None = None, width: int | None = None) -> str:
    vf = [f"crop={':'.join(str(int(v)) for v in crop)}"] if crop else []
    if width:
        vf.append(f"scale={width}:-2")
    ffrun([*FFMPEG, "-ss", f"{second:.3f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
           *(["-vf", ",".join(vf)] if vf else []), out])
    return out


def scenes(video: str, out: str, threshold: float = 0.3) -> int:
    """Scene changes of a file → [{id,start,end}]."""
    log = ffmpeg_runner.capture(
        [config.FFMPEG_PATH, "-nostats", "-hide_banner", "-i", video, "-map", "0:v:0", "-vf",
         f"scale=480:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
        timeout=7200, stderr=True).decode("utf-8", "replace")
    cuts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", log)]
    end = ffmpeg_runner.probe_duration(video)
    marks = [0.0, *cuts, end]
    spans = [(a, b) for a, b in zip(marks, marks[1:]) if b - a > 0.15]
    data = [{"id": i + 1, "start": round(a, 3), "end": round(b, 3)} for i, (a, b) in enumerate(spans)]
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=0)
    return len(data)


def sheets(video, out: str, source: str | None = None, start: float = 0.0, end: float | None = None,
           step: float = 3.0, cols: int = 6, rows: int = 5) -> list[str]:
    """Contact sheets: one thumbnail per scene (or every `step` s without a scene list),
    labelled with the text to paste in «toma»."""
    if source and source not in video.sources:
        raise SpecError(f"No existe la fuente '{source}'.")
    os.makedirs(os.path.join(out, "th"), exist_ok=True)
    made = []
    for key in [source] if source else list(video.sources):
        src = video.sources[key]
        stop = end if end is not None else video.duration(src["path"])
        found = [p for p in video.scenes[key] if p["end"] > start and p["start"] < stop]
        if not found:
            found = [{"start": float(t), "end": min(stop, float(t) + step)} for t in np.arange(start, stop, step)]

        def thumb(p):
            path = os.path.join(out, "th", f"{key}_{int(p['start'] * 1000):09d}.jpg")
            if not os.path.isfile(path):
                frame(src["path"], (p["start"] + p["end"]) / 2, path, src["recorte"], 320)
            return path

        with ThreadPoolExecutor(6) as pool:
            thumbs = list(pool.map(thumb, found))
        per = cols * rows
        for k in range(0, len(found), per):
            cell = Image.open(thumbs[k]).height + 30
            sheet = Image.new("RGB", (cols * 320, -(-len(found[k:k + per]) // cols) * cell), "black")
            d = ImageDraw.Draw(sheet)
            for j, p in enumerate(found[k:k + per]):
                x, y = j % cols * 320, j // cols * cell
                sheet.paste(Image.open(thumbs[k + j]), (x, y))
                d.text((x + 4, y + cell - 30), f"{key} {A.clock(p['start'])} ({p['end'] - p['start']:.1f}s)",
                       font=_font("segoeuib.ttf", 22), fill="yellow")
            path = os.path.join(out, f"{key}_{k // per + 1:02d}.jpg")
            sheet.save(path, quality=80)
            made.append(path)
    return made


# -- cover -------------------------------------------------------------------
def cover_image(im: Image.Image, v: dict, day: str, name: str, rng) -> Image.Image:
    """The strongest scene darkened, «DÍA N» huge and the name under it."""
    iw, ih = im.size
    fx, ratio = float(v.get("foco", 0.5)), v.get("ratio", 0.75)
    if v.get("ancho", True):
        cw = int(ih * ratio)
        x = max(0, min(iw - cw, int(fx * iw - cw / 2)))
        fh = int(W / ratio)
        fg = im.crop((x, 0, x + cw, ih)).resize((W, fh), Image.LANCZOS)
        bw = int(ih * W / H)
        bx = max(0, min(iw - bw, int(fx * iw - bw / 2)))
        bg = im.crop((bx, 0, bx + bw, ih)).resize((W // 4, H // 4)).filter(ImageFilter.GaussianBlur(6)).resize((W, H))
        bg = Image.fromarray((np.asarray(bg).astype(np.float32) * 0.6).astype(np.uint8))
        bg.paste(fg, (0, max(0, (1500 - fh) // 2)))
        im = bg
    else:
        cw = int(ih * W / H)
        x = max(0, min(iw - cw, int(fx * iw - cw / 2)))
        im = im.crop((x, 0, x + cw, ih)).resize((W, H), Image.LANCZOS)
    a = np.asarray(im).astype(np.float32) * float(v.get("oscuro", 0.8))
    y = np.linspace(0, 1, H)[:, None, None]
    a *= 1 - 0.45 * np.clip((y - 0.6) / 0.1, 0, 1) * np.clip((0.98 - y) / 0.1, 0, 1)   # darker behind the text
    a += rng.normal(0, 14, a.shape[:2])[..., None]
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)

    def center(text, font, top):
        b = d.textbbox((0, 0), text, font=font)
        d.text(((W - (b[2] - b[0])) / 2 - b[0], top - b[1]), text, font=font, fill=(255, 255, 255))
        return top + b[3] - b[1]

    end = center(day, _font("impact.ttf", 330), int(v.get("y", 1290)))
    center(name, _font("impact.ttf", 120), end + 40)
    return im


def cover(video) -> list[str]:
    cfg = video.data.get("portada")
    if not cfg:
        raise SpecError("El JSON no tiene «portada».")
    folder = video.path(cfg.get("carpeta", "portadas"))
    os.makedirs(os.path.join(folder, "fr"), exist_ok=True)
    rng = np.random.default_rng(7)
    keys, made = list(video.sources), []
    for v in cfg["variantes"]:
        key, at = A.ref(v["toma"], keys)
        src = video.sources[key]
        still = frame(src["path"], at, os.path.join(folder, "fr", f"{v['id']}.png"), src["recorte"])
        im = cover_image(Image.open(still).convert("RGB"), v, cfg["dia"], cfg["nombre"], rng)
        path = os.path.join(folder, f"portada_{v['id']}.jpg")
        im.save(path, quality=92)
        made.append(path)
    return made


# -- word times ----------------------------------------------------------------
def words(folder: str, out: str, prompt: str = "", model: str = "small") -> int:
    """Whisper's word times of every voice part (a*.mp3) → palabras.json."""
    from faster_whisper import WhisperModel

    files = sorted(glob.glob(os.path.join(folder, "a*.mp3")))
    if not files:
        raise SpecError(f"No hay a*.mp3 en {folder}.")
    m = WhisperModel(model, device="cpu", compute_type="int8")
    result = {}
    for f in files:
        key = os.path.basename(f)[:-4]
        segs, _ = m.transcribe(f, language="es", word_timestamps=True, initial_prompt=prompt, beam_size=5)
        result[key] = [{"w": w.word, "s": round(w.start, 3), "e": round(w.end, 3)} for s in segs for w in s.words]
        print(f"== {key}: " + "".join(x["w"] for x in result[key]), flush=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=0)
    return len(result)
