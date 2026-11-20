"""CLI of the fixed formats (the same as the UI, for Claude without a browser).

    python -m modules.formats recetas
    python -m modules.formats validar <config.json>
    python -m modules.formats render  <config.json>
    python -m modules.formats fuente <adaptador> tabla <salida.json>
    python -m modules.formats fuente <adaptador> diff  <hoy.json> <ayer.json> [--salida diff.json]
    python -m modules.formats fuente <adaptador> clips <tabla.json> <salida.json> [--horas 24]
    python -m modules.formats fuente <adaptador> bajar <clips.json> <carpeta> <índices|top:N>
    python -m modules.formats voz <lineas.json> <carpeta> [--marca axelsine_valo] [--tomas 1]
    python -m modules.formats palabras <salida.json> <clip.mp4:ini:fin> [...] [--modelo small]
"""
from __future__ import annotations

import argparse
import json
import sys

from core import job_manager
from modules.formats import catalog, schema


def cmd_recetas(_a) -> int:
    for r in catalog.listing(catalog.RECIPES):
        print(f"{r['id']:16} v{r.get('version', '?'):5} {r.get('motor', ''):7} {r.get('nombre', '')}")
    print("\nmarcas:", ", ".join(b["id"] for b in catalog.listing(catalog.BRANDS)))
    from modules.formats import sources
    print("fuentes:", ", ".join(s["id"] for s in sources.listing()))
    return 0


def cmd_validar(a) -> int:
    cfg = schema.load_config(a.config)
    recipe, brand = schema.resolve(cfg)
    print(f"OK · receta {recipe['id']} v{recipe['version']} ({recipe['motor']}) · marca {brand['id']}")
    if recipe["motor"] == "diario":
        from modules.formats import audio, timeline
        durs = {i: audio.duration(catalog.expand(b["archivo"])) for i, b in enumerate(cfg["bloques"]) if b["tipo"] == "voz"}
        tl = timeline.diario(cfg["bloques"], durs, cfg["abajo"], float(cfg.get("cola", recipe["audio"].get("cola", 0.5))))
        print(f"duración {tl['total']} s · {len(tl['laminas'])} láminas · {len(tl['abajo'])} tramos abajo")
    return 0


def cmd_render(a) -> int:
    from modules.formats import processor
    cfg = schema.load_config(a.config)
    job = job_manager.create_job(cfg["_path"], "")
    res = processor.render_config(cfg, job, verbose=True)
    print(f"\nlisto: {res['video']}\nmanifest: {res['manifest']}\nduración {res['duracion']} s · {res['lufs']} LUFS")
    return 0


def cmd_fuente(a) -> int:
    from modules.formats import sources
    src = sources.get(a.adaptador)
    if a.accion == "tabla":
        t = src.table()
        sources.save(t["raw"], a.args[0])
        print(f"{len(t['filas'])} filas → {a.args[0]}")
    elif a.accion == "diff":
        today, before = src.load(a.args[0]), src.load(a.args[1])
        rows = sources.diff(today, before)
        if a.salida:
            sources.save(rows, a.salida)
        for r in rows:
            mv = f"{r['sube']:+d}" if r.get("sube") else "  ="
            print(f"{r['categoria']:6} {str(r['puesto']):>3} ({mv:>3}) {r['nombre'][:18]:18} {r['victorias']:>2}-{r['derrotas']:<2}"
                  f" hoy {r['hoy_v']}-{r['hoy_d']} · {r.get('rango') or '-':14} · racha {r['racha']:4}"
                  f" · peor {r['peor_racha_d']}L{' · EN VIVO' if r.get('en_vivo') else ''}")
    elif a.accion == "clips":
        clips = sources.list_clips(src, src.load(a.args[0]), hours=a.horas)
        sources.save(clips, a.args[1])
        print(f"{len(clips)} clips → {a.args[1]}")
        for i, c in enumerate(clips[:40]):
            print(f"{i:3} {c.get('vistas') or 0:>6} {c['plataforma']:6} {c['jugador']} | {c['titulo']} | {c.get('dur')}")
    elif a.accion == "bajar":
        with open(a.args[0], encoding="utf-8") as fh:
            clips = json.load(fh)
        for name, status in sources.download(clips, a.args[1], sources.parse_selection(a.args[2], len(clips))):
            print(name, status)
    return 0


def cmd_voz(a) -> int:
    from modules.formats import voice
    with open(a.lineas, encoding="utf-8") as fh:
        lines = json.load(fh)
    brand = catalog.brand(a.marca)
    for r in voice.tts(lines, a.carpeta, brand["voz"], takes=a.tomas):
        print(f"{r['id']}{'_t' + str(r['toma']) if r['toma'] else ''}: {r['bytes']} bytes")
    return 0


def cmd_palabras(a) -> int:
    import os
    from modules.formats import voice
    out = {}
    for spec in a.tramos:
        f, ini, fin = spec.rsplit(":", 2)
        words = voice.words(f, float(ini), float(fin), a.modelo)
        out[os.path.basename(f)] = {"ini": float(ini), "fin": float(fin), "palabras": words}
        print(os.path.basename(f), "|", " ".join(w["w"] for w in words))
    with open(a.salida, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m modules.formats", description="Formatos fijos de ReelForge")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("recetas", help="lista recetas, marcas y fuentes").set_defaults(fn=cmd_recetas)
    for name in ("validar", "validate"):
        s = sub.add_parser(name, help="valida una configuración sin renderizar")
        s.add_argument("config")
        s.set_defaults(fn=cmd_validar)
    s = sub.add_parser("render", help="renderiza una configuración y escribe su manifest")
    s.add_argument("config")
    s.set_defaults(fn=cmd_render)
    s = sub.add_parser("fuente", help="tabla, diff, clips y bajar de una fuente de datos")
    s.add_argument("adaptador")
    s.add_argument("accion", choices=["tabla", "diff", "clips", "bajar"])
    s.add_argument("args", nargs="+")
    s.add_argument("--salida")
    s.add_argument("--horas", type=float, default=24)
    s.set_defaults(fn=cmd_fuente)
    s = sub.add_parser("voz", help="voces con Fish (una por línea, o varias tomas)")
    s.add_argument("lineas")
    s.add_argument("carpeta")
    s.add_argument("--marca", default="axelsine_valo")
    s.add_argument("--tomas", type=int, default=1)
    s.set_defaults(fn=cmd_voz)
    s = sub.add_parser("palabras", help="palabras con tiempos de tramos de clips (Whisper)")
    s.add_argument("salida")
    s.add_argument("tramos", nargs="+")
    s.add_argument("--modelo", default="small")
    s.set_defaults(fn=cmd_palabras)
    a = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):        # piped (Claude reads it): UTF-8, not the Windows code page
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return a.fn(a)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
