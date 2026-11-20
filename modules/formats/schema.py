"""Validation of recipes and of the config of one video. Every problem is collected
and raised together as a ValueError with readable messages (Spanish, for the UI)."""
from __future__ import annotations

import json
import os

from modules.formats import catalog

CARD_TYPES = ("tabla_top10", "espacio_creador", "agradecimientos", "cierre_si_no")
CARD_ALIASES = {"gracias": "agradecimientos"}
OWN_SLIDE_EXT = (".png", ".mp4")
SEGMENT_TYPES = ("voz", "momento")


class Problems(list):
    def add(self, msg: str) -> None:
        self.append(msg)

    def raise_if_any(self, title: str) -> None:
        if self:
            raise ValueError(title + "\n- " + "\n- ".join(self))


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _box(v) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 4 and all(_num(x) for x in v) and v[2] > 0 and v[3] > 0


def validate_recipe(r: dict) -> None:
    p = Problems()
    for key in ("id", "version", "motor", "marca", "lienzo"):
        if not r.get(key):
            p.add(f"falta «{key}»")
    if r.get("motor") and r["motor"] not in catalog.ENGINES:
        p.add(f"motor desconocido «{r['motor']}» (hay: {', '.join(catalog.ENGINES)})")
    if not isinstance(r.get("version"), str):
        p.add("«version» va como texto, p. ej. \"2.1\"")
    canvas = r.get("lienzo") or {}
    for key in ("ancho", "alto", "fps"):
        if not _num(canvas.get(key)) or canvas.get(key, 0) <= 0:
            p.add(f"lienzo.{key} tiene que ser un número positivo")
    if r.get("motor") == "diario":
        segs = r.get("segmentos") or []
        for s in segs:
            if s not in SEGMENT_TYPES:
                p.add(f"segmento desconocido «{s}» (hay: {', '.join(SEGMENT_TYPES)})")
        if "voz" not in segs:
            p.add("un diario necesita el segmento «voz»")
        for c in r.get("tarjetas") or []:
            if c not in CARD_TYPES:
                p.add(f"tarjeta desconocida «{c}» (hay: {', '.join(CARD_TYPES)})")
        if not _num((canvas or {}).get("banda")):
            p.add("lienzo.banda (alto de la banda) falta")
    if r.get("motor") == "top_n" and not (isinstance(r.get("n"), int) and 1 <= r["n"] <= 10):
        p.add("«n» tiene que ser un entero de 1 a 10")
    p.raise_if_any(f"La receta «{r.get('id')}» no es válida:")


def _credit(v, b: dict) -> str | None:
    if not isinstance(v, str) or ":" not in v:
        return "va como «plataforma:usuario», p. ej. «twitch:alpax»"
    plat = v.split(":", 1)[0]
    if plat not in (b.get("plataformas") or {}):
        return f"plataforma «{plat}» no está en la marca (hay: {', '.join(b.get('plataformas') or {})})"
    return None


def _file(p: Problems, where: str, path, check: bool) -> None:
    if not isinstance(path, str) or not path:
        p.add(f"{where}: falta el archivo")
    elif check and not os.path.isfile(catalog.expand(path)):
        p.add(f"{where}: no existe {path}")


def _subs(p: Problems, where: str, subs, dur: float | None) -> None:
    if subs is None:
        return
    if not isinstance(subs, list):
        p.add(f"{where}.subs: va como lista de [ini, fin, texto]")
        return
    last = -1.0
    for k, s in enumerate(subs):
        if not (isinstance(s, (list, tuple)) and len(s) == 3 and _num(s[0]) and _num(s[1]) and isinstance(s[2], str)):
            p.add(f"{where}.subs[{k}]: va como [ini, fin, \"texto\"]")
            continue
        if not 0 <= s[0] < s[1]:
            p.add(f"{where}.subs[{k}]: ini tiene que ser menor que fin")
        if dur is not None and s[1] > dur + 0.05:
            p.add(f"{where}.subs[{k}]: termina en {s[1]} s y el clip dura {dur:.2f} s")
        if s[0] < last - 0.01:
            p.add(f"{where}.subs[{k}]: se encima con el anterior")
        last = s[1]


def _zooms(p: Problems, where: str, blk: dict, dur: float | None) -> None:
    if "zoom" in blk and not isinstance(blk["zoom"], bool):
        p.add(f"{where}.zoom: true o false")
    zooms = blk.get("zooms")
    if zooms is None:
        return
    if blk.get("zoom") is False:
        p.add(f"{where}: «zooms» con «zoom»: false no tiene sentido")
    if not isinstance(zooms, list) or not zooms:
        p.add(f"{where}.zooms: va como lista de [ini, fin] (segundos del clip)")
        return
    for k, z in enumerate(zooms):
        if not (isinstance(z, (list, tuple)) and len(z) == 2 and _num(z[0]) and _num(z[1]) and 0 <= z[0] < z[1]):
            p.add(f"{where}.zooms[{k}]: va como [ini, fin] con ini < fin")
        elif dur is not None and z[1] > dur + 0.05:
            p.add(f"{where}.zooms[{k}]: termina en {z[1]} s y el clip dura {dur:.2f} s")


def _music(p: Problems, m, b: dict, check: bool) -> None:
    if m is None:
        return
    if not isinstance(m, dict) or not m.get("archivo"):
        p.add("musica: va como {\"archivo\": ..., \"vol\": 0.12, \"desde\": 0}")
        return
    if not _num(m.get("vol", 0.12)) or not 0 < m.get("vol", 0.12) <= 0.4:
        p.add("musica.vol va de 0 a 0.4 (detalle de fondo: 0.10–0.15)")
    if not _num(m.get("desde", 0)) or m.get("desde", 0) < 0:
        p.add("musica.desde tiene que ser ≥ 0")
    try:
        path = catalog.music_file(b, m["archivo"])
        if check and not os.path.isfile(path):
            p.add(f"musica: no existe {path}")
    except ValueError as e:
        p.add(f"musica: {e}")


def is_own_slide(ref) -> bool:
    """A slide given as an absolute path (a .png or .mp4 of its own) instead of a deck id."""
    return isinstance(ref, str) and os.path.isabs(catalog.expand(ref))


def _laminas(p: Problems, where: str, items, recipe: dict, check_files: bool = True) -> None:
    if not isinstance(items, list):
        p.add(f"{where}.laminas: va como lista de [lámina, segundo]")
        return
    for k, it in enumerate(items):
        if not (isinstance(it, (list, tuple)) and len(it) == 2 and _num(it[1]) and it[1] >= 0):
            p.add(f"{where}.laminas[{k}]: va como [\"id\", segundo] o [{{\"tarjeta\": ...}}, segundo]")
            continue
        ref = it[0]
        if isinstance(ref, dict):
            kind = CARD_ALIASES.get(ref.get("tarjeta"), ref.get("tarjeta"))
            if kind not in (recipe.get("tarjetas") or []):
                p.add(f"{where}.laminas[{k}]: la receta no admite la tarjeta «{ref.get('tarjeta')}»")
        elif not isinstance(ref, str) or not ref:
            p.add(f"{where}.laminas[{k}]: falta el id de la lámina")
        elif is_own_slide(ref):
            path = catalog.expand(ref)
            if not path.lower().endswith(OWN_SLIDE_EXT):
                p.add(f"{where}.laminas[{k}]: una lámina propia va como .png o .mp4 ({os.path.basename(path)})")
            elif check_files and not os.path.isfile(path):
                p.add(f"{where}.laminas[{k}]: no existe {path}")


def validate_diario(cfg: dict, recipe: dict, b: dict, check_files: bool = True) -> None:
    p = Problems()
    allowed = recipe.get("segmentos") or []
    blocks = cfg.get("bloques")
    if not isinstance(blocks, list) or not blocks:
        p.add("faltan los «bloques» (partes de voz y momentos)")
        blocks = []
    if blocks and blocks[0].get("tipo") != "voz":
        p.add("el primer bloque tiene que ser de voz")
    needs_deck = False
    for i, blk in enumerate(blocks):
        where = f"bloques[{i}]"
        kind = blk.get("tipo")
        if kind not in allowed:
            p.add(f"{where}: la receta «{recipe['id']}» no admite bloques «{kind}» (admite: {', '.join(allowed)})")
            continue
        if kind == "voz":
            _file(p, where, blk.get("archivo"), check_files)
        else:
            _file(p, where, blk.get("clip"), check_files)
            if not (_num(blk.get("desde")) and _num(blk.get("hasta")) and blk["hasta"] > blk["desde"] >= 0):
                p.add(f"{where}: «desde» y «hasta» del clip (hasta > desde ≥ 0)")
            if not _box(blk.get("cam")):
                p.add(f"{where}.cam: va como [x, y, ancho, alto] de la cámara en el clip")
            if blk.get("cat") not in (b.get("categorias") or {}):
                p.add(f"{where}.cat: «{blk.get('cat')}» no es una categoría de la marca")
            err = _credit(blk.get("credito"), b)
            if err:
                p.add(f"{where}.credito: {err}")
            dur = blk["hasta"] - blk["desde"] if _num(blk.get("desde")) and _num(blk.get("hasta")) else None
            _subs(p, where, blk.get("subs"), dur)
            _zooms(p, where, blk, dur)
        _laminas(p, where, blk.get("laminas", []), recipe, check_files)
        needs_deck |= any(isinstance(it, (list, tuple)) and it and isinstance(it[0], str) and not is_own_slide(it[0])
                          for it in blk.get("laminas", []))
    if not any(blk.get("laminas") for blk in blocks):
        p.add("ningún bloque tiene láminas: la banda quedaría vacía")
    if needs_deck:
        deck = cfg.get("laminas")
        if not deck:
            p.add("«laminas»: falta la carpeta de las láminas exportadas del deck")
        elif check_files and not os.path.isdir(catalog.expand(deck)):
            p.add(f"«laminas»: no existe la carpeta {deck}")
        elif check_files:
            for i, blk in enumerate(blocks):
                for ref, _ in blk.get("laminas", []):
                    if isinstance(ref, str) and not is_own_slide(ref) and not os.path.isfile(os.path.join(catalog.expand(deck), ref + ".mp4")):
                        p.add(f"bloques[{i}]: no existe la lámina {ref}.mp4 en {deck}")
    spans = cfg.get("abajo")
    if not isinstance(spans, list) or not spans:
        p.add("falta «abajo» (el recopilatorio)")
        spans = []
    for n, s in enumerate(spans):
        where = f"abajo[{n}]"
        en = s.get("en")
        if not (isinstance(en, (list, tuple)) and len(en) == 2 and isinstance(en[0], int) and _num(en[1]) and en[1] >= 0):
            p.add(f"{where}.en: va como [bloque, segundo dentro del bloque]")
        elif not 0 <= en[0] < len(blocks):
            p.add(f"{where}.en: el bloque {en[0]} no existe")
        _file(p, where, s.get("clip"), check_files)
        if not _box(s.get("cam")):
            p.add(f"{where}.cam: va como [x, y, ancho, alto] de la cámara en el clip")
        if s.get("cat") not in (b.get("categorias") or {}):
            p.add(f"{where}.cat: «{s.get('cat')}» no es una categoría de la marca")
        err = _credit(s.get("credito"), b)
        if err:
            p.add(f"{where}.credito: {err}")
        if s.get("modo") not in (None, "camara"):
            p.add(f"{where}.modo: solo «camara» (la cámara grande sobre el juego difuminado)")
        if s.get("desde") is not None and s.get("hasta_clip") is not None:
            p.add(f"{where}: «desde» o «hasta_clip», no los dos")
    _music(p, cfg.get("musica"), b, check_files)
    if not cfg.get("salida"):
        p.add("falta «salida» (la ruta del video final)")
    p.raise_if_any("La configuración no es válida:")


def validate_top_n(cfg: dict, recipe: dict, b: dict, check_files: bool = True) -> None:
    p = Problems()
    n = cfg.get("n") or recipe.get("n") or 5
    plays = cfg.get("jugadas")
    if not isinstance(plays, list):
        p.add("faltan las «jugadas»")
        plays = []
    ranks = sorted(j.get("rank") for j in plays if isinstance(j.get("rank"), int))
    if ranks != list(range(1, n + 1)):
        p.add(f"las jugadas tienen que ser los puestos 1 a {n}, una por puesto (hay: {ranks})")
    for j in plays:
        where = f"jugada #{j.get('rank')}"
        for key in ("nombre", "jugada"):
            if not j.get(key):
                p.add(f"{where}: falta «{key}»")
        _file(p, where, j.get("clip"), check_files)
        _file(p, where + ".voz", j.get("voz"), check_files)
        if not (_num(j.get("desde")) and _num(j.get("hasta")) and j["hasta"] > j["desde"] >= 0):
            p.add(f"{where}: «desde» y «hasta» de la jugada (hasta > desde ≥ 0)")
        if not _box(j.get("cam")):
            p.add(f"{where}.cam: va como [x, y, ancho, alto] de la cámara en el clip")
        if not _box(j.get("cam_caja")):
            p.add(f"{where}.cam_caja: va como [x, y, ancho, alto] del marco en la tarjeta")
        if j.get("categoria") not in (b.get("categorias") or {}):
            p.add(f"{where}.categoria: «{j.get('categoria')}» no es una categoría de la marca")
        err = _credit(j.get("credito"), b)
        if err:
            p.add(f"{where}.credito: {err}")
        if j.get("tramos") is not None:
            from modules.formats import timeline
            try:
                timeline.validate_spans(j["tramos"], j["desde"], j["hasta"])
            except (ValueError, KeyError, TypeError) as e:
                p.add(f"{where}.tramos: {e}")
    if cfg.get("emocion") is not None:
        _emotion(p, cfg["emocion"], recipe, b, check_files, cfg.get("diario"))
    for part in ("intro", "cierre"):
        sec = cfg.get(part)
        if not isinstance(sec, dict):
            p.add(f"falta «{part}» ({{\"voz\": ..., \"desde\": ...}})")
            continue
        _file(p, f"{part}.voz", sec.get("voz"), check_files)
        if not _num(sec.get("desde")) or sec["desde"] < 0:
            p.add(f"{part}.desde: el segundo del clip del #1 desde donde se ve")
    _music(p, cfg.get("musica"), b, check_files)
    if not cfg.get("salida"):
        p.add("falta «salida» (la ruta del video final)")
    p.raise_if_any("La configuración no es válida:")


def diario_clips(path: str) -> dict[str, str]:
    """{normalized clip path: where it is} of every clip a diario config uses (momentos and bottom spans)."""
    cfg = load_config(path)
    out = {}
    for i, blk in enumerate(cfg.get("bloques") or []):
        if blk.get("clip"):
            out.setdefault(os.path.normcase(catalog.expand(blk["clip"])), f"bloques[{i}]")
    for n, s in enumerate(cfg.get("abajo") or []):
        if s.get("clip"):
            out.setdefault(os.path.normcase(catalog.expand(s["clip"])), f"abajo[{n}]")
    return out


def _emotion(p: Problems, e, recipe: dict, b: dict, check_files: bool, diario: str | None) -> None:
    """«The emotion of the day» of a top N: its type, its clip and voice, the camera, the credit, the
    subtitles and, if the day's diario config is given, that its clip is not already in the diario."""
    if not isinstance(e, dict):
        p.add("emocion: va como objeto {tipo, nombre, clip, desde, hasta, cam, cam_caja, credito, voz}")
        return
    kinds = recipe.get("emociones") or {}
    if str(e.get("tipo", "")).lower() not in kinds:
        p.add(f"emocion.tipo: «{e.get('tipo')}» (hay: {', '.join(kinds)})")
    if not e.get("nombre"):
        p.add("emocion: falta «nombre»")
    _file(p, "emocion", e.get("clip"), check_files)
    _file(p, "emocion.voz", e.get("voz"), check_files)
    ok_span = _num(e.get("desde")) and _num(e.get("hasta")) and e["hasta"] > e["desde"] >= 0
    if not ok_span:
        p.add("emocion: «desde» y «hasta» del clip (hasta > desde ≥ 0)")
    if not _box(e.get("cam")):
        p.add("emocion.cam: va como [x, y, ancho, alto] de la cámara en el clip")
    if not _box(e.get("cam_caja")):
        p.add("emocion.cam_caja: va como [x, y, ancho, alto] del marco en la tarjeta")
    err = _credit(e.get("credito"), b)
    if err:
        p.add(f"emocion.credito: {err}")
    _subs(p, "emocion", e.get("subs"), e["hasta"] - e["desde"] if ok_span else None)
    center = e.get("cam_centro")
    if center is not None:
        fade = 2 * float((recipe.get("cam_centro") or {}).get("fundido", 0.3))
        if not (isinstance(center, (list, tuple)) and len(center) == 2 and _num(center[0]) and _num(center[1])
                and 0 <= center[0] < center[1]):
            p.add("emocion.cam_centro: va como [ini, fin] (segundos del clip) con ini < fin")
        elif center[1] - center[0] < fade:
            p.add(f"emocion.cam_centro: dura menos que la entrada y la salida en fundido ({fade:g} s)")
        elif ok_span and center[1] > e["hasta"] - e["desde"] + 0.05:
            p.add(f"emocion.cam_centro: termina en {center[1]} s y el clip dura {e['hasta'] - e['desde']:.2f} s")
    if diario and isinstance(e.get("clip"), str):
        try:
            used = diario_clips(diario)
        except ValueError as exc:
            p.add(f"diario: {exc}")
            return
        where = used.get(os.path.normcase(catalog.expand(e["clip"])))
        if where:
            p.add(f"emocion: el clip ya sale en el diario del día ({where}); la emoción tiene que ser otro clip")


def load_config(path: str) -> dict:
    path = catalog.expand(path)
    if not os.path.isfile(path):
        raise ValueError(f"No existe la configuración {path}.")
    with open(path, encoding="utf-8-sig") as fh:
        try:
            cfg = json.load(fh)
        except json.JSONDecodeError as e:
            raise ValueError(f"La configuración no es un JSON válido: {e}") from None
    if not isinstance(cfg, dict):
        raise ValueError("La configuración tiene que ser un objeto JSON ({…}).")
    if not cfg.get("receta"):
        raise ValueError("La configuración no dice qué «receta» usa.")
    cfg["_path"] = path
    return cfg


def resolve(cfg: dict, check_files: bool = True) -> tuple[dict, dict]:
    """(recipe, brand) of a config, everything validated."""
    recipe = catalog.recipe(cfg["receta"])
    validate_recipe(recipe)
    b = catalog.brand(cfg.get("marca") or recipe["marca"])
    if recipe["motor"] == "diario":
        validate_diario(cfg, recipe, b, check_files)
    else:
        validate_top_n(cfg, recipe, b, check_files)
    return recipe, b
