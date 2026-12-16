"""Numbers of the JSON that may change over time: a fixed value or keyframes
[[second, value], ...] (seconds from the start of the clip, linear between them;
a third element "suave" eases into that keyframe and "fijo" jumps to it).
Pure: each one can be evaluated here or written as an FFmpeg expression."""
from __future__ import annotations

from core.montage.timeline import SpecError

EASES = ("lineal", "suave", "fijo")
NOTES: list[str] = []          # odd values that were replaced; the loader turns them into warnings


def choice(value, options, default, what: str):
    """An odd value is a warning, not an error: the video still mounts with the default."""
    if value in options:
        return value
    NOTES.append(f"{what}: {value!r} no existe ({', '.join(map(str, options))}); se usa {default!r}")
    return default


def take_notes() -> list[str]:
    out = list(dict.fromkeys(NOTES))
    NOTES.clear()
    return out


def factor(v) -> float:
    """Volume: 0.5 (factor) or "-6dB" → factor."""
    if isinstance(v, str):
        text = v.strip().lower()
        try:
            return 10 ** (float(text[:-2]) / 20) if text.endswith("db") else float(text)
        except ValueError:
            raise SpecError(f"Volumen no válido: {v!r} (un factor como 0.5, o \"-6dB\").")
    return float(v)


def parse(v, conv=float):
    """→ a number, or a sorted list of (second, value, ease)."""
    try:
        if not isinstance(v, (list, tuple)):
            return conv(v)
        keys = sorted(((float(k[0]), conv(k[1]), choice(k[2], EASES, "lineal", "fotograma clave") if len(k) > 2
                        else "lineal") for k in v), key=lambda k: k[0])
    except (TypeError, ValueError, IndexError) as exc:
        if isinstance(exc, SpecError):
            raise
        raise SpecError(f"Valor no válido: {v!r} (un número o [[segundo, valor], ...]).")
    if not keys:
        raise SpecError("Una lista de fotogramas clave vacía.")
    return keys[0][1] if len(keys) == 1 else keys


def animated(v) -> bool:
    return isinstance(v, list)


def shift(v, delta: float):
    """The same value plus `delta`."""
    return [(t, x + delta, e) for t, x, e in v] if animated(v) else v + delta


def top(v) -> float:
    return max(x for _, x, _ in v) if animated(v) else v


def _progress(t: float, a: float, b: float, ease: str) -> float:
    if ease == "fijo" or b <= a:
        return 1.0 if t >= b - 1e-9 else 0.0
    p = min(max((t - a) / (b - a), 0.0), 1.0)
    return p * p * (3 - 2 * p) if ease == "suave" else p


def at(v, t: float) -> float:
    if not animated(v):
        return v
    return v[0][1] + sum((y - x) * _progress(t, a, b, e) for (a, x, _), (b, y, e) in zip(v, v[1:]))


def num(x: float) -> str:
    return f"{x:.6f}".rstrip("0").rstrip(".") if "." in f"{x:.6f}" else f"{x:g}"


def expr(v, t: str = "t", offset: float = 0.0) -> str:
    """FFmpeg expression of the value; `t` is the filter's time variable and `offset` the
    second of the clip at t = 0."""
    if not animated(v):
        return num(v)
    now = f"({t}+{num(offset)})" if abs(offset) > 1e-9 else t
    out = num(v[0][1])
    for (a, x, _), (b, y, ease) in zip(v, v[1:]):
        if y == x:
            continue
        if ease == "fijo" or b <= a:
            p = f"gte({now},{num(b)})"
        else:
            p = f"clip(({now}-{num(a)})/{num(b - a)},0,1)"
            if ease == "suave":
                p = f"{p}*{p}*(3-2*{p})"
        out += f"+({num(y - x)})*{p}"
    return f"({out})"
