"""Real slide times of a narrated deck: Whisper's words against the marked script
(guion-marcado.txt with ⟦lamina:id⟧) → voz-tiempos.json, the file the deck's
gen.js and the montage read."""
from __future__ import annotations

import json
import re
import unicodedata
import wave

from core.montage.timeline import SpecError
from modules.studio.processor import MARK, align

LEAD_S = 0.15


def normalize(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFD", word.lower()).encode("ascii", "ignore").decode())


def script_words(text: str) -> tuple[list[str], list[tuple[str, str]]]:
    """(slide ids in order, [(slide id, normalized word)]) of the marked script."""
    parts = MARK.split(text)
    blocks = list(zip(parts[1::2], parts[2::2]))
    if not blocks:
        raise SpecError("El guion no tiene marcas ⟦lamina:id⟧.")
    ids = [i for i, _ in blocks]
    if len(set(ids)) != len(ids):
        raise SpecError("El guion repite una lámina.")
    return ids, [(i, normalize(w)) for i, body in blocks for w in body.split() if normalize(w)]


def voice_times(text: str, heard: list[tuple[str, float, float]], total: float, note: str = "") -> tuple[dict, float]:
    """heard: (word, start, end) from Whisper. Returns (voz-tiempos, share of words matched)."""
    ids, words = script_words(text)
    heard = [h for h in heard if "SUSCR" not in h[0]]          # Whisper's end-of-video hallucination
    if not heard:
        raise SpecError("Whisper no oyó ninguna palabra.")
    index, matched = align([w for _, w in words], [normalize(h[0]) for h in heard])
    times = [heard[j][1] for j in index]
    start = {}
    for lid in ids:
        first = next((k for k, (i, _) in enumerate(words) if i == lid), None)
        if first is None:
            raise SpecError(f"La lámina '{lid}' no tiene texto en el guion.")
        start[lid] = max(0.0, round(times[first] - LEAD_S, 2))
    start[ids[0]] = 0.0
    out = {"nota": note, "laminas": {}}
    for k, lid in enumerate(ids):
        end = start[ids[k + 1]] if k + 1 < len(ids) else round(total, 2)
        out["laminas"][lid] = {"inicio": start[lid], "dur": round(end - start[lid], 2),
                               "palabras": [[w, round(times[n] - start[lid], 2)]
                                            for n, (i, w) in enumerate(words) if i == lid]}
    return out, matched / max(1, len(words))


def run(voice: str, script: str, out: str, note: str = "", model: str = "large-v3") -> float:
    from modules.subtitles import processor as subtitles
    from modules.subtitles.schema import SubtitlesParams

    with open(script, encoding="utf-8-sig") as fh:
        text = fh.read()
    with wave.open(voice) as w:
        total = w.getnframes() / w.getframerate()
    segments = subtitles.transcribe(voice, SubtitlesParams(language="es", model=model))
    heard = [(w["word"].strip(), float(w["start"]), float(w["end"])) for s in segments for w in s["words"]]
    data, ratio = voice_times(text, heard, total, note)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    return ratio
