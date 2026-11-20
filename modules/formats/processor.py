"""Renders the config of one video with its recipe and writes the manifest next to it.
The same function serves the CLI and the UI (each one with its job in job_manager)."""
from __future__ import annotations

import hashlib
import os
import subprocess
import time
import traceback

import config
from core import job_manager
from modules.formats import audio, catalog, manifest, render, schema
from modules.formats.engines import diario, top_n

ENGINES = {"diario": diario.build, "top_n": top_n.build}


def work_dir(cfg: dict) -> str:
    if cfg.get("trabajo"):
        return catalog.expand(cfg["trabajo"])
    out = catalog.expand(cfg["salida"])
    key = hashlib.sha1(out.encode("utf-8")).hexdigest()[:8]
    name = os.path.splitext(os.path.basename(out))[0][:40]
    return os.path.join(config.FORMATS_CACHE, "work", f"{name} · {key}")


def commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.BASE_DIR, capture_output=True,
                             text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def render_config(cfg: dict, job_id: str, verbose: bool = False) -> dict:
    """Validates, renders and writes the manifest. Returns {video, manifest, duracion, lufs}."""
    t0 = time.time()
    recipe, brand = schema.resolve(cfg)
    work = work_dir(cfg)
    os.makedirs(work, exist_ok=True)
    steps = render.Steps(job_id, verbose)
    result = ENGINES[recipe["motor"]](cfg, recipe, brand, steps, work)
    final = audio.loudness(result["video"])
    data = manifest.build(cfg, recipe, brand, result, final, time.time() - t0, commit())
    path = manifest.write(data)
    return {"video": result["video"], "manifest": path, "duracion": result.get("total"), "lufs": final.get("lufs"),
            "trabajo": work}


def process(job_id: str, config_path: str) -> None:
    """Thread body of POST /render."""
    try:
        cfg = schema.load_config(config_path)
        res = render_config(cfg, job_id)
        job_manager.update_job(job_id, status="done", progress=100, stage="listo", output_path=res["video"],
                               result=res)
    except ValueError as e:
        job_manager.update_job(job_id, status="error", error=str(e))
    except Exception as e:                     # the UI shows a readable message, the console the trace
        traceback.print_exc()
        job_manager.update_job(job_id, status="error", error=f"El render falló: {e}")
