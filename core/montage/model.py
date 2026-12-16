"""What every JSON becomes before rendering: a canvas with visual clips (video, image,
text) in layers, and sounds. The templates (band, anime) and the `pistas` section all
produce this; picture.py and sound.py only know this.

Times here are FINAL: frames for the picture, seconds for the sound. A value that may be
animated is whatever values.parse returns.
"""
from __future__ import annotations

from dataclasses import dataclass, field

MASTER = {"lufs": -20.0, "tp": -1.5, "lra": 11, "bitrate": "192k"}
ENCODE = {"calidad": 18, "preset": "p4", "extra": ["-rc", "vbr", "-b:v", "0"]}
PREVIEW = {"ancho": 540, "fps": 30, "mb": 30, "crf": 27}


@dataclass
class Clip:
    path: str
    f0: int
    f1: int
    w: int
    h: int
    x: object = 0.0                    # of its box's corner; animated
    y: object = 0.0
    kind: str = "video"                # "video" | "imagen" (a text is an image already drawn)
    layer: float = 0
    name: str = ""
    src: float = 0.0                   # second of the source at f0
    speed: float = 1.0
    freeze: float | None = None        # from this second of the clip on, the picture holds
    crop: list | None = None           # [w, h, x, y]
    fit: str = "cubrir"                # "cubrir" | "estirar" («contener» is solved into w, h)
    focus: tuple = (0.5, 0.5)          # of the crop and of the zoom; animated
    geometry: str | None = None        # raw chain that replaces crop + fit
    filter: str | None = None          # raw chain after them
    opacity: object = 1.0
    scale: object = 1.0                # size of the whole clip on the canvas, from its center
    zoom: object = 1.0                 # into the picture, inside its box
    radius: int = 0
    border: tuple | None = None        # (width, color)
    enter: tuple | None = None         # (kind, frames)
    leave: tuple | None = None
    alpha: bool = False                # the file has transparency
    blend: str = "normal"              # "diferencia": the image is a mask that inverts what is below
    exact: bool = False                # seek to `src` itself: for cuts chosen by eye on the source, not on a grid

    @property
    def frames(self) -> int:
        return self.f1 - self.f0

    def solid(self) -> bool:
        """Opaque and still: hides whatever is under its box."""
        return (self.blend == "normal" and not self.alpha and self.opacity == 1.0 and self.scale == 1.0
                and not self.radius and not self.enter and not self.leave
                and not isinstance(self.x, list) and not isinstance(self.y, list))


@dataclass
class Sound:
    path: str
    start: float                       # final second
    dur: float                         # on the timeline
    track: str = ""                    # who it is, for the ducking of the others
    src: float = 0.0
    speed: float = 1.0
    stream: str = "0:a:0"
    volume: object = 1.0               # animated, seconds from its start
    fader: object = 1.0                # of its whole track: animated, FINAL seconds
    envelope: object = 1.0             # fades of its whole track, 0 to 1: FINAL seconds
    fade_in: float = 0.0
    fade_out: float = 0.0
    curve: str = "tri"
    level: dict | None = None          # {"lufs", "modo": "ganancia"|"loudnorm", "tp", "lra", "max", "desde"}
    filter: str | None = None
    duck: list = field(default_factory=list)       # [{"con", "factor", "rampa", "rangos", "umbral"}]
    dips: list = field(default_factory=list)       # [(from, to, what is left)]: seconds from its start
    limit: float | None = None         # nothing above this peak, after the volume

    @property
    def end(self) -> float:
        return self.start + self.dur


@dataclass
class Piece:
    """An interval with the same videos on screen: one FFmpeg render."""
    f0: int
    f1: int
    clips: list[Clip]                  # bottom to top
    change: tuple | None = None        # (kind, frames, first frame) of the canvas transition it is in

    @property
    def frames(self) -> int:
        return self.f1 - self.f0


@dataclass
class Project:
    name: str
    work: str
    out: str
    preview: str
    fps: str                           # "60", "24000/1001"
    total_frames: int
    width: int = 1080
    height: int = 1920
    background: str = "black"
    clips: list[Clip] = field(default_factory=list)
    sounds: list[Sound] = field(default_factory=list)
    changes: dict[int, tuple] = field(default_factory=dict)      # {frame: (xfade kind, frames)} of the whole canvas
    master: dict = field(default_factory=lambda: dict(MASTER))
    sections: list = field(default_factory=list)  # [(from, to, master overrides)]: each with its own loudness pass
    encode: dict = field(default_factory=lambda: dict(ENCODE))
    preview_cfg: dict = field(default_factory=lambda: dict(PREVIEW))
    warnings: list[str] = field(default_factory=list)
    qa: dict = field(default_factory=dict)
    frozen_ok: list = field(default_factory=list)                # final seconds
    qa_zone: list | None = None                                  # [w, h, x, y]

    @property
    def rate(self) -> float:
        return rate(self.fps)

    @property
    def total(self) -> float:
        return self.total_frames / self.rate


def rate(fps: str) -> float:
    num, _, den = str(fps).partition("/")
    return float(num) / float(den or 1)


def pieces(p: Project) -> list[Piece]:
    """Cuts the timeline where a video starts or ends (images and texts come and go inside
    a piece) and drops what is completely hidden."""
    cuts = {0, p.total_frames} | {f for f in p.changes if 0 < f < p.total_frames}
    for c in p.clips:
        if c.kind == "video":
            cuts |= {min(max(f, 0), p.total_frames) for f in (c.f0, c.f1)}
    marks = sorted(cuts)
    layers = sorted(p.clips, key=lambda c: c.layer)
    out = []
    for a, b in zip(marks, marks[1:]):
        seen = []
        for c in reversed(layers):
            if c.f0 >= b or c.f1 <= a:
                continue
            seen.append(c)
            if (c.solid() and c.f0 <= a and c.f1 >= b and c.x <= 0 and c.y <= 0
                    and c.x + c.w >= p.width and c.y + c.h >= p.height):
                break
        change = None
        for f, (kind, frames) in p.changes.items():
            if f > 0 and f <= a < f + frames:
                change = (kind, frames, f)
        out.append(Piece(a, b, seen[::-1], change))
    return out


# -- ducking -----------------------------------------------------------------
def merge(windows: list[tuple[float, float]], gap: float = 0.01) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(w) for w in out]


def duck_windows(s: Sound, sounds: list[Sound], listen=None) -> list[tuple]:
    """[(from, to, what is left of the volume, ramp down, ramp up)] for a sound, in final time.
    listen(sound, threshold) → windows where it really sounds, for the rules with «umbral»."""
    out = [(s.start + a, s.start + b, left, 0.001, 0.001) for a, b, left in s.dips if b > 0 and a < s.dur]
    for rule in s.duck:
        ramp = rule.get("rampa", 0.4)
        down, up = ramp if isinstance(ramp, (list, tuple)) else (ramp, ramp)
        windows = [tuple(r) for r in rule.get("rangos", [])]
        heard = []
        for other in sounds:
            if other.track in rule.get("con", []) and other.track != s.track:
                if rule.get("umbral") is not None and listen:
                    heard += listen(other, float(rule["umbral"]))
                else:
                    heard.append((other.start, other.end))
        windows += merge(heard, down + up if rule.get("umbral") is not None else 0.01)
        out += [(a, b, rule["factor"], max(down, 0.001), max(up, 0.001)) for a, b in sorted(windows)
                if b + up > s.start and a - down < s.end]
    return out


def duck_expr(windows: list[tuple], offset: float) -> str:
    """Multipliers of the volume, with `t` starting at final second `offset`."""
    return "".join(f"*(1-{1 - left:g}*clip(min((t-{a - down - offset:.4f})/{down:g},({b + up - offset:.4f}-t)/{up:g}),0,1))"
                   for a, b, left, down, up in windows)
