"""soloqvalorant.com (the SoloQ Challenge of VALORANT): the public /arena page.

The page is a Next.js app: its data travels in `self.__next_f.push([1, "…"])`
chunks inside the HTML. We join them and pull every `"rows":[…]` array (the
ladders). Only that public page is read, never /api/, and a block is not forced.
"""
from __future__ import annotations

import json
import re

from modules.formats.sources.base import Source, now

URL = "https://soloqvalorant.com/arena"
_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
LADDERS = {"pro": "pro", "high": "elo", "casual": "casual"}
TIERS = {"Iron": "Hierro", "Bronze": "Bronce", "Silver": "Plata", "Gold": "Oro", "Platinum": "Platino",
         "Diamond": "Diamante", "Ascendant": "Ascendente", "Immortal": "Inmortal", "Radiant": "Radiante"}


def parse_arena(html: str) -> list[list[dict]]:
    """Every `rows` array in the page (one per ladder, or one with all of them)."""
    text = "".join(json.loads('"' + c + '"') for c in _PUSH.findall(html))
    dec, tables, i = json.JSONDecoder(), [], 0
    while True:
        i = text.find('"rows":[', i)
        if i < 0:
            break
        arr, end = dec.raw_decode(text, i + 7)
        tables.append(arr)
        i = end
    return tables


class SoloQValorant(Source):
    name = "soloqvalorant"
    label = "soloqvalorant.com"
    allowed_hosts = ("soloqvalorant.com", "www.soloqvalorant.com")

    def fetch_raw(self) -> dict:
        tables = parse_arena(self.get(URL))
        if not tables:
            raise RuntimeError("La página de soloqvalorant.com cambió: no encontré la tabla (rows).")
        return {"leido": now(), "tablas": tables}

    def normalize(self, raw: dict) -> list[dict]:
        rows = []
        for table in raw.get("tablas", []):
            for r in table:
                tier = r.get("tier")
                rank = " ".join(str(x) for x in (TIERS.get(tier, tier), r.get("division")) if x) or None
                comp = r.get("compForm") or {}
                rows.append({
                    "id": r.get("slug") or r.get("id"),
                    "nombre": r.get("displayName") or r.get("slug"),
                    "categoria": LADDERS.get(r.get("ladder"), r.get("ladder")),
                    "puesto": r.get("place"),
                    "victorias": r.get("wins") or 0,
                    "derrotas": r.get("losses") or 0,
                    "rango": rank,
                    "rr": r.get("rr"),
                    "resultados": r.get("recentResults") or "",
                    "en_vivo": bool(r.get("live")),
                    "plataformas": {k: v for k, v in (("twitch", r.get("twitchLogin")), ("kick", r.get("kickSlug"))) if v},
                    "foto": r.get("avatar") or r.get("image"),
                    "extra": {"agentes": [a.get("name") for a in (comp.get("agents") or [])[:3]],
                              "aces": comp.get("aces", 0), "multikills": comp.get("mk", 0), "acs": comp.get("acs"),
                              "riot": f"{r.get('riotName')}#{r.get('riotTag')}" if r.get("riotName") else None},
                })
        return rows

    def clip_urls(self, row: dict) -> list[tuple[str, str]]:
        out = []
        plats = row.get("plataformas") or {}
        if plats.get("twitch"):
            out.append(("twitch", f"https://www.twitch.tv/{plats['twitch']}/clips?filter=clips&range=24hr"))
        if plats.get("kick"):
            out.append(("kick", f"https://kick.com/{plats['kick']}/clips"))
        return out
