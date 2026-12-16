"""What every JSON shares, whatever its template: paths, canvas, volumes, the `pistas` section,
the ducking and the warnings."""
from __future__ import annotations

import json
import os

import config
from core import ffmpeg_runner
from core.montage import model, tracks, values
from core.montage.model import Project
from core.montage.timeline import SpecError
from modules.formats.timeline import slug

CANVAS = {"ancho": 1080, "alto": 1920, "fondo": "black"}
KEYS = {"tipo", "nombre", "fps", "lufs", "salida", "preview", "trabajo", "musica", "ducking", "qa", "pistas",
        "lienzo", "master", "video", "vista_previa", "transiciones", "credito", "subtitulos"}


def read(path: str, what: str):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError:
        raise SpecError(f"Falta {what}: {path}")
    except json.JSONDecodeError as exc:
        raise SpecError(f"{what} no es JSON válido ({path}): {exc}")


def need(d: dict, key: str, where: str):
    if key not in d:
        raise SpecError(f"Falta '{key}' en {where}.")
    return d[key]


class Base:
    def __init__(self, path: str, data: dict | None, keys: set, lufs: float, fps):
        values.take_notes()
        self.json_path = os.path.abspath(path)
        self.base = os.path.dirname(self.json_path)
        d = self.data = data if data is not None else read(self.json_path, "el JSON del video")
        self.warnings: list[str] = []
        unknown = set(d) - keys - KEYS
        if unknown:
            self.warnings.append(f"claves que el motor no conoce: {', '.join(sorted(unknown))}")
        self.name = d.get("nombre") or os.path.splitext(os.path.basename(path))[0]
        self.fps = str(d.get("fps", fps))
        self.rate = model.rate(self.fps)
        if self.rate <= 0:
            raise SpecError("fps tiene que ser mayor que 0.")
        self.master = {**model.MASTER, "lufs": d.get("lufs", lufs), **(d.get("master") or {})}
        # What «nivelar»: true aims at; with the final pass off there is still a target.
        self.lufs = float(lufs if self.master["lufs"] is None else self.master["lufs"])
        self.out = self.path(need(d, "salida", "el JSON"))
        self.work = self.path(d["trabajo"]) if d.get("trabajo") else os.path.join(
            config.BASE_DIR, "cache", "montage", slug(self.name))
        self.preview = self.path(d["preview"]) if d.get("preview") else os.path.join(self.work, "vista-previa.mp4")
        self.qa = d.get("qa") or {}
        canvas = {**CANVAS, **(d.get("lienzo") or {})}
        self.canvas = (int(canvas["ancho"]) // 2 * 2, int(canvas["alto"]) // 2 * 2)
        self.background = canvas["fondo"]
        self.marks: dict[str, tuple[float, float]] = {}      # id → final seconds, for the anchors of `pistas`
        self.heard: list[tuple[str, list]] = []              # (clip, its automatic subtitles)

    # -- paths ---------------------------------------------------------------
    def path(self, p: str) -> str:
        p = os.path.expanduser(os.path.expandvars(p))
        return os.path.normpath(p if os.path.isabs(p) else os.path.join(self.base, p))

    def file(self, p: str, what: str) -> str:
        full = self.path(p)
        if not os.path.isfile(full):
            raise SpecError(f"Falta {what}: {full}")
        return full

    def duration(self, path: str) -> float:
        d = ffmpeg_runner.probe_duration(path)
        if d is None:
            raise SpecError(f"No pude leer la duración de {path}.")
        return d

    # -- shared sections --------------------------------------------------------
    def anchor(self, where) -> float:
        """Final second of a number (voice seconds) or of a known id."""
        if isinstance(where, (int, float)):
            return float(where)
        if where in self.marks:
            return self.marks[where][0]
        raise SpecError(f"Ancla '{where}': no hay lámina, momento, voz ni clip con ese id.")

    def new_project(self, total_frames: int, encode: dict | None = None, preview: dict | None = None) -> Project:
        d = self.data
        return Project(self.name, self.work, self.out, self.preview, self.fps, total_frames, *self.canvas,
                       background=self.background, master=self.master, qa=self.qa,
                       encode={**model.ENCODE, **(encode or {}), **(d.get("video") or {})},
                       preview_cfg={**model.PREVIEW, **(preview or {}), **(d.get("vista_previa") or {})})

    def finish(self, p: Project, extra: tracks.Tracks | None, duck_default: list[str]) -> Project:
        """Adds `pistas`, the canvas transitions and the top-level ducking of the music, and closes the project."""
        if extra:
            clips, sounds = extra.build(p.total)
            p.clips += clips
            p.sounds += sounds
            self.warnings += extra.warnings
            self.marks.update(extra.named(p.total))
        for t in self.data.get("transiciones") or []:
            at = float(t["final"]) if "final" in t else self.anchor(need(t, "en", "transiciones"))
            p.changes[round((at + float(t.get("offset", 0))) * p.rate)] = tracks.change(t, p.rate)
        rules = self.data.get("ducking")
        rules = [{}] if rules is None else [rules] if isinstance(rules, dict) else rules
        rules = tracks.ducking([{"con": duck_default, **r, "rangos": [
            tuple(self.anchor(x) for x in w) for w in r.get("rangos", [])]} for r in rules])
        names = {s.track for s in p.sounds}
        for s in p.sounds:
            if s.track == "musica" and not s.duck:
                s.duck = rules
            lost = {n for r in s.duck for n in r["con"]} - names - set(duck_default)
            if lost:
                self.warnings.append(f"ducking: no hay ninguna pista de audio '{', '.join(sorted(lost))}'")
        p.frozen_ok += [(c.f0 / p.rate + c.freeze, c.f1 / p.rate) for c in p.clips if c.freeze is not None]
        p.frozen_ok += [tuple(r) for r in self.qa.get("congelados_ok", [])]
        p.warnings = self.warnings = list(dict.fromkeys(self.warnings + values.take_notes()))
        return p


def describe_tracks(p: Project) -> list[str]:
    """The clips of `pistas` (the template describes its own) and every sound."""
    t = lambda s: f"{int(s // 60)}:{s % 60:05.2f}"
    out = [f"  capa {c.layer:<4g} {t(c.f0 / p.rate)}-{t(c.f1 / p.rate)}  {c.name} {c.w}x{c.h}"
           for c in sorted(p.clips, key=lambda c: (c.layer, c.f0)) if c.layer >= 10]
    return out + [f"  audio {s.track:<10} {t(s.start)}-{t(s.end)}  {os.path.basename(s.path)} @{s.src:.2f}"
                  for s in p.sounds] + [f"ojo: {w}" for w in p.warnings]
