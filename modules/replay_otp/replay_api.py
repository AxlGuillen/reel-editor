"""The game's Replay API (https://127.0.0.1:2999), alive while a replay plays
and only with EnableReplayApi=1 in game.cfg.

- /replay/playback: time, paused, speed, length, seeking.
- /replay/render: camera (attached to a champion) and which parts of the
  interface show.
- /liveclientdata/playerlist: the ten players, to know how the game names the
  one the camera follows.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from modules.replay_otp.lcu import _ctx

BASE = "https://127.0.0.1:2999"

# The interface that gets in the way of a guide: replay controls, chat, the
# kill feed and the announcements (they carry other players' Riot IDs), the
# scoreboard, the timeline and the minimap (the vertical crops it anyway).
# Health bars stay: they say who is who in a fight.
CLEAN_UI = {
    "interfaceAll": True,
    "interfaceReplay": False, "interfaceChat": False, "interfaceTimeline": False,
    "interfaceScoreboard": False, "interfaceKillCallouts": False, "interfaceAnnounce": False,
    "interfaceMinimap": False, "interfaceNeutralTimers": False, "interfaceQuests": False,
    "interfaceFrames": False, "interfaceTarget": False, "interfaceScore": False,
    "healthBarChampions": True,
}


class ReplayApiError(RuntimeError):
    pass


def _call(method: str, path: str, body: dict | None = None, timeout: float = 5):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, context=_ctx(), timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise ReplayApiError(f"La Replay API respondió {exc.code} a {path}: "
                             f"{exc.read().decode('utf-8', 'replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise ReplayApiError(f"La Replay API no responde ({exc}).") from None
    return json.loads(raw) if raw.strip() else None


def playback() -> dict:
    return _call("GET", "/replay/playback")


def set_playback(**fields) -> dict:
    return _call("POST", "/replay/playback", fields)


def render() -> dict:
    return _call("GET", "/replay/render")


def set_render(**fields) -> dict:
    return _call("POST", "/replay/render", fields)


def players() -> list[dict]:
    return _call("GET", "/liveclientdata/playerlist") or []


def game_time() -> float | None:
    try:
        return float((_call("GET", "/liveclientdata/gamestats") or {}).get("gameTime"))
    except (ReplayApiError, TypeError, ValueError):
        return None


def process_id() -> int | None:
    try:
        return (_call("GET", "/replay/game") or {}).get("processID")
    except ReplayApiError:
        return None


def wait_ready(timeout: float = 240, on_wait=None) -> dict:
    """Waits until the replay is loaded (the API answers with a length)."""
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            pb = playback()
            if pb and pb.get("length", 0) > 0:
                return pb
        except ReplayApiError as exc:
            last = exc
        if on_wait:
            on_wait(time.time() - t0)
        time.sleep(2)
    raise ReplayApiError("La repetición no cargó a tiempo. ¿Está EnableReplayApi=1 en game.cfg? "
                         f"Último error: {last}")


def seek(t: float, timeout: float = 30) -> None:
    """Moves to second `t` paused and waits until the seek finishes."""
    set_playback(time=max(0.0, t), paused=True, speed=1.0)
    t0 = time.time()
    time.sleep(0.3)
    while time.time() - t0 < timeout:
        pb = playback()
        if not pb.get("seeking") and abs(pb.get("time", 0) - t) < 1.5:
            return
        time.sleep(0.25)


def selection_name(player_list: list[dict], riot_id: str, champion: str) -> str:
    """How the game names the player in /replay/render: the Riot ID name in
    current versions; the summoner name or the champion as a fallback."""
    name = riot_id.split("#")[0].lower()
    for p in player_list:
        game_name = (p.get("riotIdGameName") or p.get("riotId", "").split("#")[0] or p.get("summonerName", ""))
        if game_name.lower() == name:
            return p.get("riotId") or p.get("summonerName") or game_name
    for p in player_list:
        if (p.get("championName") or "").lower() == champion.lower():
            return p.get("riotId") or p.get("summonerName") or p["championName"]
    raise ReplayApiError(f"No encuentro a {riot_id} ({champion}) en la repetición.")


def follow(name: str, ui: dict | None = None) -> dict:
    """Camera attached to the player and the clean interface. Tries the full
    Riot ID and then only the name (the game took one or the other by version)."""
    fields = dict(CLEAN_UI if ui is None else ui)
    fields.update(cameraMode="top", cameraAttached=True)
    last = None
    for candidate in dict.fromkeys([name, name.split("#")[0]]):
        try:
            got = set_render(selectionName=candidate, **fields)
        except ReplayApiError as exc:
            last = exc
            continue
        if got and got.get("cameraAttached") and (got.get("selectionName") or "").lower() == candidate.lower():
            return got
        last = got
    raise ReplayApiError(f"La cámara no quedó fija en {name}: {last}")
