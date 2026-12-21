"""Parámetros y validación del módulo downloader.

Descarga un asset (video mp4 o audio mp3) desde un link de YouTube, TikTok,
Instagram, etc., usando yt-dlp. La calidad se elige según el formato.
"""
from dataclasses import dataclass

# Calidades válidas por formato.
VIDEO_QUALITIES = {"max", "1080", "720", "480"}   # altura máxima ("max" = mejor)
AUDIO_QUALITIES = {"320", "192", "128"}           # bitrate mp3 en kbps

DEFAULT_VIDEO_QUALITY = "1080"
DEFAULT_AUDIO_QUALITY = "192"

# Navegadores de los que yt-dlp sabe leer cookies (para el bot-check de YouTube).
# OJO: en Windows, Chrome/Edge/Brave cifran sus cookies con App-Bound Encryption
# y yt-dlp NO puede leerlas; para esos casos está "file" (cookies.txt subido).
BROWSERS = {"chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium"}
COOKIE_SOURCES = BROWSERS | {"file"}


@dataclass
class DownloaderParams:
    url: str
    format: str = "audio"          # "audio" | "video"
    quality: str = DEFAULT_AUDIO_QUALITY
    # Fuente de cookies: un navegador, "file" (cookies.txt subido) o "" para no
    # usarlas. Solo hace falta cuando YouTube pide verificar que no sos un bot.
    cookies_browser: str = ""

    @classmethod
    def from_form(cls, form) -> "DownloaderParams":
        """Construye y valida parámetros desde un form de Flask (request.form).

        Lanza ValueError con un mensaje legible si algo es inválido.
        """
        url = (form.get("url") or "").strip()
        if not url:
            raise ValueError("Falta el link del video.")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("El link debe empezar con http:// o https://")

        fmt = (form.get("format") or "audio").lower()
        if fmt not in {"audio", "video"}:
            raise ValueError("format debe ser 'audio' o 'video'.")

        quality = (form.get("quality") or "").strip()
        valid = VIDEO_QUALITIES if fmt == "video" else AUDIO_QUALITIES
        if not quality:
            quality = DEFAULT_VIDEO_QUALITY if fmt == "video" else DEFAULT_AUDIO_QUALITY
        if quality not in valid:
            raise ValueError(
                f"Calidad inválida para {fmt}: {quality!r}. Opciones: {sorted(valid)}"
            )

        browser = (form.get("cookies_browser") or "").strip().lower()
        if browser and browser not in COOKIE_SOURCES:
            raise ValueError(
                f"Fuente de cookies inválida: {browser!r}. "
                f"Opciones: {sorted(COOKIE_SOURCES)}"
            )

        return cls(url=url, format=fmt, quality=quality, cookies_browser=browser)


# ---------------------------------------------------------------- batch (lote)
@dataclass
class BatchParams:
    """A batch: a profile to list (url), a manifest already listed or a list of URLs."""
    url: str = ""
    manifest: str = ""
    urls: list | None = None
    creator: str = ""
    since: str | None = None
    until: str | None = None
    limit: int | None = None
    mode: str = "audio"
    quality: str = DEFAULT_AUDIO_QUALITY
    pause_min: float = 8.0
    pause_max: float = 20.0
    transcribe: bool = False
    language: str = "es"
    model: str = "large-v3-turbo"
    only_list: bool = False

    @classmethod
    def from_json(cls, data: dict) -> "BatchParams":
        import os
        from modules.downloader.batch import parse_day
        data = data or {}
        url = str(data.get("url") or "").strip()
        manifest = str(data.get("manifest") or "").strip()
        urls = data.get("urls")
        if isinstance(urls, str):
            urls = urls.splitlines()
        urls = [u.strip() for u in (urls or []) if str(u).strip()]
        if sum(bool(x) for x in (url, manifest, urls)) != 1:
            raise ValueError("Pasa UNA fuente: el link del perfil (url), un manifiesto o una lista de links.")
        if url and not url.startswith(("http://", "https://")):
            raise ValueError("El link del perfil debe empezar con http:// o https://")
        if manifest and not os.path.isfile(manifest):
            raise ValueError(f"No existe el manifiesto: {manifest}")
        for u in urls:
            if not u.startswith(("http://", "https://")):
                raise ValueError(f"Link inválido en la lista: {u!r}")
        mode = str(data.get("mode") or "audio").lower()
        if mode not in ("audio", "video"):
            raise ValueError("mode debe ser 'audio' o 'video'.")
        quality = str(data.get("quality") or (DEFAULT_AUDIO_QUALITY if mode == "audio" else DEFAULT_VIDEO_QUALITY))
        if quality not in (AUDIO_QUALITIES if mode == "audio" else VIDEO_QUALITIES):
            raise ValueError(f"Calidad inválida para {mode}: {quality!r}.")
        limit = data.get("limit")
        limit = int(limit) if limit not in (None, "", 0, "0") else None
        if limit is not None and limit < 1:
            raise ValueError("limit debe ser 1 o más.")
        try:
            pmin, pmax = float(data.get("pause_min", 8)), float(data.get("pause_max", 20))
        except (TypeError, ValueError):
            raise ValueError("Las pausas van en segundos (números).")
        if not 0 <= pmin <= pmax <= 600:
            raise ValueError("Pausas inválidas: 0 ≤ mínima ≤ máxima ≤ 600 s.")
        since, until = parse_day(data.get("since")), parse_day(data.get("until"))
        if since and until and since > until:
            raise ValueError("La fecha 'desde' es posterior a 'hasta'.")
        truthy = lambda v: str(v).lower() in ("1", "true", "on", "yes", "si", "sí")  # noqa: E731
        transcribe = truthy(data.get("transcribe", False))
        if transcribe and mode != "audio":
            raise ValueError("La transcripción por lote va con el modo audio.")
        return cls(url=url, manifest=manifest, urls=urls or None, creator=str(data.get("creator") or ""),
                   since=since, until=until, limit=limit, mode=mode, quality=quality,
                   pause_min=pmin, pause_max=pmax, transcribe=transcribe,
                   language=str(data.get("language") or "es"), model=str(data.get("model") or "large-v3-turbo"),
                   only_list=truthy(data.get("only_list", False)))
