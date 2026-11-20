"""API of the fixed formats (the UI is minimal: choose the config, validate, render,
watch the progress, read the manifest and open the video). Same as the CLI.

GET  /api/formats/recipes            recipes, brands and sources
GET  /api/formats/configs            the configs used recently
POST /api/formats/validate  (JSON)   {config} → {receta, motor, duracion, laminas, tramos}  (400 with the problems)
POST /api/formats/render    (JSON)   {config} → 202 {job_id}
GET  /api/formats/status/<id>        {status, progress, stage, error, result}
GET  /api/formats/manifest/<id>      the manifest of a finished render
GET  /api/formats/video/<id>         the video (Range)
POST /api/formats/open/<id>          {que: "video" | "carpeta"} opens it on this computer
"""
from __future__ import annotations

import json
import os
import threading

from flask import Blueprint, current_app, jsonify, request, send_file

import config
from core import job_manager
from modules.formats import audio, catalog, manifest, processor, schema, sources, timeline

bp = Blueprint("formats", __name__, url_prefix="/api/formats")
RECENT = os.path.join(config.FORMATS_CACHE, "recientes.json")


def _recent() -> list[str]:
    try:
        with open(RECENT, encoding="utf-8") as fh:
            return [p for p in json.load(fh) if os.path.isfile(p)]
    except (OSError, ValueError):
        return []


def _remember(path: str) -> None:
    items = [path] + [p for p in _recent() if os.path.normcase(p) != os.path.normcase(path)]
    os.makedirs(config.FORMATS_CACHE, exist_ok=True)
    with open(RECENT, "w", encoding="utf-8") as fh:
        json.dump(items[:15], fh, ensure_ascii=False, indent=1)


def _config_path() -> str:
    body = request.get_json(silent=True) or {}
    path = (body.get("config") or "").strip().strip('"')
    if not path:
        raise ValueError("Falta la ruta de la configuración (.json).")
    return catalog.expand(path)


@bp.get("/recipes")
def recipes():
    return jsonify(recetas=catalog.listing(catalog.RECIPES), marcas=catalog.listing(catalog.BRANDS),
                   fuentes=sources.listing())


@bp.get("/configs")
def configs():
    out = []
    for p in _recent():
        try:
            with open(p, encoding="utf-8-sig") as fh:
                c = json.load(fh)
            out.append({"path": p, "receta": c.get("receta"), "titulo": c.get("titulo"), "salida": c.get("salida")})
        except (OSError, ValueError):
            continue
    return jsonify(configs=out)


@bp.post("/validate")
def validate():
    try:
        cfg = schema.load_config(_config_path())
        recipe, brand = schema.resolve(cfg)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    _remember(cfg["_path"])
    info = {"receta": recipe["id"], "version": recipe["version"], "motor": recipe["motor"], "marca": brand["id"],
            "titulo": cfg.get("titulo"), "salida": catalog.expand(cfg["salida"])}
    if recipe["motor"] == "diario":
        durs = {i: audio.duration(catalog.expand(b["archivo"])) for i, b in enumerate(cfg["bloques"]) if b["tipo"] == "voz"}
        tl = timeline.diario(cfg["bloques"], durs, cfg["abajo"], float(cfg.get("cola", recipe["audio"].get("cola", 0.5))))
        info.update(duracion=tl["total"], laminas=len(tl["laminas"]), tramos=len(tl["abajo"]))
    else:
        info.update(jugadas=len(cfg["jugadas"]))
    return jsonify(info)


@bp.post("/render")
def render_route():
    try:
        path = _config_path()
        cfg = schema.load_config(path)
        schema.resolve(cfg)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    _remember(cfg["_path"])
    job_id = job_manager.create_job(cfg["_path"], "")
    job_manager.update_job(job_id, kind="formats", stage="en cola")
    threading.Thread(target=processor.process, args=(job_id, cfg["_path"]), daemon=True).start()
    return jsonify(job_id=job_id), 202


def _job(job_id: str) -> dict | None:
    job = job_manager.get_job(job_id)
    return job if job and job.get("kind") == "formats" else None


@bp.get("/status/<job_id>")
def status(job_id):
    job = _job(job_id)
    if not job:
        return jsonify(error="Ese render no existe (¿se reinició el servidor?)."), 404
    return jsonify({k: job.get(k) for k in ("status", "progress", "stage", "error", "result")})


@bp.get("/manifest/<job_id>")
def manifest_route(job_id):
    job = _job(job_id)
    if not job or job.get("status") != "done":
        return jsonify(error="El render todavía no terminó."), 409
    data = manifest.read(job["result"]["manifest"])        # in its own order (receta first), not sorted
    return current_app.response_class(json.dumps(data, ensure_ascii=False, indent=1), mimetype="application/json")


@bp.get("/video/<job_id>")
def video(job_id):
    job = _job(job_id)
    if not job or job.get("status") != "done":
        return jsonify(error="El render todavía no terminó."), 409
    return send_file(job["result"]["video"], mimetype="video/mp4", conditional=True)


@bp.post("/open/<job_id>")
def open_route(job_id):
    job = _job(job_id)
    if not job or job.get("status") != "done":
        return jsonify(error="El render todavía no terminó."), 409
    what = (request.get_json(silent=True) or {}).get("que", "video")
    target = job["result"]["video"] if what == "video" else os.path.dirname(job["result"]["video"])
    if not hasattr(os, "startfile"):
        return jsonify(error="Abrir archivos solo funciona en Windows.", path=target), 501
    os.startfile(target)                # local tool: opens it on this same computer
    return jsonify(ok=True, path=target)
