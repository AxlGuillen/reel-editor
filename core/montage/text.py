"""Draws a text into a PNG once; from there on it is one more image clip, with everything an
image can do (keyframes, opacity, transitions)."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont

import config
from core.montage.timeline import SpecError

STYLE = {
    "letra": "Poppins-ExtraBold.ttf", "tam": 60, "color": "white", "alinear": "centro",
    "ancho_max": 980,                 # wraps in even rows; null: only where the text has \n
    "interlinea": 1.15,               # × tam between baselines
    "separacion": None,               # px between the INK of the rows, instead of interlinea
    "mayusculas": False,
    "contorno": None,                 # {"ancho", "color"}
    "sombra": None,                   # {"color", "opacidad", "difuso", "dilatar", "fuerza", "dx", "dy"}
    "caja": None,                     # {"color", "margen": [x, y], "radio", "ancho", "alto"}
    "mezcla": "normal",               # "diferencia": inverts what is under it
}
SHADOW = {"color": "black", "opacidad": 0.6, "difuso": 12, "dilatar": 9, "fuerza": 1.6, "dx": 0, "dy": 0}
BOX = {"color": "#000000b0", "margen": [24, 14], "radio": 0, "ancho": None, "alto": None}


@dataclass
class Drawn:
    """One PNG: w×h, with the text block (what is positioned) at (ox, oy), bw×bh."""
    path: str
    w: int
    h: int
    ox: int
    oy: int
    bw: int
    bh: int
    blend: str = "normal"


def color(value, opacity: float = 1.0) -> tuple:
    """"#rrggbb", "#rrggbbaa", "white"… or "0xrrggbb@0.85" (FFmpeg's way) → RGBA."""
    text, _, alpha = str(value).partition("@")
    if text.lower().startswith("0x"):
        text = "#" + text[2:]
    try:
        rgba = ImageColor.getcolor(text, "RGBA")
        return (*rgba[:3], round(rgba[3] * (float(alpha) if alpha else 1.0) * opacity))
    except ValueError:
        raise SpecError(f"Color no válido: {value!r}.")


def font_path(name: str) -> str:
    for p in (name, os.path.join(config.FONTS_FOLDER, name), os.path.join(r"C:\Windows\Fonts", name)):
        if os.path.isfile(p):
            return p
    raise SpecError(f"Falta la letra: {name} (ruta, assets/fonts o C:\\Windows\\Fonts).")


def wrap(text: str, font, width: int | None) -> list[str]:
    """Rows of at most `width`, as few as possible and of similar length."""
    out = []
    for line in text.split("\n"):
        words = line.split()
        size = lambda ws: font.getbbox(" ".join(ws))[2]
        if not width or len(words) < 2 or size(words) <= width:
            out.append(line)
            continue
        # Two rows: the most even split; on a tie the short one goes first («la ambición / de los hombres»).
        k = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
        if size(words[:k]) <= width and size(words[k:]) <= width:
            out += [" ".join(words[:k]), " ".join(words[k:])]
            continue
        for rows in range(2, len(words) + 1):
            # Narrowest limit (in characters) that fits in `rows` rows.
            for limit in range(len(line) // rows, len(line) + 1):
                got, cur = [], []
                for w in words:
                    if cur and len(" ".join([*cur, w])) > limit:
                        got.append(cur)
                        cur = []
                    cur.append(w)
                got.append(cur)
                if len(got) <= rows:
                    break
            if all(size(g) <= width or len(g) == 1 for g in got):
                break
        out += [" ".join(g) for g in got]
    return out


def _even(n: int) -> int:
    return n + n % 2


def draw(text: str, style: dict, folder: str) -> list[Drawn]:
    """The layers of a text, bottom to top: one PNG, or shadow + mask when it blends by difference."""
    st = {**STYLE, **style}
    shadow = {**SHADOW, **(st["sombra"] if isinstance(st["sombra"], dict) else {})} if st["sombra"] else None
    box = {**BOX, **(st["caja"] if isinstance(st["caja"], dict) else {})} if st["caja"] else None
    stroke = {"ancho": 6, "color": "black", **(st["contorno"] if isinstance(st["contorno"], dict) else {})} \
        if st["contorno"] else None
    path = font_path(st["letra"])
    font = ImageFont.truetype(path, int(st["tam"]))
    rows = wrap(str(text).upper() if st["mayusculas"] else str(text), font, st["ancho_max"])

    # Where each row goes inside the block (its ink).
    inks = [font.getbbox(r) if r.strip() else (0, 0, 0, 0) for r in rows]
    tw = max(1, max(b[2] - b[0] for b in inks))
    if st["separacion"] is not None:
        tops, y = [], 0
        for b in inks:
            tops.append(y - b[1])
            y += b[3] - b[1] + int(st["separacion"])
        th = y - int(st["separacion"])
    else:
        step = round(st["tam"] * st["interlinea"])
        first = inks[0][1]
        tops = [k * step - first for k in range(len(rows))]
        th = (len(rows) - 1) * step + inks[-1][3] - first
    th = max(1, th)
    mx, my = box["margen"] if box else (0, 0)
    bw, bh = (tw + 2 * mx, th + 2 * my)
    if box:
        bw, bh = int(box["ancho"] or bw), int(box["alto"] or bh)
    grow = (stroke["ancho"] if stroke else 0)
    if shadow:
        grow += 3 * shadow["difuso"] + shadow["dilatar"] + max(abs(shadow["dx"]), abs(shadow["dy"]))
    pad = _even(grow + 2)
    w, h = _even(bw + 2 * pad), _even(bh + 2 * pad)

    key = hashlib.sha1(json.dumps([text, st, shadow, box, stroke, path, rows], sort_keys=True).encode()).hexdigest()[:16]
    os.makedirs(folder, exist_ok=True)
    name = lambda part: os.path.join(folder, f"t_{key}{part}.png")
    diff = st["mezcla"] == "diferencia"
    out = []
    if diff and shadow:
        out.append(Drawn(name("s"), w, h, pad, pad, bw, bh))
    out.append(Drawn(name(""), w, h, pad, pad, bw, bh, "diferencia" if diff else "normal"))
    if all(os.path.isfile(d.path) for d in out):
        return out

    def ink(width: int) -> Image.Image:
        im = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(im)
        for r, b, top in zip(rows, inks, tops):
            free = tw - (b[2] - b[0])
            x = mx + {"izquierda": 0, "derecha": free}.get(st["alinear"], free / 2) - b[0]
            d.text((pad + x, pad + my + top), r, font=font, fill=255, stroke_width=width)
        return im

    mask = ink(0)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    def paint(shape: Image.Image, rgba: tuple) -> None:
        nonlocal im
        layer = Image.new("RGBA", (w, h), (*rgba[:3], 0))
        layer.putalpha(shape.point(lambda v: round(v * rgba[3] / 255)))
        im = Image.alpha_composite(im, layer)

    if shadow:
        soft = ink(stroke["ancho"]) if stroke else mask
        if shadow["dilatar"] > 1:
            soft = soft.filter(ImageFilter.MaxFilter(int(shadow["dilatar"]) // 2 * 2 + 1))
        soft = soft.filter(ImageFilter.GaussianBlur(shadow["difuso"])).point(
            lambda v: min(255, round(v * shadow["fuerza"])))
        soft = ImageChops.offset(soft, int(shadow["dx"]), int(shadow["dy"]))
        paint(soft, color(shadow["color"], shadow["opacidad"]))
        if diff:
            im.save(out[0].path)
    if diff:
        mask.save(out[-1].path)
        return out
    if box:
        shape = Image.new("L", (w, h), 0)
        ImageDraw.Draw(shape).rounded_rectangle((pad, pad, pad + bw - 1, pad + bh - 1), int(box["radio"]), fill=255)
        paint(shape, color(box["color"]))
    if stroke:
        paint(ink(int(stroke["ancho"])), color(stroke["color"]))
    paint(mask, color(st["color"]))
    im.save(out[-1].path)
    return out
