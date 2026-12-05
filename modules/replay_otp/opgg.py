"""The OTP of a champion in LAN, from op.gg's public ranking by champion.

`lol-api-summoner.op.gg/api/LAN/rankings/champions/{championId}` needs no key;
it answers 50 rows with the Riot ID, the games with that champion
(`most_champion_stat.play`) and the tier and LP (`summoner.league_stats`).
"""
from __future__ import annotations

import json
import urllib.request

URL = "https://lol-api-summoner.op.gg/api/LAN/rankings/champions/{champion_id}"
UA = "Mozilla/5.0"
# Among how many of the ones who play the champion the most the LP decides.
TOP_BY_GAMES = 10
TIERS = ["IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND",
         "MASTER", "GRANDMASTER", "CHALLENGER"]


def fetch(champion_id: int, timeout: float = 20) -> list[dict]:
    req = urllib.request.Request(URL.format(champion_id=int(champion_id)), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 - any network problem is the same for the user
        raise RuntimeError(f"No se pudo leer el ranking de op.gg ({exc}). Pasa el Riot ID con --riot-id.") from None
    return (data or {}).get("data") or []


def solo_rank(row: dict) -> dict | None:
    for stat in ((row.get("summoner") or {}).get("league_stats") or []):
        if stat.get("game_type") == "SOLORANKED" and (stat.get("tier_info") or {}).get("tier"):
            info = stat["tier_info"]
            return {"tier": info["tier"], "division": info.get("division"), "lp": info.get("lp") or 0}
    return None


def rank_key(rank: dict | None) -> tuple:
    if not rank:
        return (-1, 0, 0)
    tier = TIERS.index(rank["tier"]) if rank["tier"] in TIERS else -1
    # Division 1 is above 4: the smaller, the better (apex tiers have only 1).
    return (tier, -(rank.get("division") or 4), rank.get("lp") or 0)


def candidates(rows: list[dict]) -> list[dict]:
    """[{riot_id, games, rank}] for the rows with a Riot ID, most games first."""
    out = []
    for row in rows:
        s = row.get("summoner") or {}
        if not s.get("game_name") or not s.get("tagline"):
            continue
        out.append({"riot_id": f"{s['game_name']}#{s['tagline']}",
                    "games": int((row.get("most_champion_stat") or {}).get("play") or 0),
                    "rank": solo_rank(row)})
    return sorted(out, key=lambda c: -c["games"])


def pick(rows: list[dict], top: int = TOP_BY_GAMES) -> dict:
    """The one with the best solo/duo rank among the `top` who play the champion the most."""
    cands = candidates(rows)
    if not cands:
        raise RuntimeError("op.gg no trajo jugadores para ese campeón en LAN.")
    return max(cands[:top], key=lambda c: rank_key(c["rank"]))
