"""Blueprint Flask del módulo downloader."""
import os
import threading

from flask import Blueprint, jsonify, request, send_file

from core import job_manager
from modules.downloader import processor
from modules.downloader.schema import DownloaderParams

bp = Blueprint("downloader", __name__, url_prefix="/api/downloader")

_MIMETYPES = {".mp3": "audio/mpeg", ".mp4": "video/mp4",
              ".m4a": "audio/mp4", ".webm": "video/webm"}


@bp.post("/process")
def process():
    try:
        params = DownloaderParams.from_form(request.form)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    job_id = job_manager.create_job(params.url, output_path="")
    thread = threading.Thread(
        target=processor.process, args=(job_id, params), daemon=True,
    )
    thread.start()
    return jsonify(job_id=job_id), 202


@bp.get("/cookies")
def cookies_status():
    """¿Hay un cookies.txt cargado? (para pintar el estado en la UI)."""
    return jsonify(processor.cookies_file_status())


@bp.post("/cookies")
def cookies_upload():
    """Sube/reemplaza el cookies.txt (formato Netscape, exportado del browser)."""
    f = request.files.get("cookies")
    if not f or not f.filename:
        return jsonify(error="Falta el archivo de cookies."), 400
    try:
        processor.save_cookies_file(f.read())
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(processor.cookies_file_status())


@bp.delete("/cookies")
def cookies_delete():
    """Borra el cookies.txt guardado."""
    existed = processor.delete_cookies_file()
    return jsonify(deleted=existed)


@bp.get("/status/<job_id>")
def status(job_id):
    job = job_manager.get_job(job_id)
    if not job:
        return jsonify(error="job_id no encontrado"), 404
    return jsonify(
        status=job["status"],
        progress=job["progress"],
        error=job["error"],
        title=job.get("title"),
    )


@bp.get("/download/<job_id>")
def download(job_id):
    job = job_manager.get_job(job_id)
    if not job:
        return jsonify(error="job_id no encontrado"), 404
    if job["status"] != "done":
        return jsonify(error=f"job no está listo (status: {job['status']})"), 409

    path = job["output_path"]
    ext = os.path.splitext(path)[1].lower()
    title = (job.get("title") or "descarga").replace("/", "-").replace("\\", "-")

    return send_file(
        path,
        mimetype=_MIMETYPES.get(ext, "application/octet-stream"),
        as_attachment=True,
        download_name=f"{title}{ext}",
    )


# ---------------------------------------------------------------- batch (lote)
@bp.post("/batch/process")
def batch_process():
    """JSON: {url | manifest | urls, since, until, limit, mode, quality, pause_min,
    pause_max, transcribe, language, model, only_list} → 202 {job_id}."""
    from modules.downloader import batch
    from modules.downloader.schema import BatchParams
    try:
        params = BatchParams.from_json(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    job_id = job_manager.create_job(params.url or params.manifest or "lote", output_path="")
    job_manager.update_job(job_id, kind="batch")
    threading.Thread(target=batch.process_job, args=(job_id, params), daemon=True).start()
    return jsonify(job_id=job_id), 202


@bp.get("/batch/status/<job_id>")
def batch_status(job_id):
    job = job_manager.get_job(job_id)
    if not job or job.get("kind") != "batch":
        return jsonify(error="job_id no encontrado"), 404
    return jsonify({k: job.get(k) for k in ("status", "progress", "stage", "error", "folder", "creator",
                                              "total", "counts", "manifest", "result")})


@bp.post("/batch/stop/<job_id>")
def batch_stop(job_id):
    """Stops the batch between two videos (what is down stays down; run it again to resume)."""
    job = job_manager.get_job(job_id)
    if not job or job.get("kind") != "batch":
        return jsonify(error="job_id no encontrado"), 404
    job_manager.update_job(job_id, stop_requested=True)
    return jsonify(stopping=True)
