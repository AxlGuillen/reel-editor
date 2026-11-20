"""Engine «top_n»: ranking from N to 1. Each play is one segment: its card on the band
(animated grain, the streamer's camera in its frame), the full play below with the
action at 1× and the dead time sped up with a label, the voice at the start with the
game ducked under it, and a red sweep in. Intro (a preview of #1) and closing
(«which one was the best?») around them. Ported from top5_build.py."""
from __future__ import annotations

import os

import config
from modules.formats import audio, cards, catalog, render, timeline


def fast_label(path: str, speed: float, b: dict) -> str:
    """The «▶▶ x3» label of the sped-up spans (PNG with alpha)."""
    if os.path.isfile(path):
        return path
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGBA", (170, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.polygon([(0, 0), (154, 0), (170, 16), (170, 64), (16, 64), (0, 48)], fill=(15, 25, 35, 215))
    try:
        f = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", 40)
        f.set_variation_by_name("Bold Condensed")
    except (OSError, ValueError):
        f = ImageFont.load_default()
    red = tuple(int(b["colores"]["acento"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    d.polygon([(20, 18), (40, 32), (20, 46)], fill=red)
    d.polygon([(42, 18), (62, 32), (42, 46)], fill=red)
    d.text((74, 10), f"x{speed:g}", font=f, fill=(236, 232, 225))
    im.save(path)
    return path


def spans_for(j: dict, recipe: dict) -> tuple[list[list[float]], str]:
    """The play's [from, to, speed] spans: the config's, or measured from its audio."""
    if j.get("tramos"):
        return j["tramos"], "config"
    tr = recipe.get("tramos", {})
    a, z = float(j["desde"]), float(j["hasta"])
    step = tr.get("paso", 0.25)
    db = audio.envelope(catalog.expand(j["clip"]), a, z - a, step) if z - a > tr.get("corto", 16) else []
    spans = timeline.speed_spans(db, a, z, step=step, pct=tr.get("pct", 80), fast=tr.get("rapido", 3),
                                 slow=j.get("lentos"), short=tr.get("corto", 16))
    return spans, "audio"


def retime_cmd(clip: str, spans: list[list[float]], out: str, fps: int) -> list[str]:
    fil, joined = [], ""
    for i, (a, z, v) in enumerate(spans):
        fil.append(f"[0:v]trim={a}:{z},setpts=(PTS-STARTPTS)/{v:g}[v{i}]")
        fil.append(f"[0:a]atrim={a}:{z},asetpts=PTS-STARTPTS,{render.tempo_chain(v)}[a{i}]")
        joined += f"[v{i}][a{i}]"
    fil.append(f"{joined}concat=n={len(spans)}:v=1:a=1[vc][a]")
    fil.append("[vc]scale=1920:1080,setsar=1[v]")
    return [config.FFMPEG_PATH, "-v", "error", "-y", "-i", clip, "-filter_complex", ";".join(fil),
            "-map", "[v]", "-map", "[a]", "-r", str(fps), *render.venc(fps), "-c:a", "aac", "-b:a", "256k",
            "-ar", "48000", out]


def segment_cmd(clip: str, start: float, d: float, card: str, voice: str, voice_dur: float, out: str,
                recipe: dict, b: dict, *, cam=None, box=None, dark=False, game_vol=1.0,
                fast=(), label: str | None = None, subs=(), center=None) -> list[str]:
    """One segment of the top N. `subs`: [(from, to, png)] in seconds of the segment, over the
    gameplay. `center`: (from, to) where the streamer stops playing: the gameplay blurs and darkens
    and the camera goes big to the middle of the bottom area, fading in and out (top5_build.py)."""
    canvas, au = recipe["lienzo"], recipe["audio"]
    W, H, band, fps = canvas["ancho"], canvas["alto"], canvas["banda"], canvas["fps"]
    hb = H - band
    grain = recipe.get("tarjetas", {}).get("grano", 6)
    sweep = recipe.get("tarjetas", {}).get("barrido", 0.3)
    center = center if (center and cam) else None
    f = [f"[1:v]format=yuv420p,noise=alls={grain}:allf=t,setsar=1[band]",
         f"[0:v]fps={fps},setpts=PTS-STARTPTS," + ("split=3[g][c][cc]" if center else "split=2[g][c]")]
    g = f"scale=-2:{hb},crop={W}:{hb},setsar=1"
    if dark:
        g += ",eq=brightness=-0.18:saturation=0.6,boxblur=6:1"
    f += [f"[g]{g}" + (",split=2[game][gb]" if center else "[game]"), f"color=c=black:s={W}x{H}:d={d}:r={fps}[base]",
          "[base][band]overlay=0:0:shortest=1[b1]", f"[b1][game]overlay=0:{band}[b2]"]
    last = "b2"
    if center:
        a, z = center
        x, y, w, h = cam
        c = recipe.get("cam_centro", {})
        zw, fade, zb = c.get("ancho", 1000), c.get("fundido", 0.3), c.get("borde", 6)
        zh = int(round(zw * h / w / 2) * 2)
        fades = f"fade=t=in:st={a}:d={fade}:alpha=1,fade=t=out:st={max(a, z - fade)}:d={fade}:alpha=1"
        f.append(f"[gb]boxblur=18:2,eq=brightness=-0.25:saturation=0.7,format=rgba,{fades}[gblur]")
        f.append(f"[b2][gblur]overlay=0:{band}:enable='between(t,{a},{z})'[b2b]")
        f.append(f"[cc]crop={w}:{h}:{x}:{y},scale={zw}:{zh},setsar=1,pad={zw + 2 * zb}:{zh + 2 * zb}:{zb}:{zb}:"
                 f"color={render.hex_ffmpeg(b['colores']['acento'])},format=rgba,{fades}[camc]")
        f.append(f"[b2b][camc]overlay=(W-w)/2:{band + (hb - zh - 2 * zb) // 2}:enable='between(t,{a},{z})'[b2c]")
        last = "b2c"
    if cam:
        x, y, w, h = cam
        cx, cy, cw, ch = box
        f += [f"[c]crop={w}:{h}:{x}:{y},scale={cw}:{ch},setsar=1[cam]", f"[{last}][cam]overlay={cx}:{cy}[b3]"]
        last = "b3"
    else:
        f.append("[c]nullsink")
    ins = ["-ss", f"{start}", "-t", f"{d}", "-i", clip, "-loop", "1", "-t", f"{d}", "-i", card, "-i", voice]
    nxt = 3
    if fast and label:
        ins += ["-loop", "1", "-t", f"{d}", "-i", label]
        on = "+".join(f"between(t,{a:.2f},{z:.2f})" for a, z in fast)
        f.append(f"[{last}][{nxt}:v]overlay=40:{band + 32}:enable='{on}'[rp]")
        last, nxt = "rp", nxt + 1
    f.append(f"color=c={render.hex_ffmpeg(b['colores']['acento'])}:s={W}x{band}:d={sweep}:r={fps}[w]")
    f.append(f"[{last}][w]overlay=x='-{W}+t*{2 * W / sweep:g}':y=0:enable='lt(t,{sweep})':eof_action=pass[sw]")
    last = "sw"
    margin = recipe.get("subtitulos", {}).get("margen_abajo", 230)
    for k, (a, z, png) in enumerate(subs):
        ins += ["-loop", "1", "-t", f"{d}", "-i", png]
        f.append(f"[{last}][{nxt}:v]overlay=(W-w)/2:H-h-{margin}:enable='between(t,{a},{z})'[s{k}]")
        last, nxt = f"s{k}", nxt + 1
    f.append(f"[{last}]null[v]")
    delay = au.get("voz_retardo", 0.25)
    ms = int(round(delay * 1000))
    f.append(f"[0:a]asetpts=PTS-STARTPTS,aresample=48000,volume='{game_vol}*if(between(t,0.15,{voice_dur + 0.45:.2f}),"
             f"{au.get('juego_bajo', 0.2)},1)':eval=frame[ga]")
    f.append(f"[2:a]aresample=48000,adelay={ms}|{ms},volume={au.get('voz_vol', 1.35)}[va]")
    f.append(f"[ga][va]amix=inputs=2:normalize=0:duration=first,atrim=0:{d}[a]")
    return [config.FFMPEG_PATH, "-v", "error", "-y", *ins, "-filter_complex", ";".join(f), "-map", "[v]", "-map", "[a]",
            "-t", f"{d}", *render.venc(fps), *render.AAC, out]


def build(cfg: dict, recipe: dict, b: dict, steps: render.Steps, work: str) -> dict:
    canvas, au = recipe["lienzo"], recipe["audio"]
    fps = canvas["fps"]
    n = cfg.get("n") or recipe.get("n", 5)
    dia = cfg.get("dia", "")
    texts = recipe.get("tarjetas", {})
    plays = {j["rank"]: j for j in cfg["jugadas"]}
    cards_dir = os.path.join(work, "cards")
    os.makedirs(cards_dir, exist_ok=True)

    steps.stage("Tarjetas", 0, 10)
    ordered = [plays[r] for r in sorted(plays, reverse=True)]
    card = {"intro": cards.band_png(cards.topn_intro(b, texts, n, dia, ordered), cards_dir, "intro"),
            "cierre": cards.band_png(cards.topn_close(b, texts, n, dia, ordered), cards_dir, "cierre")}
    for j in ordered:
        card[j["rank"]] = cards.band_png(cards.topn_play(b, texts, n, dia, j), cards_dir, f"j{j['rank']}")
    fast_speed = recipe.get("tramos", {}).get("rapido", 3)
    label = fast_label(os.path.join(work, f"x{fast_speed:g}.png"), fast_speed, b)

    segments, voices, manifest_plays = [], [], []
    one = plays[1]
    clip1 = catalog.expand(one["clip"])

    def voice_of(path, kind, rank=None):
        p = catalog.expand(path)
        d = audio.duration(p)
        voices.append({"archivo": p, "parte": kind, "rank": rank, "dur": round(d, 3),
                       "texto": None, "toma": None})
        return p, d

    steps.stage("Intro", 10, 18)
    vi, di = voice_of(cfg["intro"]["voz"], "intro")
    voices[-1].update({k: cfg["intro"].get(k) for k in ("texto", "toma", "tomas") if cfg["intro"].get(k)})
    d = round(di + au.get("intro_extra", 0.7), 2)
    out = os.path.join(work, "00_intro.mp4")
    steps.run(segment_cmd(clip1, float(cfg["intro"]["desde"]), d, card["intro"], vi, di, out, recipe, b,
                          game_vol=cfg["intro"].get("juego", au.get("juego_intro", 0.5))), d)
    segments.append({"parte": "intro", "archivo": out, "clip": clip1, "desde": cfg["intro"]["desde"], "dur": d})

    order = timeline.top_n_order(n)
    for k, r in enumerate(order):
        j = plays[r]
        steps.stage(f"Jugada #{r}: {j['nombre']}", 18 + 70 * k // n, 18 + 70 * (k + 1) // n)
        spans, origin = spans_for(j, recipe)
        rt = os.path.join(work, f"rt_j{r}.mp4")
        steps.run(retime_cmd(catalog.expand(j["clip"]), spans, rt, fps), None, (0, 2))
        rd = round(audio.duration(rt), 2)
        _, fast = timeline.retimed(spans)
        vp, dv = voice_of(j["voz"], "jugada", r)
        voices[-1].update({key: j.get(key) for key in ("texto", "toma", "tomas") if j.get(key)})
        out = os.path.join(work, f"{k + 1:02d}_j{r}.mp4")
        steps.run(segment_cmd(rt, 0, rd, card[r], vp, dv, out, recipe, b, cam=j["cam"], box=j["cam_caja"],
                              fast=fast, label=label), rd, (1, 2))
        segments.append({"parte": f"j{r}", "archivo": out, "dur": rd})
        manifest_plays.append({"rank": r, "nombre": j["nombre"], "jugada": j["jugada"], "categoria": j["categoria"],
                               "clip": catalog.expand(j["clip"]), "desde": j["desde"], "hasta": j["hasta"],
                               "tramos": spans, "tramos_por": origin, "rapidos": [list(w) for w in fast],
                               "fuente": dict(zip(("plataforma", "login"), j["credito"].split(":", 1))),
                               "tarjeta": card[r]})

    emotion = None
    if cfg.get("emocion"):
        steps.stage("La emoción del día", 86, 88)
        emotion = emotion_segment(cfg, recipe, b, steps, work, cards_dir, texts, n, dia, voice_of, voices, card)
        segments.append(emotion["segmento"])

    steps.stage("Cierre", 88, 92)
    vc, dc = voice_of(cfg["cierre"]["voz"], "cierre")
    voices[-1].update({k: cfg["cierre"].get(k) for k in ("texto", "toma", "tomas") if cfg["cierre"].get(k)})
    d = round(dc + au.get("cierre_extra", 1.0), 2)
    out = os.path.join(work, "09_cierre.mp4")
    steps.run(segment_cmd(clip1, float(cfg["cierre"]["desde"]), d, card["cierre"], vc, dc, out, recipe, b, dark=True,
                          game_vol=cfg["cierre"].get("juego", au.get("juego_cierre", 0.4))), d)
    segments.append({"parte": "cierre", "archivo": out, "clip": clip1, "desde": cfg["cierre"]["desde"], "dur": d})

    steps.stage("Final: música y volumen", 92, 98)
    joined = os.path.join(work, "junto.mp4")
    steps.run(render.concat_copy([s["archivo"] for s in segments], joined, os.path.join(work, "lista.txt")))
    total = audio.duration(joined)
    final = catalog.expand(cfg["salida"])
    os.makedirs(os.path.dirname(final), exist_ok=True)
    tmp_out = final[:-4] + ".part.mp4"
    music, music_path = cfg.get("musica"), None
    loud = f"loudnorm=I={au['final_lufs']}:TP=-1.5:LRA=11"
    if music:
        music_path = catalog.music_file(b, music["archivo"])
        windows = []
        if emotion and "emocion" in recipe.get("musica", {}).get("ducking_en", []):
            t0 = sum(s["dur"] for s in segments[:segments.index(emotion["segmento"])])
            windows = [(t0 + emotion["voz_dur"] + 0.45, t0 + emotion["segmento"]["dur"])]
        fc = (render.music_chain(1, total, music, recipe.get("musica", {}), windows) +
              f";[0:a]aresample=48000[base];[base][mus]amix=inputs=2:normalize=0:duration=first,{loud}[a]")
        cmd = [config.FFMPEG_PATH, "-v", "error", "-y", "-i", joined, *render.music_inputs(music_path, music.get("desde", 0)),
               "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", *render.AAC, "-t", f"{total}", tmp_out]
    else:
        cmd = [config.FFMPEG_PATH, "-v", "error", "-y", "-i", joined, "-c:v", "copy", "-af", loud, *render.AAC, tmp_out]
    steps.run(cmd, total)
    os.replace(tmp_out, final)

    steps.stage("Midiendo el resultado", 98, 99)
    for v in voices:
        v["lufs"] = audio.loudness(v["archivo"])["lufs"]
    t, parts = 0.0, []
    for s in segments:
        parts.append({"tipo": s["parte"], "t0": round(t, 3), "t1": round(t + s["dur"], 3), "dur": s["dur"],
                      **({"clip": s["clip"], "desde": s["desde"]} if s.get("clip") else {})})
        t += s["dur"]
    slide_keys = {"intro": "intro", "cierre": "cierre", "emocion": "emocion", **{f"j{r}": r for r in order}}
    result = {"video": final, "total": round(total, 3), "partes": parts,
              "laminas": [{"ref": p["tipo"], "t0": p["t0"], "t1": p["t1"], "fuente": card[slide_keys[p["tipo"]]]}
                          for p in parts],
              "tramos": manifest_plays, "voces": voices,
              "musica": render.music_record(music, music_path, recipe.get("musica", {}))}
    if emotion:
        part = next(p for p in parts if p["tipo"] == "emocion")
        result["emocion"] = {**emotion["registro"], "t0": part["t0"], "t1": part["t1"]}
    return result


def emotion_kind(recipe: dict, tipo: str) -> dict:
    kinds = recipe.get("emociones", {})
    return kinds.get(str(tipo).lower()) or {"color": "#FF4655", "titulo": "LA EMOCIÓN"}


def emotion_segment(cfg, recipe, b, steps, work, cards_dir, texts, n, dia, voice_of, voices, card) -> dict:
    """«The emotion of the day» after #1: its card, a short voice over the game at 20 % and then the
    clip with all its audio and its subtitles (top5_build.py)."""
    e = cfg["emocion"]
    kind = emotion_kind(recipe, e["tipo"])
    card["emocion"] = cards.band_png(cards.topn_emotion(b, texts, n, dia, e, kind), cards_dir, "emocion")
    clip = catalog.expand(e["clip"])
    voice, voice_dur = voice_of(e["voz"], "emocion")
    voices[-1].update({k: e.get(k) for k in ("texto", "toma", "tomas") if e.get(k)})
    d = round(max(float(e["hasta"]) - float(e["desde"]), voice_dur + 1.0), 2)
    words = timeline.load_words(os.path.join(config.FORMATS_FOLDER, b.get("groserias", "groserias_es.txt")))
    subs = [(a, z, cards.sub_png(b, timeline.censor(text, words), cards_dir)) for a, z, text in e.get("subs") or []]
    out = os.path.join(work, "08_emocion.mp4")
    steps.run(segment_cmd(clip, float(e["desde"]), d, card["emocion"], voice, voice_dur, out, recipe, b,
                          cam=e["cam"], box=e["cam_caja"], game_vol=e.get("juego", 1.0), subs=subs,
                          center=e.get("cam_centro")), d)
    plat, login = e["credito"].split(":", 1)
    return {"segmento": {"parte": "emocion", "archivo": out, "clip": clip, "desde": e["desde"], "dur": d},
            "voz_dur": voice_dur,
            "registro": {"tipo": str(e["tipo"]).lower(), "titulo": e.get("titulo") or kind["titulo"], "color": kind["color"],
                         "nombre": e["nombre"], "dato": e.get("dato"), "clip": clip, "desde": e["desde"],
                         "hasta": e["hasta"], "dur": d, "fuente": {"plataforma": plat, "login": login},
                         "voz": voice, "subs": len(subs), "tarjeta": card["emocion"],
                         "cam_centro": e.get("cam_centro")}}
