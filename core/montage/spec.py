"""Loads the JSON of a video, resolves its paths and measures what the timeline needs.
Every relative path is relative to the JSON's folder."""
from __future__ import annotations

import json
import os

import config
from core import ffmpeg_runner
from core.montage import timeline as T
from modules.formats.timeline import slug

XFADE = {"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}
MUSIC = {"volumen": 0.02, "lufs": -14.0, "cruce": 3.0, "bucle": True, "fade_in": 1.0, "fade_out": 1.5}
KEYS = {"nombre", "fps", "lufs", "cola", "salida", "preview", "trabajo", "laminas", "voz", "abajo",
        "momentos", "musica", "ducking", "transicion", "qa"}


def _read(path: str, what: str):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError:
        raise T.SpecError(f"Falta {what}: {path}")
    except json.JSONDecodeError as exc:
        raise T.SpecError(f"{what} no es JSON válido ({path}): {exc}")


def _need(d: dict, key: str, where: str):
    if key not in d:
        raise T.SpecError(f"Falta '{key}' en {where}.")
    return d[key]


class Video:
    """Everything resolved: `timeline` plus the data the renderer needs."""

    def __init__(self, path: str):
        self.json_path = os.path.abspath(path)
        self.base = os.path.dirname(self.json_path)
        d = _read(self.json_path, "el JSON del video")
        unknown = set(d) - KEYS
        if unknown:
            raise T.SpecError(f"Claves desconocidas: {', '.join(sorted(unknown))}.")
        self.data = d
        self.name = d.get("nombre") or os.path.splitext(os.path.basename(path))[0]
        self.fps = int(d.get("fps", 60))
        self.lufs = float(d.get("lufs", -20))
        if not 1 <= self.fps <= 120:
            raise T.SpecError("fps fuera de rango (1–120).")
        self.out = self.path(_need(d, "salida", "el JSON"))
        self.work = self.path(d["trabajo"]) if d.get("trabajo") else os.path.join(
            config.BASE_DIR, "cache", "montage", slug(self.name))
        self.preview = self.path(d["preview"]) if d.get("preview") else os.path.join(self.work, "vista-previa.mp4")
        self.qa = d.get("qa") or {}
        self.transition = None if d.get("transicion", {}) is None else {**XFADE, **d.get("transicion", {})}
        self.durations: dict[str, float] = {}

        # Collect every missing input at once instead of one per run.
        missing: list[str] = []
        voices, bottom, moments = None, None, []
        for step in ("_slides", "_voices", "_bottom", "_moments", "_music"):
            try:
                result = getattr(self, step)()
            except T.SpecError as exc:
                missing.append(str(exc))
                continue
            voices = result if step == "_voices" else voices
            bottom = result if step == "_bottom" else bottom
            moments = result if step == "_moments" else moments
        if missing:
            raise T.SpecError("\n  ".join(missing))

        duck = d.get("ducking") or {}
        self.duck_factor = float(duck.get("factor", 0.4))
        self.duck_ramp = float(duck.get("rampa", 0.4))
        self.timeline = T.build(
            fps=self.fps, voices=voices, starts=self.starts, full_ids=self.full_ids, moments=moments,
            bottom=bottom, tail=float(d.get("cola", 0.0)), durations=self.durations,
            transition=self.transition, duck=[tuple(r) for r in duck.get("rangos", [])])

    # -- paths ---------------------------------------------------------------
    def path(self, p: str) -> str:
        p = os.path.expanduser(os.path.expandvars(p))
        return os.path.normpath(p if os.path.isabs(p) else os.path.join(self.base, p))

    def file(self, p: str, what: str) -> str:
        full = self.path(p)
        if not os.path.isfile(full):
            raise T.SpecError(f"Falta {what}: {full}")
        return full

    def duration(self, path: str) -> float:
        d = ffmpeg_runner.probe_duration(path)
        if d is None:
            raise T.SpecError(f"No pude leer la duración de {path}.")
        return d

    # -- sections ------------------------------------------------------------
    def _slides(self) -> None:
        cfg = _need(self.data, "laminas", "el JSON")
        folder = self.path(_need(cfg, "carpeta", "laminas"))
        manifest = _read(self.path(cfg["manifest"]) if cfg.get("manifest")
                         else os.path.join(folder, "manifest.json"), "el manifest de las láminas")
        items = {m["id"]: m for m in manifest if not m.get("tipo")}
        self.full_ids = {i for i, m in items.items() if m.get("completa")}
        times = _need(cfg, "tiempos", "laminas")
        if isinstance(times, str):
            data = _read(self.path(times), "voz-tiempos.json")
            times = [(i, v["inicio"]) for i, v in data["laminas"].items()]
        self.starts = T.slide_starts(times, cfg.get("cortes"), cfg.get("reposo"))
        self.slide_files = {}
        for lid, _ in self.starts:
            if lid not in items:
                raise T.SpecError(f"La lámina '{lid}' no está en el manifest ({folder}).")
            self.slide_files[lid] = self.file(os.path.join(folder, items[lid]["archivo"]), f"la lámina {lid}")

    def _voices(self) -> list[T.Voice]:
        v = _need(self.data, "voz", "el JSON")
        v = [v] if isinstance(v, str) else v
        files = []
        for item in v:
            if isinstance(item, str):
                item = {"archivo": item}
            elif isinstance(item, list):
                item = {"archivo": item[0], "inicio": item[1]}
            p = self.file(_need(item, "archivo", "voz"), "la voz")
            files.append({"path": p, "dur": self.duration(p), "start": item.get("inicio")})
        return T.place_voice(files)

    def _source(self, key: str, s: dict) -> str:
        p = self.file(_need(s, "archivo", f"abajo '{key}'"), "el video de abajo")
        self.sources[key] = {"path": p, "recorte": s.get("recorte"), "filtro": s.get("filtro"),
                             "credito": s.get("credito")}
        self.durations[key] = self.duration(p)
        return key

    def _bottom(self) -> dict:
        cfg = _need(self.data, "abajo", "el JSON")
        self.sources: dict[str, dict] = {}
        if "archivo" in cfg:
            key = self._source(os.path.splitext(os.path.basename(cfg["archivo"]))[0], cfg)
            return {"continuo": {"source": key, "desde": cfg.get("desde", 0.0)}}
        for key, s in _need(cfg, "fuentes", "abajo").items():
            self._source(key, s)
        spans = []
        for s in _need(cfg, "tramos", "abajo"):
            key = _need(s, "fuente", "abajo.tramos")
            if key not in self.sources:
                raise T.SpecError(f"abajo.tramos: la fuente '{key}' no existe.")
            spans.append({"source": key, "en": _need(s, "en", "abajo.tramos"),
                          "offset": s.get("offset", 0.0), "desde": s.get("desde", 0.0)})
        return {"tramos": spans}

    def _moments(self) -> list[dict]:
        out = []
        for m in self.data.get("momentos") or []:
            p = self.file(_need(m, "archivo", "momentos"), "el clip del momento")
            video = m.get("video", "abajo")
            if video not in ("abajo", "completa", "ninguno"):
                raise T.SpecError("momentos.video: abajo, completa o ninguno.")
            self.durations[p] = self.duration(p)
            out.append({"path": p, "en": _need(m, "en", "momentos"), "offset": m.get("offset", 0.0),
                        "desde": m.get("desde", 0.0), "dur": _need(m, "dur", "momentos"), "video": video})
        return out

    def _music(self) -> None:
        cfg = self.data.get("musica")
        self.music = None
        if not cfg:
            return
        if isinstance(cfg, list):
            cfg = {"pistas": cfg}
        tracks = []
        for t in _need(cfg, "pistas", "musica"):
            t = {"archivo": t} if isinstance(t, str) else t
            p = self.file(_need(t, "archivo", "musica.pistas"), "la pista de música")
            start = float(t.get("desde", 0.0))
            tracks.append({"path": p, "desde": start, "dur": self.duration(p) - start})
        self.music = {**MUSIC, **cfg, "pistas": tracks}
