"""Engine «diario»: band of slides on top (each one starts on its word), below the
compilation synced with the voice (the streamer's camera in a frame of its
category's color and the credit label), the voice in parts and the momento clips
in between with their own audio and subtitles. Ported from diario_build.py.

Three passes: the band (one piece per slide, joined), the bottom (one piece per
span, joined) and the final (stack + voices + music + loudness)."""
from __future__ import annotations

import os

import config
from modules.formats import audio, cards, catalog, render, timeline
from modules.formats import sources as srcs


def _table(cfg: dict) -> list[dict] | None:
    f = cfg.get("fuente")
    if not f:
        return None
    s = srcs.get(f.get("adaptador", "soloqvalorant"))
    today = s.load(catalog.expand(f["hoy"]))
    before = s.load(catalog.expand(f["ayer"])) if f.get("ayer") else None
    return srcs.diff(today, before)


def slide_source(ref: str, deck: str | None) -> tuple[str, bool]:
    """(file, own): a deck id is <deck>/<id>.mp4; an absolute path to a .png or .mp4 is used as is."""
    path = catalog.expand(ref)
    if os.path.isabs(path):
        return path, True
    return os.path.join(deck or "", ref + ".mp4"), False


def card_doc(ref: dict, b: dict, rows: list[dict] | None, dia=None) -> str:
    kind = cards.ALIASES.get(ref["tarjeta"], ref["tarjeta"])
    data = dict(ref)
    if kind == "agradecimientos" and dia is not None:
        data.setdefault("dia", dia)
    if kind == "tabla_top10":
        if rows is None:
            raise ValueError("La tarjeta tabla_top10 necesita «fuente» (la tabla de hoy) en la configuración.")
        return cards.tabla_top10(b, srcs.top(rows, data["categoria"], 10), data["categoria"], data.get("titulo"))
    if kind == "espacio_creador" and data.get("jugador") and rows is not None:
        r = next((x for x in rows if x["id"] == data["jugador"] or str(x["nombre"]).lower() == str(data["jugador"]).lower()), None)
        if r:
            data.setdefault("nombre", r["nombre"])
            data.setdefault("categoria", r["categoria"])
            data.setdefault("foto", r.get("foto"))
            data.setdefault("datos", [[f"#{r['puesto']}", "puesto"], [f"{r['victorias']}-{r['derrotas']}", "récord"],
                                      [f"{r['hoy_v']}-{r['hoy_d']}", "hoy"]])
    return cards.CARD_BUILDERS[kind](b, data)


def _bottom_filter(item: dict, recipe: dict, b: dict, canvas: dict, cred_idx: int, subs: list[tuple],
                   gain_db: float | None, vol: float, zooms: list | None = None) -> str:
    """The filter graph of one bottom span (the gameplay, the camera in its frame, the
    credit, the subtitles and the audio)."""
    W, hb = canvas["ancho"], canvas["alto"] - canvas["banda"]
    ab = recipe["abajo"]
    x, y, w, h = item["cam"]
    col = render.hex_ffmpeg(cards.cat_color(b, item["cat"]))
    pad = ab.get("borde", 4)
    zooms = zooms if item.get("modo") != "camara" else None
    f = [f"[0:v]fps={canvas['fps']},scale=1920:1080,setsar=1," + ("split=3[g][c][cz]" if zooms else "split=2[g][c]")]
    if item.get("modo") == "camara":            # talk with a black screen: the big camera is the video
        bw = ab.get("camara_grande_ancho", 1000)
        bh = int(round(bw * h / w / 2) * 2)
        f.append(f"[g]scale=-2:{hb},crop={W}:{hb},boxblur=20:2,eq=brightness=-0.25[gg]")
        f.append(f"[c]crop={w}:{h}:{x}:{y},scale={bw}:{bh},pad={bw + 2 * pad}:{bh + 2 * pad}:{pad}:{pad}:color={col}[cam]")
        f.append("[gg][cam]overlay=(W-w)/2:(H-h)/2-60[v0]")
        f.append(f"[v0][{cred_idx}:v]overlay=(W-w)/2:{(hb - bh) // 2 - 60 + bh + 18}[v1]")
    else:
        camw = ab["cam_ancho_momento"] if item["kind"] == "momento" else ab["cam_ancho"]
        ch = int(round(camw * h / w / 2) * 2)
        cx, cy = ab.get("cam_x", 24), ab.get("cam_y", 110)
        f.append(f"[g]scale=-2:{hb},crop={W}:{hb}[gg]")
        f.append(f"[c]crop={w}:{h}:{x}:{y},scale={camw}:{ch},pad={camw + 2 * pad}:{ch + 2 * pad}:{pad}:{pad}:color={col}[cam]")
        f.append(f"[gg][cam]overlay={cx}:{cy}[v0]")
        f.append(f"[v0][{cred_idx}:v]overlay={cx}:{cy + ch + 2 * pad + ab.get('credito_sep', 14)}[v1]")
    last = "v1"
    if zooms:                                   # on the peaks of the reaction the camera jumps big (punch-in)
        z = recipe.get("zoom", {})
        zw, zb = z.get("ancho", 1000), z.get("borde", 6)
        zh = int(round(zw * h / w / 2) * 2)
        on = "+".join(f"between(t,{a:.2f},{c:.2f})" for a, c in zooms)
        f.append(f"[cz]crop={w}:{h}:{x}:{y},scale={zw}:{zh},pad={zw + 2 * zb}:{zh + 2 * zb}:{zb}:{zb}:color={col}[camz]")
        f.append(f"[{last}][camz]overlay=(W-w)/2:{z.get('y', 120)}:enable='{on}'[vz]")
        last = "vz"
    margin = recipe.get("subtitulos", {}).get("margen_abajo", 170)
    for k, (a, z, _png, idx) in enumerate(subs):
        f.append(f"[{last}][{idx}:v]overlay=(W-w)/2:H-h-{margin}:enable='between(t,{a},{z})'[s{k}]")
        last = f"s{k}"
    f.append(f"[{last}]null[v]")
    if gain_db is not None:
        f.append(f"[0:a]aresample=48000,volume={gain_db:.1f}dB,alimiter=limit=0.89[a]")
    else:
        f.append(f"[0:a]aresample=48000,volume={vol}[a]")
    return ";".join(f)


def build(cfg: dict, recipe: dict, b: dict, steps: render.Steps, work: str) -> dict:
    canvas, au = recipe["lienzo"], recipe["audio"]
    fps = canvas["fps"]
    enc = render.venc(fps)
    cards_dir = os.path.join(work, "cards")
    os.makedirs(cards_dir, exist_ok=True)
    words = timeline.load_words(os.path.join(config.FORMATS_FOLDER, b.get("groserias", "groserias_es.txt")))

    # --- timeline ---
    steps.stage("Midiendo las partes de voz", 0, 3)
    blocks = cfg["bloques"]
    voice_durs = {i: audio.duration(catalog.expand(blk["archivo"])) for i, blk in enumerate(blocks) if blk["tipo"] == "voz"}
    tl = timeline.diario(blocks, voice_durs, cfg["abajo"], float(cfg.get("cola", au.get("cola", 0.5))))
    total = tl["total"]
    steps.log(f"total {total} s")
    rows = _table(cfg)

    # --- 1. band ---
    steps.stage("Banda: láminas", 3, 25)
    deck = catalog.expand(cfg["laminas"]) if cfg.get("laminas") else None
    pieces = []
    for k, lam in enumerate(tl["laminas"]):
        out = os.path.join(work, f"b{k:02d}.mp4")
        d = lam["dur"]
        if isinstance(lam["ref"], str):
            src, own = slide_source(lam["ref"], deck)
            still = ["-loop", "1", "-t", f"{d + 1}"] if src.lower().endswith(".png") else []
            cmd = [config.FFMPEG_PATH, "-v", "error", "-y", *still, "-i", src, "-vf",
                   f"fps={fps},scale={canvas['ancho']}:{canvas['banda']},setsar=1,"
                   f"tpad=stop_mode=clone:stop_duration={d + 1},trim=0:{d},setpts=PTS-STARTPTS", "-an", *enc, out]
            lam["fuente"], lam["propia"] = src, own
        else:
            png = cards.band_png(card_doc(lam["ref"], b, rows, cfg.get("dia")), cards_dir, lam["ref"]["tarjeta"])
            grain = recipe.get("grano", 6)
            cmd = [config.FFMPEG_PATH, "-v", "error", "-y", "-loop", "1", "-t", f"{d}", "-i", png, "-vf",
                   f"fps={fps},format=yuv420p,noise=alls={grain}:allf=t,setsar=1", "-an", *enc, out]
            lam["fuente"] = png
        steps.run(cmd, d, (k, len(tl["laminas"])))
        pieces.append(out)
    band = os.path.join(work, "banda.mp4")
    steps.run(render.concat_copy(pieces, band, os.path.join(work, "banda.txt")))

    # --- 2. bottom ---
    steps.stage("Abajo: recopilatorio", 25, 80)
    parts, measured = [], []
    for k, it in enumerate(tl["abajo"]):
        clip = catalog.expand(it["clip"])
        d = it["dur"]
        if it["desde"] is None:                     # the loudest moment of the clip
            db, clip_dur = audio.envelope_and_length(clip)
            it["desde"] = round(timeline.peak_window(db, 0.25, d, clip_dur), 3)
            it["desde_por"] = "pico"
        cred = cards.credit_png(b, it["credito"], cards_dir)
        ins = ["-ss", f"{it['desde']}", "-t", f"{d}", "-i", clip, "-i", cred]
        subs = []
        for n, (a, z, text) in enumerate(it.get("subs") or []):
            png = cards.sub_png(b, timeline.censor(text, words), cards_dir)
            ins += ["-loop", "1", "-t", f"{d}", "-i", png]
            subs.append((a, z, png, 2 + n))
        gain, zooms = None, None
        if it["kind"] == "momento" and it.get("zoom", True) and it.get("modo") != "camara":
            if it.get("zooms"):
                zooms, it["zoom_por"] = it["zooms"], "config"
            else:
                z = recipe.get("zoom", {})
                db = audio.envelope(clip, it["desde"], d)
                zooms = timeline.zoom_peaks(db, d, z.get("picos", 2), z.get("largo", 1.6), z.get("separacion", 3.0))
                it["zoom_por"] = "picos"
            it["zooms_usados"] = zooms
            steps.log(f"zoom a la cámara: {zooms}")
        if it["kind"] == "momento":                  # fixed gain to the recipe's LUFS (one-pass loudnorm fell short)
            lu = audio.loudness(clip, it["desde"], d)
            gain = audio.gain_to(au["clips_lufs"], lu["lufs"], au.get("ganancia_min", -10), au.get("ganancia_max", 18))
            it["lufs"], it["ganancia_db"] = lu["lufs"], round(gain, 1)
            measured.append(lu["lufs"])
            steps.log(f"momento: {lu['lufs']} LUFS, ganancia {gain:.1f} dB")
        it["vol"] = 1.0 if gain is not None else float(cfg.get("vol_fondo", au.get("vol_fondo", 0.07)))
        fil = _bottom_filter(it, recipe, b, canvas, 1, subs, gain, it["vol"], zooms)
        out = os.path.join(work, f"a{k:02d}.mov")
        steps.run([config.FFMPEG_PATH, "-v", "error", "-y", *ins, "-filter_complex", fil, "-map", "[v]", "-map", "[a]",
                   "-t", f"{d}", *enc, "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", out], d, (k, len(tl["abajo"])))
        parts.append(out)
    bottom = os.path.join(work, "abajo.mov")
    steps.run(render.concat_copy(parts, bottom, os.path.join(work, "abajo.txt")))

    # --- 3. final ---
    steps.stage("Final: voz, música y volumen", 80, 97)
    ins = ["-i", band, "-i", bottom]
    fil = ["[0:v][1:v]vstack=inputs=2,format=yuv420p[v]"]
    mix, labels = ["[1:a]aresample=48000[ab]"], ["[ab]"]
    voices = []
    for blk, tb in zip(blocks, tl["blocks"]):
        if blk["tipo"] != "voz":
            continue
        k = len(voices)
        ins += ["-i", catalog.expand(blk["archivo"])]
        ms = int(tb["t0"] * 1000)
        mix.append(f"[{k + 2}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[v{k}]")
        labels.append(f"[v{k}]")
        voices.append({"archivo": catalog.expand(blk["archivo"]), "texto": blk.get("texto"), "toma": blk.get("toma"),
                       "tomas": blk.get("tomas"), "t0": round(tb["t0"], 3), "dur": round(tb["dur"], 3)})
    music, music_path = cfg.get("musica"), None
    if music:
        music_path = catalog.music_file(b, music["archivo"])
        idx = len(voices) + 2
        ins += render.music_inputs(music_path, music.get("desde", 0))
        kinds = recipe.get("musica", {}).get("ducking_en", [])
        windows = [(tb["t0"], tb["t1"]) for tb in tl["blocks"] if tb["tipo"] in kinds]
        mix.append(render.music_chain(idx, total, music, recipe.get("musica", {}), windows))
        labels.append("[mus]")
    mix.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,"
               f"loudnorm=I={au['final_lufs']}:TP=-1.5:LRA=11,aresample=48000[a]")
    out = catalog.expand(cfg["salida"])
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp_out = out[:-4] + ".part.mp4"
    steps.run([config.FFMPEG_PATH, "-v", "error", "-y", *ins, "-filter_complex", ";".join(fil + mix),
               "-map", "[v]", "-map", "[a]", "-t", f"{total}", *enc, *render.AAC, tmp_out], total)
    os.replace(tmp_out, out)

    steps.stage("Midiendo el resultado", 97, 99)
    for v in voices:
        v["lufs"] = audio.loudness(v["archivo"])["lufs"]
    return {
        "video": out, "total": total,
        "partes": [{"tipo": tb["tipo"], "bloque": tb["i"], "t0": round(tb["t0"], 3), "t1": round(tb["t1"], 3),
                    "dur": round(tb["dur"], 3)} for tb in tl["blocks"]],
        "laminas": [{"ref": l["ref"] if isinstance(l["ref"], str) else l["ref"]["tarjeta"],
                     "datos": None if isinstance(l["ref"], str) else l["ref"], "t0": l["t0"], "t1": l["t1"],
                     "fuente": l.get("fuente"), **({"propia": True} if l.get("propia") else {})}
                    for l in tl["laminas"]],
        "tramos": [{"t0": it["t0"], "t1": it["t1"], "tipo": it["kind"], "clip": catalog.expand(it["clip"]),
                    "desde": it["desde"], "hasta": round(it["desde"] + it["dur"], 3), "desde_por": it.get("desde_por"),
                    "fuente": _credit(it["credito"]), "categoria": it["cat"], "vol": it["vol"],
                    **({"lufs": it["lufs"], "ganancia_db": it["ganancia_db"]} if "lufs" in it else {}),
                    **({"subs": len(it.get("subs") or [])} if it.get("subs") else {}),
                    **({"zooms": it["zooms_usados"], "zoom_por": it["zoom_por"]} if it.get("zooms_usados") is not None else {}),
                    **({"zoom": False} if it["kind"] == "momento" and it.get("zoom") is False else {})}
                   for it in tl["abajo"]],
        "voces": voices,
        "musica": render.music_record(music, music_path, recipe.get("musica", {})),
        "lufs_clips": measured,
    }


def _credit(credit: str) -> dict:
    plat, login = credit.split(":", 1)
    return {"plataforma": plat, "login": login}
