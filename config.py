"""Configuración global de ReelForge."""
import os
import re
import shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
OUTPUT_FOLDER = os.path.join(BASE_DIR, "outputs")
DOWNLOAD_FOLDER = os.path.join(BASE_DIR, "downloads")

# Assets persistentes (versionados, NO temporales): librería de watermarks y
# la fuente para los textos. El botón "Limpiar archivos" no los toca.
ASSETS_FOLDER = os.path.join(BASE_DIR, "assets")
WATERMARKS_FOLDER = os.path.join(ASSETS_FOLDER, "watermarks")
FONTS_FOLDER = os.path.join(ASSETS_FOLDER, "fonts")

# Cookies para yt-dlp (bot-check de YouTube). Persistente pero SENSIBLE:
# va en su propia carpeta, ignorada por git y fuera de "Limpiar archivos".
COOKIES_FOLDER = os.path.join(BASE_DIR, "cookies")
COOKIES_FILE = os.path.join(COOKIES_FOLDER, "cookies.txt")

# Librería de clips: carpeta LOCAL que la app lista y procesa in situ (sin
# subir el archivo por el browser: las capturas de Overwolf pesan varios GB).
# Se puede apuntar a otra carpeta con la variable de entorno
# REELFORGE_CLIPS_FOLDER. Las miniaturas se cachean en cache/thumbs/.
CLIPS_LIBRARY_FOLDER = os.environ.get("REELFORGE_CLIPS_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "Overwolf", "Insights Capture")
THUMBS_FOLDER = os.path.join(BASE_DIR, "cache", "thumbs")

# Resúmenes del módulo competitivo: carpeta PERSISTENTE (fuera de outputs/, que
# "Limpiar archivos" vacía). Una subcarpeta por serie con resumen.mp4, los
# clips sueltos e info.json. Override: REELFORGE_COMPETITIVO_FOLDER.
COMPETITIVO_FOLDER = os.environ.get("REELFORGE_COMPETITIVO_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "ReelForge", "Competitivo")

# Layout of the competitivo module: "v2" (the stats table on top, as always) or "ext"
# (no table: the gameplay takes its place, 1080x1232, and the crop follows the action).
# Read at import time, so it needs a server restart. Override: REELFORGE_COMPETITIVO_LAYOUT.
COMPETITIVO_LAYOUT = os.environ.get("REELFORGE_COMPETITIVO_LAYOUT", "v2").strip().lower()

# Song analysis (beatmap): cached by file fingerprint, so the same song is not
# analyzed again for every edit (temporary: cache/).
BEATMAPS_FOLDER = os.path.join(BASE_DIR, "cache", "beatmaps")
# Motion maps of video spans, cached by file fingerprint + span + width + version.
MOTION_FOLDER = os.path.join(BASE_DIR, "cache", "motion")
# Competitivo's phase-1 sessions, on disk so they survive a restart of the
# server (the debug reloader restarts it on every code change).
SESSIONS_FOLDER = os.path.join(BASE_DIR, "cache", "competitivo", "sessions")
# Slots per resource (core/scheduler.py): how many jobs use each one at the same
# time; the rest wait their turn. Override: REELFORGE_SLOTS_<NAME> (e.g.
# REELFORGE_SLOTS_TWITCH=2 to go back to the old limit). twitch: downloads
# (Twitch drops sections when there are too many); whisper: the speech model;
# analysis: the CPU reading of a clip; nvenc: video encodes on the GPU.
SLOTS = {"twitch": 4, "whisper": 1, "analysis": 2, "nvenc": 2}
for _name in SLOTS:
    try:
        SLOTS[_name] = max(1, int(os.environ.get(f"REELFORGE_SLOTS_{_name.upper()}", SLOTS[_name])))
    except ValueError:
        pass
# Anchors already measured per (VOD, game): a phase 1 repeated for the same game
# (the daily summary, an edit after a summary, the next day's retry) does not
# download and read its window again. Temporary: cache/.
ANCHORS_FOLDER = os.path.join(BASE_DIR, "cache", "competitivo", "anchors")
# Competitivo's calibration set: real spans of the VODs with the result each
# detector must give (outside git: they weigh hundreds of MB).
# Override: REELFORGE_CALIBRATION_FOLDER.
CALIBRATION_FOLDER = os.environ.get("REELFORGE_CALIBRATION_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "ReelForge", "Calibracion")

# LUTs (.cube) for color grading the edits: persistent and versionable.
LUTS_FOLDER = os.path.join(ASSETS_FOLDER, "luts")
# Corrections of the names in Ibai's subtitles (competitivo/vocab.py)
VOCAB_FILE = os.path.join(ASSETS_FOLDER, "vocab.json")

# Anime edits and edits of series without a day folder: PERSISTENT, like the
# competitivo folder. Override: REELFORGE_EDITS_FOLDER.
EDITS_FOLDER = os.environ.get("REELFORGE_EDITS_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "ReelForge", "Edits")

# Montage: animated layers (flyers, slides) are read in place from inside this
# root (e.g. presentations/<deck>/video-out/laminas). No path may leave it.
# Override: REELFORGE_LAYERS_FOLDER.
LAYERS_FOLDER = os.environ.get("REELFORGE_LAYERS_FOLDER") or os.path.expanduser("~")

# Studio: the montages of Presentations slides over a video (montaje.json and
# its transcript), PERSISTENT, one folder per base video under EDITS_FOLDER.
STUDIO_FOLDER = os.path.join(EDITS_FOLDER, "Estudio")
# Open studio sessions (which video each one edits): they survive a restart.
STUDIO_SESSIONS_FOLDER = os.path.join(BASE_DIR, "cache", "studio")
# The local server of Presentations (tools/servidor-local.mjs): its API, the
# slides in "layer mode" for the preview and the marked script. Only local.
# Override: REELFORGE_PRESENTATIONS_URL.
PRESENTATIONS_URL = (os.environ.get("REELFORGE_PRESENTATIONS_URL") or "http://localhost:3125").rstrip("/")

# Pasarela (narrated video: deck band + vertical gameplay + clips). Its cache
# (vertical bases by fingerprint, transcripts, band pieces, reports) is
# temporary; the highlights generated from Insights Capture are not.
PASARELA_CACHE = os.path.join(BASE_DIR, "cache", "pasarela")
# Insights Capture's database: ONLY read, always on a copy (modules/pasarela/insights.py).
# Override: REELFORGE_INSIGHTS_DB.
INSIGHTS_DB = os.environ.get("REELFORGE_INSIGHTS_DB") or os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"), "Insights Capture", "db.sqlite3")
# Where a highlight generated on its own goes. Override: REELFORGE_HIGHLIGHTS_FOLDER.
HIGHLIGHTS_FOLDER = os.environ.get("REELFORGE_HIGHLIGHTS_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "ReelForge", "Highlights")
# Batch downloads of a creator (modules/downloader/batch.py), PERSISTENT: one folder per
# creator with its manifest, audio/, video/, transcripciones/ and the report. Outside
# downloads/ on purpose: a batch of hundreds of audios and transcripts is not temporary.
# Override: REELFORGE_BATCH_FOLDER.
BATCH_FOLDER = os.environ.get("REELFORGE_BATCH_FOLDER") or os.path.join(
    os.path.expanduser("~"), "Videos", "ReelForge", "Lotes")

# Fixed formats (modules/formats): the recipes, brands and card templates are persistent
# and versioned (assets/formats); the work folders of each render are temporary.
FORMATS_FOLDER = os.path.join(ASSETS_FOLDER, "formats")
FORMATS_CACHE = os.path.join(BASE_DIR, "cache", "formats")
# The .env that holds FISH_API_KEY for the voices (read, never printed or logged).
# Override: REELFORGE_FISH_ENV.
FISH_ENV_FILE = os.environ.get("REELFORGE_FISH_ENV") or os.path.join(
    os.path.dirname(BASE_DIR), "presentacion-diego", ".env")

# Storage view (modules/storage): what it measures and may delete. Claude's scratchpads
# are only measured (they may belong to a session that is still running).
CLAUDE_TEMP_FOLDER = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Temp", "claude")
# Never listed, never deleted: a path is protected if ANY of its parts (folders or
# the file name) matches one of these globs (case-insensitive), or if it is inside
# one of the protected roots.
STORAGE_PROTECTED = ["Calibracion", "_Assets*", "_metricas", "_claves", "assets", "cookies",
                     "presets.json", "montaje.json", "transcripcion.json"]
STORAGE_PROTECTED_ROOTS = [CALIBRATION_FOLDER, ASSETS_FOLDER, COOKIES_FOLDER]
# Automatic retention (the "TTL cleanup"): days after which the app's temporaries,
# the interrupted runs (.tmp-*) and _descartados are deleted at startup and once a
# day. Never main videos nor _extras. Empty = off (the default).
try:
    RETENTION_DAYS = int(os.environ.get("REELFORGE_RETENTION_DAYS") or 0) or None
except ValueError:
    RETENTION_DAYS = None

# OPTIONAL external binaries (ncnn-vulkan: run on NVIDIA, AMD, Intel and Mac).
# Without them the edits still work: slow motion repeats frames and small
# sources are scaled with lanczos. Override with the full path.
RIFE_PATH = os.environ.get("REELFORGE_RIFE") or shutil.which("rife-ncnn-vulkan") or ""
REALESRGAN_PATH = os.environ.get("REELFORGE_REALESRGAN") or shutil.which("realesrgan-ncnn-vulkan") or ""

MAX_UPLOAD_SIZE_MB = 2000
MAX_CONTENT_LENGTH = MAX_UPLOAD_SIZE_MB * 1024 * 1024


def _resolve_ffmpeg() -> str:
    """Encuentra el binario de ffmpeg de forma robusta.

    El PATH que ve el proceso de Python puede no incluir la carpeta donde
    vive ffmpeg (p. ej. ~/bin). Buscamos primero en el PATH y, si no está,
    en las ubicaciones típicas. Si no se encuentra, devolvemos "ffmpeg" y el
    error saltará al ejecutar (más claro que fallar al importar).
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [
        os.path.expanduser("~/bin/ffmpeg"),
        "/opt/homebrew/bin/ffmpeg",  # Apple Silicon (Homebrew)
        "/usr/local/bin/ffmpeg",     # Intel Mac (Homebrew)
        "/usr/bin/ffmpeg",
    ]
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return "ffmpeg"


# Se puede sobreescribir con la variable de entorno FFMPEG_PATH.
# En Windows suele ser algo como "C:/ffmpeg/bin/ffmpeg.exe".
FFMPEG_PATH = os.environ.get("FFMPEG_PATH") or _resolve_ffmpeg()


def _resolve_ffprobe() -> str:
    """Deriva el path de ffprobe del de ffmpeg.

    No basta con FFMPEG_PATH.replace("ffmpeg", "ffprobe"): el path suele
    contener "ffmpeg" también en el nombre de la carpeta (p. ej.
    "ffmpeg-8.1.1-full_build"), y reemplazar todo arma una ruta inexistente.
    Sólo tocamos el nombre del archivo, de forma case-insensitive.
    """
    found = shutil.which("ffprobe")
    if found:
        return found
    folder, name = os.path.split(FFMPEG_PATH)
    probe_name = re.sub(r"ffmpeg", "ffprobe", name, flags=re.IGNORECASE)
    candidate = os.path.join(folder, probe_name)
    if os.path.isfile(candidate):
        return candidate
    return "ffprobe"


FFPROBE_PATH = os.environ.get("FFPROBE_PATH") or _resolve_ffprobe()

ALLOWED_EXTENSIONS = {"mp4", "mov", "mkv", "avi"}
# Fuentes de audio para sound_drop: archivos de audio o videos (se extrae su pista).
ALLOWED_AUDIO_EXTENSIONS = {"mp3", "wav", "m4a", "aac", "ogg"} | ALLOWED_EXTENSIONS
# Watermarks: PNG o WebP (los dos guardan transparencia; JPG no, sale como un rectángulo opaco).
# Todo pasa por FFmpeg (format=rgba), que lee los tres. Fuentes: solo las que soporta freetype.
ALLOWED_WATERMARK_EXTENSIONS = {"png", "webp", "jpg", "jpeg"}
ALLOWED_FONT_EXTENSIONS = {"ttf", "otf"}
# Imágenes usables como fondo (p. ej. el fondo del segmento 1 en hook_reel).
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp"}
# Montage layers: video with alpha (ProRes 4444 .mov, VP9 .webm) or an image.
ALLOWED_LAYER_EXTENSIONS = {"mov", "webm", "mp4", "mkv", "png"}
ALLOWED_LUT_EXTENSIONS = {"cube"}

# Lienzo vertical de salida (9:16)
OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920


def _has_allowed_ext(filename: str, allowed: set[str]) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed


def allowed_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_EXTENSIONS)


def allowed_audio_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_AUDIO_EXTENSIONS)


def allowed_watermark_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_WATERMARK_EXTENSIONS)


def allowed_image_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_IMAGE_EXTENSIONS)


def allowed_font_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_FONT_EXTENSIONS)


def allowed_layer_file(filename: str) -> bool:
    return _has_allowed_ext(filename, ALLOWED_LAYER_EXTENSIONS)


# Fuente por defecto, EXPLÍCITA. Antes se tomaba "la primera de la carpeta" en
# orden alfabético: con varias fuentes en assets/fonts (las de los subtítulos)
# el watermark y los subtítulos cambiaban de letra solos al sumar, p. ej.,
# Anton-Regular.ttf, que ordena antes que Poppins.
DEFAULT_FONT_FILE = "Poppins-Bold.ttf"


def resolve_font_path() -> str | None:
    """Path de la fuente por defecto del proyecto (DEFAULT_FONT_FILE).

    Si no está, cae a la primera .ttf/.otf de assets/fonts/ para no romper en
    una instalación incompleta; None si la carpeta no tiene ninguna."""
    if not os.path.isdir(FONTS_FOLDER):
        return None
    preferred = os.path.join(FONTS_FOLDER, DEFAULT_FONT_FILE)
    if os.path.isfile(preferred):
        return preferred
    for name in sorted(os.listdir(FONTS_FOLDER)):
        if allowed_font_file(name):
            return os.path.join(FONTS_FOLDER, name)
    return None
