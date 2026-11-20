"""Cards and labels of the fixed formats: HTML built from the brand (colors, fonts,
background) and drawn with a headless Chrome/Edge into PNGs, cached by content.

Ported from the SoloQ scripts (creditos.py, subs.py, top5_tarjetas.py) with the
same HTML, so the pixels match; the diario cards (top 10 table, a creator's
space, thanks, yes/no closing) are new and share the same visual language.
"""
from __future__ import annotations

import hashlib
import html
import os
import shutil
import subprocess
import tempfile
import time

from modules.formats import catalog

BROWSERS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)
CHAF = "polygon(0 0, calc(100% - 18px) 0, 100% 18px, 100% 100%, 18px 100%, 0 calc(100% - 18px))"
CHAF_S = "polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 10px 100%, 0 calc(100% - 10px))"
FONTS = "https://fonts.googleapis.com/css2?family={}&display=block"


def browser() -> str:
    for p in BROWSERS:
        if os.path.exists(p):
            return p
    raise RuntimeError("No encontré Chrome ni Edge para dibujar las tarjetas.")


def esc(text) -> str:
    return html.escape(str(text if text is not None else ""))


def file_uri(path: str) -> str:
    return "file:///" + os.path.abspath(path).replace("\\", "/").replace(" ", "%20")


def _wait(path: str, timeout: float = 30.0) -> None:
    end, last = time.time() + timeout, -1
    while time.time() < end:
        size = os.path.getsize(path) if os.path.exists(path) else -1
        if size > 0 and size == last:
            return
        last = size
        time.sleep(0.3)
    raise RuntimeError("El navegador no generó la tarjeta a tiempo.")


def render(doc: str, out_dir: str, size: tuple[int, int], transparent: bool = False, crop: bool = False,
           name: str | None = None) -> str:
    """PNG of an HTML document, cached by its content (the same card is drawn once)."""
    key = hashlib.sha1(f"{size}|{transparent}|{crop}|{doc}".encode("utf-8")).hexdigest()[:16]
    png = os.path.join(out_dir, f"{name + '_' if name else ''}{key}.png")
    if os.path.isfile(png) and os.path.getsize(png) > 0:
        return png
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="reelforge-card-")
    try:
        page = os.path.join(tmp, "card.html")
        with open(page, "w", encoding="utf-8") as fh:
            fh.write(doc)
        raw = os.path.join(tmp, "raw.png")
        cmd = [browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               f"--user-data-dir={os.path.join(tmp, 'perfil')}", f"--screenshot={raw}",
               f"--window-size={size[0]},{size[1]}", "--virtual-time-budget=6000"]
        if transparent:
            cmd.append("--default-background-color=00000000")
        subprocess.run(cmd + [file_uri(page)], capture_output=True, timeout=120)
        _wait(raw)
        from PIL import Image
        im = Image.open(raw).convert("RGBA")
        if crop:
            box = im.getbbox()
            if not box:
                raise RuntimeError("La tarjeta salió vacía.")
            im = im.crop(box)
        im.save(png)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return png


def _c(b: dict, key: str) -> str:
    return b["colores"][key]


def cat_color(b: dict, cat: str) -> str:
    return b["categorias"][cat]["color"]


def cat_label(b: dict, cat: str) -> str:
    return b["categorias"][cat]["etiqueta"]


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{alpha})"


# --- credit and subtitles (transparent, cropped) -------------------------------------------------

def credit_html(b: dict, plat: str, login: str) -> str:
    p = b["plataformas"][plat]
    font = b["fuentes"]["titulo"]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link href="{FONTS.format(font.replace(' ', '+'))}" rel="stylesheet">
<style>html,body{{margin:0;background:transparent;width:640px;height:64px;overflow:hidden}}
.t{{position:absolute;left:0;top:6px;display:inline-flex;align-items:center;gap:12px;padding:6px 18px 4px 14px;
background:rgba(15,25,35,.86);font-family:'{font}';font-size:34px;letter-spacing:2px;color:{_c(b, 'luz')};
clip-path:polygon(0 0,calc(100% - 12px) 0,100% 12px,100% 100%,12px 100%,0 calc(100% - 12px))}}
.c{{width:16px;height:16px;background:{p['color']};clip-path:polygon(0 0,calc(100% - 5px) 0,100% 5px,100% 100%,5px 100%,0 calc(100% - 5px))}}
</style></head><body><div class="t"><div class="c"></div>{esc(p['dominio'].upper())}/{esc(login.upper())}</div></body></html>"""


def credit_png(b: dict, credit: str, out_dir: str) -> str:
    plat, login = credit.split(":", 1)
    return render(credit_html(b, plat, login), out_dir, (640, 64), transparent=True, crop=True, name="cred")


def sub_html(b: dict, text: str) -> str:
    font = b["fuentes"]["subtitulos"]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link href="{FONTS.format(font.replace(' ', '+') + ':wght@800')}" rel="stylesheet">
<style>html,body{{margin:0;background:transparent;width:1080px;height:260px;overflow:hidden}}
.w{{position:absolute;left:0;right:0;bottom:10px;display:flex;justify-content:center}}
.t{{max-width:960px;text-align:center;font-family:{font};font-weight:800;font-size:54px;line-height:1.18;color:#fff;
padding:10px 26px 12px;background:rgba(10,16,22,.72);border-radius:10px;
-webkit-text-stroke:2px #000;paint-order:stroke fill;text-shadow:0 3px 0 #000}}</style></head>
<body><div class="w"><div class="t">{esc(text)}</div></div></body></html>"""


def sub_png(b: dict, text: str, out_dir: str) -> str:
    return render(sub_html(b, text), out_dir, (1080, 260), transparent=True, crop=True, name="sub")


# --- band cards (1080x680) -------------------------------------------------------------------

def _base(b: dict, body: str, color: str | None = None) -> str:
    bg, red, light = _c(b, "fondo"), _c(b, "acento"), _c(b, "luz")
    color = color or red
    font = b["fuentes"]["titulo"]
    svg = b.get("fondo_svg")
    contour = f'<img class="abs contornos" src="{file_uri(catalog.brand_asset(b, svg))}">' if svg else ""
    vignette = (f'<div class="abs" style="inset:0;background:radial-gradient(70% 90% at 22% 60%, {color}38 0%, '
                f'{color}10 45%, transparent 75%)"></div>')
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link href="{FONTS.format(font.replace(' ', '+'))}" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:1080px;height:680px;overflow:hidden;background:{bg}}}
body{{position:relative;font-family:'{font}',Impact,sans-serif;color:{light}}}
.abs{{position:absolute}}
.contornos{{left:0;top:0;width:1080px;height:680px;opacity:.08}}
.linea{{left:0;right:0;height:2px;background:linear-gradient(90deg,transparent,{red}55,transparent)}}
</style></head><body>
{contour}
{vignette}
<div class="abs" style="left:-40px;top:520px;width:260px;height:2px;transform:rotate(-35deg);background:{red}40"></div>
<div class="abs" style="left:-20px;top:560px;width:260px;height:2px;transform:rotate(-35deg);background:{red}25"></div>
<div class="abs linea" style="bottom:0"></div>
{body}
<script>
document.fonts.ready.then(()=>{{
  document.querySelectorAll('[data-ajusta]').forEach(e=>{{
    const max=+e.dataset.ajusta; let t=parseFloat(getComputedStyle(e).fontSize);
    while(e.scrollWidth>max && t>20){{t-=2;e.style.fontSize=t+'px';}}
  }});
  document.body.dataset.listo=1;
}});
</script></body></html>"""


def band_png(doc: str, out_dir: str, name: str) -> str:
    return render(doc, out_dir, (1080, 680), name=name)


# --- top N ---------------------------------------------------------------------------------------

def _fmt(text: str, **kw) -> str:
    return text.format(**kw)


def topn_header(b: dict, texts: dict, n: int, dia, actual: int | None) -> str:
    red, light, grey, grey2 = _c(b, "acento"), _c(b, "luz"), _c(b, "gris"), _c(b, "gris2")
    pips = ""
    for k in range(n, 0, -1):
        if actual is None:
            st = f"border:2px solid {grey};color:{grey2}"
        elif k == actual:
            st = f"background:{red};color:{light};border:2px solid {red}"
        elif k > actual:
            st = f"background:#22313D;color:{grey2};border:2px solid #22313D"
        else:
            st = f"border:2px solid {grey};color:{grey2}"
        pips += (f'<div style="width:52px;height:46px;display:flex;align-items:center;justify-content:center;'
                 f'font-size:34px;clip-path:{CHAF_S};{st}">{k}</div>')
    return (f'<div class="abs" style="left:60px;top:192px;font-size:44px;letter-spacing:5px">'
            f'{esc(_fmt(texts["titulo"], n=n, dia=dia))} '
            f'<span style="color:{grey}">·</span> <span style="color:{red}">{esc(_fmt(texts["dia"], n=n, dia=dia))}</span></div>'
            f'<div class="abs" style="right:40px;top:190px;display:flex;gap:8px">{pips}</div>')


def topn_intro(b: dict, texts: dict, n: int, dia, plays: list[dict]) -> str:
    red, grey2 = _c(b, "acento"), _c(b, "gris2")
    serie = b.get("textos", {}).get("serie", "")
    chips = "".join(
        f'<div style="font-size:40px;letter-spacing:3px;color:{grey2};clip-path:{CHAF_S};background:#16222D;'
        f'padding:4px 16px"><span style="color:{red}">#{j["rank"]}</span> {esc(j["nombre"].upper())}</div>'
        for j in plays)
    return _base(b, topn_header(b, texts, n, dia, None) + f"""
<div class="abs" style="left:60px;top:250px;font-size:250px;line-height:.9;color:{red};text-shadow:0 8px 30px rgba(0,0,0,.5)">{esc(_fmt(texts['intro_titulo'], n=n, dia=dia))}</div>
<div class="abs" style="left:66px;top:480px;font-size:76px;letter-spacing:3px">{esc(_fmt(texts['intro_sub'], n=n, dia=dia))}</div>
<div class="abs" style="left:68px;top:566px;font-size:38px;letter-spacing:6px;color:{grey2}">{esc(serie)}</div>
<div class="abs" style="right:60px;top:300px;width:330px;height:300px;display:flex;flex-direction:column;justify-content:center;gap:10px">
""" + chips + "</div>")


def topn_play(b: dict, texts: dict, n: int, dia, j: dict) -> str:
    red, bg, grey2 = _c(b, "acento"), _c(b, "fondo"), _c(b, "gris2")
    col = cat_color(b, j["categoria"])
    plat, login = j["credito"].split(":", 1)
    credit = f"{b['plataformas'][plat]['dominio']}/{login}"
    cx, cy, cw, ch = j["cam_caja"]
    tag_y = cy + ch + 14
    body = topn_header(b, texts, n, dia, j["rank"]) + f"""
<div class="abs" style="left:48px;top:246px;font-size:220px;line-height:1;color:{red};text-shadow:0 10px 34px rgba(0,0,0,.55)">#{j['rank']}</div>
<div class="abs" style="left:268px;top:268px;display:flex;flex-direction:column;gap:6px">
  <div style="align-self:flex-start;background:{col};color:{bg};font-size:30px;letter-spacing:3px;padding:2px 14px;clip-path:{CHAF_S}">{esc(cat_label(b, j['categoria']))}</div>
  <div data-ajusta="{cx - 268 - 30}" style="align-self:flex-start;font-size:92px;line-height:1;white-space:nowrap">{esc(j['nombre'].upper())}</div>
  <div data-ajusta="{cx - 268 - 30}" style="align-self:flex-start;font-size:34px;letter-spacing:3px;color:{grey2};white-space:nowrap">{esc((j.get('dato') or '').upper())}</div>
</div>
<div class="abs" style="left:60px;top:500px;max-width:{cx - 90}px;background:{red};clip-path:{CHAF};padding:6px 30px 2px 26px">
  <div data-ajusta="{cx - 150}" style="display:inline-block;font-size:78px;line-height:1;white-space:nowrap;letter-spacing:2px">{esc(j['jugada'].upper())}</div>
</div>
<div class="abs" style="left:{cx - 6}px;top:{cy - 6}px;width:{cw + 12}px;height:{ch + 12}px;background:{col};clip-path:{CHAF}"></div>
<div class="abs" style="left:{cx}px;top:{cy}px;width:{cw}px;height:{ch}px;background:#000"></div>
<div class="abs" style="left:{cx}px;top:{tag_y}px;display:flex;align-items:center;gap:10px;font-size:32px;letter-spacing:2px">
  <div style="width:16px;height:16px;background:{b['plataformas'][plat]['color']};clip-path:{CHAF_S}"></div>{esc(credit.upper())}
</div>"""
    return _base(b, body, col)


def topn_emotion(b: dict, texts: dict, n: int, dia, e: dict, kind: dict) -> str:
    """«And as a gift… THE TILT OF THE DAY» (top5_tarjetas.py): the color and title of the
    emotion, the name, a fact, the camera in its frame and the credit."""
    red, grey, grey2 = _c(b, "acento"), _c(b, "gris"), _c(b, "gris2")
    col = kind["color"]
    plat, login = e["credito"].split(":", 1)
    credit = f"{b['plataformas'][plat]['dominio']}/{login}"
    cx, cy, cw, ch = e["cam_caja"]
    title = e.get("titulo") or kind["titulo"]
    return _base(b, f"""
<div class="abs" style="left:60px;top:192px;font-size:44px;letter-spacing:5px">{esc(_fmt(texts['titulo'], n=n, dia=dia))} <span style="color:{grey}">·</span> <span style="color:{red}">{esc(_fmt(texts['dia'], n=n, dia=dia))}</span></div>
<div class="abs" style="left:60px;top:262px;font-size:40px;letter-spacing:6px;color:{grey2}">{esc(texts.get('regalo', 'Y DE REGALO…'))}</div>
<div class="abs" style="left:56px;top:310px;font-size:118px;line-height:.95;color:{col};text-shadow:0 8px 30px rgba(0,0,0,.5)">{esc(title)}<br>{esc(texts.get('emocion_sufijo', 'DEL DÍA'))}</div>
<div class="abs" style="left:60px;top:548px;display:flex;flex-direction:column;gap:4px">
  <div data-ajusta="{cx - 90}" style="font-size:64px;line-height:1;white-space:nowrap">{esc(e['nombre'].upper())}</div>
  <div data-ajusta="{cx - 90}" style="font-size:30px;letter-spacing:3px;color:{grey2};white-space:nowrap">{esc((e.get('dato') or '').upper())}</div>
</div>
<div class="abs" style="left:{cx - 6}px;top:{cy - 6}px;width:{cw + 12}px;height:{ch + 12}px;background:{col};clip-path:{CHAF}"></div>
<div class="abs" style="left:{cx}px;top:{cy}px;width:{cw}px;height:{ch}px;background:#000"></div>
<div class="abs" style="left:{cx}px;top:{cy + ch + 14}px;display:flex;align-items:center;gap:10px;font-size:32px;letter-spacing:2px">
  <div style="width:16px;height:16px;background:{b['plataformas'][plat]['color']};clip-path:{CHAF_S}"></div>{esc(credit.upper())}
</div>""", col)


def topn_close(b: dict, texts: dict, n: int, dia, plays: list[dict]) -> str:
    red = _c(b, "acento")
    chips = "".join(
        f'<div style="display:flex;flex-direction:column;align-items:center;gap:2px;width:180px;padding:8px 0;'
        f'background:#16222D;clip-path:{CHAF}"><div style="font-size:74px;line-height:1;color:{red}">{j["rank"]}</div>'
        f'<div data-ajusta="166" style="font-size:30px;letter-spacing:2px;white-space:nowrap">{esc(j["nombre"].upper())}</div></div>'
        for j in sorted(plays, key=lambda x: -x["rank"]))
    return _base(b, topn_header(b, texts, n, dia, None) + f"""
<div class="abs" style="left:0;right:0;top:250px;text-align:center;font-size:118px;line-height:1">{esc(texts['cierre'])}</div>
<div class="abs" style="left:0;right:0;top:372px;text-align:center;font-size:56px;letter-spacing:6px;color:{red}">{esc(texts['cierre_sub'])}</div>
<div class="abs" style="left:0;right:0;top:470px;display:flex;justify-content:center;gap:16px">{chips}</div>""")


# --- diario cards (generated slides) ---------------------------------------------------------------
# Like the top N cards, they leave the first ~190 px of the band free (the account's header goes there).

TOP = 192


def _title_block(b: dict, kicker: str, title: str, color: str) -> str:
    return (f'<div class="abs" style="left:60px;top:{TOP}px;display:flex;align-items:center;gap:14px">'
            f'<div style="background:{color};color:{_c(b, "fondo")};font-size:30px;letter-spacing:3px;padding:2px 14px;'
            f'clip-path:{CHAF_S}">{esc(kicker)}</div>'
            f'<div data-ajusta="820" style="font-size:52px;line-height:1;white-space:nowrap">{esc(title)}</div></div>')


def tabla_top10(b: dict, rows: list[dict], categoria: str, titulo: str | None = None) -> str:
    """The top 10 of one category: place, name, record, change since yesterday."""
    col, grey2 = cat_color(b, categoria), _c(b, "gris2")
    up, down = b["colores"].get("sube", "#3DDC84"), _c(b, "acento")
    items = ""
    for k, r in enumerate(rows[:10]):
        x, y = (60 if k < 5 else 560), 252 + (k % 5) * 84
        mv = r.get("sube")
        arrow = (f'<span style="color:{up}">▲{mv}</span>' if mv and mv > 0 else
                 f'<span style="color:{down}">▼{-mv}</span>' if mv and mv < 0 else
                 f'<span style="color:{grey2}">—</span>')
        items += (f'<div class="abs" style="left:{x}px;top:{y}px;width:460px;height:76px;background:#16222D;'
                  f'clip-path:{CHAF_S};display:flex;align-items:center;gap:14px;padding:0 18px">'
                  f'<div style="width:62px;font-size:50px;color:{col}">#{r.get("puesto")}</div>'
                  f'<div style="flex:1;min-width:0"><div data-ajusta="240" style="font-size:40px;line-height:1;white-space:nowrap">{esc(str(r.get("nombre", "")).upper())}</div>'
                  f'<div style="font-size:22px;letter-spacing:2px;color:{grey2}">{esc(r.get("rango") or "")}</div></div>'
                  f'<div style="text-align:right"><div style="font-size:36px;line-height:1">{r.get("victorias", 0)}-{r.get("derrotas", 0)}</div>'
                  f'<div style="font-size:24px">{arrow}</div></div></div>')
    title = titulo or f"TOP 10 · {cat_label(b, categoria)}"
    return _base(b, _title_block(b, cat_label(b, categoria), title, col) + items, col)


def espacio_creador(b: dict, data: dict) -> str:
    """The fixed space of a creator: photo, name, title and 1–3 big numbers."""
    col = cat_color(b, data.get("categoria") or "pro")
    grey2 = _c(b, "gris2")
    photo = data.get("foto")
    img = (f'<img src="{esc(photo if "://" in photo else file_uri(photo))}" style="width:100%;height:100%;object-fit:cover">'
           if photo else f'<div style="font-size:130px;color:{col};text-align:center;line-height:250px">'
                         f'{esc(str(data.get("nombre", "?"))[:1].upper())}</div>')
    stats = "".join(f'<div style="display:flex;flex-direction:column;gap:2px"><div style="font-size:76px;line-height:1;color:{col}">{esc(v)}</div>'
                    f'<div style="font-size:28px;letter-spacing:3px;color:{grey2}">{esc(str(k).upper())}</div></div>'
                    for v, k in (data.get("datos") or [])[:3])
    title = data.get("titulo") or ("EL ESPACIO DE " + str(data.get("nombre", "")).upper())
    return _base(b, f"""
{_title_block(b, data.get('kicker') or 'ESPACIO FIJO', title, col)}
<div class="abs" style="left:60px;top:262px;width:262px;height:262px;background:{col};clip-path:{CHAF};padding:6px">
  <div style="width:100%;height:100%;background:#000;clip-path:{CHAF};overflow:hidden">{img}</div></div>
<div class="abs" style="left:360px;top:262px;font-size:104px;line-height:1" data-ajusta="660">{esc(str(data.get('nombre', '')).upper())}</div>
<div class="abs" style="left:364px;top:384px;display:flex;gap:40px">{stats}</div>
<div class="abs" style="left:60px;top:560px;right:60px;font-size:42px;letter-spacing:2px" data-ajusta="960">{esc(str(data.get('nota') or '').upper())}</div>""", col)


def _photo(path: str | None, initial: str) -> str:
    if path and ("://" in path or os.path.exists(path)):
        src = path if "://" in path else "file:///" + path.replace(os.sep, "/")
        return f'<img src="{esc(src)}" style="width:100%;height:100%;object-fit:cover">'
    return (f'<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:40px;'
            f'background:#22313D">{esc(initial[:1].upper())}</div>')


def agradecimientos(b: dict, data: dict) -> str:
    """Thanks (gracias.py): up to 4 comments with the photo, @name and text of each one; the
    creators («creador»: true) get a gold border and a CREADOR seal."""
    bg, light, grey2 = _c(b, "fondo"), _c(b, "luz"), _c(b, "gris2")
    gold = b["colores"].get("oro", "#F2C14E")
    chaf = "polygon(0 0, calc(100% - 14px) 0, 100% 14px, 100% 100%, 14px 100%, 0 calc(100% - 14px))"
    coms = (data.get("comentarios") or [])[:4]
    rows = ""
    for c in coms:
        border = gold if c.get("creador") else "#22313D"
        seal = (f'<span style="margin-left:10px;font-size:22px;letter-spacing:2px;color:{bg};background:{gold};padding:0 8px">CREADOR</span>'
                if c.get("creador") else "")
        rows += f"""
<div style="display:flex;align-items:center;gap:16px;background:#16222D;clip-path:{chaf};padding:8px 18px;border-left:6px solid {border}">
  <div style="flex:none;width:62px;height:62px;border-radius:50%;overflow:hidden;border:3px solid {border}">{_photo(c.get('foto'), str(c.get('nombre', '?')))}</div>
  <div style="min-width:0">
    <div style="font-size:30px;letter-spacing:2px;color:{light};white-space:nowrap">@{esc(c.get('nombre', ''))}{seal}</div>
    <div style="font-family:Montserrat,sans-serif;font-weight:700;font-size:23px;line-height:1.2;color:{grey2};
         display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden">{esc(c.get('texto', ''))}</div>
  </div>
</div>"""
    svg = b.get("fondo_svg")
    contour = (f'<img class="abs" style="left:0;top:0;width:1080px;height:680px;opacity:.08" src="{file_uri(catalog.brand_asset(b, svg))}">'
               if svg else "")
    serie = b.get("textos", {}).get("serie", "")
    kicker = " · ".join(x for x in (serie, f"DÍA {data['dia']}" if data.get("dia") else "") if x)
    font = b["fuentes"]["titulo"]
    title = data.get("titulo") or "LOS QUE NOS TIRARON BUENA ONDA"
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family={font.replace(' ', '+')}&family=Montserrat:wght@700&display=block" rel="stylesheet">
<style>*{{margin:0;padding:0;box-sizing:border-box}}html,body{{width:1080px;height:680px;overflow:hidden;background:{bg}}}
body{{position:relative;font-family:'{font}',Impact,sans-serif;color:{light}}}.abs{{position:absolute}}</style></head><body>
{contour}
<div class="abs" style="inset:0;background:radial-gradient(60% 80% at 20% 40%, {gold}22 0%, transparent 70%)"></div>
<div class="abs" style="left:60px;top:192px;font-size:30px;letter-spacing:5px;color:{grey2}">{esc(kicker)}</div>
<div class="abs" style="left:60px;top:224px;font-size:58px;letter-spacing:2px;color:{gold}">{esc(title)}</div>
<div class="abs" style="left:60px;right:60px;top:300px;display:flex;flex-direction:column;gap:{10 if len(coms) > 4 else 14}px">{rows}</div>
<div class="abs" style="left:0;right:0;bottom:0;height:2px;background:linear-gradient(90deg,transparent,{gold}66,transparent)"></div>
</body></html>"""


def cierre_si_no(b: dict, data: dict) -> str:
    """One yes/no question with two big options, to answer in a word."""
    red, light = _c(b, "acento"), _c(b, "luz")
    opts = data.get("opciones") or ["SÍ", "NO"]
    boxes = "".join(f'<div style="width:320px;height:170px;display:flex;align-items:center;justify-content:center;'
                    f'font-size:136px;clip-path:{CHAF};background:{red if k == 0 else "#16222D"};color:{light}">{esc(o)}</div>'
                    for k, o in enumerate(opts[:2]))
    return _base(b, f"""
<div class="abs" style="left:60px;right:60px;top:{TOP + 6}px;text-align:center;font-size:84px;line-height:1.02" data-ajusta="960">{esc(data.get('pregunta', '').upper())}</div>
<div class="abs" style="left:0;right:0;top:360px;display:flex;justify-content:center;gap:60px">{boxes}</div>
<div class="abs" style="left:0;right:0;top:584px;text-align:center;font-size:42px;letter-spacing:6px;color:{red}">{esc(data.get('pie') or 'COMENTA TU RESPUESTA')}</div>""")


CARD_BUILDERS = {"espacio_creador": espacio_creador, "agradecimientos": agradecimientos, "cierre_si_no": cierre_si_no}
ALIASES = {"gracias": "agradecimientos"}
