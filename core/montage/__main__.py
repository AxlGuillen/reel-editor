"""CLI of the montage engine.

  python -m core.montage <video.json>            render + preview + QA
  python -m core.montage <video.json> --check    validate and print the timeline
  python -m core.montage <video.json> --qa       check an already rendered video
  python -m core.montage tiempos <voz.wav> <guion-marcado.txt> <voz-tiempos.json>

Anime edits ("tipo": "anime" in the JSON), same commands plus:
  python -m core.montage portada <video.json>
  python -m core.montage hojas <video.json> <carpeta> [--fuente k] [--desde mm:ss] [--hasta mm:ss]
  python -m core.montage planos <episodio.mkv> <planos.json>
  python -m core.montage palabras <carpeta-voz> <palabras.json> [--prompt texto]

Exit code: 0 fine, 1 the QA (or FFmpeg) failed, 2 the JSON or its inputs are wrong.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from core.montage import align, qa, render, spec
from core.montage import timeline as T
from core.montage.anime import render as anime_render
from core.montage.anime import spec as anime_spec
from core.montage.anime import timeline as anime_time


def load(path: str):
    """The JSON's «tipo» picks the template; without it, the band-and-gameplay montage."""
    data = spec._read(os.path.abspath(path), "el JSON del video")
    kind = data.get("tipo")
    if kind is None:
        return spec.Video(path)
    if kind == "anime":
        return anime_spec.AnimeVideo(path, data)
    raise T.SpecError(f"tipo desconocido: {kind!r} (anime, o sin «tipo» para el montaje con láminas).")


def _extra(argv: list[str]) -> int:
    from core.montage.anime import extras

    p = argparse.ArgumentParser(prog=f"core.montage {argv[0]}")
    if argv[0] == "portada":
        p.add_argument("video")
        a = p.parse_args(argv[1:])
        print("\n".join(extras.cover(load(a.video))))
    elif argv[0] == "hojas":
        p.add_argument("video")
        p.add_argument("carpeta")
        p.add_argument("--fuente")
        p.add_argument("--desde", default="0")
        p.add_argument("--hasta")
        a = p.parse_args(argv[1:])
        end = anime_time.seconds(a.hasta) if a.hasta else None
        print("\n".join(extras.sheets(load(a.video), a.carpeta, a.fuente, anime_time.seconds(a.desde), end)))
    elif argv[0] == "planos":
        p.add_argument("video")
        p.add_argument("salida")
        a = p.parse_args(argv[1:])
        if not os.path.isfile(a.video):
            raise T.SpecError(f"Falta: {a.video}")
        print(f"{extras.scenes(a.video, a.salida)} planos en {a.salida}")
    else:
        p.add_argument("carpeta")
        p.add_argument("salida")
        p.add_argument("--prompt", default="")
        p.add_argument("--modelo", default="small")
        a = p.parse_args(argv[1:])
        print(f"{extras.words(a.carpeta, a.salida, a.prompt, a.modelo)} partes en {a.salida}")
    return 0


def _report(video) -> int:
    anime = getattr(video, "kind", "") == "anime"
    report = qa.check_anime(video) if anime else qa.check(video)
    report.update({"video": video.out, "preview": video.preview})
    path = os.path.join(video.work, "qa.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    for name, c in report["checks"].items():
        detail = "" if c["ok"] else json.dumps({k: v for k, v in c.items() if k != "ok"}, ensure_ascii=False)
        print(f"  QA {name:<11} {'ok' if c['ok'] else 'FALLA'}  {detail}")
    print(f"QA {'ok' if report['ok'] else 'FALLÓ'} · informe: {path}")
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if argv[:1] and argv[0] in ("portada", "hojas", "planos", "palabras"):
            return _extra(argv)
        if argv[:1] == ["tiempos"]:
            p = argparse.ArgumentParser(prog="core.montage tiempos")
            p.add_argument("voz")
            p.add_argument("guion")
            p.add_argument("salida")
            p.add_argument("--nota", default="")
            p.add_argument("--modelo", default="large-v3")
            a = p.parse_args(argv[1:])
            for f in (a.voz, a.guion):
                if not os.path.isfile(f):
                    raise T.SpecError(f"Falta: {f}")
            ratio = align.run(a.voz, a.guion, a.salida, a.nota, a.modelo)
            print(f"{a.salida} · coincidencia con el guion {ratio:.0%}")
            return 0
        p = argparse.ArgumentParser(prog="core.montage")
        p.add_argument("video")
        p.add_argument("--check", action="store_true", help="solo valida e imprime la línea de tiempo")
        p.add_argument("--qa", action="store_true", help="solo revisa la salida ya renderizada")
        p.add_argument("--sobrescribir", action="store_true", help="reemplaza la salida si ya existe")
        a = p.parse_args(argv)
        video = load(a.video)
        anime = getattr(video, "kind", "") == "anime"
        if a.check:
            print(video.describe() if anime else T.describe(video.timeline))
            if os.path.exists(video.out):
                print(f"ojo: la salida ya existe: {video.out}")
            return 0
        os.makedirs(video.work, exist_ok=True)
        if a.qa:
            return _report(video)
        if os.path.exists(video.out) and not a.sobrescribir:
            raise T.SpecError(f"La salida ya existe: {video.out} (usa --sobrescribir).")
        engine = anime_render if anime else render
        if anime:
            print(f"{video.name}: {video.total:.2f} s, {len(video.segments)} segmentos")
            for w in video.warnings:
                print(f"  ojo: {w}")
        else:
            print(f"{video.name}: {video.timeline.total:.2f} s, {len(video.timeline.pieces)} piezas")
        picture = engine.render_video(video)
        print("  audio…")
        sound = engine.render_audio(video)
        engine.mux(video, picture, sound)
        render.make_preview(video)
        print(f"salida: {video.out}\nvista previa: {video.preview}")
        return _report(video)
    except T.SpecError as exc:
        print(f"error:\n  {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
