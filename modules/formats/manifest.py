"""The manifest written next to every video: what was used and what came out, so each
video can be crossed later with its views (config and recipe version, part durations,
measured LUFS, music, slides with their times, the bottom spans with their source and
the voices with their takes)."""
from __future__ import annotations

import datetime
import json
import os

VERSION = 1


def path_for(video: str) -> str:
    return os.path.splitext(video)[0] + ".manifest.json"


def build(cfg: dict, recipe: dict, brand: dict, result: dict, final: dict, elapsed: float,
          commit: str | None = None) -> dict:
    clean_cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    video = result["video"]
    size = os.path.getsize(video) if os.path.isfile(video) else None
    return {
        "manifest": VERSION,
        "generado": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "reelforge": commit,
        "receta": {k: recipe.get(k) for k in ("id", "version", "motor", "nombre")},
        "marca": brand.get("id"),
        "config_archivo": cfg.get("_path"),
        "config": clean_cfg,
        "video": {"archivo": video, "duracion": result.get("total"), "lufs": final.get("lufs"),
                  "pico_dbtp": final.get("peak"), "mb": round(size / 1e6, 1) if size else None},
        "lufs": {"final": final.get("lufs"), "objetivo_final": recipe.get("audio", {}).get("final_lufs"),
                 "clips": result.get("lufs_clips", []),
                 "objetivo_clips": recipe.get("audio", {}).get("clips_lufs")},
        "partes": result.get("partes", []),
        "laminas": result.get("laminas", []),
        "tramos": result.get("tramos", []),
        "voces": result.get("voces", []),
        "musica": result.get("musica"),
        **({"emocion": result["emocion"]} if result.get("emocion") else {}),
        "tiempos": {"render_s": round(elapsed, 1)},
    }


def write(data: dict) -> str:
    path = path_for(data["video"]["archivo"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def read(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)
