"""Pure time math of the fixed formats: where each part, slide and bottom span goes,
the speed spans of a full play, the music ducking expression and the subtitle
censor. No FFmpeg here (the renderers measure and pass the durations in), so all
of it is unit-tested.
"""
from __future__ import annotations

import re
import unicodedata

import numpy as np


# --- censor --------------------------------------------------------------------------------

def load_words(path: str) -> list[str]:
    try:
        with open(path, encoding="utf-8") as fh:
            return [l.strip().lower() for l in fh if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        return []


def _mask(word: str) -> str:
    return word if len(word) <= 2 else word[0] + "*" * (len(word) - 2) + word[-1]


def swear_pattern(words: list[str]) -> re.Pattern:
    """Whole words, any case, with or without a final s/es."""
    alts = "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))
    return re.compile(rf"(?<![\wáéíóúüñ])((?:{alts})(?:es|s)?)(?![\wáéíóúüñ])", re.I)


def censor(text: str, words: list[str], mask=_mask) -> str:
    """Covers the swear words on screen keeping the first and last letter
    («coño» → «c**o», «Joder» → «J***r»). Matches whole words, any case, with
    or without a final s/es."""
    if not words:
        return text
    return swear_pattern(words).sub(lambda m: mask(m.group(1)), text)


# --- diario ----------------------------------------------------------------------------------

def block_duration(block: dict, voice_dur: float | None) -> float:
    if block["tipo"] == "voz":
        if voice_dur is None:
            raise ValueError("Falta la duración de una parte de voz.")
        return float(voice_dur)
    return float(block["hasta"]) - float(block["desde"])


def diario(blocks: list[dict], voice_durs: dict[int, float], spans: list[dict], cola: float) -> dict:
    """The whole timeline of a diario.

    blocks: the config's `bloques` (voz with its file, momento with clip/desde/hasta),
    voice_durs: {block index: seconds} of each voice part,
    spans: the config's `abajo` (each one starts at `en: [block, offset]` and lasts until
    the next one or the next momento; the momento blocks fill their own window).
    Returns {blocks, total, laminas, abajo} with absolute seconds."""
    t, out_blocks = 0.0, []
    for i, b in enumerate(blocks):
        d = block_duration(b, voice_durs.get(i))
        out_blocks.append({"i": i, "tipo": b["tipo"], "t0": t, "t1": t + d, "dur": d})
        t += d
    total = round(t + cola, 2)

    # band: each slide from its trigger to the next one
    triggers = []
    for i, b in enumerate(blocks):
        for ref, off in b.get("laminas", []):
            triggers.append((round(out_blocks[i]["t0"] + float(off), 2), ref, i))
    triggers.sort(key=lambda x: x[0])
    laminas = []
    for k, (t0, ref, bi) in enumerate(triggers):
        t1 = triggers[k + 1][0] if k + 1 < len(triggers) else total
        laminas.append({"ref": ref, "t0": t0, "t1": t1, "dur": round(t1 - t0, 3), "bloque": bi})

    # bottom: regular spans + the momento windows
    starts = []
    for n, s in enumerate(spans):
        bi, off = s["en"]
        if not 0 <= bi < len(blocks):
            raise ValueError(f"abajo[{n}]: el bloque {bi} no existe.")
        starts.append((round(out_blocks[bi]["t0"] + float(off), 3), "tramo", n))
    for b in out_blocks:
        if b["tipo"] == "momento":
            starts.append((round(b["t0"], 3), "momento", b["i"]))
    starts.sort(key=lambda x: (x[0], x[1] != "momento"))
    if not starts or starts[0][0] > 0.001:
        raise ValueError("El recopilatorio de abajo tiene que arrancar en el segundo 0 (abajo[0].en = [0, 0]).")
    abajo = []
    for k, (t0, kind, idx) in enumerate(starts):
        if kind == "momento":
            b = out_blocks[idx]
            t1 = round(b["t1"], 3)
            src = blocks[idx]
            item = {"kind": "momento", "bloque": idx, "clip": src["clip"], "desde": float(src["desde"])}
        else:
            nxt = starts[k + 1][0] if k + 1 < len(starts) else round(total, 3)
            t1 = nxt
            src = spans[idx]
            item = {"kind": "tramo", "tramo": idx, "clip": src["clip"], "desde": None}
        if abajo and t0 < abajo[-1]["t1"] - 0.001:
            raise ValueError(f"abajo: un tramo empieza en {t0:.2f} s, dentro del momento que va hasta "
                             f"{abajo[-1]['t1']:.2f} s.")
        if abajo and t0 > abajo[-1]["t1"] + 0.001:
            raise ValueError(f"abajo: hay un hueco entre {abajo[-1]['t1']:.2f} y {t0:.2f} s sin video.")
        d = round(t1 - t0, 3)
        if d <= 0:
            raise ValueError(f"abajo: el tramo que empieza en {t0:.2f} s no dura nada.")
        item.update({"t0": t0, "t1": t1, "dur": d})
        if kind == "tramo":
            if src.get("desde") is not None:
                item["desde"] = float(src["desde"])
            elif src.get("hasta_clip") is not None:        # ends exactly where the clip second says (lead-in)
                item["desde"] = round(float(src["hasta_clip"]) - d, 3)
        for key in ("cam", "cat", "credito", "subs", "modo", "zoom", "zooms"):
            if src.get(key) is not None:
                item[key] = src[key]
        abajo.append(item)
    if abajo[-1]["t1"] < total - 0.01:
        raise ValueError("abajo: el recopilatorio termina antes que el video.")
    return {"blocks": out_blocks, "total": total, "laminas": laminas, "abajo": abajo}


def zoom_peaks(db: np.ndarray, dur: float, n: int = 2, length: float = 1.6, sep: float = 3.0,
               step: float = 0.25) -> list[list[float]]:
    """The n loudest moments of a span (shouts, reactions) as [from, to] windows in seconds of
    the span: each one starts 0.5 s before its peak and lasts `length`; peaks closer than `sep`
    to a chosen one, in the first 0.8 s or in the last second are skipped (diario_build.py)."""
    if len(db) < 4:
        return []
    k = np.convolve(db, np.ones(4) / 4, mode="same")
    chosen: list[float] = []
    for i in np.argsort(-k):
        t = i * step
        if t < 0.8 or t > dur - 1.0 or any(abs(t - e) < sep for e in chosen):
            continue
        chosen.append(t)
        if len(chosen) == n:
            break
    return sorted([[float(round(max(0, t - 0.5), 2)), float(round(min(dur, t - 0.5 + length), 2))] for t in chosen])


def peak_window(db: np.ndarray, step: float, length: float, clip_dur: float) -> float:
    """Start of the window of `length` s around the loudest second of a clip
    (RMS in dB every `step` s, smoothed 1 s): the peak at 65 % of the window."""
    if len(db) == 0:
        return 0.0
    k = np.convolve(db, np.ones(4) / 4, mode="same")
    peak = float(np.argmax(k) * step)
    return max(0.0, min(peak - 0.65 * length, clip_dur - length))


# --- top N -------------------------------------------------------------------------------------

def _fill(m: np.ndarray, value: bool, minimum: int) -> None:
    """Runs of `value` shorter than `minimum` steps become `not value` (edges untouched)."""
    n, i = len(m), 0
    while i < n:
        if m[i] == value:
            k = i
            while k < n and m[k] == value:
                k += 1
            if k - i < minimum and i > 0 and k < n:
                m[i:k] = not value
            i = k
        else:
            i += 1


def speed_spans(db: np.ndarray, a: float, b: float, *, step: float = 0.25, pct: float = 80.0,
                fast: float = 3.0, slow: list | None = None, short: float = 16.0) -> list[list[float]]:
    """The full play [a, b] as contiguous [from, to, speed] spans: action (audio peaks,
    with 2 s before and 1.25 s after, plus the `slow` ranges seen by eye, the first
    second and the last 3) at 1×, the rest (walking between kills) at `fast`."""
    if b - a <= short:
        return [[a, b, 1.0]]
    n = len(db)
    if n == 0:
        return [[a, b, 1.0]]
    thr = np.percentile(db, pct)
    m = np.zeros(n, bool)
    for i in np.where(db >= thr)[0]:
        m[max(0, i - int(2.0 / step)): min(n, i + int(1.25 / step) + 1)] = True
    m[: int(1.0 / step)] = True
    for x, y in slow or []:
        m[max(0, int((x - a) / step)): min(n, int((y - a) / step) + 1)] = True
    m[-int(3.0 / step):] = True
    _fill(m, False, int(1.5 / step))
    _fill(m, True, int(0.75 / step))
    out, i = [], 0
    while i < n:
        k = i
        while k < n and m[k] == m[i]:
            k += 1
        out.append([round(a + i * step, 2), round(min(b, a + k * step), 2), 1.0 if m[i] else float(fast)])
        i = k
    out[-1][1] = b
    return out


def retimed(spans: list[list[float]]) -> tuple[float, list[tuple[float, float]]]:
    """(duration after the speed changes, the windows in output seconds that go fast)."""
    t, fast = 0.0, []
    for a, b, v in spans:
        d = (b - a) / v
        if v > 1:
            fast.append((round(t, 3), round(t + d, 3)))
        t += d
    return t, fast


def validate_spans(spans: list[list[float]], a: float, b: float) -> None:
    if not spans:
        raise ValueError("Una jugada no tiene tramos.")
    if abs(spans[0][0] - a) > 0.01 or abs(spans[-1][1] - b) > 0.01:
        raise ValueError(f"Los tramos tienen que cubrir la jugada completa ({a}–{b}).")
    for (x0, x1, v), (y0, _, _) in zip(spans, spans[1:] + [[spans[-1][1], 0, 0]]):
        if x1 <= x0 or v <= 0:
            raise ValueError(f"Tramo inválido: {x0}–{x1} a {v}×.")
        if abs(x1 - y0) > 0.01:
            raise ValueError(f"Los tramos no son contiguos ({x1} → {y0}).")


def top_n_order(n: int) -> list[int]:
    return list(range(n, 0, -1))


# --- music --------------------------------------------------------------------------------------

def duck_expr(vol: float, windows: list[tuple[float, float]], ramp: float = 0.4, factor: float = 0.0) -> str:
    """volume expression of the background music: `vol` everywhere and 0 inside each
    window (a clip with its own audio), with linear ramps of `ramp` s before and after."""
    depth = f"{1 - factor:g}*" if factor else ""              # factor: what is left of `vol` inside a window
    factors = [f"(1-{depth}clip(min((t-{a - ramp:.3f})/{ramp},({b + ramp:.3f}-t)/{ramp}),0,1))" for a, b in windows]
    return f"{vol}" + "".join("*" + f for f in factors)


def duck_value(vol: float, windows: list[tuple[float, float]], ramp: float, t: float) -> float:
    """What duck_expr evaluates to at second t (to test it without FFmpeg)."""
    v = vol
    for a, b in windows:
        v *= 1 - min(max(min((t - (a - ramp)) / ramp, ((b + ramp) - t) / ramp), 0), 1)
    return v


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40] or "x"
