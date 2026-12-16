"""From the cut of an anime edit to the model: each segment is a video clip whose geometry is
its framing (the blurred background and the picture come from ONE decode), the text is image
clips blended by Difference, and the music is a clip per stretch between originals."""
from __future__ import annotations

import os

from core.montage import media, tracks, values
from core.montage.anime import timeline as A
from core.montage.model import Clip, Project, Sound

W, H = 1080, 1920
BG = "[a]scale=-2:1920,crop=1080:1920,scale=270:480,boxblur=12:2,scale=1080:1920,eq=brightness=-0.08[bg];"
# RGB weights of the script the black and white comes from.
GRAY = "format=gbrp,colorchannelmixer=.299:.587:.114:0:.299:.587:.114:0:.299:.587:.114"
TEXT = {"mezcla": "diferencia", "separacion": 14, "sombra": True}
VOICE_TEXT = {**TEXT, "letra": "seguibl.ttf", "tam": 70, "ancho_max": 940, "posicion": ["centro", 960]}
ORIG_TEXT = {**TEXT, "letra": "segoeuib.ttf", "tam": 54, "ancho_max": 980, "posicion": ["centro", 1590]}
ORIGINAL = {"volumen": 1.0, "fade_in": 0.04, "fade_out": 0.04}
SEGMENTS, ORIG_LAYER, VOICE_LAYER = 0, 1, 2


def even(x: float) -> int:
    return int(round(x / 2)) * 2


def video_filter(framing: str, focus: float, size: tuple[int, int], crop: list | None, base_ratio: float) -> str:
    """size: (w, h) of the source. crop [w,h,x,y] takes burnt-in subtitles out first."""
    pre = ""
    w, h = size
    if crop:
        w, h = int(crop[0]), int(crop[1])
        pre = f"crop={':'.join(str(int(v)) for v in crop)},"

    def x(cw):
        return int(min(max(focus * w - cw / 2, 0), w - cw)) // 2 * 2

    if framing == "A":
        cw = min(w, even(h * 9 / 16))
        return f"{pre}crop={cw}:{h}:{x(cw)}:0,scale={W}:{H}:flags=lanczos"
    if framing == "C":
        return f"{pre}split[a][b];{BG}[b]scale={W}:-2:flags=lanczos[fg];[bg][fg]overlay=0:(H-h)/2"
    cw = min(w, even(h * base_ratio))
    out_h = even(W * h / cw)
    y = 420 if out_h == W else max(0, (H - out_h) // 2)
    return (f"{pre}split[a][b];{BG}[b]crop={cw}:{h}:{x(cw)}:0,scale={W}:{out_h}:flags=lanczos[fg];"
            f"[bg][fg]overlay=0:{y}")


# -- to the model ---------------------------------------------------------------
def add_picture(p: Project, video) -> None:
    for seg in video.segments:
        src = video.sources[seg.source]
        m = media.probe(src["path"])
        chain = video_filter(seg.framing, seg.focus, (m.w, m.h), src["recorte"], video.base_ratio)
        p.clips.append(Clip(src["path"], seg.f0, seg.f0 + seg.frames, W, H, layer=SEGMENTS, src=round(seg.src, 3),
                            geometry=chain, filter=GRAY if seg.bw else None, exact=True,
                            name=f"{seg.source} {A.clock(seg.src)}"))
    end = video.cut.total_frames
    folder = os.path.join(video.work, "capas")
    for events, style, layer in ((video.orig_events, {**ORIG_TEXT, **video.text.get("originales", {})}, ORIG_LAYER),
                                 (video.voice_events, {**VOICE_TEXT, **video.text.get("narracion", {})}, VOICE_LAYER)):
        for a, z, words in events:
            # A frame shows the text if its own second is inside [a, z).
            f0, f1 = (min(end, max(0, -int(-(t * A.FPS) // 1))) for t in (a, z))
            if f1 > f0:
                p.clips += tracks.text_clips(words, style, folder, (W, H), A.FPS, f0=f0, f1=f1, layer=layer)
    if video.closing:
        p.clips.append(Clip(video.closing["lamina"], end, video.total_frames, W, H, fit="estirar", layer=SEGMENTS,
                            name="cierre"))


def add_sound(p: Project, video) -> None:
    cut, lufs = video.cut, video.lufs
    orig = tracks.sound_options({**ORIGINAL, **video.original_options}, lufs)
    for s in cut.shots:
        if s.role == "orig":
            p.sounds.append(Sound(video.sources[s.source]["path"], s.f0 / A.FPS, s.frames / A.FPS, "originales", s.src,
                                  **{"stream": video.sources[s.source]["pista"], **orig}))
    voice = tracks.sound_options(video.voice_options, lufs)
    for name, start in cut.voices:
        path = video.voice_files[name]
        p.sounds.append(Sound(path, round(start, 3), video.duration(path), "voz", **voice))
    if video.music:
        m = video.music
        # Normalized as the recipe does: no LRA.
        options = {"nivelar": {"lufs": m["lufs"], "modo": "loudnorm", "lra": None},
                   **{k: v for k, v in m.items() if k in tracks.SOUND - {"volumen", "fade_in", "fade_out"}}}
        song, length, end = m["archivo"], video.duration(m["archivo"]), cut.total
        fades = values.parse([[0, 1], [max(0.0, end - m["fade_out"]), 1], [end, 0]]) if m["fade_out"] else 1.0
        for t0, t1, at in A.music_holes(cut.origs, end, length, bool(m["cubrir"])):
            ramp = float(m["rampa"])
            while t1 - t0 > 0.001 and length - at > 0.05:
                d = min(t1 - t0, length - at)              # a stretch longer than the piece goes around
                p.sounds.append(Sound(song, t0, d, "musica", at, **{
                    "fade_in": ramp if t0 > 0 else 0.0, "fade_out": ramp, "envelope": fades,
                    "fader": values.parse(m["volumen"], values.factor), **tracks.sound_options(options, lufs)}))
                t0 += d
                if not m["cubrir"]:
                    break
    if video.closing:
        c, t0, t1 = video.closing, cut.total, video.total
        if video.music:
            p.sounds.append(Sound(video.music["archivo"], t0, t1 - t0, "musica-cierre", fade_in=0.5, fade_out=1.5, **{
                "volume": values.parse(c["volumen"], values.factor),
                "level": tracks.level({"lufs": video.music["lufs"], "modo": "loudnorm", "lra": None}, lufs)}))
        if c.get("voz"):
            d = min(video.duration(c["voz"]), t1 - t0 - c["voz_en"])
            p.sounds.append(Sound(c["voz"], t0 + c["voz_en"], d, "voz", **voice))
        p.sections = [(0.0, t0, {}), (t0, t1, {"lra": None})]
