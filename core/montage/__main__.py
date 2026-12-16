"""CLI of the montage engine.

  python -m core.montage <video.json>            render + preview + QA
  python -m core.montage <video.json> --check    validate and print the timeline
  python -m core.montage <video.json> --qa       check an already rendered video
  python -m core.montage tiempos <voz.wav> <guion-marcado.txt> <voz-tiempos.json>

Exit code: 0 fine, 1 the QA (or FFmpeg) failed, 2 the JSON or its inputs are wrong.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from core.montage import align, qa, render, spec
from core.montage import timeline as T


def _report(video) -> int:
    report = qa.check(video)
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
        video = spec.Video(a.video)
        if a.check:
            print(T.describe(video.timeline))
            if os.path.exists(video.out):
                print(f"ojo: la salida ya existe: {video.out}")
            return 0
        os.makedirs(video.work, exist_ok=True)
        if a.qa:
            return _report(video)
        if os.path.exists(video.out) and not a.sobrescribir:
            raise T.SpecError(f"La salida ya existe: {video.out} (usa --sobrescribir).")
        print(f"{video.name}: {video.timeline.total:.2f} s, {len(video.timeline.pieces)} piezas")
        picture = render.render_video(video)
        print("  audio…")
        sound = render.render_audio(video)
        render.mux(video, picture, sound)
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
