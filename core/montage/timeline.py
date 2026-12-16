"""Pure time math of the band template: no FFmpeg, everything measured comes in as data.

Two time domains. VOICE time is the one of voz-tiempos.json and of every number
in the JSON. FINAL time is voice time plus the moments that pause the voice
before it. Everything is cut in whole frames so no drift accumulates.

A slide band and a video under it, or a slide at full screen (`completa` in the
deck's manifest). Slides, bottom video and voice are all optional.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SPAN_TOLERANCE_S = 0.05        # how much a span may run past its clip (cloned last frame)


class SpecError(ValueError):
    """The JSON describes something that cannot be mounted."""


@dataclass
class Voice:
    path: str
    start: float           # voice time
    dur: float

    @property
    def end(self) -> float:
        return self.start + self.dur


@dataclass
class Moment:
    path: str
    at: float              # voice time where the voice pauses
    src: float             # second of the clip
    dur: float
    video: str             # "abajo" | "completa" | "ninguno"
    speed: float = 1.0
    f0: int = 0
    f1: int = 0


@dataclass
class Slide:
    id: str
    f0: int
    f1: int
    full: bool
    skip: int = 0          # frames of it already gone when it comes back after a clip


@dataclass
class Span:
    """A span of bottom video in FINAL frames."""
    source: str
    f0: int
    f1: int
    src: float             # second of the source at f0
    speed: float = 1.0
    item: int = 0          # position in `tramos`


@dataclass
class Piece:
    """An interval where nothing changes."""
    f0: int
    f1: int
    slide: str
    slide_offset: int      # frame of the slide at f0
    full: bool             # the slide (or the moment) covers the whole canvas
    source: str | None     # bottom source key / moment path
    src: float             # second of the source at f0
    moment: int | None = None
    span: int | None = None        # position in `tramos` of the bottom video
    transition: str | None = None
    window: int = 0                # frames the transition has before something else changes

    @property
    def frames(self) -> int:
        return self.f1 - self.f0


@dataclass
class Timeline:
    fps: int
    total_frames: int
    slides: list[Slide]
    pieces: list[Piece]
    moments: list[Moment]
    voice: list[dict]              # {path, src0, src1, at (final s)}
    used: dict[str, float] = field(default_factory=dict)   # source key → last second used

    @property
    def total(self) -> float:
        return self.total_frames / self.fps

    def full_ranges(self) -> list[tuple[float, float]]:
        """Final-time intervals covered by a full-screen slide or moment (merged)."""
        out: list[list[float]] = []
        for p in self.pieces:
            if not p.full:
                continue
            a, b = p.f0 / self.fps, p.f1 / self.fps
            if out and abs(out[-1][1] - a) < 1e-6:
                out[-1][1] = b
            else:
                out.append([a, b])
        return [(a, b) for a, b in out]


def place_voice(files: list[dict]) -> list[Voice]:
    """files: [{path, dur, start?}] → voice pieces; without `start` each one follows the last."""
    out: list[Voice] = []
    end = 0.0
    for f in files:
        start = end if f.get("start") is None else float(f["start"])
        if start < end - 0.001:
            raise SpecError(f"La voz {f['path']} empieza en {start:.2f} s, antes de que acabe la anterior.")
        out.append(Voice(f["path"], start, float(f["dur"])))
        end = out[-1].end
    return out


def sequence(blocks: list[dict], gap: float) -> tuple[list[dict], dict[str, float], float]:
    """Voice parts and clips one after another with `gap` s between them.

    blocks: [{"clip": bool, "dur": seconds (of a voice), "part": its name}]. A clip takes no voice
    time: it only pauses it. Returns (blocks with "at", their voice second; {part: second where it
    starts}; voice second of the end)."""
    t, out, parts = 0.0, [], {}
    for b in blocks:
        # A hair later, so that what starts with a voice goes after the clip that has no gap before it.
        parts.setdefault(b["part"], t if b["clip"] else t + 1e-6)
        out.append({**b, "at": t})
        t += gap + (0.0 if b["clip"] else b["dur"])
    return out, parts, t - gap if blocks else 0.0


def part_times(times: dict, parts: dict[str, float]) -> list[tuple[str, float]]:
    """{part: [[slide, second of the part], ...]} → [(slide, voice second)]."""
    lost = [p for p, slides in times.items() if slides and p not in parts]
    if lost:
        raise SpecError(f"laminas.tiempos: no hay ninguna parte '{', '.join(lost)}' "
                        f"(las que hay: {', '.join(parts) or 'ninguna'}).")
    return [(str(lid), parts[p] + float(s)) for p, slides in times.items() for lid, s in slides]


def under_clips(slides: list[Slide], ms: list[Moment], rest: str | None) -> list[Slide]:
    """A full-screen slide leaves room to a clip that goes below: meanwhile, the resting slide."""
    out = []
    for s in slides:
        a = s.f0
        for m in ms:
            if not (s.full and rest and m.video == "abajo" and m.f0 < s.f1 and m.f1 > a):
                continue
            if m.f0 > a:
                out.append(Slide(s.id, a, m.f0, True, a - s.f0))
            a = min(m.f1, s.f1)
            out.append(Slide(rest, max(m.f0, s.f0), a, False))
        if a < s.f1:
            out.append(Slide(s.id, a, s.f1, s.full, a - s.f0))
    return out


class Playlist:
    """The continuous bottom video: one file or several in a row. It only advances while it is seen."""

    def __init__(self, items: list[dict], loop: bool, fps: float):
        self.fps, self.loop, self.k, self.pos = fps, loop, 0, 0
        self.items = [{**i, "desde": float(i.get("desde", 0.0)), "velocidad": float(i.get("velocidad", 1.0))} for i in items]
        for i in self.items:
            end = i.get("hasta")
            i["frames"] = None if end is None else round((float(end) - i["desde"]) / i["velocidad"] * fps)
            if i["frames"] is not None and i["frames"] < 1:
                raise SpecError(f"abajo: un tramo de '{i['source']}' no dura nada.")

    def take(self, n: int) -> list[tuple[str, float, float, int]]:
        """The next n frames: [(source, second, speed, frames)]."""
        out = []
        while n > 0:
            i = self.items[self.k]
            last = self.k == len(self.items) - 1 and not self.loop
            left = n if last or i["frames"] is None else i["frames"] - self.pos
            run = min(n, left)
            out.append((i["source"], i["desde"] + self.pos / self.fps * i["velocidad"], i["velocidad"], run))
            self.pos += run
            n -= run
            if run == left and not last and i["frames"] is not None:
                self.k, self.pos = (self.k + 1) % len(self.items), 0
        return out


def slide_starts(times: list, cuts: dict | None = None, rest: str | None = None) -> list[tuple[str, float]]:
    """[(slide id, voice second it comes in)], with the `cortes` applied and the
    resting slide filling the beginning if nothing starts at 0."""
    starts = sorted(((str(i), float(t)) for i, t in times), key=lambda x: x[1])
    if not starts:
        raise SpecError("No hay láminas.")
    extra = []
    for lid, cut in (cuts or {}).items():
        k = next((n for n, (i, _) in enumerate(starts) if i == lid), None)
        if k is None:
            raise SpecError(f"cortes: la lámina '{lid}' no está en los tiempos.")
        first = starts[k][1]
        nxt = starts[k + 1][1] if k + 1 < len(starts) else None
        at = first + float(cut["hasta"])
        if at <= first or (nxt is not None and at >= nxt):
            raise SpecError(f"cortes: '{lid}' hasta {cut['hasta']} s no cae dentro de su ventana.")
        extra.append((str(cut["luego"]), at))
    starts = sorted(starts + extra, key=lambda x: x[1])
    if starts[0][1] > 0.001:
        if rest:
            starts.insert(0, (rest, 0.0))
        else:
            starts[0] = (starts[0][0], 0.0)
    return starts


def shift(v: float, moments: list[Moment]) -> float:
    """Final time of what happens at voice second v (a moment AT v: v is where it starts)."""
    return v + sum(m.dur for m in moments if m.at < v - 1e-9)


def anchor(where, starts: list[tuple[str, float]], offset: float = 0.0) -> float:
    """Voice second of an anchor: a slide id (its first time) or seconds, plus offset."""
    if isinstance(where, (int, float)):
        return float(where) + offset
    for lid, t in starts:
        if lid == where:
            return t + offset
    raise SpecError(f"Ancla '{where}': esa lámina no está en los tiempos.")


def build(*, fps: int, voices: list[Voice], starts: list[tuple[str, float]], full_ids: set[str],
          bottom: dict | None, durations: dict[str, float], moments: list[dict] | None = None, tail: float = 0.0,
          transition: dict | None = None, length: float | None = None, rest: str | None = None,
          voice_end: float | None = None) -> Timeline:
    """The whole montage.

    bottom: {"continuo": {"source", "desde"}} (it stops while a full screen is on and goes on
    from there; it may be a list that plays in a row, with "hasta" and "bucle") or {"tramos": [{"source", "en", "offset", "desde"}]} (anchored in time: each
    span runs from its anchor to the next one, covered or not). Both accept "velocidad".
    length: the video lasts this instead of voice + moments + tail.
    rest: the slide under a clip that goes below when the current one is full screen.
    voice_end: where the voice time ends, if it is not with the last voice.
    durations: {source key or moment path: seconds}. Raises SpecError."""
    F = lambda t: int(round(t * fps))
    if voice_end is None:
        voice_end = voices[-1].end if voices else 0.0
    bottom = bottom or {}

    ms: list[Moment] = []
    for m in moments or []:
        at = anchor(m["en"], starts, float(m.get("offset", 0.0)))
        if not -0.001 <= at <= voice_end + 0.001:
            raise SpecError(f"Momento en {at:.2f} s: fuera de la voz ({voice_end:.2f} s).")
        dur = float(m["dur"])
        if F(dur) <= 0:
            raise SpecError("Un momento no dura nada.")
        ms.append(Moment(m["path"], at, float(m.get("desde", 0.0)), dur, m.get("video", "abajo"),
                         float(m.get("velocidad", 1.0))))
    ms.sort(key=lambda m: m.at)
    before = 0.0
    for m in ms:
        m.f0 = F(m.at + before)
        m.f1 = F(m.at + before + m.dur)
        before += m.dur
        need = m.src + m.dur * m.speed
        if m.path in durations and need > durations[m.path] + SPAN_TOLERANCE_S:
            raise SpecError(f"Momento {m.path}: pide hasta {need:.2f} s y el clip dura "
                            f"{durations[m.path]:.2f} s.")

    total = F(length if length is not None else voice_end + sum(m.dur for m in ms) + tail)

    slides: list[Slide] = []
    firsts = [(lid, F(shift(t, ms))) for lid, t in starts]
    for k, (lid, f0) in enumerate(firsts):
        f1 = firsts[k + 1][1] if k + 1 < len(firsts) else total
        if f1 <= f0 or f0 >= total:
            raise SpecError(f"La lámina '{lid}' (en {f0 / fps:.2f} s) no dura nada.")
        slides.append(Slide(lid, f0, f1, lid in full_ids))
    slides = under_clips(slides, ms, rest)

    used: dict[str, float] = {}
    spans: list[Span] = []
    if "tramos" in bottom:
        raw = [(F(shift(anchor(s["en"], starts, float(s.get("offset", 0.0))), ms)), s, i)
               for i, s in enumerate(bottom["tramos"])]
        raw.sort(key=lambda x: x[0])
        if not raw or raw[0][0] > 0:
            raise SpecError("abajo: el primer tramo tiene que arrancar en el segundo 0.")
        for k, (f0, s, item) in enumerate(raw):
            f1 = raw[k + 1][0] if k + 1 < len(raw) else total
            if f1 <= f0:
                raise SpecError(f"abajo: el tramo en {f0 / fps:.2f} s no dura nada.")
            sp = Span(s["source"], f0, f1, float(s.get("desde", 0.0)), float(s.get("velocidad", 1.0)), item)
            end = sp.src + (f1 - f0) / fps * sp.speed
            if end > durations[sp.source] + SPAN_TOLERANCE_S:
                raise SpecError(f"abajo: el tramo de '{sp.source}' en {f0 / fps:.2f} s pide hasta el segundo "
                                f"{end:.2f} de su clip, que dura {durations[sp.source]:.2f} s.")
            used[sp.source] = max(used.get(sp.source, 0.0), end)
            spans.append(sp)

    cuts = {0, total}
    for x in [*slides, *spans, *ms]:
        cuts |= {x.f0, x.f1}
    cuts = sorted(c for c in cuts if 0 <= c <= total)
    pieces: list[Piece] = []
    playlist = None
    if "continuo" in bottom:
        c = bottom["continuo"]
        playlist = Playlist(c if isinstance(c, list) else [c], bool(bottom.get("bucle")), fps)
    for a, b in zip(cuts, cuts[1:]):
        sl = next((s for s in slides if s.f0 <= a < s.f1), Slide("", a, b, False))
        mi = next((i for i, m in enumerate(ms) if m.f0 <= a < m.f1), None)
        m = ms[mi] if mi is not None else None
        full, source, src, moment, span = sl.full, None, 0.0, None, None
        skip = a - sl.f0 + sl.skip
        if m and m.video == "completa":
            full, source, src, moment = True, m.path, m.src + (a - m.f0) / fps * m.speed, mi
        elif m and m.video == "abajo":
            if sl.full:
                raise SpecError(f"Momento sobre la lámina completa '{sl.id}': abajo no se vería "
                                "(usa video completa o ninguno, o di cuál es «laminas.reposo»).")
            source, src, moment = m.path, m.src + (a - m.f0) / fps * m.speed, mi
        elif not full and bottom:
            if "tramos" in bottom:
                sp = next(s for s in spans if s.f0 <= a < s.f1)
                source, src, span = sp.source, sp.src + (a - sp.f0) / fps * sp.speed, sp.item
            else:
                at = a
                for source, src, speed, n in playlist.take(b - a):
                    pieces.append(Piece(at, at + n, sl.id, skip + at - a, full, source, src, None, None))
                    pieces[-1].window = b - at if at == a else 0
                    used[source] = max(used.get(source, 0.0), src + n / fps * speed)
                    at += n
                continue
        pieces.append(Piece(a, b, sl.id, skip, full, source, src, moment, span, window=b - a))

    for i in playlist.items if playlist else []:
        key, end = i["source"], i.get("hasta")
        has = durations[key] if end is None else min(durations[key], float(end))
        if used.get(key, 0.0) > has + SPAN_TOLERANCE_S:
            raise SpecError(f"abajo: el video necesita {used[key]:.2f} s de '{key}' y dura {has:.2f} s.")

    if transition:
        whole = lambda p: (p.slide, p.moment if p.source else None)      # what fills the canvas
        for prev, p in zip(pieces, pieces[1:]):
            if not p.window or p.window < F(float(transition.get("minimo") or 0)):
                continue
            if prev.full != p.full:
                p.transition = transition["entrada" if p.full else "salida"]
            elif p.full and whole(prev) != whole(p):
                p.transition = transition.get("entre")

    out_voice: list[dict] = []
    for v in voices:
        marks = [v.start] + [m.at for m in ms if v.start + 1e-3 < m.at < v.end - 1e-3] + [v.end]
        for a, b in zip(marks, marks[1:]):
            at = a + sum(m.dur for m in ms if m.at <= a + 1e-3)
            out_voice.append({"path": v.path, "src0": a - v.start, "src1": b - v.start, "at": at})

    return Timeline(fps, total, slides, pieces, ms, out_voice, used)


def music_plan(durations: list[float], total: float, cross: float, loop: bool = True) -> list[int]:
    """Indices of the tracks to chain (crossfaded `cross` s) until they cover `total`."""
    if not durations:
        return []
    out, length, i = [], 0.0, 0
    while length < total:
        d = durations[i % len(durations)]
        if d <= cross + 0.1:
            raise SpecError("Una pista de música dura menos que el cruce.")
        length += d - (cross if out else 0.0)
        out.append(i % len(durations))
        i += 1
        if not loop and i == len(durations):
            break
    return out


def describe(tl: Timeline) -> str:
    """The timeline in text (what --check prints)."""
    fps = tl.fps
    name = lambda p: p.replace("\\", "/").split("/")[-1]
    t = lambda f: f"{int(f / fps // 60)}:{f / fps % 60:05.2f}"
    lines = [f"total {t(tl.total_frames)} ({tl.total:.3f} s, {tl.total_frames} cuadros a {fps} fps)"]
    for p in tl.pieces:
        bottom = f"{name(p.source)} @{p.src:.2f}" if p.source else "COMPLETA" if p.full else "—"
        extra = (f"  (lámina +{p.slide_offset / fps:.2f}s)" if p.slide_offset else "") + \
                (f"  [momento {p.moment + 1}]" if p.moment is not None else "") + \
                (f"  ~{p.transition}" if p.transition else "")
        lines.append(f"  {t(p.f0)}-{t(p.f1)}  {p.slide:<24} {bottom}{extra}")
    for k, m in enumerate(tl.moments):
        lines.append(f"  momento {k + 1}: {t(m.f0)}-{t(m.f1)} {name(m.path)} desde {m.src:.2f} ({m.video})")
    for k, s in sorted(tl.used.items()):
        lines.append(f"  fuente '{k}': usada hasta el segundo {s:.2f}")
    return "\n".join(lines)
