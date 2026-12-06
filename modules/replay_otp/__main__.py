"""CLI of replay_otp (the UI comes once this works).

    python -m modules.replay_otp Lux --riot-id "eapc#LAN" --posicion mid
        → lists his Lux games (fecha, resultado, KDA, rivales) and exits
    python -m modules.replay_otp Lux --riot-id "eapc#LAN" --partida <gameId> --muestra
        → records a 20 s sample of the first stretch (to check before the whole thing)
    python -m modules.replay_otp Lux --riot-id "eapc#LAN" --partida <gameId>
        → records the whole plan: maestro, vertical con color y crédito
    python -m modules.replay_otp Lux --posicion mid
        → without --riot-id, the OTP comes from op.gg's ranking in LAN
    python -m modules.replay_otp Lux --riot-id "eapc#LAN" --partida <gameId> --grabadora juego --sin-bordes
        → the game's own recorder (WindowMode=2 while recording, restored after)
    python -m modules.replay_otp --habilitar-api
        → sets EnableReplayApi=1 in game.cfg (keeps a copy)
    python -m modules.replay_otp --restaurar-ventana
        → puts back WindowMode from its copy (if a run was cut)
"""
from __future__ import annotations

import argparse
import sys

from core import job_manager
from modules.replay_otp import lcu, plan, processor
from modules.replay_otp.schema import ReplayOtpParams


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m modules.replay_otp", description="Gameplay de un OTP de LAN desde su repetición.")
    ap.add_argument("campeon", nargs="?", help="nombre del campeón (Lux, Kai'Sa, …)")
    ap.add_argument("--riot-id", default="", help="«nombre#TAG»; sin él, el OTP del ranking de op.gg")
    ap.add_argument("--posicion", default=None, help="top, jungla, mid, adc o support")
    ap.add_argument("--cola", default="ambas", choices=list(lcu.QUEUES))
    ap.add_argument("--partida", type=int, default=None, help="gameId; sin él, solo lista las partidas")
    ap.add_argument("--muestra", action="store_true", help="graba solo una muestra del primer tramo")
    ap.add_argument("--muestra-s", type=float, default=20.0)
    ap.add_argument("--antes", type=float, default=plan.BEFORE_S)
    ap.add_argument("--despues", type=float, default=plan.AFTER_S)
    ap.add_argument("--min", dest="min_s", type=float, default=plan.MIN_S)
    ap.add_argument("--max", dest="max_s", type=float, default=plan.MAX_S)
    ap.add_argument("--eventos", default=",".join(plan.EVENT_KINDS), help="kill, assist, death")
    ap.add_argument("--look", default="vivid")
    ap.add_argument("--lut", default="")
    ap.add_argument("--realce", type=int, default=0)
    ap.add_argument("--dejar-abierta", action="store_true", help="no cierra la repetición al terminar")
    ap.add_argument("--monitor", type=int, default=0, help="índice del monitor donde se ve la repetición")
    ap.add_argument("--zoom", type=float, default=None, help="fieldOfView de la cámara (el juego usa 40; por omisión 28)")
    ap.add_argument("--grabadora", default="pantalla", choices=["pantalla", "juego"],
                    help="pantalla (captura del monitor) o juego (la grabadora interna de la repetición)")
    ap.add_argument("--sin-bordes", action="store_true",
                    help="OK para poner WindowMode=2 en game.cfg mientras graba la grabadora del juego")
    ap.add_argument("--restaurar-ventana", action="store_true", help="regresa WindowMode al valor de la copia")
    ap.add_argument("--habilitar-api", action="store_true", help="pone EnableReplayApi=1 en game.cfg")
    a = ap.parse_args(argv)

    try:
        if a.habilitar_api:
            if lcu.replay_api_enabled():
                print("La Replay API ya estaba activada.")
            else:
                backup = lcu.enable_replay_api()
                print(f"Listo: EnableReplayApi=1. Copia del archivo original: {backup}")
            return 0
        if a.restaurar_ventana:
            old = lcu.restore_window_mode()
            print(f"WindowMode restaurado a {old}." if old is not None else "No había copia de WindowMode que restaurar.")
            return 0
        if not a.campeon:
            ap.error("falta el campeón")
        params = ReplayOtpParams(
            champion=a.campeon, riot_id=a.riot_id, position=a.posicion, queue=a.cola, game_id=a.partida,
            sample=a.muestra, sample_s=a.muestra_s, before=a.antes, after=a.despues, min_s=a.min_s,
            max_s=a.max_s, kinds=tuple(k.strip() for k in a.eventos.split(",") if k.strip()),
            look=a.look, lut=a.lut, enhance=a.realce, keep_open=a.dejar_abierta, output_idx=a.monitor,
            recorder=a.grabadora, borderless_ok=a.sin_bordes,
            **({"zoom": a.zoom} if a.zoom is not None else {}),
        ).validate()

        if params.game_id is None:
            client = lcu.Client()
            champs = client.champions()
            champ = lcu.find_champion(champs, params.champion)
            who = processor.choose_player(client, champ["id"], params.riot_id)
            games = processor.list_games(client, who["puuid"], champ["id"], lcu.QUEUES[params.queue],
                                         params.position, {c["id"]: c["name"] for c in champs})
            pos = f" de {params.position}" if params.position else ""
            print(f"\nPartidas de {champ['name']}{pos} de {who['riot_id']} (últimas 20 del historial):")
            if not games:
                print("  ninguna. Prueba sin --posicion o con otra --cola.")
            for s in games:
                print("  " + processor.describe(s))
            print("\nElige una y vuelve a correr con --partida <gameId> (y --muestra la primera vez).")
            return 0

        job = job_manager.create_job("", "")
        res = processor.record(params, job)
        lock = res.get("lock_check") or {}
        print(f"\nCámara: a {lock.get('player')} u del jugador (el siguiente, a {lock.get('nearest_other')} u)")
        print(f"\nListo ({res['windows']} tramos, {res['duration_s']:.0f} s):\n  maestro:  {res['master']}"
              f"\n  vertical: {res['vertical']}\n  crédito:  {res['credit']}")
        return 0
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
