"""The band template: loads the JSON, measures what the timeline needs and translates slides,
bottom video, voice, moments and music into clips and sounds. Every section is optional: with
only `pistas` it is a free montage. Every relative path is relative to the JSON's folder."""
from __future__ import annotations

import os

from core.montage import media, tracks, values
from core.montage import timeline as T
from core.montage.base import Base, describe_tracks, need, read
from core.montage.model import Clip, Project, Sound

XFADE = {"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}
MUSIC = {"volumen": 0.02, "lufs": -14.0, "cruce": 3.0, "bucle": True, "fade_in": 1.0, "fade_out": 1.5}
MOMENT = {"nivelar": True, "fade_in": 0.08, "fade_out": 0.12}
BAND = {"alto": 680, "lado": "arriba"}
BLOCKS = {"pausa": 0.3, "voz": {}, "clip": {}}
KEYS = {"cola", "duracion", "laminas", "voz", "abajo", "momentos", "transicion", "banda", "bloques"}
# Order of the layers (what is stuck to a clip goes just over it); `pistas` go from 10 on.
BOTTOM, SLIDES, FULL_MOMENT = 0, 2, 3


class Video(Base):
    """`timeline` is what the template decided; `project`, the clips and sounds."""

    def __init__(self, path: str, data: dict | None = None):
        super().__init__(path, data, KEYS, -20.0, 60)
        d = self.data
        self.timeline = None
        self.transition = None if d.get("transicion", {}) is None else {**XFADE, **d.get("transicion", {})}
        self.durations: dict[str, float] = {}
        self.starts: list[tuple[str, float]] = []
        self.full_ids: set[str] = set()
        self.sources: dict[str, dict] = {}
        self.spans: list[dict] = []
        self.voice_options: dict[str, dict] = {}

        # Collect every missing input at once instead of one per run.
        missing: list[str] = []

        def step(make):
            try:
                return make()
            except T.SpecError as exc:
                missing.append(str(exc))

        # Voice second of each part of the voice (by its file name) and of the end; clips of the blocks.
        self.parts: dict[str, float] = {}
        self.voice_end, self.block_clips = None, []
        voices = step(self._blocks if d.get("bloques") else self._voices)
        if voices is not None:
            step(self._slides)
        bottom = step(self._bottom)
        moments = step(self._moments)
        self.music = step(self._music)
        extra = step(lambda: tracks.Tracks(d.get("pistas") or [], self))
        if missing:
            raise T.SpecError("\n  ".join(missing))

        length = d.get("duracion")
        if length is None and not voices and not self.block_clips:
            if self.starts or bottom:
                raise T.SpecError("Sin voz hace falta «duracion» para saber cuánto dura el video.")
            length = extra.length() + float(d.get("cola", 0))
            if length <= 0:
                raise T.SpecError("No hay nada que montar: ni voz, ni pistas con duración.")
        # Same order as the moments of the timeline.
        self.moments = sorted(moments, key=lambda m: T.anchor(m["en"], self.starts, float(m.get("offset", 0))))
        self.timeline = T.build(
            fps=self.rate, voices=voices, starts=self.starts, full_ids=self.full_ids, moments=self.moments,
            bottom=bottom, tail=float(d.get("cola", 0.0)), durations=self.durations, transition=self.transition,
            length=length, rest=(d.get("laminas") or {}).get("reposo"), voice_end=self.voice_end)
        self.project = self._project(extra)

    # -- sections ------------------------------------------------------------
    def _slides(self) -> None:
        cfg = self.data.get("laminas")
        if not cfg:
            return
        folder = self.path(need(cfg, "carpeta", "laminas"))
        manifest = read(self.path(cfg["manifest"]) if cfg.get("manifest")
                        else os.path.join(folder, "manifest.json"), "el manifest de las láminas")
        items = {m["id"]: m for m in manifest if not m.get("tipo")}
        self.full_ids = {i for i, m in items.items() if m.get("completa")}
        times = need(cfg, "tiempos", "laminas")
        if isinstance(times, str):
            times = read(self.path(times), "los tiempos de las láminas")
        if isinstance(times, dict):
            times = [(i, v["inicio"]) for i, v in times["laminas"].items()] if "laminas" in times \
                else T.part_times(times, self.parts)
        self.starts = T.slide_starts(times, cfg.get("cortes"), cfg.get("reposo"))
        self.slide_files = {}
        for lid in dict.fromkeys([i for i, _ in self.starts] + ([cfg["reposo"]] if cfg.get("reposo") in items else [])):
            if lid not in items:
                raise T.SpecError(f"La lámina '{lid}' no está en el manifest ({folder}).")
            self.slide_files[lid] = self.file(os.path.join(folder, items[lid]["archivo"]), f"la lámina {lid}")

    def _voices(self) -> list[T.Voice]:
        v = self.data.get("voz") or []
        files = []
        for item in [v] if isinstance(v, (str, dict)) else v:
            if isinstance(item, str):
                item = {"archivo": item}
            elif isinstance(item, list):
                item = {"archivo": item[0], "inicio": item[1]}
            p = self.file(need(item, "archivo", "voz"), "la voz")
            files.append({"path": p, "dur": self.duration(p), "start": item.get("inicio"), "part": self._part(item)})
            self.voice_options[p] = {"nivelar": True, **{k: v for k, v in item.items() if k in tracks.SOUND}}
        out = T.place_voice(files)
        for f, v in zip(files, out):
            self.parts.setdefault(f["part"], v.start)
        return out

    @staticmethod
    def _part(item: dict) -> str:
        return str(item.get("parte") or os.path.splitext(os.path.basename(item["archivo"]))[0])

    def _blocks(self) -> list[T.Voice]:
        """«bloques»: voice parts and clips in order. It only says where each thing goes: the voices
        are those of «voz» with their start, and the clips are moments."""
        cfg = self.data["bloques"]
        cfg = {**BLOCKS, **({"orden": cfg} if isinstance(cfg, list) else cfg)}
        if self.data.get("voz"):
            self.warnings.append("con «bloques», la voz es la de los bloques: «voz» se ignora")
        items, missing = [], []
        for b in need(cfg, "orden", "bloques"):
            b = {"archivo": b} if isinstance(b, str) else b
            clip = media.kind(need(b, "archivo", "bloques.orden")) != "audio"
            b = {**tracks.merged(cfg["clip" if clip else "voz"], b), "clip": clip}
            try:
                b["path"] = self.file(b["archivo"], "el clip" if clip else "la voz")
                items.append({**b, "part": self._part(b), "dur": b.get("dur") if clip else self.duration(b["path"])})
            except T.SpecError as exc:
                missing.append(str(exc))
        if missing:
            raise T.SpecError("\n  ".join(dict.fromkeys(missing)))
        placed, self.parts, self.voice_end = T.sequence(items, float(cfg["pausa"]))
        self.block_clips = [{k: v for k, v in {**b, "en": b["at"]}.items() if v is not None} for b in placed if b["clip"]]
        for b in placed:
            if not b["clip"]:
                self.voice_options[b["path"]] = {"nivelar": True, **{k: v for k, v in b.items() if k in tracks.SOUND}}
        return T.place_voice([{"path": b["path"], "dur": b["dur"], "start": b["at"]} for b in placed if not b["clip"]])

    def _source(self, key: str, s: dict) -> str:
        p = self.file(need(s, "archivo", f"abajo '{key}'"), "el video de abajo")
        self.sources[key] = {**s, "archivo": p}
        self.durations[key] = self.duration(p)
        return key

    def _bottom(self) -> dict | None:
        cfg = self.data.get("abajo")
        if not cfg:
            return None
        if "archivo" in cfg:
            key = self._source(os.path.splitext(os.path.basename(cfg["archivo"]))[0], cfg)
            return {"continuo": {"source": key, "desde": cfg.get("desde", 0.0), "velocidad": tracks.speed_of(cfg)}}
        if "seguidos" in cfg:
            shared = {k: v for k, v in cfg.items() if k not in ("seguidos", "bucle")}
            items = []
            for n, s in enumerate(cfg["seguidos"]):
                s = {**shared, **({"archivo": s} if isinstance(s, str) else s)}
                key = self._source(f"{os.path.splitext(os.path.basename(need(s, 'archivo', 'abajo.seguidos')))[0]}#{n + 1}", s)
                end, has = float(s.get("hasta", self.durations[key])), self.durations[key]
                if end > has + T.SPAN_TOLERANCE_S:
                    self.warnings.append(f"abajo.seguidos: '{key}' pide hasta {end:.2f} s y dura {has:.2f}")
                items.append({"source": key, "desde": s.get("desde", 0.0), "hasta": min(end, has),
                              "velocidad": tracks.speed_of(s)})
            return {"continuo": items, "bucle": cfg.get("bucle", True)} if items else None
        for key, s in need(cfg, "fuentes", "abajo").items():
            self._source(key, s)
        self.spans = need(cfg, "tramos", "abajo")
        out = []
        for s in self.spans:
            key = need(s, "fuente", "abajo.tramos")
            if key not in self.sources:
                raise T.SpecError(f"abajo.tramos: la fuente '{key}' no existe.")
            need(s, "en", "abajo.tramos")
            out.append({**s, "source": key, "velocidad": tracks.speed_of({**self.sources[key], **s})})
        return {"tramos": out}

    def _moments(self) -> list[dict]:
        out = []
        for m in [*self.block_clips, *(self.data.get("momentos") or [])]:
            p = self.file(need(m, "archivo", "momentos"), "el clip del momento")
            need(m, "en", "momentos")
            has, speed = self.duration(p), tracks.speed_of(m)
            self.durations[p] = has
            dur = m.get("dur", (float(m.get("hasta", has)) - float(m.get("desde", 0.0))) / speed)
            out.append({**m, "path": p, "dur": dur, "velocidad": speed, "video": values.choice(
                m.get("video", "abajo"), ("abajo", "completa", "ninguno"), "abajo", "momentos.video")})
        return out

    def _music(self) -> dict | None:
        cfg = self.data.get("musica")
        if not cfg:
            return None
        cfg = {"pistas": cfg} if isinstance(cfg, list) else cfg
        songs = []
        for t in need(cfg, "pistas", "musica"):
            t = {"archivo": t} if isinstance(t, str) else t
            p = self.file(need(t, "archivo", "musica.pistas"), "la pista de música")
            start = float(t.get("desde", 0.0))
            songs.append({**t, "path": p, "desde": start, "dur": self.duration(p) - start})
        return {**MUSIC, **cfg, "pistas": songs}

    # -- to the model -----------------------------------------------------------
    def anchor(self, where) -> float:
        if isinstance(where, (int, float)) and self.timeline:
            return T.shift(float(where), self.timeline.moments)
        return super().anchor(where)

    def _clip(self, path: str, f0: int, f1: int, options: dict, box: tuple, **fields) -> Clip:
        """box: (w, h, x, y) the template gives it; the JSON can say another one."""
        m = media.probe(path)
        options = {"tamano": box[:2], "posicion": box[2:], **options}
        return Clip(path, f0, f1, **{**fields, **tracks.place(options, self.canvas, (m.w, m.h)),
                                     **tracks.look_options(options, self.rate)})

    def _project(self, extra: tracks.Tracks) -> Project:
        tl, rate = self.timeline, self.rate
        W, H = self.canvas
        for k, m in enumerate(tl.moments):
            self.marks[f"momento-{k + 1}"] = (m.f0 / rate, m.f1 / rate)
        for s in reversed(tl.slides):                       # an id that repeats is its first time
            self.marks[s.id] = (s.f0 / rate, s.f1 / rate)
        p = self.new_project(tl.total_frames)

        band = {**BAND, **(self.data.get("banda") or {})}
        band_h = min(int(band["alto"]) // 2 * 2, H) if tl.slides else 0
        top = band["lado"] != "abajo"
        full = (W, H, 0, 0)
        slides = (W, band_h, 0, 0 if top else H - band_h)
        rest = (W, H - band_h, 0, band_h if top else 0)

        def look(options: dict) -> dict:
            return {k: v for k, v in options.items() if k in tracks.LOOK | {"velocidad"}}

        def heard(options) -> dict:
            return options if isinstance(options, dict) else {}

        for s in tl.slides:
            own = {} if s.full else look(self.data["laminas"])
            p.clips.append(self._clip(self.slide_files[s.id], s.f0, s.f1, {"ajuste": "estirar", **own},
                                      full if s.full else slides, src=s.skip / rate, layer=SLIDES, name=s.id))

        for piece in tl.pieces:
            if piece.transition:
                kind, frames = tracks.change({"tipo": piece.transition, "dur": self.transition["dur"]}, rate)
                p.changes[piece.f0] = (kind, min(piece.window, frames))
            if piece.source is None or piece.moment is not None:
                continue
            options = {**self.sources[piece.source], **(self.spans[piece.span] if piece.span is not None else {})}
            path = options["archivo"]
            shown = look(options)
            if shown.get("filtro"):                          # here it replaces crop and fit
                shown["geometria"] = shown.pop("filtro")
            p.clips.append(self._clip(path, piece.f0, piece.f1, shown, rest, src=piece.src, layer=BOTTOM,
                                      name=piece.source))
            if options.get("credito"):
                p.clips += tracks.credit(self, options["credito"], p.clips[-1])
            if options.get("audio") and media.probe(path).audio:
                p.sounds.append(Sound(path, piece.f0 / rate, piece.frames / rate, "abajo", piece.src,
                                      tracks.speed_of(options), **tracks.sound_options(heard(options["audio"]), self.lufs)))

        for m, options in zip(tl.moments, self.moments):
            got = tracks.said(self, options, m.path, m.src, m.dur, m.speed)
            if m.video != "ninguno":
                whole = m.video == "completa"
                p.clips.append(self._clip(m.path, m.f0, m.f1, look(options), full if whole else rest, src=m.src,
                                          layer=FULL_MOMENT if whole else BOTTOM, name=os.path.basename(m.path)))
                clip = p.clips[-1]
                if options.get("credito"):
                    p.clips += tracks.credit(self, options["credito"], clip)
                p.clips += tracks.subtitles(self, options, got, clip)
            if options.get("audio") is not False and media.probe(m.path).audio:
                p.sounds.append(Sound(m.path, m.f0 / rate, m.dur, "momentos", m.src, m.speed, **tracks.sound_options(
                    {**MOMENT, **heard(options.get("audio"))}, self.lufs)))
                p.sounds[-1].dips += got.dips

        for v in tl.voice:
            own = tracks.sound_options(self.voice_options[v["path"]], self.lufs)
            own["dips"] = [(a - v["src0"], b - v["src0"], left) for a, b, left in own.get("dips", [])]
            if values.animated(own.get("volume")):           # seconds of the file, not of this part of it
                own["volume"] = [(t - v["src0"], x, e) for t, x, e in own["volume"]]
            p.sounds.append(Sound(v["path"], v["at"], v["src1"] - v["src0"], "voz", v["src0"], **own))

        if self.music:
            self._add_music(p)
        if tl.slides and self.sources:
            p.qa_zone = [rest[0], rest[1], rest[2], rest[3]]
        p.frozen_ok = list(tl.full_ranges())
        return self.finish(p, extra, ["momentos"])

    def _add_music(self, p: Project) -> None:
        """The songs chained with a crossfade until they cover the video."""
        mus, total, cross = self.music, p.total, float(self.music["cruce"])
        songs = mus["pistas"]
        plan = T.music_plan([t["dur"] for t in songs], total, cross, mus["bucle"])
        shared = {"nivelar": {"lufs": mus["lufs"], "modo": "loudnorm"}, **{
            k: v for k, v in mus.items() if k in tracks.SOUND - {"volumen", "fade_in", "fade_out"}}}
        # Volume and fades are of the whole music, in seconds of the video.
        fades = [[0.0, 0.0], [mus["fade_in"], 1.0]] if mus["fade_in"] else [[0.0, 1.0]]
        if mus["fade_out"]:
            fades += [[max(fades[-1][0], total - mus["fade_out"]), 1.0], [total, 0.0]]
        at = 0.0
        for j, k in enumerate(plan):
            song, last = songs[k], j == len(plan) - 1
            own = tracks.sound_options({**shared, **{a: b for a, b in song.items() if a in tracks.SOUND}}, self.lufs)
            if own.get("level"):
                own["level"]["desde"] = song["desde"]
            p.sounds.append(Sound(song["path"], at, min(song["dur"], total - at), "musica", song["desde"], **{
                "fade_in": cross if j else 0.0, "fade_out": 0.0 if last else cross,
                "fader": values.parse(mus["volumen"], values.factor), "envelope": values.parse(fades), **own}))
            at += song["dur"] - cross

    def describe(self) -> str:
        head = T.describe(self.timeline) if self.starts or self.sources else \
            f"total {self.project.total:.3f} s ({self.project.total_frames} cuadros a {self.fps} fps)"
        return "\n".join([head, *describe_tracks(self.project)])
