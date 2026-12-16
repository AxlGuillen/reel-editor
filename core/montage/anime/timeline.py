"""Pure time math of a narrated anime edit: blocks (voice / original audio) → shots in
whole frames → segments cut at the scene changes → text and music intervals.

The person (or Claude) chooses WHICH shot goes where; every time is computed from the
length of the voice files. Times of a source are seconds of that file.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.montage.timeline import SpecError

FPS = 24000 / 1001
FPS_TEXT = "24000/1001"
MIN_SHOT_S = 0.3
SPLIT_S = 5.5              # a longer segment changes framing half way («every change is a cut»)
SNAP_S = 0.15              # a scene change this close to the end of the shot is ignored
ORIG_SHARE_MAX = 0.30      # the voice rules: at least 70 %


def seconds(value) -> float:
    """12.5 · "17:47" · "1:02:03.5" → seconds."""
    if isinstance(value, (int, float)):
        return float(value)
    try:
        parts = [float(p) for p in str(value).strip().split(":")]
    except ValueError:
        raise SpecError(f"Tiempo no válido: {value!r}.")
    if not 1 <= len(parts) <= 3:
        raise SpecError(f"Tiempo no válido: {value!r}.")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def ref(value, sources: list[str], default: str | None = None) -> tuple[str, float]:
    """"e53 17:47" → ("e53", 1067.0); the source can be left out if it is the default one
    (the only source, or the one of the previous time of the same block)."""
    text = str(value).strip()
    if " " in text:
        key, when = text.rsplit(" ", 1)
    else:
        key, when = default or (sources[0] if len(sources) == 1 else None), text
    if key not in sources:
        raise SpecError(f"Toma {value!r}: di la fuente ({', '.join(sources)}).")
    return key, seconds(when)


@dataclass
class Shot:
    """A span of the cut. `src` is where its AUDIO comes from, `vsrc` where its picture does."""
    source: str
    src: float
    vsource: str
    vsrc: float
    frames: int
    role: str                   # "bg" (under the voice) | "orig"
    f0: int = 0
    framing: str | None = None
    focus: float | None = None
    bw: bool = False


@dataclass
class Segment:
    """One render: the picture of a shot inside one scene, with one framing."""
    source: str
    src: float
    f0: int
    frames: int
    framing: str                # "A" full vertical · "B" base · "C" whole 16:9
    focus: float
    bw: bool = False


@dataclass
class Cut:
    shots: list[Shot]
    voices: list[tuple[str, float]]          # (voice key, second of the timeline)
    origs: list[tuple[float, float]]
    total_frames: int

    @property
    def total(self) -> float:
        return self.total_frames / FPS


def build(blocks: list[dict], sources: list[str], voice_dur: dict[str, float], lead: float = 0.15,
          pad: float = 0.30) -> Cut:
    """blocks: {"voz", "tomas": [[ref, until?] | {"toma","hasta",…}], "colchon"?, "desemboca"?}
    or {"original": [from, to], "imagen": [[ref, seconds?]]?, …}."""
    shots: list[Shot] = []
    voices: list[tuple[str, float]] = []
    origs: list[tuple[float, float]] = []
    cursor = 0

    def add(source, src, secs, role, vsource=None, vsrc=None, **look):
        nonlocal cursor
        n = max(1, round(secs * FPS))
        shots.append(Shot(source, src, vsource or source, src if vsrc is None else vsrc, n, role,
                          f0=cursor, **look))
        cursor += n

    def looks(d: dict) -> dict:
        f = d.get("encuadre")
        if f not in (None, "A", "B", "C"):
            raise SpecError(f"encuadre: A, B o C (no {f!r}).")
        return {"framing": f, "focus": d.get("foco"), "bw": bool(d.get("bn"))}

    last_source = None
    for k, b in enumerate(blocks):
        where = f"bloque {k + 1}"
        if "original" in b:
            a, z = b["original"]
            source, t0 = ref(a, sources, last_source)
            _, t1 = ref(z, sources, source)
            if t1 <= t0:
                raise SpecError(f"{where}: el original termina antes de empezar.")
            last_source = source
            start = cursor / FPS
            if b.get("imagen"):
                used = 0.0
                for item in b["imagen"]:
                    item = item if isinstance(item, dict) else dict(zip(("toma", "dur"), item))
                    vsource, vsrc = ref(item["toma"], sources, source)
                    d = (t1 - t0) - used if item.get("dur") is None else float(item["dur"])
                    if d <= 0:
                        raise SpecError(f"{where}: «imagen» pide más de lo que dura el original.")
                    add(source, t0 + used, d, "orig", vsource, vsrc, **looks({**b, **item}))
                    used += d
            else:
                add(source, t0, t1 - t0, "orig", **looks(b))
            origs.append((start, cursor / FPS))
            continue
        if "voz" not in b:
            raise SpecError(f"{where}: necesita «voz» u «original».")
        name = b["voz"]
        if name not in voice_dur:
            raise SpecError(f"{where}: no hay voz '{name}'.")
        length = lead + voice_dur[name] + float(b.get("colchon", pad))
        voices.append((name, cursor / FPS + lead))
        # «desemboca»: the last seconds of this block show what comes right before the next original.
        tail, target = float(b.get("desemboca", 0.0)), None
        if tail:
            nxt = blocks[k + 1] if k + 1 < len(blocks) else {}
            if "original" not in nxt:
                raise SpecError(f"{where}: «desemboca» necesita un original después.")
            target = ref(nxt["original"][0], sources, last_source)
        rest, prev = length - tail, 0.0
        takes = b.get("tomas") or []
        if not takes:
            raise SpecError(f"{where} ({name}): sin tomas.")
        for j, item in enumerate(takes):
            item = item if isinstance(item, dict) else dict(zip(("toma", "hasta"), item))
            source, at = ref(item["toma"], sources, last_source)
            last_source = source
            until = item.get("hasta")
            if (until is None) != (j == len(takes) - 1):
                raise SpecError(f"{where} ({name}): todas las tomas llevan «hasta» menos la última.")
            end = rest if until is None else float(until) + lead
            d = end - prev
            if d <= MIN_SHOT_S or end > rest + 1e-6:
                raise SpecError(f"{where} ({name}): la toma {j + 1} dura {d:.2f} s (la voz con su colchón "
                                f"llega a {rest:.2f} s).")
            add(source, at, d, "bg", **looks(item))
            prev = end
        if tail:
            source, at = target
            if at - tail < 0:
                raise SpecError(f"{where}: «desemboca» empieza antes del segundo 0.")
            add(source, at - tail, tail, "bg")
    if not shots:
        raise SpecError("No hay bloques.")
    return Cut(shots, voices, origs, cursor)


# -- scenes -----------------------------------------------------------------------
def scene_at(scenes: list[dict], second: float) -> dict | None:
    for p in scenes:
        if p["start"] <= second + 0.05 < p["end"]:
            return p
    return None


def scene_report(cut: Cut, scenes: dict[str, list[dict]]) -> tuple[list[str], list[str]]:
    """(warnings of shots that run past their scene, shots repeating a scene)."""
    warnings, used = [], {}
    for s in cut.shots:
        if s.role != "bg":
            continue
        p = scene_at(scenes.get(s.vsource, []), s.vsrc)
        if not p:
            continue
        d = s.frames / FPS
        if s.vsrc + d > p["end"] + 0.05:
            warnings.append(f"{s.vsource} {clock(s.vsrc)}: {d:.2f} s pasa del plano {p['id']} "
                            f"(le quedan {p['end'] - s.vsrc:.2f} s)")
        used.setdefault((s.vsource, p["id"]), []).append(s.vsrc)
    repeated = [f"{k[0]} plano {k[1]}: {', '.join(clock(t) for t in v)}" for k, v in used.items() if len(v) > 1]
    return warnings, repeated


def segments(cut: Cut, scenes: dict[str, list[dict]], framings: list[dict] | None = None,
             split: float = SPLIT_S) -> list[Segment]:
    """Cuts every shot at the scene changes and gives each piece its framing. framings:
    [{"fuente","desde","hasta","encuadre","foco"}] by time of the source (the latest wins)."""
    ordered = sorted(framings or [], key=lambda x: -x["desde"])

    def style(shot: Shot, second: float) -> tuple[str, float]:
        framing, focus = "B", 0.5
        for f in ordered:
            if f["fuente"] == shot.vsource and f["desde"] - 0.05 <= second < f["hasta"]:
                framing, focus = f.get("encuadre", "B"), float(f.get("foco", 0.5))
                break
        return shot.framing or framing, focus if shot.focus is None else float(shot.focus)

    out: list[Segment] = []
    for shot in cut.shots:
        start, end = shot.vsrc, shot.vsrc + shot.frames / FPS
        marks, cur = [start], start
        while cur < end - 0.04:
            p = scene_at(scenes.get(shot.vsource, []), cur)
            z = min(end, p["end"]) if p else end
            if end - z < SNAP_S:
                z = end
            marks.append(z)
            cur = z
        for a, z in zip(marks, marks[1:]):
            framing, focus = style(shot, a)
            other = "B" if framing == "C" else "C"
            parts = [framing, other] if split and framing != "A" and z - a > split else [framing]
            n = len(parts)
            for j, fr in enumerate(parts):
                x, y = a + (z - a) * j / n, a + (z - a) * (j + 1) / n
                f0 = round((x - shot.vsrc) * FPS)
                f1 = min(shot.frames, round((y - shot.vsrc) * FPS))
                if y >= end - 1e-6:
                    f1 = shot.frames
                if f1 > f0:
                    out.append(Segment(shot.vsource, x, shot.f0 + f0, f1 - f0, fr, focus, shot.bw))
    if sum(s.frames for s in out) != cut.total_frames:
        raise SpecError(f"Los segmentos suman {sum(s.frames for s in out)} cuadros y el corte tiene "
                        f"{cut.total_frames}.")
    return out


# -- subtitles of the original audio ------------------------------------------------
def orig_events(cut: Cut, subs: dict[str, list[tuple[float, float, str]]]) -> list[tuple[float, float, str]]:
    """subs: {source: [(from, to, text)]} in source time → [(t0, t1, text)] on the timeline."""
    out = []
    for s in cut.shots:
        if s.role != "orig":
            continue
        t0, d, T0 = s.src, s.frames / FPS, s.f0 / FPS
        for a, z, text in subs.get(s.source, []):
            if z > t0 and a < t0 + d:
                out.append((T0 + max(a, t0) - t0, T0 + min(z, t0 + d) - t0, text))
    return out


# -- subtitles of the narration -------------------------------------------------------
DANGLING = {"de", "la", "el", "que", "y", "a", "en", "con", "por", "su", "sus", "un", "una", "lo", "se", "le",
            "no", "al", "del", "los", "las", "te", "tu", "mi", "es", "ni", "para", "como", "ese", "esa", "me"}
STARTERS = {"que", "y", "ni", "el", "cuando", "para", "porque", "por", "con", "como", "a", "de", "se"}


def _cost(g: list[dict]) -> float:
    length = len(" ".join(x["t"] for x in g))
    c = (length - 19) ** 2 / 10 + (400 if length > 28 else 0)
    if g[-1]["e"] - g[0]["s"] < 0.6:
        c += 150
    if g[-1]["t"].lower() in DANGLING:
        c += 300
    if len(g) == 1 and len(g[0]["t"]) < 7:
        c += 120
    return c


def split_sentence(ws: list[dict]) -> list[list[dict]]:
    """Even groups (DP): no dangling ending, no lonely word."""
    n = len(ws)
    best, cut = [0.0] + [1e18] * n, [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(max(0, j - 6), j):
            c = best[i] + _cost(ws[i:j]) + (0 if j == n or ws[j]["t"].lower() not in STARTERS else -15)
            if c < best[j]:
                best[j], cut[j] = c, i
    out, j = [], n
    while j > 0:
        out.append(ws[cut[j]:j])
        j = cut[j]
    return out[::-1]


def phrases(words: list[dict], fixes: dict[str, str] | None = None,
            phrase_fixes: list[list[str]] | None = None) -> list[list[dict]]:
    """Whisper's words ({w,s,e}) → the groups shown on screen. «·» in a fix joins two words
    so they are never split."""
    fixes = fixes or {}
    ws = [dict(w) for w in words]
    norm = lambda x: x.strip().rstrip(".,;:")
    for a, b in phrase_fixes or []:
        ta, tb = a.split(), b.split()
        for i in range(len(ws) - len(ta) + 1):
            if [norm(w["w"]) for w in ws[i:i + len(ta)]] == [norm(x) for x in ta]:
                end = ws[i + len(ta) - 1]["w"].strip()
                punct = end[len(norm(end)):]
                for j in range(len(ta)):
                    ws[i + j]["w"] = tb[j] if j < len(tb) else ""
                ws[i + len(tb) - 1]["w"] += punct
    sentences, cur = [], []
    for w in ws:
        raw = w["w"].strip()
        n = raw.rstrip(".,;:")
        text = (fixes.get(n, n) + raw[len(n):] if n else raw).replace("·", " ")
        if not text:
            continue
        clean = text.rstrip(".,;:")
        cur.append({"t": clean, "s": w["s"], "e": w["e"]})
        if text != clean or text.endswith("?"):
            sentences.append(cur)
            cur = []
    if cur:
        sentences.append(cur)
    return [g for s in sentences for g in split_sentence(s)]


def voice_events(voices: list[tuple[str, float]], words: dict[str, list[dict]], fixes=None,
                 phrase_fixes=None) -> list[tuple[float, float, str]]:
    out = []
    for name, start in voices:
        groups = phrases(words[name], fixes, phrase_fixes)
        for i, g in enumerate(groups):
            a, z = start + g[0]["s"], start + g[-1]["e"] + 0.35
            if i + 1 < len(groups):
                z = min(z, start + groups[i + 1][0]["s"])
            out.append((a, z, " ".join(x["t"] for x in g)))
    return out


# -- music -----------------------------------------------------------------------------
def music_holes(origs: list[tuple[float, float]], total: float, length: float,
                cover: bool = True) -> list[tuple[float, float, float]]:
    """[(t0, t1, second of the piece)]: the music stops during the originals (it does not
    advance) and the last stretch jumps so the end of the piece falls on the end.
    cover: a piece shorter than the video jumps back instead of going silent (the jump falls
    on an original, where the music is paused). cover=False is what the old scripts did."""
    holes, c0 = [], 0.0
    for a, b in origs:
        if a > c0:
            holes.append((c0, a))
        c0 = b
    if total > c0:
        holes.append((c0, total))
    out, pos = [], 0.0
    for k, (a, b) in enumerate(holes):
        if k == len(holes) - 1:
            pos = max(pos, length - (b - a) - 0.3)
        if cover and pos + (b - a) > length:
            pos = max(0.0, length - (b - a) - 0.3) if k == len(holes) - 1 else 0.0
        out.append((a, b, pos))
        pos += b - a
    return out


# -- checks ------------------------------------------------------------------------------
def rule_warnings(blocks: list[dict], cut: Cut) -> list[str]:
    out = []
    orig = sum(b - a for a, b in cut.origs)
    if cut.total and orig / cut.total > ORIG_SHARE_MAX:
        out.append(f"la voz va en el {100 - 100 * orig / cut.total:.0f} % (la regla pide al menos 70 %)")
    if any("original" in a and "original" in b for a, b in zip(blocks, blocks[1:])):
        out.append("hay dos audios originales seguidos")
    return out


def clock(second: float) -> str:
    h, rest = divmod(second, 3600)
    m, s = divmod(rest, 60)
    return (f"{int(h)}:{int(m):02d}:" if h else f"{int(m)}:") + f"{s:04.1f}"


def describe(cut: Cut, segs: list[Segment]) -> str:
    lines = [f"total {clock(cut.total)} ({cut.total:.3f} s, {cut.total_frames} cuadros a {FPS_TEXT})",
             f"{len(cut.shots)} tomas, {len(segs)} segmentos ({sum(s.framing == 'C' for s in segs)} en C, "
             f"{sum(s.framing == 'A' for s in segs)} en A), {len(cut.origs)} audios originales"]
    for s in cut.shots:
        audio = f"  (audio {s.source} {clock(s.src)})" if (s.vsource, s.vsrc) != (s.source, s.src) else ""
        lines.append(f"  {clock(s.f0 / FPS):>8} {s.frames / FPS:5.2f}s {s.role:<4} {s.vsource} {clock(s.vsrc)}{audio}")
    return "\n".join(lines)
