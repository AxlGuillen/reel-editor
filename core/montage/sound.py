"""The sound of a Project, in its own FFmpeg pass (never together with the picture: on long
videos that cut the voice). What is slow and does not depend on the mix — measuring each
clip, normalizing the music — is kept, so changing a volume takes seconds."""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor

from core.montage import media, model, values
from core.montage.model import Project, Sound
from core.montage.picture import FFMPEG, digest, ffrun
from modules.formats import audio as measure
from modules.formats.render import concat_copy

AFMT = "aresample=48000,aformat=channel_layouts=stereo"
RATE = 48000
PREROLL_S = 1.0                # seek this early and trim: compressed audio loses its first ms after a seek
LISTEN_STEP_S = 0.1


def tempo(speed: float) -> str:
    """atempo in steps of 0.5–2 (outside of them it skips samples)."""
    if abs(speed - 1) < 1e-6:
        return ""
    parts = []
    while speed > 2.0 + 1e-9:
        parts.append(2.0)
        speed /= 2.0
    while speed < 0.5 - 1e-9:
        parts.append(0.5)
        speed /= 0.5
    return ",".join(f"atempo={v:g}" for v in [*parts, speed])


class Measures:
    """Loudness and envelopes already measured, by file and span (<trabajo>/medidas.json)."""

    def __init__(self, work: str):
        self.path = os.path.join(work, "medidas.json")
        try:
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except (OSError, ValueError):
            self.data = {}

    def get(self, what: list, make):
        key = digest(what)
        if key not in self.data:
            self.data[key] = make()
        return self.data[key]

    def save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh)

    def gain(self, s: Sound) -> float:
        """Fixed gain (dB) that takes the span to its target."""
        whole = s.src == 0 and abs(media.probe(s.path).dur - s.dur * s.speed) < 0.05
        span = (None, None) if whole else (s.src, s.dur * s.speed)
        lufs = self.get(["lufs", media.stamp(s.path), span], lambda: measure.loudness(s.path, *span)["lufs"])
        limit = float(s.level["max"])
        return measure.gain_to(float(s.level["lufs"]), lufs, -limit, limit)

    def heard(self, s: Sound, threshold: float) -> list[tuple[float, float]]:
        """Final-time windows where the sound is above `threshold` dB (RMS)."""
        env = self.get(["env", media.stamp(s.path), s.src, s.dur * s.speed], lambda: [
            round(float(v), 1) for v in measure.envelope(s.path, s.src, s.dur * s.speed, LISTEN_STEP_S)])
        step = LISTEN_STEP_S / s.speed
        return [(s.start + i * step, s.start + (i + 1) * step) for i, v in enumerate(env) if v > threshold]


def normalized(p: Project, s: Sound) -> tuple[str, float]:
    """The whole file through loudnorm, once: (wav, second of the file where it starts)."""
    lv = s.level
    start = float(lv.get("desde") or 0.0)
    lra = f":LRA={lv['lra']:g}" if lv.get("lra") else ""
    chain = f"loudnorm=I={lv['lufs']:g}:TP={lv['tp']:g}{lra}"
    folder = os.path.join(p.work, "audio")
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"norm_{digest([media.stamp(s.path), s.stream, chain, start])}.wav")
    if not os.path.isfile(out):
        tmp = out[:-4] + ".part.wav"
        ffrun([*FFMPEG, "-ss", f"{start:g}", "-i", s.path, "-filter_complex",
               f"[{s.stream}]{AFMT},{chain},aresample=48000[a]", "-map", "[a]", "-c:a", "pcm_s16le", tmp])
        os.replace(tmp, out)
    return out, start


def volume_filter(s: Sound, ducks: list[tuple], cut: float) -> str:
    """The volume as one filter. `cut`: seconds of the sound left out at its start."""
    if not ducks and not any(values.animated(v) for v in (s.volume, s.fader, s.envelope)):
        v = s.volume * s.fader * s.envelope
        return "" if v == 1 else f"volume={v:.6f}"
    e = "*".join([values.expr(s.volume, "t", cut), values.expr(s.fader, "t", s.start + cut),
                  values.expr(s.envelope, "t", s.start + cut)])
    return f"volume='max(0,{e}{model.duck_expr(ducks, s.start + cut)})':eval=frame"


def mix_command(p: Project, section: tuple, stems: list[tuple], out: str) -> list[str]:
    """The mix of one section. stems: [(sound, file, offset of the file, gain dB, duck windows)]."""
    t0, t1, master = section
    m = {**p.master, **master}
    length = t1 - t0
    cmd, labels = [*FFMPEG], []
    # Silence goes first: amix starts counting at the first sample of its first input.
    graph = [f"anullsrc=r={RATE}:cl=stereo,atrim=0:{length:.4f}[base]"]
    for s, path, offset, gain, ducks in stems:
        a, b = max(s.start, t0), min(s.end, t1)
        if b - a < 0.001:
            continue
        cut, dur = a - s.start, b - a                       # what of the sound falls in this section
        src = s.src - offset + cut * s.speed
        pre = min(PREROLL_S, max(0.0, src))
        k = len(labels)
        cmd += ["-ss", f"{src - pre:.5f}", "-i", path]
        stream = s.stream if path == s.path else "0:a:0"
        fades = []
        if s.fade_in > 0 and not cut:
            fades.append(f"afade=t=in:d={s.fade_in:g}:curve={s.curve}")
        if s.fade_out > 0 and s.end - s.fade_out < t1:
            fades.append(f"afade=t=out:st={max(0.0, s.dur - s.fade_out - cut):.4f}:d={s.fade_out:g}:curve={s.curve}")
        chain = [AFMT, f"atrim=start={pre:.5f}:duration={dur * s.speed:.5f}", "asetpts=PTS-STARTPTS",
                 tempo(s.speed), f"apad=whole_dur={dur:.5f}", f"atrim=0:{dur:.5f}", s.filter or "",
                 f"volume={gain:.2f}dB" if gain else "", volume_filter(s, ducks, cut), *fades,
                 f"alimiter=limit={s.limit:g}:level=0" if s.limit else "",
                 f"adelay={round((a - t0) * RATE)}S:all=1" if a > t0 else ""]
        graph.append(f"[{k}:{stream.split(':', 1)[1]}]{','.join(c for c in chain if c)}[s{k}]")
        labels.append(f"[s{k}]")
    lra = f":LRA={m['lra']:g}" if m.get("lra") else ""
    loud = f"loudnorm=I={m['lufs']:g}:TP={m['tp']:g}{lra},aresample=48000," if m.get("lufs") is not None else ""
    graph.append(f"[base]{''.join(labels)}amix=inputs={len(labels) + 1}:normalize=0:duration=longest,"
                 f"apad=whole_dur={length:.4f},atrim=0:{length:.4f},{m['filtro'] + ',' if m.get('filtro') else ''}"
                 f"{loud}apad=whole_dur={length:.4f},atrim=0:{length:.4f}[a]")
    return [*cmd, "-filter_complex", ";".join(graph), "-map", "[a]", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", out]


def render_audio(p: Project) -> str:
    memory = Measures(p.work)
    music = {digest([s.path, s.stream, s.level]): s for s in p.sounds if s.level and s.level["modo"] == "loudnorm"}
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda s: normalized(p, s), music.values()))
    stems = []
    for s in p.sounds:
        path, offset, gain = s.path, 0.0, 0.0
        if s.level and s.level["modo"] == "loudnorm":
            path, offset = normalized(p, s)
        elif s.level:
            gain = memory.gain(s)
        stems.append((s, path, offset, gain, model.duck_windows(s, p.sounds, memory.heard)))
    memory.save()
    out = os.path.join(p.work, "audio.wav")
    sections = p.sections or [(0.0, p.total, {})]
    if len(sections) == 1:
        ffrun(mix_command(p, sections[0], stems, out))
        return out
    parts = []
    for k, section in enumerate(sections):
        parts.append(os.path.join(p.work, "audio", f"seccion{k}.wav"))
        os.makedirs(os.path.dirname(parts[-1]), exist_ok=True)
        ffrun(mix_command(p, section, stems, parts[-1]))
    ffrun(concat_copy(parts, out, os.path.join(p.work, "audio", "secciones.txt")))
    return out
