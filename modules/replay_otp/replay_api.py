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
import math
import threading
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


def wait_players(count: int = 10, timeout: float = 60) -> list[dict]:
    """The player list once it has all `count` players: right after loading it
    can come empty or short (Akali, 06/12)."""
    t0, last = time.time(), []
    while time.time() - t0 < timeout:
        try:
            last = players()
        except ReplayApiError:
            last = []
        if len(last) >= count and all(p.get("championName") for p in last):
            return last
        time.sleep(1.0)
    raise ReplayApiError(f"La repetición solo trajo {len(last)} de {count} jugadores en {timeout:.0f} s.")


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


def short_name(entry: dict) -> str:
    """The name /replay/render takes as selectionName: the Riot ID name WITHOUT
    the tag (with «#TAG» the game leaves it empty, measured on 05/12)."""
    return entry.get("riotIdGameName") or (entry.get("riotId") or "").split("#")[0] or entry.get("championName", "")


class Selection:
    """Re-applies selectionName + cameraAttached every `every` seconds while a
    stretch plays: the game clears the selection as soon as the replay moves.
    On its own it does NOT move the camera (selecting Lux or Viktor gave the
    same path); the replay's native lock (keys.lock_camera) does, and this
    keeps the selection in step with it."""

    def __init__(self, name: str, every: float = 0.25):
        self.name, self.every = name, every
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            try:
                set_render(selectionName=self.name, cameraAttached=True)
            except ReplayApiError:
                pass
            self._stop.wait(self.every)

    def __enter__(self):
        self._th.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._th.join(2)


def look_point(state: dict) -> tuple[float, float]:
    """Where on the map (x, z) the centre of the screen is: the camera looks
    down at `cameraRotation.y` degrees from `cameraPosition`."""
    pos, pitch = state["cameraPosition"], math.radians(state["cameraRotation"]["y"])
    return pos["x"], pos["z"] + pos["y"] / math.tan(pitch)


# ---------------------------------------------------------------- recorder
def recording_body(path: str, start: float, end: float, width: int = 1920, height: int = 1080,
                   fps: int = 60) -> dict:
    """The game's own recorder: lossless webm of [start, end] at a fixed frame
    rate (it does not depend on what is on screen)."""
    return {"recording": True, "path": path.replace("\\", "/"), "codec": "webm", "lossless": True,
            "width": width, "height": height, "framesPerSecond": fps, "enforceFrameRate": True,
            "startTime": round(start, 3), "endTime": round(end, 3), "replaySpeed": 1.0}


def recording() -> dict:
    return _call("GET", "/replay/recording") or {}


def start_recording(body: dict) -> dict:
    return _call("POST", "/replay/recording", body)


def wait_recording(timeout: float, on_tick=None) -> dict:
    t0 = time.time()
    time.sleep(1.0)
    while time.time() - t0 < timeout:
        state = recording()
        if not state.get("recording"):
            return state
        if on_tick:
            on_tick(state)
        time.sleep(0.5)
    raise ReplayApiError("La grabadora del juego no terminó a tiempo.")
