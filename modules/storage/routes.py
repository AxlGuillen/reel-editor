"""Storage: how much each area weighs and a two-phase cleanup (preview → delete).

GET  /api/storage/summary          free space + every area by age, kind and group
POST /api/storage/preview  (JSON)  filters → the exact list of files, total and a token
POST /api/storage/delete   (JSON)  {token, [exclude]} → deletes exactly that list (permanent)

Deleting is permanent on purpose: the Recycle Bin would not free space on C:. Every
path is validated again right before it is deleted (inside its root after resolving,
no symlink or junction on the way, not protected, unchanged since the preview).
"""
from __future__ import annotations

import glob
import json
import os
import secrets
import shutil
import threading
import time

from flask import Blueprint, jsonify, request

import config
from core import job_manager
from modules.storage import scanner as S

bp = Blueprint("storage", __name__, url_prefix="/api/storage")

TOKEN_TTL_S = 10 * 60
MAX_TOKENS = 20
LOG_FILE = None                 # tests point it to a temporary file; None = COMPETITIVO_FOLDER/_metricas
ROOTS = None                    # tests replace the roots; None = default_roots()

_plans: dict[str, dict] = {}
_plans_lock = threading.Lock()
_delete_lock = threading.Lock()
_retention_started = False


class Busy(Exception):
    def __init__(self, paths: list[str]):
        super().__init__("busy")
        self.paths = paths


def default_roots() -> dict[str, list[tuple[str, str]]]:
    temp = [("uploads", config.UPLOAD_FOLDER), ("outputs", config.OUTPUT_FOLDER),
            ("downloads", config.DOWNLOAD_FOLDER), ("cache/thumbs", config.THUMBS_FOLDER),
            ("cache/motion", config.MOTION_FOLDER), ("cache/beatmaps", config.BEATMAPS_FOLDER),
            ("cache/pasarela (bases)", os.path.join(config.PASARELA_CACHE, "base")),
            ("cache/pasarela (tramos)", os.path.join(config.PASARELA_CACHE, "work")),
            ("sesiones de competitivo", config.SESSIONS_FOLDER),
            ("sesiones del estudio", config.STUDIO_SESSIONS_FOLDER)]
    return {"temp": temp,
            "competitivo": [("", config.COMPETITIVO_FOLDER)],
            "edits": [("", config.EDITS_FOLDER)],
            "highlights": [("", config.HIGHLIGHTS_FOLDER)],
            "recordings": [("", config.CLIPS_LIBRARY_FOLDER)],
            "claude": [("", config.CLAUDE_TEMP_FOLDER)]}


def roots() -> dict[str, list[tuple[str, str]]]:
    return ROOTS if ROOTS is not None else default_roots()


def guard() -> S.Guard:
    return S.Guard(config.STORAGE_PROTECTED, config.STORAGE_PROTECTED_ROOTS)


def log_file() -> str:
    return LOG_FILE or os.path.join(config.COMPETITIVO_FOLDER, "_metricas", "cleanup.jsonl")


def disk() -> dict:
    path = config.COMPETITIVO_FOLDER
    while path and not os.path.exists(path):
        parent = os.path.dirname(path)
        path = parent if parent != path else ""
    u = shutil.disk_usage(path or config.BASE_DIR)
    return {"path": os.path.splitdrive(path or config.BASE_DIR)[0] or path, "total": u.total,
            "used": u.used, "free": u.free}


# --- busy folders: a running job writes there ------------------------------------------------

def _paths_in(value, depth=0):
    if depth > 3:
        return
    if isinstance(value, str):
        if len(value) > 3 and os.path.isabs(value):
            yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _paths_in(v, depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _paths_in(v, depth + 1)


def busy_check(jobs: list[dict] | None = None):
    """A function path → bool: True if a pending/processing job writes in its
    folder. Uses every absolute path the job carries (its folder, or the file's
    folder) and the job id in the competitivo renders (`.Mapa N.tmp-<job>`: the
    whole match folder is busy while it exists)."""
    jobs = job_manager.active_jobs() if jobs is None else jobs
    folders, markers = set(), []
    for job in jobs:
        jid = str(job.get("job_id") or "")
        if jid:
            markers.append(f"tmp-{jid}".lower())
        for p in _paths_in(job):
            folders.add(S._norm(p if os.path.isdir(p) else os.path.dirname(p)))
    for _, root in roots().get("competitivo", []):
        for m in markers:                          # <day>/<match>/_extras/.Mapa N.tmp-<job> or <series>/_extras/…
            for depth in ("*", os.path.join("*", "*")):
                for hit in glob.glob(os.path.join(glob.escape(root), depth, S.EXTRAS, f"*{m}*"), include_hidden=True):
                    folders.add(S._norm(os.path.dirname(os.path.dirname(hit))))

    def busy(path: str) -> bool:
        low = S._norm(path)
        if any(m in low for m in markers):
            return True
        return any(low == f or S.inside(low, f) for f in folders)
    return busy


# --- preview ---------------------------------------------------------------------------------

def _filters(body: dict) -> dict:
    areas = body.get("areas") or body.get("area") or []
    if isinstance(areas, str):
        areas = [a.strip() for a in areas.split(",") if a.strip()]
    if not areas:
        raise ValueError("Elegí al menos un área.")
    for a in areas:
        if a == "claude":
            raise ValueError("Los scratchpads de Claude no se borran desde la app: pueden ser sesiones activas.")
        if a not in S.DEFAULT_INCLUDE:
            raise ValueError(f"Área desconocida: {a}.")
    include = body.get("include")
    if isinstance(include, str):
        include = [k.strip() for k in include.split(",") if k.strip()]
    if not include:
        include = sorted({k for a in areas for k in S.DEFAULT_INCLUDE[a]})
    known = set().union(*S.DELETABLE.values()) | {"duplicates"}
    for k in include:
        if k not in known:
            raise ValueError(f"No conozco «{k}». Se puede incluir: {', '.join(sorted(known))}.")
    try:
        days = float(body.get("older_than_days", 7))
    except (TypeError, ValueError):
        raise ValueError("older_than_days tiene que ser un número de días.")
    if not 0 <= days <= 3650:
        raise ValueError("older_than_days va de 0 a 3650.")
    group = (body.get("day") or body.get("edit") or body.get("group") or "").strip() or None
    sub = (body.get("partido") or body.get("match") or "").strip() or None
    return {"areas": areas, "include": include, "older_than_days": days, "group": group, "sub": sub}


def _insights_meta() -> dict[str, dict]:
    """Champion, KDA and result of each recording, from a COPY of Insights' database."""
    try:
        from modules.pasarela import insights
        return {S._norm(r["archivo"]): {k: r.get(k) for k in ("campeon", "kda", "resultado", "duracion")}
                for r in insights.recordings() if r.get("archivo")}
    except Exception:
        return {}


def _with_meta(items: list[S.Item]) -> None:
    if not any(i.area == "recordings" for i in items):
        return
    meta = _insights_meta()
    for i in items:
        if i.area == "recordings":
            m = meta.get(S._norm(i.path))
            if m:
                i.meta = {k: v for k, v in m.items() if v is not None}


def plan(f: dict, now: float | None = None) -> dict:
    """The selection for these filters (nothing is deleted)."""
    now = time.time() if now is None else now
    g = guard()
    wanted = set(f["areas"])
    if "duplicates" in f["include"]:
        wanted |= set(S.DUP_AREAS)              # the copy that stays can be in another area
    items = S.scan(roots(), g, [a for a in S.AREAS if a in wanted])
    dups = S.duplicates(items) if "duplicates" in f["include"] else None
    res = S.select(items, areas=f["areas"], include=f["include"], older_than_days=f["older_than_days"],
                   now=now, group=f["group"], sub=f["sub"], busy=busy_check(), dups=dups)
    _with_meta(res["items"])
    return res


def _store(items: list[S.Item], f: dict) -> str:
    token = secrets.token_urlsafe(24)
    with _plans_lock:
        if len(_plans) >= MAX_TOKENS:
            for old in sorted(_plans, key=lambda t: _plans[t]["created"])[:len(_plans) - MAX_TOKENS + 1]:
                _plans.pop(old, None)
        _plans[token] = {"created": time.time(), "filters": f,
                         "items": [(i.path, i.root, i.size, i.mtime, i.area, i.kind) for i in items]}
    return token


@bp.post("/preview")
def preview():
    try:
        f = _filters(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify(error=str(e)), 400
    t0 = time.time()
    res = plan(f)
    token = _store(res["items"], f)
    return jsonify(token=token, expires_in=TOKEN_TTL_S, filters=f, count=res["count"], bytes=res["bytes"],
                   gb=round(res["bytes"] / 1e9, 2), items=[i.public() for i in res["items"]],
                   busy=[i.public() for i in res["busy"]], ms=round((time.time() - t0) * 1000))


# --- delete ----------------------------------------------------------------------------------

def validate(path: str, root: str, g: S.Guard) -> str | None:
    """None if `path` may be deleted, else why not (in Spanish, for the report)."""
    real, real_root = os.path.realpath(path), os.path.realpath(root)
    if not S.inside(real, real_root):
        return "fuera de su carpeta"
    if S._norm(real) != S._norm(os.path.abspath(path)):
        return "pasa por un enlace o junction"
    cur = os.path.abspath(path)
    while S.inside(cur, root):                     # the file and every folder up to its root
        if S.is_link(cur):
            return "pasa por un enlace o junction"
        cur = os.path.dirname(cur)
    if S.is_link(root):
        return "la carpeta raíz es un enlace"
    if g.protected(path, root):
        return "protegido"
    if not os.path.isfile(path):
        return "ya no existe"
    return None


def _prune(folder: str, root: str) -> int:
    removed = 0
    while S.inside(folder, root) and not S.is_link(folder):
        try:
            if os.listdir(folder):
                break
            os.rmdir(folder)
            removed += 1
        except OSError:
            break
        folder = os.path.dirname(folder)
    return removed


def _log(entry: dict) -> None:
    path = log_file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"[storage] no pude escribir {path}: {e}")


def execute(entries: list[tuple], filters: dict, auto: bool = False, skip_busy: bool = False) -> dict:
    """Deletes these (path, root, size, mtime, area, kind) after validating each one.
    Raises Busy if a running job writes where one of them is (unless skip_busy)."""
    with _delete_lock:
        busy = busy_check()
        held = [e[0] for e in entries if busy(e[0])]
        if held and not skip_busy:
            raise Busy(held)
        g, now = guard(), time.time()
        deleted, skipped, folders = [], [], {}
        for path, root, size, mtime, area, kind in entries:
            if path in held:
                skipped.append({"path": path, "reason": "un trabajo está escribiendo ahí"})
                continue
            why = validate(path, root, g)
            if not why:
                try:
                    st = os.stat(path)
                    if st.st_size != size or abs(st.st_mtime - mtime) > 1:
                        why = "cambió desde la vista previa"
                    elif st.st_mtime > now - S.RECENT_GUARD_S:
                        why = "se modificó hace menos de 15 min"
                except OSError:
                    why = "ya no existe"
            if why:
                skipped.append({"path": path, "reason": why})
                continue
            try:
                os.remove(path)
            except OSError as e:
                skipped.append({"path": path, "reason": f"no se pudo borrar: {e.strerror or e}"})
                continue
            deleted.append((path, size))
            folders[os.path.dirname(path)] = root
        removed = sum(_prune(f, r) for f, r in sorted(folders.items(), key=lambda x: -len(x[0])))
        freed = sum(s for _, s in deleted)
        _log({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "auto": auto, "filters": filters,
              "count": len(deleted), "bytes": freed, "gb": round(freed / 1e9, 3),
              "paths": [p for p, _ in deleted], "skipped": skipped})
        return {"deleted": len(deleted), "bytes": freed, "gb": round(freed / 1e9, 2),
                "skipped": skipped, "removed_dirs": removed}


@bp.post("/delete")
def delete():
    body = request.get_json(silent=True) or {}
    token = str(body.get("token") or "")
    with _plans_lock:
        p = _plans.get(token)
    if not p:
        return jsonify(error="Esa vista previa no existe (o ya se usó). Generá una nueva antes de borrar."), 400
    if time.time() - p["created"] > TOKEN_TTL_S:
        with _plans_lock:
            _plans.pop(token, None)
        return jsonify(error="La vista previa venció (dura 10 minutos). Generala de nuevo."), 410
    exclude = {S._norm(x) for x in (body.get("exclude") or []) if isinstance(x, str)}
    entries = [e for e in p["items"] if S._norm(e[0]) not in exclude]
    try:
        res = execute(entries, {**p["filters"], "excluded": len(p["items"]) - len(entries)})
    except Busy as b:
        return jsonify(error="Hay un trabajo corriendo que escribe en esa carpeta. Esperá a que termine.",
                       busy=b.paths[:50]), 409
    with _plans_lock:
        _plans.pop(token, None)
    return jsonify(**res, disk=disk())


# --- summary ---------------------------------------------------------------------------------

@bp.get("/summary")
def summary():
    t0, now = time.time(), time.time()
    items = S.scan(roots(), guard())
    _with_meta([i for i in items if i.area == "recordings"])
    areas = S.summarize(items, now)
    out = []
    for area in S.AREAS:
        folders = [p for _, p in roots().get(area, [])]
        box = areas.get(area, {"size": 0, "files": 0, "buckets": {"lt7": 0, "d7_30": 0, "gt30": 0},
                               "kinds": {}, "groups": [], "last_modified": None})
        out.append({"id": area, "label": S.AREA_LABELS[area], "folders": folders,
                    "exists": any(os.path.isdir(p) for p in folders), "deletable": area != "claude",
                    **box,
                    **({"note": "Solo se muestra el tamaño: pueden ser sesiones de Claude que siguen abiertas. "
                                "No se borran desde la app."} if area == "claude" else {})})
    return jsonify(disk=disk(), areas=out, kinds=S.KIND_LABELS, retention_days=config.RETENTION_DAYS,
                   generated_at=now, ms=round((time.time() - t0) * 1000))


# --- automatic retention (off unless REELFORGE_RETENTION_DAYS) --------------------------------

def run_retention(days: float) -> dict:
    """Deletes the app's temporaries, .tmp-* runs and _descartados older than `days`
    (never main videos nor _extras). Busy files are skipped, not an error."""
    f = {"areas": ["temp", "competitivo", "edits"], "include": ["temp", "tmp_runs", "discarded"],
         "older_than_days": float(days), "group": None, "sub": None}
    res = plan(f)
    entries = [(i.path, i.root, i.size, i.mtime, i.area, i.kind) for i in res["items"]]
    if not entries:
        return {"deleted": 0, "bytes": 0}
    return execute(entries, {**f, "retention": True}, auto=True, skip_busy=True)


def start_retention() -> None:
    """At most once per process: a daemon thread that runs the retention now and
    every 24 h. Started on the first request, so the reloader's parent process
    (which never serves) does not run it too."""
    global _retention_started
    if _retention_started or not config.RETENTION_DAYS:
        return
    _retention_started = True

    def loop():
        while True:
            try:
                r = run_retention(config.RETENTION_DAYS)
                if r.get("deleted"):
                    print(f"[storage] retención: {r['deleted']} archivos, {r.get('gb', 0)} GB")
            except Exception as e:          # never take the server down
                print(f"[storage] la retención falló: {e}")
            time.sleep(DAY_S)

    threading.Thread(target=loop, name="storage-retention", daemon=True).start()


DAY_S = 24 * 3600
