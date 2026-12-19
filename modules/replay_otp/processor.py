"""Orchestration of replay_otp: player → game → replay → recording → guide.

    choose_player   op.gg's ranking (or the Riot ID given) → puuid and rank
    list_games      the games of that champion, queue and position, with summary
    record          download, open, record the stretches, join, vertical with
                    color and the credit JSON in outputs/replay_otp/<champion>_<date>/

The camera: the replay's native lock (keys.lock_camera, the player's key
twice) after every jump, the Replay API selection re-applied every 0.25 s
while the stretch plays (replay_api.Selection) and the zoom (fieldOfView).
"""
from __future__ import annotations

import json
import contextlib
import os
import shutil
import signal
import subprocess
import threading
import time

import config
from core import ffmpeg_runner, job_manager
from modules.replay_otp import keys, lcu, opgg, plan, render, replay_api
from modules.replay_otp.schema import ReplayOtpParams

OUT_ROOT = os.path.join(config.OUTPUT_FOLDER, "replay_otp")
# Seconds recorded before each stretch: FFmpeg takes ~0.5 s to start after
# the replay resumes, so the stretch begins inside this margin.
LEAD_S = 1.5
# Programs whose overlay ends up in the video (they draw over the game).
OVERLAYS = {"insights capture.exe": "Insights Capture", "overwolf.exe": "Overwolf"}


def _say(log, msg: str) -> None:
    (log or print)(msg)


def overlays_running() -> list[str]:
    """The overlay programs open now (their box shows in the recording)."""
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=15).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted({name for exe, name in OVERLAYS.items() if f'"{exe}"' in out})


def wait_overlays_closed(log=None, timeout: float = 900, every: float = 5) -> list[str]:
    """Waits (up to `timeout`) while an overlay program is open: its box would
    end up in the video. Returns what was open at the start."""
    first = overlays_running()
    if not first:
        return []
    _say(log, f"Aviso: {', '.join(first)} está abierto y su recuadro sale en el video. "
              "Espero a que lo cierres…")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(every)
        if not overlays_running():
            _say(log, "Listo, ya se cerró.")
            return first
    raise RuntimeError(f"{', '.join(first)} siguió abierto {timeout / 60:.0f} min: no grabé nada.")


def _check_at(key: str, zoom: float, ft: float, offset: float, timeline: dict, pid: int) -> dict:
    """Locks `key` one second before the timeline frame `ft`, plays to it and
    measures how far the centre of the screen is from the player."""
    replay_api.seek(ft - offset - 1.0)
    _aim(key, zoom)
    replay_api.set_playback(paused=False)
    time.sleep(1.0)
    replay_api.set_playback(paused=True)
    return plan.lock_distance(timeline, pid, ft, replay_api.look_point(replay_api.render()))


def find_key(candidates: list[str], zoom: float, frames_s: list[float], offset: float,
             timeline: dict, pid: int, log=None) -> tuple[str, dict]:
    """The hotkey that leaves the camera on the player (plan.lock_ok), trying
    the team's five keys at up to two timeline frames. Raises if none does."""
    tried = []
    for ft in frames_s:
        for key in candidates:
            check = _check_at(key, zoom, ft, offset, timeline, pid)
            tried.append(f"{key.upper()}@{ft / 60:.0f}′: {check.get('player')} u")
            if plan.lock_ok(check):
                return key, check
    raise RuntimeError("Ninguna tecla dejó la cámara en el jugador (a menos de "
                       f"{plan.LOCK_MAX_U} u): {'; '.join(tried)}. No grabé nada.")


def choose_player(client: lcu.Client, champion_id: int, riot_id: str = "", log=None) -> dict:
    """{riot_id, puuid, source, games_with_champion}."""
    if riot_id:
        return {"riot_id": riot_id, "puuid": client.puuid(riot_id), "source": "riot_id", "games_with_champion": None}
    rows = opgg.fetch(champion_id)
    best = opgg.pick(rows)
    r = best["rank"] or {}
    _say(log, f"OTP elegido en op.gg: {best['riot_id']} ({best['games']} partidas con el campeón, "
              f"{r.get('tier', '?')} {r.get('lp', '?')} LP)")
    return {"riot_id": best["riot_id"], "puuid": client.puuid(best["riot_id"]), "source": "opgg",
            "games_with_champion": best["games"]}


def list_games(client: lcu.Client, puuid: str, champion_id: int, queues: tuple[int, ...],
               position: str | None, champ_names: dict[int, str], count: int = 20) -> list[dict]:
    """The summaries (with rivals) of the history games that fit."""
    found = plan.filter_history(client.history(puuid, count), champion_id, queues, position)
    return [plan.summary(client.game(g["gameId"]), puuid, champ_names) for g in found]


def describe(s: dict) -> str:
    when = s["date"][:16].replace("T", " ")
    res = "Victoria" if s["win"] else "Derrota "
    vs = f"vs {s['lane_opponent']}" if s["lane_opponent"] else ""
    mins = f"{s['duration_s'] // 60}:{s['duration_s'] % 60:02d}"
    return (f"{s['game_id']}  {when} UTC  {lcu.QUEUE_NAMES.get(s['queue_id'], s['queue_id']):8} "
            f"{res}  {s['kda']:>8}  {mins:>5}  {s['lane'] or '?':7} {vs}\n"
            f"      rivales: {', '.join(s['opponents'])}")


def _out_dir(summ: dict) -> str:
    name = "".join(c for c in summ["champion"] if c.isalnum()) or "campeon"
    return os.path.join(OUT_ROOT, f"{name}_{summ['date'][:10]}")


def _aim(key: str, zoom: float) -> None:
    """Clean interface, zoom and the native lock on the player (after every jump)."""
    replay_api.set_render(fieldOfView=zoom, **replay_api.CLEAN_UI)
    if not keys.lock_camera(key):
        raise RuntimeError("No pude poner la ventana del juego al frente para fijar la cámara (no se tecleó "
                           "nada). Deja la repetición al frente mientras graba.")
    time.sleep(0.4)


def _record_screen(job_id: str, out: str, seconds: float, output_idx: int) -> None:
    """Resumes the replay and records `seconds` of the screen meanwhile."""
    errors: list[Exception] = []

    def go():
        try:
            ffmpeg_runner.run(render.capture_command(out, seconds, output_idx), job_id, total_duration=seconds)
        except Exception as exc:  # noqa: BLE001 - re-raised below, in the caller's thread
            errors.append(exc)

    replay_api.set_playback(paused=False, speed=1.0)
    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(seconds + 60)
    replay_api.set_playback(paused=True)
    if errors:
        raise errors[0]
    if th.is_alive() or not os.path.exists(out):
        raise RuntimeError("La grabación de un tramo no terminó.")


def _record_game(job_id: str, out_mp4: str, start: float, end: float, key: str, zoom: float) -> None:
    """The game's own recorder: lossless webm of [start, end], then h264."""
    webm = out_mp4[:-4] + ".webm"
    replay_api.start_recording(replay_api.recording_body(webm, start, end))
    time.sleep(0.8)
    _aim(key, zoom)                      # the recorder jumps to startTime: lock again
    replay_api.set_playback(paused=False, speed=1.0)
    replay_api.wait_recording(timeout=(end - start) * 6 + 60)
    replay_api.set_playback(paused=True)
    if not os.path.exists(webm) or os.path.getsize(webm) < 1024:
        raise RuntimeError("La grabadora del juego no dejó archivo (¿se minimizó el juego?).")
    ffmpeg_runner.run(render.transcode_command(webm, out_mp4), job_id, total_duration=end - start)
    os.remove(webm)


def _close_game(log=None) -> None:
    pid_game = replay_api.process_id()
    if not pid_game:
        return
    try:
        os.kill(int(pid_game), signal.SIGTERM)
    except OSError:
        return
    for _ in range(40):                  # wait until it is gone (it may write game.cfg on exit)
        if replay_api.process_id() is None:
            break
        time.sleep(0.5)
    time.sleep(1.0)


def record(params: ReplayOtpParams, job_id: str, log=None) -> dict:
    """Downloads and opens the replay of `params.game_id` and records it.
    With `params.sample`, only `sample_s` seconds of the first stretch."""
    client = lcu.Client()
    client.assert_idle()
    if not lcu.replay_api_enabled():
        raise RuntimeError("La Replay API del juego está apagada (EnableReplayApi=0 en game.cfg). "
                           "Actívala con: python -m modules.replay_otp --habilitar-api")
    over = wait_overlays_closed(log)
    champs = client.champions()
    champ = lcu.find_champion(champs, params.champion)
    names = {c["id"]: c["name"] for c in champs}
    who = choose_player(client, champ["id"], params.riot_id, log)
    game = client.game(params.game_id)
    summ = plan.summary(game, who["puuid"], names)
    if summ["champion"] != champ["name"]:
        raise ValueError(f"En la partida {params.game_id} {who['riot_id']} jugó {summ['champion']}, no {champ['name']}.")
    pid = plan.participant_id(game, who["puuid"])
    timeline = client.timeline(params.game_id)
    evts = plan.events(timeline, pid, params.kinds)
    wins = plan.windows(evts, summ["duration_s"], params.before, params.after, params.min_s, params.max_s)
    if not wins:
        raise ValueError("En esa partida no hay kills ni asistencias del jugador que grabar.")
    total = sum(w["end"] - w["start"] for w in wins)
    _say(log, f"Plan: {len(wins)} tramos, {total:.0f} s ({total / 60:.1f} min) · zoom {params.zoom:g} · "
              f"grabadora {params.recorder}")

    out_dir = _out_dir(summ)
    work = os.path.join(out_dir, "tramos")
    os.makedirs(work, exist_ok=True)

    window_changed = False
    cursor = contextlib.ExitStack()      # the parked cursor (keys.ParkedCursor), released in finally
    try:
        if params.recorder == "juego":
            backup = lcu.set_window_mode(2)
            window_changed = True
            _say(log, f"WindowMode=2 mientras graba (copia: {backup}).")
        bound = lcu.bind_unbound_select_keys()
        if bound:
            window_changed = True        # the game must be closed before putting them back
            _say(log, "Teclas de jugador asignadas mientras graba: "
                      + ", ".join(f"{n.replace('evtSelect', '')}={v}" for n, v in bound.items()))
        job_manager.update_job(job_id, status="processing", stage="Bajando la repetición…")
        client.prepare_replay(game, on_state=lambda m: job_manager.update_job(
            job_id, stage=f"Repetición: {m.get('state', '?')} {int(m.get('downloadProgress', 0) or 0) % 101} %"))
        _say(log, "Abriendo la repetición…")
        client.watch(params.game_id)
        replay_api.wait_ready(on_wait=lambda s: job_manager.update_job(job_id, stage=f"Cargando la repetición ({s:.0f} s)…"))
        time.sleep(3)
        replay_api.set_playback(paused=True)
        cursor.enter_context(keys.ParkedCursor())
        _say(log, "Cursor en el centro del juego hasta terminar (no muevas el mouse).")
        # Replay seconds vs game seconds (the timeline counts from the game's start).
        gt, pb = replay_api.game_time(), replay_api.playback().get("time", 0)
        offset = (gt - pb) if gt is not None else 0.0
        players = replay_api.wait_players()
        team = plan.team_name(next(p["teamId"] for p in game["participants"] if p["participantId"] == pid))
        riot_name = who["riot_id"].split("#")[0]
        _, _, entry = keys.find_player(players, summ["champion"], riot_name, team)
        name = replay_api.short_name(entry)
        candidates = keys.candidate_keys(players, summ["champion"], riot_name, team)

        # The key that really locks on him, measured against the timeline
        # (positions once a minute): the six frames nearest the first stretch (a support
        # stands on top of her ADC in lane, so early frames can be ambiguous).
        first = plan.sample_window(wins, params.sample_s) if params.sample else wins[0]
        frames_s = sorted((f["timestamp"] / 1000 for f in timeline.get("frames", []) if f["timestamp"] > 60000),
                          key=lambda t: abs(t - first["start"]))[:6]
        try:
            key, lock = find_key(candidates, params.zoom, frames_s, offset, timeline, pid, log)
        except RuntimeError:
            _close_game(log)
            raise
        _say(log, f"Cámara fija en {name} (tecla {key.upper()}): a {lock.get('player')} u de él en el minuto "
                  f"{lock.get('frame_s', 0) / 60:.0f}; el siguiente jugador, a {lock.get('nearest_other')} u. "
                  f"Desfase partida/repetición: {offset:+.2f} s")

        stretches = [plan.sample_window(wins, params.sample_s)] if params.sample else wins
        pieces = []
        for i, w in enumerate(stretches, 1):
            start = w["start"] - offset
            length = w["end"] - w["start"]
            out = os.path.join(work, f"tramo_{i:02d}.mp4")
            job_manager.update_job(job_id, stage=f"Grabando el tramo {i} de {len(stretches)} ({length:.0f} s)…")
            _say(log, f"Tramo {i}/{len(stretches)}: {w['start']:.0f}–{w['start'] + length:.0f} s de la partida "
                      f"({', '.join(w['events'])})")
            with replay_api.Selection(name):
                if params.recorder == "juego":
                    _record_game(job_id, out, start - LEAD_S, start + length, key, params.zoom)
                else:
                    replay_api.seek(start - LEAD_S)
                    _aim(key, params.zoom)
                    _record_screen(job_id, out, length + LEAD_S, params.output_idx)
            pieces.append(out)

        if not params.keep_open or window_changed:
            _close_game(log)
    finally:
        cursor.close()
        if window_changed:
            _close_game(log)             # no-op if already closed; it may rewrite its settings on exit
            if lcu.window_mode() is not None and os.path.exists(lcu.GAME_CFG + lcu.OVERRIDE_SUFFIX):
                old = lcu.restore_window_mode()
                _say(log, f"WindowMode restaurado a {old}.")
            back = lcu.restore_keybinds()
            if back:
                _say(log, f"Teclas de jugador devueltas a como estaban ({len(back)}).")

    prefix = "muestra_" if params.sample else ""
    master = os.path.join(out_dir, f"{prefix}maestro_1920x1080.mp4")
    lst = os.path.join(work, "lista.txt")
    with open(lst, "w", encoding="utf-8") as f:
        f.write(render.concat_list(pieces))
    job_manager.update_job(job_id, stage="Uniendo los tramos…")
    ffmpeg_runner.run(render.concat_command(lst, master), job_id)
    vertical = os.path.join(out_dir, f"{prefix}vertical_1080x1240.mp4")
    job_manager.update_job(job_id, stage="Vertical con color…")
    ffmpeg_runner.run(render.guide_command(master, vertical, params.look, params.lut, params.enhance), job_id,
                      total_duration=ffmpeg_runner.probe_duration(master), cwd=config.BASE_DIR)

    rank = client.rank(who["puuid"])
    credit = plan.credit(summ, rank, who["source"])
    credit.update(windows=[{**w, "start_replay": round(w["start"] - offset, 2)} for w in stretches],
                  duration_s=round(ffmpeg_runner.probe_duration(vertical) or 0, 2), sample=params.sample,
                  camera={"zoom": params.zoom, "key": key, "lock_check": lock, "recorder": params.recorder})
    cred_path = os.path.join(out_dir, f"{prefix}credito.json")
    with open(cred_path, "w", encoding="utf-8") as f:
        json.dump(credit, f, ensure_ascii=False, indent=2)
    if not params.sample:
        shutil.rmtree(work, ignore_errors=True)
    result = {"folder": out_dir, "master": master, "vertical": vertical, "credit": cred_path,
              "duration_s": credit["duration_s"], "windows": len(stretches), "lock_check": lock,
              "overlays": over}
    job_manager.update_job(job_id, status="done", progress=100, stage=None, result=result, output_path=vertical)
    return result
