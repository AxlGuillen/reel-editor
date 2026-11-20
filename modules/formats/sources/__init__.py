"""Registry of data sources and the clip helpers they share (yt-dlp).

To add a source: a module here with a `Source` subclass (fetch_raw, normalize,
clip_urls) and one line in ADAPTERS. The formats and the render don't change.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import time

from modules.formats import timeline
from modules.formats.sources.base import Source, SourceBlocked, diff, top  # noqa: F401
from modules.formats.sources.soloqvalorant import SoloQValorant

ADAPTERS: dict[str, type[Source]] = {SoloQValorant.name: SoloQValorant}


def get(name: str) -> Source:
    try:
        return ADAPTERS[name]()
    except KeyError:
        raise ValueError(f"No hay una fuente «{name}» (hay: {', '.join(ADAPTERS)}).") from None


def listing() -> list[dict]:
    return [{"id": k, "nombre": v.label} for k, v in ADAPTERS.items()]


def _flat(url: str, limit: int = 40) -> list[dict]:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": limit, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        return list(info.get("entries") or [])
    except Exception:
        return []


def list_clips(source: Source, table: dict, hours: float = 24, lister=_flat) -> list[dict]:
    """The clips of the last `hours` of every row (most viewed first)."""
    limit = time.time() - hours * 3600
    jobs = [(r, plat, url) for r in table["filas"] for plat, url in source.clip_urls(r)]
    out = []
    with cf.ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(lister, url): (r, plat) for r, plat, url in jobs}
        for f in cf.as_completed(futs):
            r, plat = futs[f]
            for e in f.result():
                ts = e.get("timestamp") or 0
                if ts and ts < limit:
                    continue
                out.append({"jugador": r.get("nombre"), "id": r.get("id"),
                            "login": (r.get("plataformas") or {}).get(plat), "categoria": r.get("categoria"),
                            "puesto": r.get("puesto"), "plataforma": plat, "titulo": e.get("title"),
                            "vistas": e.get("view_count"), "dur": e.get("duration"), "ts": ts,
                            "url": e.get("url") or e.get("webpage_url")})
    out.sort(key=lambda c: -(c.get("vistas") or 0))
    return out


def clip_name(i: int, clip: dict) -> str:
    return f"{i:02d}_{(clip.get('login') or 'x').lower()}_{timeline.slug(clip.get('titulo') or '')}.mp4"


def download(clips: list[dict], folder: str, indices: list[int]) -> list[tuple[str, str]]:
    """Downloads the chosen clips (up to 1080p) as NN_<login>_<title>.mp4. Skips the ones already there."""
    import yt_dlp
    import config
    os.makedirs(folder, exist_ok=True)

    def one(i):
        c = clips[i]
        name = clip_name(i, c)
        dst = os.path.join(folder, name)
        if os.path.exists(dst):
            return name, "ya estaba"
        opts = {"quiet": True, "no_warnings": True, "outtmpl": dst, "merge_output_format": "mp4",
                "format": "bv*[height<=1080]+ba/b[height<=1080]/b", "ffmpeg_location": config.FFMPEG_PATH}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([c["url"]])
        except Exception as e:
            return name, f"error: {str(e)[-200:]}"
        return name, "ok" if os.path.exists(dst) else "error"

    with cf.ThreadPoolExecutor(6) as ex:
        return list(ex.map(one, indices))


def parse_selection(sel: str, total: int) -> list[int]:
    if sel.startswith("top:"):
        return list(range(min(total, int(sel.split(":")[1]))))
    idx = [int(x) for x in re.split(r"[,\s]+", sel.strip()) if x]
    bad = [i for i in idx if not 0 <= i < total]
    if bad:
        raise ValueError(f"Índices fuera de la lista: {bad}")
    return idx


def save(data, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
