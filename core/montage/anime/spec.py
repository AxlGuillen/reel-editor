"""Loads the JSON of an anime edit: paths (relative to the JSON's folder), sources, scenes,
subtitles and voice lengths."""
from __future__ import annotations

import json
import os
import re

import config
from core import ffmpeg_runner
from core.montage import spec as base
from core.montage.anime import timeline as A
from core.montage.timeline import SpecError
from modules.formats.timeline import slug

KEYS = {"tipo", "nombre", "salida", "preview", "trabajo", "qa", "lufs", "fuentes", "voz", "bloques",
        "encuadres", "base", "partir", "texto", "musica", "cierre", "portada"}
SOURCE_KEYS = {"archivo", "recorte", "planos", "ass", "subtitulos", "pista"}
MUSIC = {"volumen": 0.05, "lufs": -14.0, "rampa": 0.4, "fade_out": 2.0, "cubrir": True}
CLOSING = {"voz_en": 0.35, "volumen": 0.05}


def ass_events(path: str) -> list[tuple[float, float, str]]:
    """Dialogue lines of an .ass translation, in source time."""
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        lines = fh.read().splitlines()
    out = []
    for line in lines:
        if not line.startswith("Dialogue:"):
            continue
        parts = line[len("Dialogue:"):].strip().split(",", 9)
        if len(parts) < 10:
            continue
        text = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", "\n").replace("\\n", "\n").strip()
        if text:
            out.append((A.seconds(parts[1]), A.seconds(parts[2]), text))
    return sorted(out)


def load_scenes(cfg, path: str) -> list[dict]:
    """A scene list [{id,start,end}]; with {"archivo", "base"} the file mixes several sources
    and this one is the window [base, base+10000) (times come back relative to it)."""
    data = base._read(path, "la lista de planos")
    offset = float(cfg.get("base", 0)) if isinstance(cfg, dict) else 0.0
    if isinstance(cfg, dict) and "base" in cfg:
        data = [p for p in data if offset <= p["start"] < offset + 10000]
    return [{"id": p["id"], "start": p["start"] - offset, "end": p["end"] - offset} for p in data]


class AnimeVideo:
    """Everything resolved; `cut` + `segments` are the timeline."""
    kind = "anime"
    fps = A.FPS
    preview_fps = A.FPS_TEXT

    def __init__(self, path: str, data: dict | None = None):
        self.json_path = os.path.abspath(path)
        self.base = os.path.dirname(self.json_path)
        d = data if data is not None else base._read(self.json_path, "el JSON del video")
        unknown = set(d) - KEYS
        if unknown:
            raise SpecError(f"Claves desconocidas: {', '.join(sorted(unknown))}.")
        self.data = d
        self.name = d.get("nombre") or os.path.splitext(os.path.basename(path))[0]
        self.lufs = float(d.get("lufs", -16))
        self.out = self.path(base._need(d, "salida", "el JSON"))
        self.work = self.path(d["trabajo"]) if d.get("trabajo") else os.path.join(
            config.BASE_DIR, "cache", "montage", slug(self.name))
        self.preview = self.path(d["preview"]) if d.get("preview") else os.path.join(self.work, "vista-previa.mp4")
        self.qa = d.get("qa") or {}

        missing: list[str] = []

        def file(p, what):
            full = self.path(p)
            if not os.path.isfile(full):
                missing.append(f"Falta {what}: {full}")
            return full

        self.sources: dict[str, dict] = {}
        for key, s in base._need(d, "fuentes", "el JSON").items():
            if set(s) - SOURCE_KEYS:
                raise SpecError(f"fuentes.{key}: claves desconocidas {', '.join(set(s) - SOURCE_KEYS)}.")
            src = {"path": file(base._need(s, "archivo", f"fuentes.{key}"), f"la fuente '{key}'"),
                   "recorte": s.get("recorte"), "pista": s.get("pista", "0:a:0"), "planos_cfg": s.get("planos"),
                   "planos_path": None, "ass": None, "subtitulos": s.get("subtitulos") or []}
            if s.get("planos"):
                p = s["planos"]
                src["planos_path"] = file(p["archivo"] if isinstance(p, dict) else p, f"los planos de '{key}'")
            if s.get("ass"):
                src["ass"] = file(s["ass"], f"la traducción .ass de '{key}'")
            self.sources[key] = src
        self.blocks = base._need(d, "bloques", "el JSON")

        voice = base._need(d, "voz", "el JSON")
        folder = self.path(base._need(voice, "carpeta", "voz"))
        self.voice_lead = float(voice.get("lead", 0.15))
        self.voice_pad = float(voice.get("colchon", 0.30))
        self.voice_files = {}
        for b in self.blocks:
            if "voz" in b:
                self.voice_files[b["voz"]] = file(os.path.join(folder, b["voz"] + ".mp3"), f"la voz {b['voz']}")
        words = file(voice.get("palabras") or os.path.join(folder, "palabras.json"),
                     "palabras.json (python -m core.montage palabras)")

        m = d.get("musica")
        self.music = None
        if m:
            self.music = {**MUSIC, **m}
            self.music["archivo"] = file(base._need(m, "archivo", "musica"), "la música")
        c = d.get("cierre")
        self.closing = None
        if c:
            self.closing = {**CLOSING, **c}
            self.closing["lamina"] = file(base._need(c, "lamina", "cierre"), "la lámina del cierre")
            if c.get("voz"):
                self.closing["voz"] = file(c["voz"], "la voz del cierre")
        if missing:
            raise SpecError("\n  ".join(missing))

        self.words = base._read(words, "palabras.json")
        lost = sorted(set(self.voice_files) - set(self.words))
        if lost:
            raise SpecError(f"palabras.json no tiene: {', '.join(lost)}.")
        dur = {k: self.duration(p) for k, p in self.voice_files.items()}
        keys = list(self.sources)
        self.cut = A.build(self.blocks, keys, dur, self.voice_lead, self.voice_pad)
        self.scenes = {k: load_scenes(s["planos_cfg"], s["planos_path"]) if s["planos_path"] else []
                       for k, s in self.sources.items()}
        framings = []
        for f in d.get("encuadres") or []:
            key, a = A.ref(f["desde"], keys, f.get("fuente"))
            framings.append({**f, "fuente": key, "desde": a, "hasta": A.ref(f["hasta"], keys, key)[1]})
        self.base_ratio = float(d.get("base", 1.0))
        self.segments = A.segments(self.cut, self.scenes, framings, float(d.get("partir", A.SPLIT_S)))
        for key, s in self.sources.items():
            length = self.duration(s["path"])
            for shot in self.cut.shots:
                for src, at in ((shot.source, shot.src), (shot.vsource, shot.vsrc)):
                    if src == key and at + shot.frames / A.FPS > length + 0.05:
                        raise SpecError(f"La toma {key} {A.clock(at)} se pasa del final ({A.clock(length)}).")

        text = d.get("texto") or {}
        subs = {}
        for key, s in self.sources.items():
            own = [(A.ref(a, keys, key)[1], A.ref(z, keys, key)[1], t) for a, z, t in s["subtitulos"]]
            subs[key] = own or (ass_events(s["ass"]) if s["ass"] else [])
        self.orig_events = A.orig_events(self.cut, subs)
        self.voice_events = A.voice_events(self.cut.voices, self.words, text.get("arreglos"),
                                           text.get("frases_arreglo"))

        warnings, repeated = A.scene_report(self.cut, self.scenes)
        self.repeated = repeated
        self.warnings = A.rule_warnings(self.blocks, self.cut) + warnings
        silent = [A.clock(a) for a, z in self.cut.origs
                  if not any(x < z and y > a for x, y, _ in self.orig_events)]
        if silent:
            self.warnings.append(f"audios originales sin subtítulo en {', '.join(silent)}")

        self.closing_frames = 0
        if self.closing:
            self.closing_frames = round(self.duration(self.closing["lamina"]) * A.FPS)

    def path(self, p: str) -> str:
        p = os.path.expanduser(os.path.expandvars(p))
        return os.path.normpath(p if os.path.isabs(p) else os.path.join(self.base, p))

    def duration(self, path: str) -> float:
        d = ffmpeg_runner.probe_duration(path)
        if d is None:
            raise SpecError(f"No pude leer la duración de {path}.")
        return d

    @property
    def total_frames(self) -> int:
        return self.cut.total_frames + self.closing_frames

    @property
    def total(self) -> float:
        return self.total_frames / A.FPS

    def describe(self) -> str:
        out = [A.describe(self.cut, self.segments)]
        if self.closing:
            out.append(f"  + cierre {self.closing_frames / A.FPS:.2f} s → total {A.clock(self.total)}")
        out += [f"ojo: {w}" for w in self.warnings]
        out.append("planos repetidos: " + ("; ".join(self.repeated) or "ninguno"))
        return "\n".join(out)
