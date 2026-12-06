"""Pure decisions of the module: which games fit, their summary for the list,
the credit data and which stretches of the replay get recorded.

Nothing here talks to the client or runs FFmpeg, so all of it is tested."""
from __future__ import annotations

import math

from modules.pasarela.insights import merge_windows

# --posicion → (lane, role) as the client's match history writes them. Bottom
# needs the role to tell the ADC from the support.
POSITIONS = {
    "top": ("TOP", None), "jungla": ("JUNGLE", None), "mid": ("MIDDLE", None),
    "adc": ("BOTTOM", "CARRY"), "support": ("BOTTOM", "SUPPORT"),
}
ALIASES = {"jungle": "jungla", "jg": "jungla", "middle": "mid", "medio": "mid", "bot": "adc",
           "carry": "adc", "sup": "support", "soporte": "support", "supp": "support"}

# Recording budget (seconds of the final video) and the window around each
# event of the player. The windows widen until the budget's minimum.
MIN_S, MAX_S = 240, 300
BEFORE_S, AFTER_S = 10.0, 4.0
MAX_BEFORE_S = 30.0
EVENT_KINDS = ("kill", "assist")
ALL_KINDS = ("kill", "assist", "death")


def position(name: str | None) -> str | None:
    if not name:
        return None
    key = ALIASES.get(name.lower(), name.lower())
    if key not in POSITIONS:
        raise ValueError(f"Posición desconocida: «{name}». Opciones: {', '.join(POSITIONS)}.")
    return key


def plays_position(participant: dict, pos: str | None) -> bool:
    if not pos:
        return True
    lane, role = POSITIONS[pos]
    tl = participant.get("timeline") or {}
    if tl.get("lane") != lane:
        return False
    return role is None or tl.get("role") == role


def filter_history(games: list[dict], champion_id: int, queues: tuple[int, ...], pos: str | None) -> list[dict]:
    """The history entries (one participant: the player) with that champion,
    queue and position, newest first."""
    out = []
    for g in games:
        if g.get("queueId") not in queues or not g.get("participants"):
            continue
        p = g["participants"][0]
        if p.get("championId") == champion_id and plays_position(p, pos):
            out.append(g)
    return sorted(out, key=lambda g: g.get("gameCreation", 0), reverse=True)


def participant_id(game: dict, puuid: str) -> int:
    for ident in game.get("participantIdentities") or []:
        if (ident.get("player") or {}).get("puuid") == puuid:
            return ident["participantId"]
    raise ValueError("El jugador no aparece en esa partida.")


def _riot_id(ident: dict) -> str:
    p = ident.get("player") or {}
    return f"{p.get('gameName', '')}#{p.get('tagLine', '')}".strip("#")


def summary(game: dict, puuid: str, champ_names: dict[int, str]) -> dict:
    """What the list shows and what the credit keeps, from the full game
    detail (all ten participants)."""
    pid = participant_id(game, puuid)
    parts = {p["participantId"]: p for p in game["participants"]}
    idents = {i["participantId"]: i for i in game["participantIdentities"]}
    me = parts[pid]
    s = me["stats"]
    enemies = [p for p in game["participants"] if p["teamId"] != me["teamId"]]
    tl = me.get("timeline") or {}
    lane_opp = next((p for p in enemies if (p.get("timeline") or {}).get("lane") == tl.get("lane")
                     and (tl.get("lane") != "BOTTOM" or (p.get("timeline") or {}).get("role") == tl.get("role"))), None)
    name = lambda p: champ_names.get(p["championId"], str(p["championId"]))  # noqa: E731
    return {
        "game_id": game["gameId"],
        "date": game.get("gameCreationDate", ""),
        "queue_id": game.get("queueId"),
        "version": game.get("gameVersion", ""),
        "duration_s": game.get("gameDuration", 0),
        "riot_id": _riot_id(idents[pid]),
        "champion": name(me),
        "lane": tl.get("lane", ""),
        "role": tl.get("role", ""),
        "win": bool(s.get("win")),
        "kda": f"{s.get('kills', 0)}/{s.get('deaths', 0)}/{s.get('assists', 0)}",
        "cs": s.get("totalMinionsKilled", 0) + s.get("neutralMinionsKilled", 0),
        "lane_opponent": name(lane_opp) if lane_opp else None,
        "opponents": [name(p) for p in enemies],
        "allies": [name(p) for p in game["participants"] if p["teamId"] == me["teamId"] and p is not me],
    }


def events(timeline: dict, pid: int, kinds: tuple[str, ...] = EVENT_KINDS) -> list[tuple[float, str]]:
    """(second of the game, kind) of the champion kills the player took part in."""
    out = []
    for frame in timeline.get("frames") or []:
        for e in frame.get("events") or []:
            if e.get("type") != "CHAMPION_KILL":
                continue
            t = e.get("timestamp", 0) / 1000
            if "kill" in kinds and e.get("killerId") == pid:
                out.append((t, "kill"))
            elif "assist" in kinds and pid in (e.get("assistingParticipantIds") or []):
                out.append((t, "assist"))
            elif "death" in kinds and e.get("victimId") == pid:
                out.append((t, "death"))
    return sorted(out)


def _total(windows: list[dict]) -> float:
    return sum(w["end"] - w["start"] for w in windows)


def _score(w: dict) -> float:
    return sum({"kill": 2, "assist": 1, "death": 0.5}.get(k, 0) for k in w["events"])


def windows(evts: list[tuple[float, str]], duration: float, before: float = BEFORE_S,
            after: float = AFTER_S, min_s: float = MIN_S, max_s: float = MAX_S) -> list[dict]:
    """The stretches to record: [t − before, t + after] around each event,
    joined when they touch. Widened (more before) while the total is under
    `min_s`; if it passes `max_s`, the weakest stretches go (kills weigh 2,
    assists 1) and the rest stay in order."""
    if not evts:
        return []
    b = before
    wins = merge_windows(evts, b, after, duration)
    while _total(wins) < min_s and b < MAX_BEFORE_S:
        b = min(MAX_BEFORE_S, b + 4)
        wins = merge_windows(evts, b, after, duration)
    if _total(wins) > max_s:
        keep = sorted(wins, key=lambda w: (-_score(w), w["start"]))
        chosen, total = [], 0.0
        for w in keep:
            length = w["end"] - w["start"]
            if total + length <= max_s:
                chosen.append(w)
                total += length
        wins = sorted(chosen, key=lambda w: w["start"]) or [keep[0]]
    return wins


LOCK_MAX_U = 500


def lock_ok(check: dict, limit: float = LOCK_MAX_U) -> bool:
    """The camera is on the player: within `limit` map units of him and not
    nearer to someone else."""
    d = check.get("player")
    return d is not None and d <= limit and (check.get("nearest_other") is None or d <= check["nearest_other"])


def team_name(team_id: int) -> str:
    return "ORDER" if team_id == 100 else "CHAOS"


def sample_window(wins: list[dict], seconds: float) -> dict:
    """The sample: `seconds` from the start of the strongest stretch (kills
    weigh 2, assists 1), longer than the stretch if needed."""
    best = max(wins, key=lambda w: (_score(w), -w["start"]))
    return {**best, "end": round(best["start"] + seconds, 3)}


def credit(summ: dict, rank: dict, source: str) -> dict:
    """The credit for the guide's slide («la partida es de él»)."""
    solo = rank.get("solo") or rank.get("flex") or {}
    return {
        "riot_id": summ["riot_id"],
        "rank": solo,
        "rank_queue": "solo" if rank.get("solo") else ("flex" if rank.get("flex") else None),
        "champion": summ["champion"],
        "position": summ["lane"].lower() if summ["lane"] else None,
        "game_id": summ["game_id"],
        "date": summ["date"],
        "queue_id": summ["queue_id"],
        "result": "victoria" if summ["win"] else "derrota",
        "kda": summ["kda"],
        "cs": summ["cs"],
        "lane_opponent": summ["lane_opponent"],
        "opponents": summ["opponents"],
        "version": summ["version"],
        "source": source,
    }


def lock_distance(timeline: dict, pid: int, t: float, look: tuple[float, float]) -> dict:
    """How far the centre of the screen is from the player, against the
    positions the timeline keeps once a minute: at the frame nearest to `t`,
    the distance to the player and to the nearest other one (map units; the
    vertical crop is ~1,000 wide at the default zoom)."""
    frames = timeline.get("frames") or []
    if not frames:
        return {}
    f = min(frames, key=lambda fr: abs(fr.get("timestamp", 0) / 1000 - t))
    dists = {}
    for key, pf in (f.get("participantFrames") or {}).items():
        pos = pf.get("position") or {}
        dists[int(key)] = math.dist(look, (pos.get("x", 0), pos.get("y", 0)))
    others = [d for k, d in dists.items() if k != pid]
    return {"frame_s": round(f.get("timestamp", 0) / 1000, 1), "player": round(dists.get(pid, float("inf"))),
            "nearest_other": round(min(others)) if others else None}
