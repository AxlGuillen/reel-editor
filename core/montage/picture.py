"""The picture of a Project: one FFmpeg per piece (cached by what goes into it), joined with
-c copy. A clip is a chain of filters; the chains are stacked from bottom to top."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import pathlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw

import config
from core import ffmpeg_runner
from core.montage import media, text, values
from core.montage.model import Clip, Piece, Project, pieces
from core.montage.tracks import FADES
from modules.formats.render import concat_copy

FFMPEG = [config.FFMPEG_PATH, "-nostdin", "-v", "error", "-y"]
TIMEOUT = 3600
WORKERS = 3                    # the nvenc slots of core/scheduler.py limit them further
# Every source is taken as it is and labelled the same: with mixed labels FFmpeg converts some of
# them, and a file whose label changes half way may change color in the player.
COLOR = "setparams=colorspace={0}:color_primaries={0}:color_trc={0}"
MAX_OVERSAMPLE = 2.0           # a zoomed picture is worked at up to this × its box


def ffrun(cmd: list[str], cwd: str | None = None) -> None:
    ffmpeg_runner.capture(cmd, timeout=TIMEOUT, cwd=cwd)


def digest(data) -> str:
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def encoder(p: Project) -> list[str]:
    e = p.encode
    if e.get("codec"):
        codec = [str(v) for v in e["codec"]]
    elif ffmpeg_runner._nvenc_available():
        codec = ["-c:v", "h264_nvenc", "-preset", e["preset"], *map(str, e["extra"]), "-cq", str(e["calidad"])]
    else:
        codec = ["-c:v", "libx264", "-crf", str(e["calidad"]), "-preset", "veryfast"]
    num, _, den = p.fps.partition("/")
    scale = ["-video_track_timescale", num] if den else []
    return [*codec, "-pix_fmt", "yuv420p", "-r", p.fps, *scale]


def _once(folder: str, name: str, make) -> str:
    """A generated input (mask, command list), named by its content."""
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        make(tmp)
        os.replace(tmp, path)
    return path


def _frame_png(c: Clip, folder: str) -> tuple[str | None, str | None]:
    """(border ring, rounded mask) of a clip, at its size."""
    inner = c.border[0] if c.border else 0
    ring = mask = None
    big = (c.w * 4, c.h * 4)
    if c.border:
        def draw_ring(tmp):
            hole = Image.new("L", big, 255)
            ImageDraw.Draw(hole).rounded_rectangle(
                (inner * 4, inner * 4, big[0] - inner * 4 - 1, big[1] - inner * 4 - 1),
                max(0, c.radius - inner) * 4, fill=0)
            rgba = text.color(c.border[1])
            im = Image.new("RGBA", (c.w, c.h), rgba)
            im.putalpha(hole.resize((c.w, c.h), Image.LANCZOS).point(lambda v: round(v * rgba[3] / 255)))
            im.save(tmp, "PNG")
        ring = _once(folder, f"borde_{digest([c.w, c.h, c.border, c.radius])}.png", draw_ring)
    if c.radius:
        def draw_mask(tmp):
            im = Image.new("L", big, 0)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, big[0] - 1, big[1] - 1), c.radius * 4, fill=255)
            im.resize((c.w, c.h), Image.LANCZOS).save(tmp, "PNG")
        mask = _once(folder, f"mascara_{digest([c.w, c.h, c.radius])}.png", draw_mask)
    return ring, mask


def _is_fade(change: tuple | None) -> bool:
    return bool(change) and change[0] in FADES


def opacity_at(c: Clip, frame: int, rate: float) -> float:
    """Opacity at a frame of the clip, with its fades in."""
    v = values.at(c.opacity, frame / rate)
    if _is_fade(c.enter):
        v *= min(1.0, (frame + 1) / (c.enter[1] + 1))
    if _is_fade(c.leave):
        v *= min(1.0, (c.frames - frame) / (c.leave[1] + 1))
    return min(max(v, 0.0), 1.0)


def private_labels(chain: str, tag: str) -> str:
    """The labels of a raw chain, renamed so two clips can use the same ones."""
    return re.sub(r"\[([A-Za-z_]\w*)\]", lambda m: f"[{tag}{m.group(1)}]", chain)


class Graph:
    """Inputs and filters of one piece."""

    def __init__(self, p: Project, piece: Piece):
        self.p, self.piece, self.folder = p, piece, os.path.join(p.work, "capas")
        self.inputs: list[str] = []
        self.files: list[str] = []
        self.parts: list[str] = []
        self.n = 0

    def add(self, path: str, *before: str) -> int:
        self.inputs += [*before, "-i", path]
        self.files.append(path)
        return len(self.files) - 1

    def label(self) -> str:
        self.n += 1
        return f"_{self.n}"

    def chain(self, source: str, filters: list[str]) -> str:
        out = self.label()
        self.parts.append(f"[{source}]{','.join(f for f in filters if f) or 'null'}[{out}]")
        return out

    # -- one clip -------------------------------------------------------------
    def zoom(self, c: Clip, k: int) -> str:
        """Into the picture with sub-pixel steps (zoompan and crop jump from pixel to pixel)."""
        t = f"(on-1+{k})/{values.num(self.p.rate)}"
        z = f"max(1,{values.expr(c.zoom, t)})"
        x, y = (f"({side}-{side}/{z})*{values.expr(f, t)}" for side, f in zip("WH", c.focus))
        return (f"perspective=x0='{x}':y0='{y}':x1='{x}+W/{z}':y1='{y}':x2='{x}':y2='{y}+H/{z}':"
                f"x3='{x}+W/{z}':y3='{y}+H/{z}':interpolation=cubic:eval=frame")

    def frame(self, c: Clip, k: int) -> list[str]:
        """Crop + fit to the box (or the raw geometry), zoom and the raw filter."""
        zoomed = values.animated(c.zoom) or c.zoom > 1
        if c.geometry:
            out = [private_labels(c.geometry, f"g{self.n}_")]
            big = (c.w, c.h)
        else:
            over = min(MAX_OVERSAMPLE, values.top(c.zoom)) if zoomed else 1
            big = tuple(round(v * over / 2) * 2 for v in (c.w, c.h))
            out = [f"crop={':'.join(str(int(v)) for v in c.crop)}" if c.crop else ""]
            if c.fit == "estirar":
                out.append(f"scale={big[0]}:{big[1]}")
            else:
                fx, fy = (values.at(f, 0) for f in c.focus)
                where = "" if (fx, fy) == (0.5, 0.5) else f":(iw-ow)*{fx:g}:(ih-oh)*{fy:g}"
                out.append(f"scale={big[0]}:{big[1]}:force_original_aspect_ratio=increase,crop={big[0]}:{big[1]}{where}")
        out.append("setsar=1")
        if zoomed:
            out.append(self.zoom(c, k))
            if big != (c.w, c.h):
                out.append(f"scale={c.w}:{c.h}")
        if c.filter:
            out.append(private_labels(c.filter, f"f{self.n}_"))
        return out

    def video(self, c: Clip, k: int, n: int) -> str:
        """n frames of a video clip from its frame k."""
        m, rate = media.probe(c.path), self.p.rate
        hold = None if c.freeze is None else max(0, round(c.freeze * rate))
        first = k if hold is None else min(k, hold)
        live = n if hold is None else max(1, min(n, hold - k))
        at = c.src + first / rate * c.speed
        if m.fps:                                  # past its end: the last frame, held
            at = min(at, max(0.0, m.dur - 1.25 / m.fps))
        # A quarter of a frame early, so rounding never skips the wanted one.
        before = ["-ss", f"{max(0.0, at - (0 if c.exact else 0.25 / rate)):.5f}"]
        if c.alpha and c.path.lower().endswith(".webm"):
            before += ["-c:v", "libvpx-vp9"]       # the default decoder drops the transparency
        i = self.add(c.path, *before)
        return self.chain(f"{i}:v:0", [
            "scale=out_range=tv" if m.full_range else "", COLOR.format("bt709"),
            f"setpts=(PTS-STARTPTS)/{c.speed:g}" if c.speed != 1 else "", f"fps={self.p.fps}{':start_time=0' if c.exact else ''}",
            *self.frame(c, k),
            f"trim=end_frame={live}" if live < n else "",
            f"tpad=stop_mode=clone:stop_duration={n / rate + 2:.3f}", f"trim=end_frame={n}", "setpts=PTS-STARTPTS"])

    def still(self, c: Clip, n: int, moving: bool) -> str:
        i = self.add(c.path, *(["-loop", "1", "-framerate", self.p.fps, "-t", f"{n / self.p.rate + 0.5:.3f}"]
                               if moving else []))
        with Image.open(c.path) as im:
            natural = im.size == (c.w, c.h) and not (c.geometry or c.crop or values.animated(c.zoom) or c.zoom > 1)
        look = [f"setsar=1{',' + private_labels(c.filter, f'f{self.n}_') if c.filter else ''}"] if natural \
            else self.frame(c, 0)
        return self.chain(f"{i}:v:0", [
            "format=rgba", *look, "scale=out_color_matrix=bt709:out_range=tv", "format=yuva420p", COLOR.format("bt709"),
            f"trim=end_frame={n}" if moving else "", "setpts=PTS-STARTPTS" if moving else ""])

    def dress(self, c: Clip, cur: str, k: int, n: int) -> str:
        """Border, rounded corners, opacity, transitions and scale."""
        rate = self.p.rate
        ring, mask = _frame_png(c, self.folder)
        if ring:
            i, out = self.add(ring), self.label()
            self.parts.append(f"[{i}:v:0]scale=out_color_matrix=bt709:out_range=tv,format=yuva420p,"
                              f"{COLOR.format('bt709')}[{out}r];[{cur}][{out}r]overlay[{out}]")
            cur = out
        if mask:
            i, out = self.add(mask), self.label()
            if c.alpha:
                a, b, both = self.label(), self.label(), self.label()
                self.parts.append(f"[{cur}]format=yuva420p,split[{a}][{b}];[{b}]alphaextract[{b}x];"
                                  f"[{i}:v:0]format=gray[{b}m];[{b}x][{b}m]blend=all_mode=multiply[{both}];"
                                  f"[{a}][{both}]alphamerge[{out}]")
            else:
                self.parts.append(f"[{i}:v:0]format=gray[{out}m];[{cur}][{out}m]alphamerge[{out}]")
            cur = out
        levels = [opacity_at(c, k + f, rate) for f in range(n)]
        if min(levels) < 1:
            if min(levels) == max(levels):
                cur = self.chain(cur, ["format=yuva420p", f"lutyuv=a='val*{levels[0]:.4f}'"])
            else:
                name, last, lines = f"op{self.n}", None, []
                for f, v in enumerate(levels):
                    if v != last:
                        lines.append(f"{max(0, f - 0.25) / rate:.5f} lutyuv@{name} a 'val*{v:.4f}';")
                    last = v
                body = "\n".join(lines)
                path = _once(self.folder, f"opacidad_{digest(body)}.cmd",
                             lambda tmp: pathlib.Path(tmp).write_text(body, encoding="ascii"))
                cur = self.chain(cur, ["format=yuva420p", f"sendcmd=f=capas/{os.path.basename(path)}",
                                       f"lutyuv@{name}=a=val"])
        for change, entering in ((c.enter, True), (c.leave, False)):
            if change and not _is_fade(change):
                cur = self.wipe(cur, change, entering, k, n, c)
        if values.animated(c.scale) or c.scale != 1:
            e = f"max(0.01,{values.expr(c.scale, 't', k / rate)})"
            cur = self.chain(cur, ["format=yuva420p", f"scale=w='trunc(iw*{e})':h='trunc(ih*{e})':eval=frame"])
        return cur

    def wipe(self, cur: str, change: tuple, entering: bool, k: int, n: int, c: Clip) -> str:
        """An xfade from (or to) nothing. A piece may start or end in the middle of it: the missing
        beginning is a held frame that is trimmed away afterwards."""
        kind, frames = change[0], min(change[1], c.frames)
        at = -k if entering else c.frames - frames - k             # first frame of the change, in this piece
        if at + frames <= 0 or at >= n:
            return cur
        return self.xfade(None if entering else cur, cur if entering else None, kind, frames, at, n, (c.w, c.h))

    def xfade(self, a: str | None, b: str | None, kind: str, frames: int, at: int, n: int, size) -> str:
        """a → b from frame `at` (may be negative) for `frames`; None is transparent."""
        rate, lead = self.p.rate, max(0, -at)
        ends = []
        for side in (a, b):
            if side is None:
                out = self.label()
                self.parts.append(f"color=c=black@0:s={size[0]}x{size[1]}:r={self.p.fps}:d={(lead + n + frames) / rate + 1:.3f},"
                                  f"format=yuva444p,{COLOR.format('bt709')},settb=AVTB[{out}]")
            else:
                # b only starts counting where the change starts.
                cut = f"trim=start_frame={at},setpts=PTS-STARTPTS" if side is b and at > 0 else ""
                out = self.chain(side, ["format=yuva444p", cut,
                                        f"tpad=start={lead}:start_mode=clone:stop={frames + 2}:stop_mode=clone",
                                        "settb=AVTB"])
            ends.append(out)
        out = self.label()
        self.parts.append(f"[{ends[0]}][{ends[1]}]xfade=transition={kind}:duration={frames / rate:.5f}:"
                          f"offset={max(0, at) / rate:.5f},trim=start_frame={lead}:end_frame={lead + n},"
                          f"setpts=PTS-STARTPTS[{out}]")
        return out

    # -- the piece --------------------------------------------------------------
    def canvas(self) -> str:
        out = self.label()
        self.parts.append(f"color=c={self.p.background}:s={self.p.width}x{self.p.height}:r={self.p.fps},"
                          f"trim=end_frame={self.piece.frames},format=yuv420p,{COLOR.format('bt709')}[{out}]")
        return out

    def stack(self) -> str:
        p, piece, base = self.p, self.piece, None
        for c in piece.clips:
            a, b = max(c.f0, piece.f0) - piece.f0, min(c.f1, piece.f1) - piece.f0
            k, n, rate = max(0, piece.f0 - c.f0), b - a, p.rate
            if c.blend == "diferencia":
                base = self.difference(base or self.canvas(), c, a, b)
                continue
            moving = c.kind == "imagen" and any(
                [c.enter, c.leave, *(values.animated(v) for v in (c.opacity, c.scale, c.zoom, *c.focus))])
            if c.kind == "video":
                cur = self.video(c, k, n)
            else:
                # A still that moves runs from its own start, so its times are those of the clip.
                cur = self.still(c, k + n if moving else 1, moving)
                if moving and k:
                    cur = self.chain(cur, [f"trim=start_frame={k}", "setpts=PTS-STARTPTS"])
            cur = self.dress(c, cur, k, n if moving or c.kind == "video" else 1)
            if base is None and c.kind == "video" and c.solid():
                if (c.x, c.y, c.w, c.h) == (0, 0, p.width, p.height):
                    base = cur
                    continue
                if c.x % 2 == c.y % 2 == 0 and c.x >= 0 and c.y >= 0 and c.x + c.w <= p.width and c.y + c.h <= p.height:
                    base = self.chain(cur, [f"pad={p.width}:{p.height}:{c.x}:{c.y}:{p.background}"])
                    continue
            base = base or self.canvas()
            t = (k - a) / rate                                     # clip second at t = 0 of the piece
            grown = values.animated(c.scale) or c.scale != 1
            x, y = (f"{values.expr(v, 't', t)}{f'+({size}-overlay_{side})/2' if grown else ''}"
                    for v, size, side in ((c.x, c.w, "w"), (c.y, c.h, "h")))
            still = not (grown or values.animated(c.x) or values.animated(c.y))
            opts = [f"x='{x}'", f"y='{y}'", f"eval={'init' if still else 'frame'}"]
            if moving and a:
                cur = self.chain(cur, [f"setpts=PTS+{a / rate:.6f}/TB"])
            if n < piece.frames:
                opts.append(f"enable='between(n,{a},{b - 1})'")
            out = self.label()
            self.parts.append(f"[{base}][{cur}]overlay={':'.join(opts)}[{out}]")
            base = out
        return base or self.canvas()

    def difference(self, base: str, c: Clip, a: int, b: int) -> str:
        """Inverts what is under the mask (white blended by Difference), only on its box."""
        p = self.p
        x, y = max(0, int(values.at(c.x, 0))), max(0, int(values.at(c.y, 0)))
        ox, oy = x - int(values.at(c.x, 0)), y - int(values.at(c.y, 0))
        w, h = min(c.w - ox, p.width - x) // 2 * 2, min(c.h - oy, p.height - y) // 2 * 2
        i = self.add(c.path)
        under, box, ink, out = (self.label() for _ in range(4))
        level = f",lutyuv=y='val*{values.at(c.opacity, 0):g}'" if values.at(c.opacity, 0) != 1 else ""
        self.parts.append(
            f"[{base}]format=yuv420p,split[{under}][{box}];"
            f"[{box}]crop={w}:{h}:{x}:{y},lutyuv=y='251-val':u='256-val':v='256-val'[{box}n];"
            f"[{i}:v:0]format=gray,crop={w}:{h}:{ox}:{oy}{level}[{ink}];[{box}n][{ink}]alphamerge[{ink}t];"
            f"[{under}][{ink}t]overlay={x}:{y}:enable='between(n,{a},{b - 1})'[{out}]")
        return out


def piece_command(p: Project, piece: Piece, out: str, still: str | None = None) -> tuple[list[str], list[str]]:
    """(FFmpeg command, its input files). `still`: the frozen frame the canvas transition leaves from."""
    g, n = Graph(p, piece), piece.frames
    last = g.stack()
    if piece.change and still:
        kind, frames, start = piece.change
        i = g.add(still, "-loop", "1", "-framerate", p.fps, "-t", f"{(frames + n) / p.rate + 1:.4f}")
        frozen = g.chain(f"{i}:v:0", [f"fps={p.fps}", "setsar=1", "scale=out_color_matrix=bt709:out_range=tv",
                                      "format=yuv420p", COLOR.format("bt709")])
        last = g.xfade(frozen, last, "fade" if kind in FADES else kind, frames, start - piece.f0, n,
                       (p.width, p.height))
    label = p.encode.get("color") or "unknown"
    last = g.chain(last, ["format=yuv420p", COLOR.format(label) + (":range=tv" if p.encode.get("color") else ":range=unknown")])
    cmd = [*FFMPEG, *g.inputs, "-filter_complex", ";".join(g.parts), "-map", f"[{last}]", "-frames:v", str(n),
           "-an", *encoder(p), out]
    return cmd, g.files


def render_video(p: Project, log=print) -> tuple[str, str]:
    """(silent video, its key). Only the pieces whose command or inputs changed are rendered."""
    folder = os.path.join(p.work, "piezas")
    os.makedirs(folder, exist_ok=True)
    plan = pieces(p)
    stamps: dict[str, list] = {}

    def identity(cmd, files) -> list:
        for f in files:
            if f not in stamps:
                stamps[f] = media.stamp(f) if os.path.isfile(f) else [f]
        return [cmd, [stamps[f] for f in files]]

    jobs, paths = [], []                      # (command, still, index of the piece the still comes from)
    for k, piece in enumerate(plan):
        still = source = None
        if piece.change:
            source = next(j for j, q in enumerate(plan) if q.f1 == piece.change[2])
            # Named after the piece it comes from: if that changes, so does this one.
            still = os.path.splitext(paths[source])[0] + ".png"
        cmd, files = piece_command(p, piece, "", still)
        path = os.path.join(folder, f"p_{digest(identity(cmd, [f for f in files if f != still]))}.mp4")
        jobs.append((cmd[:-1], still, source))
        paths.append(path)

    todo = [k for k, path in enumerate(paths) if not os.path.isfile(path) and path not in paths[:k]]
    done = []
    with ThreadPoolExecutor(WORKERS) as pool:
        futures, freezing = {}, threading.Lock()

        def one(k):
            cmd, still, source = jobs[k]
            if still:
                if paths[source] in futures:
                    futures[paths[source]].result()
                with freezing:
                    if not os.path.isfile(still):
                        # -update 1 keeps overwriting the image: what stays is the very last frame.
                        ffrun([*FFMPEG, "-sseof", "-0.5", "-i", paths[source],
                               "-vf", "scale=in_color_matrix=bt709", "-update", "1", still])
            tmp = paths[k][:-4] + ".part.mp4"
            ffrun([*cmd, tmp], cwd=p.work)
            os.replace(tmp, paths[k])
            done.append(k)
            if len(todo) < 25 or len(done) % 20 == 0 or len(done) == len(todo):
                q = plan[k]
                log(f"  pieza {len(done)}/{len(todo)}  {q.f0 / p.rate:7.2f}-{q.f1 / p.rate:7.2f}  "
                    f"{q.clips[-1].name if q.clips else ''}")

        for k in todo:
            futures[paths[k]] = pool.submit(one, k)
        for f in futures.values():
            f.result()
    log(f"  {len(plan)} piezas: {len(todo)} renderizadas, {len(plan) - len(todo)} de la caché")

    key = digest([os.path.basename(x) for x in paths])
    silent = os.path.join(p.work, f"video_{key}.mp4")
    if not os.path.isfile(silent):
        tmp = silent[:-4] + ".part.mp4"
        ffrun(concat_copy(paths, tmp, os.path.join(p.work, "video.txt")))
        os.replace(tmp, silent)
    keep = {os.path.normcase(x) for x in (*paths, *(s for _, s, _ in jobs if s), silent)}
    for old in [*glob.glob(os.path.join(glob.escape(folder), "p_*.*")),
                *glob.glob(os.path.join(glob.escape(p.work), "video_*.mp4"))]:
        if os.path.normcase(old) not in keep:
            os.remove(old)
    return silent, key
