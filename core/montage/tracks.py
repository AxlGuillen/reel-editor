"""The `pistas` section of the JSON → clips and sounds of the model. Also the small parsers
of visual and sound options that the templates share, so an option means the same everywhere."""
from __future__ import annotations

import math
import os

from PIL import Image

from core.montage import captions, media, text, values
from core.montage.model import Clip, Sound
from core.montage.timeline import SpecError

TIME = {"id", "en", "tras", "con", "final", "offset", "dur", "fin", "tipo", "archivo"}
LOOK = {"posicion", "ancla", "tamano", "ajuste", "foco", "recorte", "opacidad", "escala", "zoom", "radio", "borde",
        "congelar", "entrada", "salida", "capa", "geometria", "filtro", "alfa", "relleno"}
PLAY = {"desde", "hasta", "velocidad"}
SOUND = {"volumen", "nivelar", "fade_in", "fade_out", "curva", "pista", "ducking", "filtro", "bajar", "limite"}
SAID = {"credito", "subtitulos", "censura"}
TEXT = {"texto", *text.STYLE}
KNOWN = {"video": TIME | LOOK | PLAY | SAID | {"audio"}, "imagen": TIME | LOOK, "texto": (TIME | LOOK | TEXT) - {"archivo"},
         "audio": TIME | PLAY | SOUND}
FILL = {"difuso": 24, "pasadas": 2, "brillo": -0.3}
CREDIT = {"letra": "arialbd.ttf", "tam": 28, "color": "white", "alinear": "izquierda", "ancho_max": None,
          "caja": {"color": "0x0f1923@0.85", "margen": [12, 9], "alto": 44}, "x": 24, "desde_abajo": 70}
BADGE_TOP = 24                         # px from the top of the clip to the credit with a platform
SUBTITLE = {"letra": "arialbd.ttf", "tam": 46, "color": "white", "ancho_max": 940, "renglones": "llenos",
            "interlinea": 1.39, "ancla": [0.5, 0], "altura": 0.62,
            "caja": {"color": "#000000cd", "margen": [16, 5], "radio": 10, "por_renglon": True}}
LEVEL = {"modo": "ganancia", "tp": -1.5, "lra": 11, "max": 30.0, "desde": 0.0}
FADES = ("fade", "fundido")
XFADES = tuple("""wipeleft wiperight wipeup wipedown slideleft slideright slideup slidedown circlecrop rectcrop
    distance fadeblack fadewhite radial smoothleft smoothright smoothup smoothdown circleopen circleclose vertopen
    vertclose horzopen horzclose dissolve pixelize diagtl diagtr diagbl diagbr hlslice hrslice vuslice vdslice hblur
    fadegrays wipetl wipetr wipebl wipebr squeezeh squeezev zoomin fadefast fadeslow hlwind hrwind vuwind vdwind
    coverleft coverright coverup coverdown revealleft revealright revealup revealdown""".split())
PLACES = {"izquierda": 0.0, "arriba": 0.0, "centro": 0.5, "derecha": 1.0, "abajo": 1.0}


# -- shared option parsers -----------------------------------------------------
def level(v, lufs: float) -> dict | None:
    """«nivelar»: true (to the video's LUFS), a LUFS number, or {"lufs", "modo", "tp", "lra", "max"}."""
    if v is None or v is False:
        return None
    if v is True:
        v = {}
    elif not isinstance(v, dict):
        v = {"lufs": float(v)}
    out = {**LEVEL, "lufs": lufs, **v}
    out["modo"] = values.choice(out["modo"], ("ganancia", "loudnorm"), "ganancia", "nivelar.modo")
    return out


def ducking(v) -> list[dict]:
    """«ducking»: one rule or a list. «db» is another way to say «factor»."""
    rules = []
    for r in ([v] if isinstance(v, dict) else v or []):
        left = values.factor(f"{r['db']}dB") if "db" in r else values.factor(r.get("factor", 0.4))
        con = r.get("con", [])
        rules.append({**r, "factor": left, "con": [con] if isinstance(con, str) else list(con),
                      "rangos": r.get("rangos", [])})
    return rules


def sound_options(d: dict, lufs: float) -> dict:
    """The keys of the JSON that are sound options → fields of Sound."""
    out = {}
    if "volumen" in d:
        out["volume"] = values.parse(d["volumen"], values.factor)
    if "nivelar" in d:
        out["level"] = level(d["nivelar"], lufs)
    for key, field in (("fade_in", "fade_in"), ("fade_out", "fade_out")):
        if key in d:
            out[field] = float(d[key])
    for key, field in (("curva", "curve"), ("pista", "stream"), ("filtro", "filter")):
        if d.get(key):
            out[field] = d[key]
    if "ducking" in d:
        out["duck"] = ducking(d["ducking"])
    if d.get("bajar"):
        out["dips"] = captions.dips(d["bajar"])
    if d.get("limite") is not None:
        out["limit"] = min(1.0, max(0.0625, values.factor(d["limite"])))
    return out


def change(v, fps: float, default: float = 0.4) -> tuple | None:
    """«entrada»/«salida»: "fade", any xfade name, or {"tipo", "dur"} → (kind, frames)."""
    if not v:
        return None
    v = {"tipo": v} if isinstance(v, str) else v
    return values.choice(v.get("tipo", "fade"), (*FADES, *XFADES), "fade", "transición"), max(1, round(float(v.get("dur", default)) * fps))


def speed_of(d: dict) -> float:
    speed = float(d.get("velocidad", 1))
    if speed <= 0:
        values.NOTES.append("velocidad: tiene que ser mayor que 0 (para dejarlo quieto está «congelar»); se usa 1")
        return 1.0
    return speed


def _focus(v) -> tuple:
    return tuple(values.parse(PLACES.get(x, x) if isinstance(x, str) else x) for x in v)


def look_options(d: dict, fps: float) -> dict:
    """The visual keys that do not depend on the size of the source → fields of Clip."""
    out = {}
    for key, field in (("opacidad", "opacity"), ("escala", "scale"), ("zoom", "zoom")):
        if key in d:
            out[field] = values.parse(d[key])
    for key, field in (("geometria", "geometry"), ("filtro", "filter")):
        if d.get(key):
            out[field] = d[key]
    if "foco" in d:
        out["focus"] = _focus(d["foco"] if isinstance(d["foco"], list) else [d["foco"], 0.5])
    if d.get("radio"):
        out["radius"] = int(d["radio"])
    if d.get("borde"):
        b = d["borde"] if isinstance(d["borde"], dict) else {"ancho": d["borde"]}
        out["border"] = (int(b.get("ancho", 4)), b.get("color", "white"))
    if d.get("congelar") is not None and d["congelar"] is not False:
        out["freeze"] = 0.0 if d["congelar"] is True else float(d["congelar"])
    out["enter"], out["leave"] = change(d.get("entrada"), fps), change(d.get("salida"), fps)
    if d.get("alfa"):
        out["alpha"] = True
    if "velocidad" in d:
        out["speed"] = speed_of(d)
    if "capa" in d:
        out["layer"] = float(d["capa"])
    return out


def place(d: dict, canvas: tuple[int, int], size: tuple[int, int], anchor=(0.0, 0.0),
          natural: tuple[int, int] | None = None) -> dict:
    """x, y, w, h and fit. size: of the source (after its crop); natural: what to use without «tamano»."""
    W, H = canvas
    fit = values.choice(d.get("ajuste", "cubrir"), ("cubrir", "contener", "estirar"), "cubrir", "ajuste")
    crop = d.get("recorte")
    if crop:
        crop = inside([int(v) for v in crop], size)
        size = (crop[0], crop[1])
    even = lambda v: max(2, round(v / 2) * 2)
    tam = d.get("tamano") if d.get("tamano") is not None else (natural or canvas)
    tam = [tam, None] if isinstance(tam, (int, float)) else list(tam)
    w, h = tam
    if w is None and h is None:
        w, h = size
    w = even(h * size[0] / size[1]) if w is None else even(w)
    h = even(w * size[1] / size[0]) if h is None else even(h)
    bw, bh = w, h
    out = {}
    if fit == "contener":
        k = min(w / size[0], h / size[1])
        w, h = min(w, even(size[0] * k)), min(h, even(size[1] * k))
        if d.get("relleno") and (w, h) != (bw, bh):
            out["geometry"] = filled(d["relleno"], (bw, bh), (w, h), crop)
            w, h = bw, bh

    def along(v, total: int, box: int, real: int, a: float):
        if v is None:
            v, a = total / 2, 0.5
        elif isinstance(v, str):
            a = PLACES[values.choice(v, tuple(PLACES), "centro", "posicion")]
            v = total * a
        # Whole pixels when it does not move: an odd half pixel only blurs.
        v = values.shift(values.parse(v), -a * box + (box - real) / 2)
        return v if values.animated(v) else round(v)

    pos = d.get("posicion") or [None, None]
    anchor = [PLACES.get(a, a) for a in d.get("ancla", anchor)]
    return {"x": along(pos[0], W, bw, w, anchor[0]), "y": along(pos[1], H, bh, h, anchor[1]), "w": w, "h": h,
            "fit": "estirar" if fit == "contener" else fit, "crop": crop, **out}


def filled(how, box: tuple[int, int], real: tuple[int, int], crop: list | None) -> str:
    """The whole picture on its box, over itself blurred (true or {"difuso", "pasadas", "brillo"}) or over a color."""
    (w, h), (rw, rh) = box, real
    first = f"crop={':'.join(str(v) for v in crop)}," if crop else ""
    x, y = (w - rw) // 2, (h - rh) // 2
    if isinstance(how, str):
        r, g, b, _ = text.color(how)
        return f"{first}scale={rw}:{rh},pad={w}:{h}:{x}:{y}:0x{r:02x}{g:02x}{b:02x}"
    o = {**FILL, **(how if isinstance(how, dict) else {})}
    blur = f",boxblur={float(o['difuso']):g}:{int(o['pasadas'])}" if o["difuso"] and o["pasadas"] else ""
    dark = f",eq=brightness={float(o['brillo']):g}" if o["brillo"] else ""
    return (f"{first}split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}{blur}{dark}[bg];"
            f"[b]scale={rw}:{rh}[fg];[bg][fg]overlay={x}:{y}")


def inside(crop: list[int], size: tuple[int, int]) -> list[int]:
    """A crop [w, h, x, y] that really is inside the source."""
    w, h = min(crop[0], size[0]), min(crop[1], size[1])
    out = [w, h, min(max(crop[2], 0), size[0] - w), min(max(crop[3], 0), size[1] - h)]
    if out != crop:
        values.NOTES.append(f"recorte {crop} se sale de {size[0]}x{size[1]}; se usa {out}")
    return out


def text_clips(content: str, d: dict, folder: str, canvas, fps: float, **fields) -> list[Clip]:
    """A drawn text as image clips. «posicion» is of the text block (its box if it has one),
    centered on the point unless «ancla» says otherwise."""
    out = []
    for dr in text.draw(content, {k: v for k, v in d.items() if k in text.STYLE}, folder):
        spot = place({"posicion": d.get("posicion"), "ancla": d.get("ancla", [0.5, 0.5])}, canvas, (dr.bw, dr.bh),
                     natural=(dr.bw, dr.bh))
        x, y = values.shift(spot["x"], -dr.ox), values.shift(spot["y"], -dr.oy)
        if dr.blend == "diferencia":           # chroma is shared by pairs of pixels
            x, y = (v if values.animated(v) else v // 2 * 2 for v in (x, y))
        out.append(Clip(dr.path, w=dr.w, h=dr.h, x=x, y=y, kind="imagen", alpha=True, blend=dr.blend,
                        name=content[:30].replace("\n", " "), **{**fields, **look_options(d, fps)}))
    return out


def merged(shared: dict, own: dict) -> dict:
    """Options of a clip over the shared ones; what is a group in both is merged too."""
    both = {k: {**shared[k], **v} for k, v in own.items() if isinstance(v, dict) and isinstance(shared.get(k), dict)}
    return {**shared, **own, **both}


# -- what goes stuck to a clip --------------------------------------------------
def credit(ctx, label, clip: Clip) -> list[Clip]:
    """The label of a clip, inside its box: a text, or ["kick", "channel"] / {"plataforma", "texto"}."""
    mine = getattr(ctx, "data", {}).get("credito") or {}
    if isinstance(label, dict):
        mine = {**mine, **{k: v for k, v in label.items() if k not in ("plataforma", "texto")}}
        label = [label.get("plataforma"), label.get("texto", "")]
    platform, who = (None, label) if isinstance(label, str) else label
    folder = os.path.join(ctx.work, "capas")
    spot = dict(f0=clip.f0, f1=clip.f1, layer=clip.layer + 0.5)
    if platform:
        dr = text.badge(str(platform), str(who), mine, folder)
        out = [Clip(dr.path, w=dr.w, h=dr.h, x=0, y=0, kind="imagen", alpha=True, name=f"{platform} {who}", **spot)]
        size = (dr.w, dr.h)
        if mine.get("posicion"):
            where = place({"posicion": mine["posicion"], "ancla": mine.get("ancla", [0, 0])}, ctx.canvas, size, natural=size)
            out[0].x, out[0].y = where["x"], where["y"]
            return out
        st = {"x": CREDIT["x"], **mine}
        top = st.get("desde_arriba", clip.h - st["desde_abajo"] if "desde_abajo" in st else BADGE_TOP)
    else:
        st = {**CREDIT, **mine}
        if isinstance(st["caja"], dict):
            st["caja"] = {**CREDIT["caja"], **st["caja"]}
            if not {"letra", "tam", "caja"} & set(mine):
                st["caja"]["ancho"] = 20 + 17 * len(who)            # the label of always
        out = text_clips(who, {"posicion": [0, 0], "ancla": [0, 0], **st}, folder, ctx.canvas, ctx.rate, **spot)
        if st.get("posicion"):
            return out
        top = st.get("desde_arriba", clip.h - st["desde_abajo"])
    for c in out:
        c.x, c.y = (values.shift(v, values.at(u, 0) + d) for v, u, d in ((clip.x, c.x, st["x"]), (clip.y, c.y, top)))
    return out


def said(ctx, d: dict, path: str, src: float, dur: float, speed: float) -> captions.Caption:
    """Subtitles and swear words of the part of a file that a clip plays."""
    sub = captions.subtitle_options(d.get("subtitulos"))
    if sub is not None:
        sub = merged(getattr(ctx, "data", {}).get("subtitulos") or {}, sub)
    got = captions.of(path, src, dur, speed, sub, d.get("censura"), getattr(ctx, "path", lambda p: p))
    if got.heard is not None and hasattr(ctx, "heard"):
        ctx.heard.append((os.path.basename(path), got.heard))
    return got


def subtitles(ctx, d: dict, got: captions.Caption, clip: Clip) -> list[Clip]:
    """The lines as texts over the clip."""
    out, st = [], merged(SUBTITLE, merged(getattr(ctx, "data", {}).get("subtitulos") or {},
                                          captions.subtitle_options(d.get("subtitulos")) or {}))
    if not st.get("posicion"):
        x, y = values.at(clip.x, 0), values.at(clip.y, 0)
        st["posicion"] = [round(x + clip.w / 2), round(y + clip.h * float(st["altura"]))]
    for a, b, line in got.lines:
        # A frame shows the line if its own second is inside [a, b).
        f0, f1 = (min(clip.f1, clip.f0 + max(0, math.ceil(t * ctx.rate - 1e-6))) for t in (a, b))
        if f1 > f0 and line.strip():
            out += text_clips(line, st, os.path.join(ctx.work, "capas"), ctx.canvas, ctx.rate, f0=f0, f1=f1,
                              layer=clip.layer + 0.6)
    return out


# -- the section ----------------------------------------------------------------
class Tracks:
    """ctx: the video being loaded; it gives file(path, what), anchor(where) → final second,
    marks {id: (from, to)} (slides, moments…), canvas, rate, lufs, work."""

    def __init__(self, tracks: list, ctx):
        self.ctx, self.items, self.by_id = ctx, [], {}
        self.warnings: list[str] = []
        self.times: dict[int, tuple] = {}
        for k, t in enumerate(tracks):
            where = f"pistas[{k + 1}]"
            clips = t.get("clips")
            # Lines of text, unless the track has files: then they are the subtitles of its videos.
            texts = "subtitulos" in t and not (t.get("archivo") or any(c.get("archivo") for c in clips or []))
            lines = t["subtitulos"] if texts else []
            shared = {a: b for a, b in t.items() if a not in ("clips", "id", "rol") and not (texts and a == "subtitulos")}
            if clips is None:
                clips = [] if texts else [{}]
            clips = [{"final" if t.get("tiempo") == "final" else "en": a, "fin": {"final": b} if
                      t.get("tiempo") == "final" else b, "texto": s} for a, b, s in lines] + list(clips)
            shared.pop("tiempo", None)
            track = t.get("id") or t.get("rol") or f"pista-{k + 1}"
            prev = None
            for n, c in enumerate(clips):
                item = {**self._role(t.get("rol")), "capa": 10 + k, **shared, **c}
                i = len(self.items)
                kind = item.get("tipo") or ("texto" if "texto" in item else
                                            media.kind(item["archivo"]) if item.get("archivo") else None)
                if kind not in KNOWN:
                    raise SpecError(f"{where}: cada clip necesita «archivo» o «texto» (tipo: {', '.join(KNOWN)}).")
                if kind == "audio":
                    item.pop("capa")
                extra = set(item) - KNOWN[kind]
                if extra:
                    self.warnings.append(f"{where}: «{', '.join(sorted(extra))}» no hace nada en un clip de {kind}")
                item.update(_kind=kind, _track=track, _prev=prev, _where=f"{where} clip {n + 1}")
                if kind == "texto":
                    if not str(item.get("texto", "")).strip():
                        self.warnings.append(f"{where}: un texto vacío se ignora")
                        continue
                else:
                    if not item.get("archivo"):
                        raise SpecError(f"{where}: falta «archivo».")
                    item["archivo"] = ctx.file(item["archivo"], f"el archivo de {where}")
                self.items.append(item)
                prev = i
                for name in {c.get("id"), t.get("id") if n == 0 else None} - {None}:
                    if name in self.by_id:
                        raise SpecError(f"{where}: el id '{name}' está repetido.")
                    self.by_id[name] = i

    def _role(self, role: str | None) -> dict:
        """Defaults by role; everything can be said again in the track or the clip."""
        if role is None:
            return {}
        roles = {"voz": {"nivelar": True}, "momento": {"nivelar": True, "fade_in": 0.08, "fade_out": 0.12},
                 "musica": {"nivelar": {"lufs": -14, "modo": "loudnorm"}, "volumen": 0.05, "fade_in": 1.0,
                            "fade_out": 1.5}}
        return roles.get(values.choice(role, tuple(roles), None, "rol"), {})

    # -- times ---------------------------------------------------------------
    def _point(self, where, i: int) -> float:
        """Final second of an anchor: a voice second, a slide or clip id, or {"final": s}."""
        if isinstance(where, dict):
            if "final" in where:
                return float(where["final"]) + float(where.get("offset", 0))
            if "en" in where:
                return self._point(where["en"], i) + float(where.get("offset", 0))
            raise SpecError(f"Ancla no válida: {where!r}.")
        if isinstance(where, str) and where in self.by_id:
            return self._times(self.by_id[where], i)[0]
        return self.ctx.anchor(where)

    def _other(self, name: str, i: int) -> tuple:
        if name in self.by_id:
            return self._times(self.by_id[name], i)
        if name in self.ctx.marks:
            return self.ctx.marks[name]
        raise SpecError(f"{self.items[i]['_where']}: no existe el clip '{name}'.")

    def _times(self, i: int, asked: int | None = None) -> tuple:
        """(start, end) in final seconds; end None = until the end of the video."""
        if i in self.times:
            if self.times[i] is None:
                raise SpecError(f"{self.items[i]['_where']}: las referencias entre clips dan vueltas.")
            return self.times[i]
        self.times[i] = None
        d = self.items[i]
        off = float(d.get("offset", 0))
        if "final" in d:
            start = float(d["final"]) + off
        elif "tras" in d:
            start = self._known_end(self._other(d["tras"], i), d["tras"], i) + off
        elif "con" in d:
            start = self._other(d["con"], i)[0] + off
        elif "en" in d:
            start = self._point(d["en"], i) + off
        elif d["_prev"] is not None:
            start = self._known_end(self._times(d["_prev"], i), "anterior", i) + off
        else:
            start = off
        if "dur" in d:
            end = start + float(d["dur"])
        elif "fin" in d:
            end = self._point(d["fin"], i)
        elif "con" in d:
            end = self._other(d["con"], i)[1]
        elif d["_kind"] in ("video", "audio"):
            natural = float(d["hasta"]) if "hasta" in d else media.probe(d["archivo"]).dur
            end = start + (natural - float(d.get("desde", 0))) / speed_of(d)
        else:
            end = None
        self.times[i] = (start, end)
        return self.times[i]

    def _known_end(self, span: tuple, name: str, i: int) -> float:
        if span[1] is None:
            raise SpecError(f"{self.items[i]['_where']}: va después de '{name}', que dura hasta el final "
                            "(ponle «dur» o «fin»).")
        return span[1]

    def length(self) -> float:
        """Last second with something whose end is known."""
        ends = [self._times(i)[1] for i in range(len(self.items))]
        return max([e for e in ends if e is not None], default=0.0)

    def named(self, total: float) -> dict[str, tuple[float, float]]:
        spans = {name: self._times(i) for name, i in self.by_id.items()}
        return {name: (a, total if b is None else b) for name, (a, b) in spans.items()}

    # -- result --------------------------------------------------------------
    def build(self, total: float) -> tuple[list[Clip], list[Sound]]:
        ctx, clips, sounds = self.ctx, [], []
        for i, d in enumerate(self.items):
            start, end = self._times(i)
            end = total if end is None else end
            if start < -1e-6 or end > total + 0.02:
                self.warnings.append(f"{d['_where']}: va de {start:.2f} a {end:.2f} s y el video de 0 a "
                                     f"{total:.2f}: se recorta")
            lost, start, end = max(0.0, -start), max(0.0, start), min(end, total)
            f0, f1 = round(start * ctx.rate), round(end * ctx.rate)
            if f1 <= f0:
                self.warnings.append(f"{d['_where']}: no dura nada, se ignora")
                continue
            speed = speed_of(d)
            src = float(d.get("desde", 0)) + lost * speed
            name = os.path.basename(d.get("archivo", ""))
            if d["_kind"] == "audio":
                opts = sound_options(d, ctx.lufs)
                for rule in opts.get("duck", []):
                    rule["rangos"] = [tuple(ctx.anchor(x) for x in w) for w in rule["rangos"]]
                sounds.append(Sound(d["archivo"], start, end - start, track=d["_track"], src=src, speed=speed, **opts))
            elif d["_kind"] == "texto":
                clips += text_clips(str(d["texto"]), d, os.path.join(ctx.work, "capas"), ctx.canvas, ctx.rate,
                                    f0=f0, f1=f1)
            elif d["_kind"] == "imagen":
                with Image.open(d["archivo"]) as im:
                    size, alpha = im.size, im.mode in ("RGBA", "LA", "P", "PA")
                clips.append(Clip(d["archivo"], f0, f1, kind="imagen", name=name, **{
                    "alpha": alpha, **place(d, ctx.canvas, size, natural=size), **look_options(d, ctx.rate)}))
            else:
                m = media.probe(d["archivo"])
                if not m.w:
                    raise SpecError(f"{d['_where']}: {name} no tiene video (usa tipo audio).")
                clips.append(Clip(d["archivo"], f0, f1, name=name, src=src, **{
                    **place(d, ctx.canvas, (m.w, m.h)), **look_options(d, ctx.rate)}))
                need = src + (end - start) * speed
                if need > m.dur + 0.1 and clips[-1].freeze is None:
                    self.warnings.append(f"{d['_where']}: {name} dura {m.dur:.2f} s y se pide hasta {need:.2f}: "
                                         "se queda en el último cuadro")
                clip, got = clips[-1], said(ctx, d, d["archivo"], src, end - start, speed)
                clips += [*(credit(ctx, d["credito"], clip) if d.get("credito") else []), *subtitles(ctx, d, got, clip)]
                if d.get("audio"):
                    if m.audio:
                        opts = d["audio"] if isinstance(d["audio"], dict) else {}
                        sounds.append(Sound(d["archivo"], start, end - start, track=d["_track"], src=src,
                                            speed=speed, **sound_options(opts, ctx.lufs)))
                        sounds[-1].dips += got.dips
                    else:
                        self.warnings.append(f"{d['_where']}: {name} no tiene audio")
        return clips, sounds
