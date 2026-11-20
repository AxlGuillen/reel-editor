"""Recipes and brands of the fixed formats (assets/formats).

A recipe is the declarative description of one kind of video (its engine, its
segments, its audio rules); a brand holds what changes from one account to
another (colors per category, fonts, credit platforms, music folder, voice). A
new account is a new brand and a new recipe, not new code.
"""
from __future__ import annotations

import json
import os
import re

import config

RECIPES = "recipes"
BRANDS = "brands"
ENGINES = ("diario", "top_n")


def folder(kind: str) -> str:
    return os.path.join(config.FORMATS_FOLDER, kind)


def _load(kind: str, ident: str) -> dict:
    if not re.fullmatch(r"[a-z0-9_\-]+", ident or ""):
        raise ValueError(f"Nombre inválido: «{ident}» (solo minúsculas, números, _ y -).")
    path = os.path.join(folder(kind), ident + ".json")
    if not os.path.isfile(path):
        what = "receta" if kind == RECIPES else "marca"
        raise ValueError(f"No existe la {what} «{ident}» ({path}).")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("id", ident)
    return data


def recipe(ident: str) -> dict:
    return _load(RECIPES, ident)


def brand(ident: str) -> dict:
    data = _load(BRANDS, ident)
    data["_carpeta"] = os.path.join(folder(BRANDS), ident)      # its own assets (contornos.svg…)
    return data


def listing(kind: str) -> list[dict]:
    out = []
    base = folder(kind)
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        if name.endswith(".json"):
            try:
                data = _load(kind, name[:-5])
            except (ValueError, json.JSONDecodeError):
                continue
            out.append({k: data.get(k) for k in ("id", "nombre", "version", "motor", "marca", "descripcion")
                        if data.get(k) is not None})
    return out


def expand(path: str) -> str:
    return os.path.normpath(os.path.expandvars(os.path.expanduser(path)))


def brand_asset(b: dict, name: str) -> str:
    return os.path.join(b["_carpeta"], name)


# --- music ---------------------------------------------------------------------------------

def _title(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", text.upper())


def allowed_tracks(b: dict) -> set[str] | None:
    """Titles of the brand's allowed list (e.g. Riot's Creator-Safe playlist), normalized;
    None if the brand has no list (then any file in its music folder goes)."""
    m = b.get("musica") or {}
    path = m.get("permitidas")
    if not path:
        return None
    path = expand(path)
    if not os.path.isfile(path):
        return set()
    out = set()
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            parts = line.strip().split("|")
            if len(parts) >= 2 and parts[1].strip():
                out.add(_title(parts[1]))
    return out


def music_file(b: dict, archivo: str) -> str:
    """The track's full path, inside the brand's music folder and in its allowed list.
    Raises ValueError with a readable reason otherwise."""
    m = b.get("musica") or {}
    base = m.get("carpeta")
    if not base:
        raise ValueError(f"La marca «{b.get('id')}» no tiene carpeta de música.")
    base = expand(base)
    path = os.path.normpath(os.path.join(base, archivo))
    real, real_base = os.path.realpath(path), os.path.realpath(base)
    if os.path.commonpath([os.path.normcase(real), os.path.normcase(real_base)]) != os.path.normcase(real_base):
        raise ValueError(f"La música tiene que estar dentro de {base}.")
    allowed = allowed_tracks(b)
    if allowed is not None and _title(os.path.splitext(os.path.basename(path))[0]) not in allowed:
        raise ValueError(f"«{os.path.basename(path)}» no está en la lista de pistas permitidas de la marca.")
    return path
