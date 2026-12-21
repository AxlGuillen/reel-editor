"""Batch downloads of a creator: list a profile, download it slowly, transcribe it.

Three steps, each one usable on its own (CLI, API or another module):

    list_profile()   a TikTok profile (also a YouTube channel; Instagram usually asks
                     for a login) → rows with id, url, date, duration, description,
                     hashtags and views, filtered by a range of dates
    run_batch()      the manifest (or a list of URLs) → audio/ or video/, one file per
                     id, with random pauses between downloads, retries with a growing
                     wait on 403/429, a brake when the site keeps blocking, an archive
                     of what is already down (to resume) and a report
    transcribe_folder()  each audio → transcripciones/<id>.json and .txt, with the
                     faster-whisper of modules/subtitles (one Whisper at a time on the
                     GPU through core/scheduler)

Everything of a creator lives in BATCH_FOLDER/<creator>/:

    manifiesto.json / manifiesto.csv   the listed videos
    audio/<id>.mp3 · video/<id>.mp4    the downloads
    transcripciones/<id>.json · .txt   the transcripts, with timestamps
    descargados.txt                    the archive: one id per line, appended on success
    reporte.json                       the last run: ok, skipped, failed (and why), timings
    reportes/<start>.json              every run

No cookies of any account, on purpose: TikTok public profiles do not need them.
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import time
from datetime import date, datetime

import config

MANIFEST = "manifiesto.json"
MANIFEST_CSV = "manifiesto.csv"
ARCHIVE = "descargados.txt"
REPORT = "reporte.json"
CSV_FIELDS = ("id", "url", "fecha", "duracion", "descripcion", "hashtags", "vistas")

PAUSE_S = (8.0, 20.0)          # random pause between two downloads
BACKOFF_S = (30.0, 60.0, 120.0)  # waits before each retry of a blocked download
MAX_BLOCKED_IN_A_ROW = 3       # videos in a row that end blocked → the batch stops
_HASHTAG = re.compile(r"#(\w+)", re.UNICODE)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


# ------------------------------------------------------------------ listing
def creator_name(url: str, info: dict | None = None) -> str:
    """A folder name for the creator: the @handle of the URL, or what yt-dlp says."""
    m = re.search(r"/@([^/?#]+)", url)
    name = m.group(1) if m else ((info or {}).get("uploader") or (info or {}).get("channel")
                                 or (info or {}).get("title") or "creador")
    return safe_name(name)


def safe_name(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(text)).strip(" .")
    return text[:80] or "creador"


def hashtags(text: str) -> list[str]:
    return _HASHTAG.findall(text or "")


def _day(ts) -> str:
    return datetime.fromtimestamp(ts).date().isoformat() if ts else ""


def row_from_entry(e: dict) -> dict:
    """One manifest row from a flat yt-dlp entry (TikTok gives all of it; a
    YouTube channel listed flat has no date)."""
    desc = e.get("description") or e.get("title") or ""
    ts = e.get("timestamp")
    if not ts and e.get("upload_date"):
        ts = datetime.strptime(e["upload_date"], "%Y%m%d").timestamp()
    vid = str(e.get("id") or "")
    return {
        "id": vid,
        "url": e.get("webpage_url") or e.get("url") or "",
        "fecha": _day(ts),
        "timestamp": int(ts) if ts else None,
        "duracion": e.get("duration"),
        "descripcion": desc.strip(),
        "hashtags": hashtags(desc),
        "vistas": e.get("view_count"),
    }


def in_range(row: dict, since: str | None, until: str | None) -> bool:
    """Dates as YYYY-MM-DD, both ends included. A row without a date is kept
    only when there is no range."""
    if not since and not until:
        return True
    if not row["fecha"]:
        return False
    return (not since or row["fecha"] >= since) and (not until or row["fecha"] <= until)


def parse_day(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        raise ValueError(f"Fecha inválida: {text!r}. Usa AAAA-MM-DD.")


def list_profile(url: str, since: str | None = None, until: str | None = None,
                 limit: int | None = None, extract=None, sleep=time.sleep,
                 backoff=BACKOFF_S, log=None) -> tuple[str, list[dict]]:
    """(creator, rows) of a profile, newest first, inside [since, until].
    `extract(url, opts) -> info` is yt-dlp's by default (the tests pass their own).
    The listing reads the profile page by page; a 429 on any page (21/12: right
    after another listing of the same profile) retries the whole listing after
    each wait of `backoff`, with 1.5 s between the pages."""
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
            "skip_download": True, "socket_timeout": 20, "sleep_interval_requests": 1.5}
    if extract is None:
        import yt_dlp

        def extract(u, o):
            with yt_dlp.YoutubeDL(o) as ydl:
                return ydl.extract_info(u, download=False)
    tries = 0
    while True:
        tries += 1
        try:
            info = extract(url, opts) or {}
            break
        except Exception as exc:  # noqa: BLE001
            kind = classify(str(exc))
            if kind not in ("blocked", "transient") or tries > len(backoff):
                raise
            if log:
                log(f"El listado dio {kind} ({http_code(str(exc)) or '—'}): espero {backoff[tries - 1]:.0f} s y reintento")
            sleep(backoff[tries - 1])
    entries = info.get("entries") or ([info] if info.get("id") else [])
    rows = [r for r in (row_from_entry(e) for e in entries if e) if r["id"] and in_range(r, since, until)]
    if limit:
        rows = rows[:limit]
    return creator_name(url, info), rows


def folder_for(creator: str, root: str | None = None) -> str:
    return os.path.join(root or config.BATCH_FOLDER, safe_name(creator))


def write_manifest(folder: str, rows: list[dict], meta: dict) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, MANIFEST)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({**meta, "total": len(rows), "videos": rows}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(folder, MANIFEST_CSV), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "hashtags": " ".join(r["hashtags"])})
    return path


def read_manifest(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["videos"] if isinstance(data, dict) else data


def rows_from_urls(urls: list[str]) -> list[dict]:
    """Rows for a plain list of links (the id is the last number of the URL)."""
    rows = []
    for u in urls:
        u = u.strip()
        if not u or u.startswith("#"):
            continue
        m = re.findall(r"\d{6,}", u) or re.findall(r"[A-Za-z0-9_-]{6,}", u.rstrip("/").split("/")[-1])
        rows.append({"id": m[-1] if m else safe_name(u)[-40:], "url": u, "fecha": "", "timestamp": None,
                     "duracion": None, "descripcion": "", "hashtags": [], "vistas": None})
    return rows


# ------------------------------------------------------------------ archive
def read_archive(folder: str) -> set[str]:
    path = os.path.join(folder, ARCHIVE)
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def add_to_archive(folder: str, vid: str) -> None:
    with open(os.path.join(folder, ARCHIVE), "a", encoding="utf-8") as f:
        f.write(vid + "\n")


# ------------------------------------------------------------------ errors
def classify(message: str) -> str:
    """'blocked' (403, 429, anti-bot: wait and retry), 'transient' (timeouts),
    'gone' (removed or private), 'restricted' (asks for a login) or 'other'."""
    m = _ANSI.sub("", message or "").lower()
    if "429" in m or "too many requests" in m or "403" in m or "forbidden" in m or "not a bot" in m:
        return "blocked"
    if "timed out" in m or "timeout" in m or "connection" in m or "unexpected response" in m:
        return "transient"
    if "not be comfortable" in m or "log in for access" in m or "login" in m:
        return "restricted"
    if "unavailable" in m or "not available" in m or "removed" in m or "private" in m:
        return "gone"
    return "other"


def http_code(message: str) -> int | None:
    m = re.search(r"\b(403|429|404|410)\b", message or "")
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ download
def ytdlp_download(row: dict, folder: str, mode: str, quality: str) -> str:
    """Downloads one video with yt-dlp; returns the file. No cookies, no playlist."""
    import yt_dlp
    sub = "audio" if mode == "audio" else "video"
    out_dir = os.path.join(folder, sub)
    os.makedirs(out_dir, exist_ok=True)
    opts: dict = {
        "outtmpl": os.path.join(out_dir, f"{row['id']}.%(ext)s"),
        "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
        "socket_timeout": 30, "retries": 2,
        "js_runtimes": {r: {} for r in ("deno", "node", "quickjs", "bun")},
    }
    ffmpeg_dir = os.path.dirname(config.FFMPEG_PATH)
    if ffmpeg_dir:
        opts["ffmpeg_location"] = ffmpeg_dir
    if mode == "audio":
        opts["format"] = "ba/b"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                   "preferredquality": quality}]
        final = os.path.join(out_dir, f"{row['id']}.mp3")
    else:
        h = {"1080": 1080, "720": 720, "480": 480}.get(quality)
        opts["format"] = f"bv*[height<={h}]+ba/b[height<={h}]" if h else "bv*+ba/b"
        opts["merge_output_format"] = "mp4"
        final = os.path.join(out_dir, f"{row['id']}.mp4")
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(row["url"], download=True)
    if not os.path.exists(final):
        raise RuntimeError("La descarga terminó pero no está el archivo.")
    return final


def download_with_backoff(row: dict, download, sleep=time.sleep, backoff=BACKOFF_S, log=None) -> dict:
    """One video, retrying a 403/429 or a timeout after each wait of `backoff`.
    Returns {ok, path | error, kind, code, tries}."""
    tries = 0
    while True:
        tries += 1
        try:
            return {"ok": True, "path": download(row), "tries": tries}
        except Exception as exc:  # noqa: BLE001 - every failure goes to the report
            msg = _ANSI.sub("", str(exc)).strip()
            kind = classify(msg)
            if kind in ("blocked", "transient") and tries <= len(backoff):
                wait = backoff[tries - 1]
                if log:
                    log(f"  {row['id']}: {kind} ({http_code(msg) or '—'}), espero {wait:.0f} s y reintento")
                sleep(wait)
                continue
            return {"ok": False, "error": msg[-400:], "kind": kind, "code": http_code(msg), "tries": tries}


def run_batch(rows: list[dict], folder: str, mode: str = "audio", quality: str = "192",
              pause_s: tuple[float, float] = PAUSE_S, backoff=BACKOFF_S,
              max_blocked: int = MAX_BLOCKED_IN_A_ROW, download=None, sleep=time.sleep,
              rng: random.Random | None = None, should_stop=lambda: False,
              on_progress=None, log=None) -> dict:
    """Downloads `rows` into `folder` one by one and writes reporte.json.

    Skips what descargados.txt already has (to resume), pauses a random
    uniform(*pause_s) between two real downloads, and stops when `max_blocked`
    videos in a row end blocked (the site is throttling: going on only digs
    deeper) or when should_stop() says so."""
    os.makedirs(folder, exist_ok=True)
    rng = rng or random.Random()
    download = download or (lambda row: ytdlp_download(row, folder, mode, quality))
    done = read_archive(folder)
    report = {"carpeta": folder, "modo": mode, "calidad": quality, "inicio": datetime.now().isoformat(timespec="seconds"),
              "total": len(rows), "ok": [], "saltados": [], "fallidos": [], "pausas_s": 0.0,
              "bloqueos": {"403": 0, "429": 0, "otros": 0}, "detenido": None}
    t0 = time.monotonic()
    blocked_in_a_row = 0
    downloaded_before = False
    for i, row in enumerate(rows, 1):
        if should_stop():
            report["detenido"] = "pedido"
            break
        if on_progress:
            on_progress(i, len(rows), row, report)
        if row["id"] in done:
            report["saltados"].append(row["id"])
            continue
        if downloaded_before and pause_s and pause_s[1] > 0:
            wait = rng.uniform(*pause_s)
            report["pausas_s"] += wait
            sleep(wait)
        t1 = time.monotonic()
        res = download_with_backoff(row, download, sleep=sleep, backoff=backoff, log=log)
        downloaded_before = True
        if res["ok"]:
            add_to_archive(folder, row["id"])
            done.add(row["id"])
            report["ok"].append({"id": row["id"], "archivo": os.path.relpath(res["path"], folder),
                                 "segundos": round(time.monotonic() - t1, 1), "intentos": res["tries"]})
            blocked_in_a_row = 0
            if log:
                log(f"  ok {row['id']} ({time.monotonic() - t1:.1f} s, {res['tries']} intento(s))")
            continue
        code = res.get("code")
        if res["kind"] == "blocked":
            report["bloqueos"][str(code) if code in (403, 429) else "otros"] += 1
            blocked_in_a_row += 1
        else:
            blocked_in_a_row = 0
        report["fallidos"].append({"id": row["id"], "url": row["url"], "motivo": res["kind"],
                                   "codigo": code, "intentos": res["tries"], "error": res["error"]})
        if log:
            log(f"  falló {row['id']}: {res['kind']} ({code or '—'})")
        if blocked_in_a_row >= max_blocked:
            report["detenido"] = (f"freno: {blocked_in_a_row} videos seguidos bloqueados por el sitio. "
                                  "Espera un rato (una hora o más) y vuelve a correr el lote: retoma donde quedó.")
            break
    report["fin"] = datetime.now().isoformat(timespec="seconds")
    report["segundos"] = round(time.monotonic() - t0, 1)
    report["pausas_s"] = round(report["pausas_s"], 1)
    write_report(folder, report)
    return report


def write_report(folder: str, report: dict, name: str = REPORT) -> str:
    """reporte.json is the last run; reportes/<start>.json keeps every run."""
    path = os.path.join(folder, name)
    copies = [path]
    if report.get("inicio"):
        os.makedirs(os.path.join(folder, "reportes"), exist_ok=True)
        copies.append(os.path.join(folder, "reportes", report["inicio"].replace(":", "-") + ".json"))
    for p in copies:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    return path


# ------------------------------------------------------------------ transcripts
def _clock(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def transcript_text(segments: list[dict]) -> str:
    return "".join(f"[{_clock(seg['start'])}] {seg['text']}\n" for seg in segments)


def transcribe_folder(folder: str, language: str = "es", model: str = "large-v3-turbo",
                      ids: list[str] | None = None, transcribe=None, should_stop=lambda: False,
                      on_progress=None, log=None) -> dict:
    """Each audio of `folder`/audio without its transcript → transcripciones/<id>.json
    (segments with words and times) and .txt ([m:ss] per sentence)."""
    audio_dir = os.path.join(folder, "audio")
    out_dir = os.path.join(folder, "transcripciones")
    os.makedirs(out_dir, exist_ok=True)
    files = sorted(f for f in os.listdir(audio_dir) if f.lower().endswith(".mp3")) if os.path.isdir(audio_dir) else []
    if ids is not None:
        wanted = set(ids)
        files = [f for f in files if os.path.splitext(f)[0] in wanted]
    if transcribe is None:
        from modules.subtitles.processor import transcribe as whisper
        from modules.subtitles.schema import SubtitlesParams
        params = SubtitlesParams(language=language, model=model)

        def transcribe(path):
            return whisper(path, params, allow_empty=True)
    result = {"ok": [], "saltados": [], "fallidos": []}
    t0 = time.monotonic()
    for i, name in enumerate(files, 1):
        if should_stop():
            break
        vid = os.path.splitext(name)[0]
        if on_progress:
            on_progress(i, len(files), vid)
        js = os.path.join(out_dir, vid + ".json")
        if os.path.exists(js):
            result["saltados"].append(vid)
            continue
        try:
            segments = transcribe(os.path.join(audio_dir, name))
        except Exception as exc:  # noqa: BLE001
            result["fallidos"].append({"id": vid, "error": str(exc)[-300:]})
            continue
        with open(js, "w", encoding="utf-8") as f:
            json.dump({"id": vid, "idioma": language, "modelo": model, "segmentos": segments},
                      f, ensure_ascii=False, indent=1)
        with open(os.path.join(out_dir, vid + ".txt"), "w", encoding="utf-8") as f:
            f.write(transcript_text(segments))
        result["ok"].append(vid)
        if log:
            log(f"  transcrito {vid} ({len(segments)} frases)")
    result["segundos"] = round(time.monotonic() - t0, 1)
    return result


# ------------------------------------------------------------------ job (API)
def process_job(job_id: str, params) -> None:
    """The batch as a ReelForge job (BatchParams): list → download → transcribe.
    The job shows stage, progress and counts; `stop_requested` stops it between
    two videos."""
    from core import job_manager

    def stopped() -> bool:
        return bool((job_manager.get_job(job_id) or {}).get("stop_requested"))

    try:
        job_manager.update_job(job_id, status="processing", progress=0, stage="Leyendo la lista…")
        if params.manifest:
            folder = os.path.dirname(os.path.abspath(params.manifest))
            rows = read_manifest(params.manifest)
            creator = os.path.basename(folder)
        elif params.urls:
            rows = rows_from_urls(params.urls)
            creator = safe_name(params.creator or "lote")
            folder = folder_for(creator)
        else:
            job_manager.update_job(job_id, stage="Listando el perfil…")
            creator, rows = list_profile(params.url, params.since, params.until)
            folder = folder_for(creator)
            write_manifest(folder, rows, {"perfil": params.url, "creador": creator, "desde": params.since,
                                          "hasta": params.until, "listado": datetime.now().isoformat(timespec="seconds")})
        if params.limit:
            rows = rows[:params.limit]
        job_manager.update_job(job_id, folder=folder, creator=creator, total=len(rows),
                               manifest=os.path.join(folder, MANIFEST))
        if params.only_list:
            job_manager.update_job(job_id, status="done", progress=100, stage=None,
                                   result={"carpeta": folder, "creador": creator, "videos": len(rows),
                                           "primeros": rows[:5]})
            return

        span = 80 if params.transcribe else 100

        def on_dl(i, n, row, rep):
            job_manager.update_job(job_id, progress=int((i - 1) / max(n, 1) * span),
                                   stage=f"Bajando {i} de {n} · {row['id']}",
                                   counts={"ok": len(rep["ok"]), "fallidos": len(rep["fallidos"]),
                                           "saltados": len(rep["saltados"])})
        report = run_batch(rows, folder, params.mode, params.quality, (params.pause_min, params.pause_max),
                           should_stop=stopped, on_progress=on_dl)
        if params.transcribe and params.mode == "audio" and not report["detenido"]:
            ids = [r["id"] for r in rows]

            def on_tr(i, n, vid):
                job_manager.update_job(job_id, progress=span + int((i - 1) / max(n, 1) * (100 - span)),
                                       stage=f"Transcribiendo {i} de {n} · {vid}")
            report["transcripcion"] = transcribe_folder(folder, params.language, params.model, ids=ids,
                                                        should_stop=stopped, on_progress=on_tr)
            write_report(folder, report)
        job_manager.update_job(job_id, status="done", progress=100, stage=None, result=report,
                               counts={"ok": len(report["ok"]), "fallidos": len(report["fallidos"]),
                                       "saltados": len(report["saltados"])})
    except Exception as exc:  # noqa: BLE001
        from modules.downloader.processor import _friendly_error
        job_manager.update_job(job_id, status="error", error=_friendly_error(exc))
