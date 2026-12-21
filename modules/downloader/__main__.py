"""CLI del downloader por lote (equivalente a /api/downloader/batch).

    python -m modules.downloader lote listar <perfil> [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD] [--limite N]
    python -m modules.downloader lote bajar <manifiesto.json | carpeta | urls.txt> [--solo N]
        [--modo audio|video] [--calidad 192] [--pausa 8-20] [--transcribir] [--idioma es] [--modelo large-v3-turbo]
    python -m modules.downloader lote transcribir <carpeta> [--idioma es] [--modelo large-v3-turbo]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from modules.downloader import batch
from modules.downloader.schema import AUDIO_QUALITIES, VIDEO_QUALITIES


def _say(text: str) -> None:
    print(text, flush=True)


def _pause(text: str) -> tuple[float, float]:
    try:
        lo, _, hi = text.partition("-")
        lo, hi = float(lo), float(hi or lo)
    except ValueError:
        raise SystemExit(f"--pausa va como MIN-MAX en segundos, p. ej. 8-20 (llegó {text!r}).")
    if not 0 <= lo <= hi <= 600:
        raise SystemExit("--pausa: 0 ≤ MIN ≤ MAX ≤ 600.")
    return lo, hi


def _rows_and_folder(source: str, creator: str | None) -> tuple[list[dict], str]:
    if os.path.isdir(source):
        source = os.path.join(source, batch.MANIFEST)
    if source.lower().endswith(".json"):
        return batch.read_manifest(source), os.path.dirname(os.path.abspath(source))
    with open(source, encoding="utf-8") as f:
        rows = batch.rows_from_urls(f.read().splitlines())
    return rows, batch.folder_for(creator or os.path.splitext(os.path.basename(source))[0])


def cmd_list(a) -> None:
    since, until = batch.parse_day(a.desde), batch.parse_day(a.hasta)
    t0 = time.monotonic()
    creator, rows = batch.list_profile(a.perfil, since, until, a.limite, log=_say)
    folder = batch.folder_for(creator)
    path = batch.write_manifest(folder, rows, {"perfil": a.perfil, "creador": creator, "desde": since,
                                               "hasta": until, "listado": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _say(f"{creator}: {len(rows)} videos ({since or 'sin inicio'} → {until or 'hoy'}) en {time.monotonic() - t0:.1f} s")
    for r in rows[:5]:
        _say(f"  {r['fecha']}  {r['duracion'] or '?':>4} s  {r['id']}  {r['descripcion'][:60]}")
    if len(rows) > 5:
        _say(f"  … y {len(rows) - 5} más")
    _say(f"Manifiesto: {path}")


def cmd_download(a) -> None:
    rows, folder = _rows_and_folder(a.fuente, a.creador)
    if a.solo:
        rows = rows[:a.solo]
    quality = a.calidad or ("192" if a.modo == "audio" else "1080")
    if quality not in (AUDIO_QUALITIES if a.modo == "audio" else VIDEO_QUALITIES):
        raise SystemExit(f"Calidad inválida para {a.modo}: {quality}")
    if a.transcribir and a.modo != "audio":
        raise SystemExit("--transcribir va con --modo audio.")
    pause = _pause(a.pausa)
    _say(f"Lote: {len(rows)} videos → {folder} ({a.modo} {quality}, pausas de {pause[0]:g}–{pause[1]:g} s)")
    rep = batch.run_batch(rows, folder, a.modo, quality, pause,
                          on_progress=lambda i, n, row, r: _say(f"[{i}/{n}] {row['id']}"), log=_say)
    _say(f"Bajados {len(rep['ok'])}, ya estaban {len(rep['saltados'])}, fallaron {len(rep['fallidos'])} "
         f"en {rep['segundos']:.0f} s (pausas {rep['pausas_s']:.0f} s). Bloqueos: {rep['bloqueos']}")
    if rep["detenido"]:
        _say(f"DETENIDO: {rep['detenido']}")
    if a.transcribir and not rep["detenido"]:
        tr = batch.transcribe_folder(folder, a.idioma, a.modelo, ids=[r["id"] for r in rows], log=_say)
        rep["transcripcion"] = tr
        batch.write_report(folder, rep)
        _say(f"Transcritos {len(tr['ok'])} (ya estaban {len(tr['saltados'])}, fallaron {len(tr['fallidos'])}) "
             f"en {tr['segundos']:.0f} s")
    _say(f"Reporte: {os.path.join(folder, batch.REPORT)}")


def cmd_transcribe(a) -> None:
    tr = batch.transcribe_folder(a.carpeta, a.idioma, a.modelo, log=_say)
    _say(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in tr.items()}, ensure_ascii=False))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m modules.downloader")
    sub = ap.add_subparsers(dest="grupo", required=True)
    lote = sub.add_parser("lote", help="descarga por lote").add_subparsers(dest="cmd", required=True)

    p = lote.add_parser("listar", help="lista un perfil en un manifiesto")
    p.add_argument("perfil")
    p.add_argument("--desde")
    p.add_argument("--hasta")
    p.add_argument("--limite", type=int)
    p.set_defaults(fn=cmd_list)

    p = lote.add_parser("bajar", help="baja un manifiesto, una carpeta o un .txt de links")
    p.add_argument("fuente")
    p.add_argument("--solo", type=int, help="solo los primeros N")
    p.add_argument("--modo", default="audio", choices=["audio", "video"])
    p.add_argument("--calidad")
    p.add_argument("--pausa", default="8-20", help="segundos entre descargas, MIN-MAX (al azar)")
    p.add_argument("--transcribir", action="store_true")
    p.add_argument("--idioma", default="es")
    p.add_argument("--modelo", default="large-v3-turbo")
    p.add_argument("--creador", help="nombre de la carpeta para un .txt de links")
    p.set_defaults(fn=cmd_download)

    p = lote.add_parser("transcribir", help="transcribe los audios de una carpeta de lote")
    p.add_argument("carpeta")
    p.add_argument("--idioma", default="es")
    p.add_argument("--modelo", default="large-v3-turbo")
    p.set_defaults(fn=cmd_transcribe)

    a = ap.parse_args(argv)
    try:
        a.fn(a)
    except ValueError as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
