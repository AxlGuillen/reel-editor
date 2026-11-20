"""The common interface of the data sources (one per tournament / game / site).

A source gives three things: today's table, the comparison with yesterday's, and
the clips of the day. Every adapter converts its site's data to the same rows, so
the formats and the render never know where the data came from:

    row = {"id", "nombre", "categoria", "puesto", "victorias", "derrotas", "rango",
           "rr", "resultados" ("WWL…", oldest first), "en_vivo",
           "plataformas": {"twitch": login, "kick": slug}, "foto", "extra": {...}}
"""
from __future__ import annotations

import datetime
import json
import re
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "Mozilla/5.0 (ReelForge; lectura de una página pública)"


class SourceBlocked(RuntimeError):
    """The site said no (403, 429, 503…): it is not forced."""


class Source:
    name = ""
    label = ""
    allowed_hosts: tuple[str, ...] = ()

    # --- what an adapter implements ---
    def fetch_raw(self) -> dict:
        raise NotImplementedError

    def normalize(self, raw: dict) -> list[dict]:
        raise NotImplementedError

    def clip_urls(self, row: dict) -> list[tuple[str, str]]:
        """[(platform, url of its clips page)] of a row."""
        return []

    # --- shared ---
    def table(self) -> dict:
        raw = self.fetch_raw()
        return {"fuente": self.name, "leido": raw.get("leido") or now(), "filas": self.normalize(raw), "raw": raw}

    def load(self, path: str) -> dict:
        """A table saved before: the raw one of this site or an already normalized one."""
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if "filas" in data:
            return data
        return {"fuente": self.name, "leido": data.get("leido"), "filas": self.normalize(data), "raw": data}

    def get(self, url: str, timeout: float = 60) -> str:
        """GET of a PUBLIC page of the site (never an /api/ path); a block is not retried."""
        check_public(url, self.allowed_hosts)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429, 503):
                raise SourceBlocked(f"{self.label or self.name} no dejó leer la página (HTTP {e.code}). "
                                    "No se insiste: probá más tarde o cargá una tabla guardada.") from None
            raise RuntimeError(f"{self.label or self.name}: HTTP {e.code} al leer {url}") from None


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def check_public(url: str, hosts: tuple[str, ...]) -> None:
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or (hosts and u.hostname not in hosts):
        raise ValueError(f"URL fuera de las páginas permitidas: {url}")
    if re.match(r"^/api(/|$)", u.path or "/", re.I):
        raise ValueError("Las fuentes solo leen páginas públicas, nunca /api/.")


def streak(results: str | None) -> str:
    """The current streak of a W/L string (oldest first): «3W», «2L» or «»."""
    if not results:
        return ""
    m = re.match(r"(W+|L+)", results[::-1])
    return f"{len(m.group(1))}{m.group(1)[0]}" if m else ""


def longest(results: str | None, letter: str) -> int:
    return max((len(x) for x in re.findall(f"{letter}+", results or "")), default=0)


def diff(today: dict, yesterday: dict | None) -> list[dict]:
    """Today's rows with what changed since yesterday's table, by category and place."""
    before = {r["id"]: r for r in (yesterday or {}).get("filas", [])}
    out = []
    for r in today["filas"]:
        a = before.get(r["id"]) or {}
        out.append({**r,
                    "puesto_ayer": a.get("puesto"),
                    "sube": (a["puesto"] - r["puesto"]) if a.get("puesto") and r.get("puesto") else None,
                    "hoy_v": (r.get("victorias") or 0) - (a.get("victorias") or 0),
                    "hoy_d": (r.get("derrotas") or 0) - (a.get("derrotas") or 0),
                    "racha": streak(r.get("resultados")),
                    "mejor_racha_v": longest(r.get("resultados"), "W"),
                    "peor_racha_d": longest(r.get("resultados"), "L"),
                    "nuevo": not a})
    out.sort(key=lambda r: (r.get("categoria") or "", r.get("puesto") or 999))
    return out


def top(rows: list[dict], categoria: str, n: int = 10) -> list[dict]:
    return sorted([r for r in rows if r.get("categoria") == categoria], key=lambda r: r.get("puesto") or 999)[:n]
