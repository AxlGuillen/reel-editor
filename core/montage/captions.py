"""What is said in a clip: Whisper's words (kept on disk by file), grouped into subtitle lines, and
the swear words: covered on screen and lowered in the sound. Everything comes back in seconds of
the clip on the timeline."""
from __future__ import annotations

import functools
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field

import config
from core.montage import media, values
from core.montage.timeline import SpecError
from modules.formats.timeline import censor, load_words, swear_pattern

# How it is heard and cut into lines; the look is in tracks.SUBTITLE.
HEAR = {"modelo": "medium", "idioma": "es", "vad": False, "prompt": None, "dispositivo": None}
LINES = {"lineas": None, "palabras": 6, "max_s": 2.4, "cambios": None}
CENSOR = {"palabras": [], "lista": None, "vocales": {"a": "4", "e": "3", "i": "1", "o": "0"},
          "volumen": 0.12, "margen": 0.05}
DIP = {"rangos": [], "volumen": 0.12, "margen": 0.05}
KEEP = os.path.join(config.BASE_DIR, "cache", "montage", "oido")


@dataclass
class Caption:
    lines: list = field(default_factory=list)      # [(from, to, text)], already covered
    dips: list = field(default_factory=list)       # [(from, to, what is left of the volume)]
    heard: list | None = None                      # the automatic lines before covering, to correct them by hand


def hear(path: str, options: dict) -> list[tuple[str, float, float]]:
    """[(word, from, to)] of a whole file, in its own seconds."""
    from core.montage.picture import digest

    o = {**HEAR, **{k: v for k, v in options.items() if k in HEAR}}
    keep = os.path.join(KEEP, f"{digest([media.stamp(path), o])}.json")
    if os.path.isfile(keep):
        with open(keep, encoding="utf-8") as fh:
            return [tuple(w) for w in json.load(fh)]
    from modules.subtitles import processor
    from modules.subtitles.schema import SubtitlesParams

    print(f"  oyendo {os.path.basename(path)}…", flush=True)
    segments = processor.transcribe(path, SubtitlesParams(language=o["idioma"], model=o["modelo"]),
                                    initial_prompt=o["prompt"], vad=bool(o["vad"]), allow_empty=True,
                                    device=o["dispositivo"])
    words = [(w["word"], w["start"], w["end"]) for s in segments for w in s["words"]]
    os.makedirs(KEEP, exist_ok=True)
    with open(keep + ".part", "w", encoding="utf-8") as fh:
        json.dump(words, fh, ensure_ascii=False)
    os.replace(keep + ".part", keep)
    return words


def group(words: list[tuple], most: int, longest: float) -> list[tuple[float, float, str]]:
    """Words → lines: a line ends with `most` words, at the end of a sentence or after `longest` s."""
    out, line, start = [], [], 0.0
    for k, (word, a, b) in enumerate(words):
        start = start if line else a
        line.append(word)
        if len(line) >= most or word.endswith((".", "?", "!")) or b - start > longest or k == len(words) - 1:
            out.append((round(start, 2), round(b, 2), " ".join(line)))
            line = []
    return out


def plain(word: str) -> str:
    """Lowercase, without accents (ñ stays) or punctuation."""
    flat = "".join(c for c in unicodedata.normalize("NFD", word.lower()) if c == "̃" or not unicodedata.combining(c))
    return re.sub(r"[^\wñ]", "", unicodedata.normalize("NFC", flat))


@functools.lru_cache(maxsize=None)
def _words(path: str) -> tuple:
    return tuple(load_words(path))


class Censor:
    """The words of the list (and of the JSON) with numbers for vowels: «puta» → «put4»."""

    def __init__(self, options: dict, resolve=lambda p: p):
        o = {**CENSOR, **options}
        path = resolve(o["lista"]) if o["lista"] else os.path.join(config.BASE_DIR, "assets", "formats", "groserias_es.txt")
        if not os.path.isfile(path):
            raise SpecError(f"censura: falta la lista de palabras: {path}")
        words = [*_words(path), *(str(w).lower() for w in o["palabras"])]
        self.words = sorted({*words, *map(plain, words)})           # «cabrones» loses its accent
        self.pattern = swear_pattern(self.words)
        self.vowels = {str(k).lower(): str(v) for k, v in o["vocales"].items()}
        self.volume, self.margin = values.factor(o["volumen"]), float(o["margen"])

    def mask(self, word: str) -> str:
        return "".join(self.vowels.get(plain(c) or c, c) for c in word)

    def cover(self, text: str) -> str:
        return censor(text, self.words, self.mask)

    def hit(self, word: str) -> bool:
        return bool(self.words) and bool(self.pattern.search(word))


def subtitle_options(value) -> dict | None:
    """«subtitulos» of a clip: true, the lines by hand [[from, to, text]], or {"lineas", "modelo", …, style}."""
    if value is None or value is False:
        return None
    if value is True:
        return {}
    return {"lineas": value} if isinstance(value, list) else dict(value)


def of(path: str, src: float, dur: float, speed: float, subtitles: dict | None, censorship, resolve=lambda p: p) -> Caption:
    """Captions of the part of `path` that a clip shows."""
    out = Caption()
    cover = Censor(censorship if isinstance(censorship, dict) else {}, resolve) if censorship else None
    o = {**LINES, **(subtitles or {})}
    lines = o["lineas"]
    words = []
    if (cover or (subtitles is not None and lines is None)) and media.probe(path).audio:
        changes = {plain(k): v for k, v in (o["cambios"] or {}).items()}
        for word, a, b in hear(path, o):
            a, b = (a - src) / speed, (b - src) / speed
            if (b <= 0 and a < 0) or a >= dur:
                continue
            if cover and cover.hit(word):
                out.dips.append((a - cover.margin, b + cover.margin, cover.volume))
            fixed = changes.get(plain(word))
            if fixed is not None:                          # its punctuation stays; "" takes it out
                word = fixed + re.search(r"[.,;:?!…]*$", word).group() if fixed else ""
            if word:
                words.append((word, max(0.0, a), min(b, dur)))
    if subtitles is None:
        return out
    if lines is None:
        lines = out.heard = group(words, max(1, int(o["palabras"])), float(o["max_s"]))
    out.lines = [(float(a), float(b), cover.cover(str(t)) if cover else str(t)) for a, b, t in lines]
    return out


def dips(value) -> list[tuple[float, float, float]]:
    """«bajar»: [[from, to], …] or {"rangos", "volumen", "margen"}, in seconds of the clip."""
    o = {**DIP, **(value if isinstance(value, dict) else {"rangos": value or []})}
    return [(float(a) - float(o["margen"]), float(b) + float(o["margen"]), values.factor(o["volumen"]))
            for a, b in o["rangos"]]
