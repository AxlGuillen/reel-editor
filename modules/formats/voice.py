"""Voices of the fixed formats: TTS with Fish (the brand's voice and model) and the
words of a span with their times (faster-whisper, the model cache of subtitles).

The Fish key is read from config.FISH_ENV_FILE when it is needed and never printed,
logged or saved: errors name the variable, not its value.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import tempfile
import urllib.error
import urllib.request

import config
from core import ffmpeg_runner

FISH_URL = "https://api.fish.audio/v1/tts"
MIN_BYTES = 10000


def read_key(env_file: str | None = None) -> str:
    path = env_file or config.FISH_ENV_FILE
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip().startswith("FISH_API_KEY"):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if key:
                        return key
    except OSError:
        pass
    raise RuntimeError(f"Falta FISH_API_KEY en {path}.")


def request(text: str, voice: dict, key: str) -> urllib.request.Request:
    body = json.dumps({"text": text, "format": "mp3", "mp3_bitrate": 192, "reference_id": voice["reference_id"],
                       "latency": "normal"}).encode()
    return urllib.request.Request(FISH_URL, data=body, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json", "model": voice["modelo"]})


def tts(lines: dict[str, str], out_dir: str, voice: dict, takes: int = 1, env_file: str | None = None,
        opener=urllib.request.urlopen) -> list[dict]:
    """One mp3 per line (`<id>.mp3`, or `<id>_t1..tN.mp3` with several takes). The ones
    already there are kept. Returns [{id, archivo, texto, toma, bytes}]."""
    key = read_key(env_file)
    os.makedirs(out_dir, exist_ok=True)
    jobs = []
    for ident, text in lines.items():
        for t in range(1, takes + 1):
            jobs.append((ident, text, t if takes > 1 else None))

    def one(job):
        ident, text, take = job
        name = f"{ident}_t{take}.mp3" if take else f"{ident}.mp3"
        dst = os.path.join(out_dir, name)
        if not (os.path.exists(dst) and os.path.getsize(dst) > MIN_BYTES):
            data = None
            for attempt in range(3):
                try:
                    with opener(request(text, voice, key), timeout=180) as resp:
                        data = resp.read()
                    break
                except urllib.error.HTTPError as e:
                    if e.code in (401, 402, 403) or attempt == 2:
                        raise RuntimeError(f"Fish respondió HTTP {e.code} para «{ident}».") from None
                except OSError:
                    if attempt == 2:
                        raise RuntimeError(f"No pude conectar con Fish para «{ident}».") from None
            with open(dst, "wb") as fh:
                fh.write(data)
        return {"id": ident, "archivo": dst, "texto": text, "toma": take, "bytes": os.path.getsize(dst)}

    with cf.ThreadPoolExecutor(4) as ex:
        return list(ex.map(one, jobs))


def words(path: str, start: float, end: float, model: str = "small", language: str = "es") -> list[dict]:
    """[{ini, fin, w}] of a span of a clip (seconds relative to the span)."""
    from modules.subtitles import processor as subs
    tmp = os.path.join(tempfile.mkdtemp(prefix="reelforge-words-"), "span.wav")
    try:
        ffmpeg_runner.capture([config.FFMPEG_PATH, "-v", "error", "-y", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
                               "-i", path, "-ac", "1", "-ar", "16000", tmp])
        device, compute = subs._get_device()
        m = subs._get_model(model, device, compute)
        segs, _ = m.transcribe(tmp, language=language, word_timestamps=True)
        return [{"ini": round(w.start, 2), "fin": round(w.end, 2), "w": w.word.strip()} for s in segs for w in s.words]
    finally:
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass
