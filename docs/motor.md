# Motor de montaje (`core/montage/`)

Un video = un archivo JSON de datos, no un script. Por dentro es un editor declarativo: un **lienzo**, **clips** en
capas (video, imagen, texto) y **sonidos**. Hay tres formas de escribir el JSON y las tres llegan a lo mismo:

- **Plantilla de banda** (sin `tipo`): láminas + video de abajo + voz + momentos + música. Guías, «Hoy toca», noticias
  y series (con `bloques`).
- **Plantilla anime** (`"tipo": "anime"`): los «Día N. Recordando lo cruel que es el anime».
- **Solo `pistas`**: montaje libre. `pistas` también se puede sumar a cualquiera de las dos plantillas.

Todo valor por defecto se puede decir en el JSON. Un valor raro es un **aviso** (se imprime y se usa el de por
defecto); es error solo si no se puede montar (falta un archivo, un ancla que no existe, un filtro que FFmpeg rechaza).

```
python -m core.montage <video.json> --check     # valida y escribe la línea de tiempo y los avisos
python -m core.montage <video.json>             # render + vista previa + QA
python -m core.montage <video.json> --qa        # solo revisa la salida
python -m core.montage <video.json> --sobrescribir
python -m core.montage tiempos <voz.wav> <guion-marcado.txt> <voz-tiempos.json>   # Whisper large-v3
```

**Ejemplos completos de videos reales**, en `docs/ejemplos/` (para copiar la forma; sus archivos de `Videos` pueden ya no
estar): `guia.json` (Sylas), `hoy-toca.json` (erde), `noticia.json` (Nate), `anime.json` (Día 11), `valorant-banda.json`
(banda arriba, cámara en recuadro y momento) y `pistas.json` (montaje libre).

Salida: 0 bien · 1 falló el QA o FFmpeg · 2 el JSON o un insumo está mal (se listan todos los que faltan).

## Cómo trabaja

| Archivo | Qué hace |
|---|---|
| `spec.py` + `timeline.py` | plantilla de banda → clips y sonidos |
| `anime/` | plantilla anime → clips y sonidos |
| `tracks.py` | la sección `pistas` → clips y sonidos, y el significado de cada opción (las plantillas usan los mismos lectores) |
| `model.py` | `Project`, `Clip`, `Sound`: lo único que conoce el render. Puro |
| `values.py` | números fijos o con fotogramas clave |
| `text.py` | dibuja un texto o la etiqueta de un crédito en PNG; desde ahí es una imagen más |
| `captions.py` | lo que se oye en un clip (Whisper, guardado por archivo), sus renglones y las groserías |
| `picture.py` | video por piezas, con caché |
| `sound.py` | audio en una pasada aparte |
| `render.py`, `qa.py` | unión con `-c:v copy`, vista previa y revisión |

- Todo se corta en cuadros enteros. El video se parte donde **empieza o termina un clip de video**; imágenes y textos
  entran y salen dentro de la pieza. Lo que queda tapado del todo no se procesa.
- **Caché:** cada pieza se llama por el contenido de su comando y de sus archivos (ruta, tamaño, fecha). Al volver a
  montar solo se renderiza lo que cambió; lo que ya no se usa se borra de `<trabajo>/piezas`. También se guardan la
  imagen de la vista previa, la música normalizada y las mediciones. Cambiar un volumen no toca el video.
- **Color:** las fuentes pasan sin convertir y todas las piezas llevan la misma etiqueta. (Hasta la fase 2, FFmpeg
  convertía a bt601 las fuentes bt709 que iban junto a una lámina sin etiqueta.)
- Una pieza con transición de lienzo sale del último cuadro de la anterior: si esa cambia, también se rehace.
- Audio y video nunca comparten `filter_complex`: en videos largos eso corta la voz.
- `qa.py`: duración, número de cuadros, `freezedetect`, RMS cada 5 s y tamaño de la vista previa. Informe en
  `<trabajo>/qa.json`.

## Valores que cambian con el tiempo

Donde diga **animable** va un número fijo o fotogramas clave `[[segundo, valor], ...]`, en segundos **desde que empieza
el clip** (en `musica.volumen`, segundos del video). Entre ellos es lineal; un tercer dato cambia cómo se llega a ese
fotograma: `"suave"` o `"fijo"` (salta).

```json
"zoom": [[0, 1], [3, 1], [3.6, 1.7, "suave"], [5.5, 1.7], [6, 1, "suave"]]
```

Un **volumen** es un factor (`0.5`) o decibeles (`"-6dB"`).

## Claves generales

| Clave | Por defecto | Qué es |
|---|---|---|
| `salida` | (obligatoria) | mp4 final; no se sobrescribe sin `--sobrescribir` |
| `nombre`, `trabajo`, `preview` | nombre del JSON, `cache/montage/<nombre>/`, `<trabajo>/vista-previa.mp4` | |
| `fps` | 60 | número o fracción (`"30000/1001"`) |
| `lufs` | -20 (anime -16) | volumen final |
| `lienzo` | `{"ancho": 1080, "alto": 1920, "fondo": "black"}` | |
| `master` | `{"tp": -1.5, "lra": 11, "bitrate": "192k"}` | pasada final de loudnorm; además `lufs` (`null`: sin pasada) y `filtro` |
| `video` | `{"calidad": 18, "preset": "p4", "extra": ["-rc","vbr","-b:v","0"]}` | encode; anime: 19, `p5`, sin extra. `codec`: lista con los flags completos, manda sobre lo demás. `color`: etiqueta de color del archivo (`"bt709"` en anime; sin ella en lo demás) |
| `vista_previa` | `{"ancho": 540, "fps": 30, "mb": 30, "crf": 27}` | `mb` es el tope |
| `credito`, `subtitulos` | — | estilo de todos los créditos y de todos los subtítulos de clips (abajo) |
| `transiciones` | `[]` | de **todo el lienzo**: `{"en", "offset", "tipo", "dur"}`; entra sobre el último cuadro de lo anterior |
| `ducking` | `{"con": ["momentos"], "factor": 0.4, "rampa": 0.4}` | regla (o lista) de la pista `musica`; ver Audio |
| `qa` | `congelado_min` 2 (anime 3), `rms_min` -35, `margen` 0.75, `tolerancia` 0.1, `congelado_ruido` -60 | además `congelados_ok` `[[a,b]]`, `zona` `[w,h,x,y]` (donde se busca lo congelado) y, en anime, `repetidos_ok` |

## `pistas`

Una lista. Cada pista es `{"id", "tipo", "clips": [...], ...}` y **cualquier opción puesta en la pista vale para todos
sus clips**; el clip la puede cambiar. Una pista de un solo clip se escribe sin `clips`. El `tipo` (`video`, `imagen`,
`texto`, `audio`) sale solo de la extensión o de `texto`. La primera queda debajo (capas 10, 11, 12…).

**Cuándo** (todos los clips):

| Clave | Qué es |
|---|---|
| `en` | segundo de la **voz** (los momentos lo corren solos), o el id de una lámina, de otro clip, `momento-1`…; en anime, además `a01` (voz), `original-1`, `cierre` |
| `final` | segundo absoluto del video |
| `tras` / `con` | al terminar / junto con otro clip o lámina (`con` también copia su final) |
| (nada) | después del clip anterior de la pista; el primero, en 0 |
| `offset` | segundos que se suman a lo anterior |
| `dur` / `fin` | cuánto dura / hasta dónde (mismas anclas, o `{"final": s}`). Sin ellos: video y audio, lo que queda de su archivo; imagen y texto, hasta el final |

**Qué parte del archivo** (video y audio): `desde` (0), `hasta`, `velocidad` (1; 3 = triple, 0.5 = cámara lenta).

**Cómo se ve** (video, imagen y texto):

| Clave | Por defecto | Qué es |
|---|---|---|
| `tamano` | el lienzo; en imágenes, su tamaño | `[ancho, alto]`; un `null` se calcula por proporción |
| `posicion` | centrado | `[x, y]` **animable**, o `izquierda`/`centro`/`derecha`, `arriba`/`centro`/`abajo` |
| `ancla` | `[0, 0]`; textos `[0.5, 0.5]` | qué punto de la caja cae en `posicion` |
| `ajuste` | `cubrir` | `cubrir`, `contener` o `estirar` |
| `relleno` | — | con `contener`: `true` = el mismo cuadro desenfocado detrás, `{"difuso": 24, "pasadas": 2, "brillo": -0.3}`, o un color |
| `recorte` | — | `[w, h, x, y]` de la fuente |
| `foco` | `[0.5, 0.5]` | **animable**: qué parte queda al cubrir y hacia dónde va el zoom (0 a 1) |
| `zoom` | 1 | **animable**: se acerca dentro de su caja (por debajo de 1 no hace nada) |
| `escala` | 1 | **animable**: tamaño del clip entero, desde su centro |
| `opacidad` | 1 | **animable** |
| `radio`, `borde` | — | esquinas en px; `{"ancho": 4, "color": "white"}` (hacia adentro) |
| `congelar` | — | `true` (todo el clip quieto en `desde`) o el segundo del clip en que se detiene |
| `entrada`, `salida` | — | `"fade"`, cualquier nombre de [xfade](https://ffmpeg.org/ffmpeg-filters.html#xfade) o `{"tipo", "dur": 0.4}` |
| `capa` | 10 + lugar de la pista | número; en la plantilla de banda: 0 abajo, 1 crédito, 2 láminas, 3 momento completo |
| `filtro` | — | cadena libre de FFmpeg, después del ajuste |
| `geometria` | — | cadena libre que **reemplaza** recorte y ajuste; tiene que entregar el `tamano` |
| `alfa` | `false` | el video trae transparencia (ProRes 4444, WebM) |

**Texto:** `texto` (con `\n`), o en la pista `"subtitulos": [[desde, hasta, "texto"], ...]` (con `"tiempo": "final"`, en
segundos del video y no de la voz).

| Clave | Por defecto |
|---|---|
| `letra` / `tam` / `color` | `Poppins-ExtraBold.ttf` (ruta, `assets/fonts` o Windows) / 60 / `white` |
| `ancho_max` / `alinear` / `interlinea` / `mayusculas` | 980 px / `centro` / 1.15 / `false` |
| `renglones` | `parejos`; `llenos` mete en cada uno lo que quepa |
| `separacion` | —; px entre la tinta de los renglones, en vez de `interlinea` |
| `contorno` | —; `{"ancho": 6, "color": "black"}` |
| `sombra` | —; `true` o `{"color": "black", "opacidad": 0.6, "difuso": 12, "dilatar": 9, "fuerza": 1.6, "dx": 0, "dy": 0}` |
| `caja` | —; `{"color": "#000000b0", "margen": [24, 14], "radio": 0, "ancho", "alto", "por_renglon": false}` (`true`: una caja por renglón) |
| `mezcla` | `normal`; `diferencia` invierte lo que tiene debajo (fija: sin fotogramas clave ni transiciones) |

**Audio.** Un clip de video es mudo hasta que lleva `"audio": true` o `"audio": {…}`; un clip de audio lleva las mismas
opciones directo:

| Clave | Por defecto | Qué es |
|---|---|---|
| `volumen` | 1 | **animable** |
| `nivelar` | no | `true` (al `lufs` del video), un número de LUFS, o `{"lufs", "modo": "ganancia"/"loudnorm", "max": 30, "tp": -1.5, "lra": 11}`. `ganancia` mide el tramo y aplica un solo ajuste; `loudnorm` normaliza el archivo entero |
| `fade_in`, `fade_out`, `curva` | 0, 0, `tri` | segundos; curva de [afade](https://ffmpeg.org/ffmpeg-filters.html#afade-1) |
| `pista` | `0:a:0` | qué pista de audio del archivo |
| `filtro` | — | cadena libre, antes del volumen |
| `bajar` | — | `[[desde, hasta], ...]` en segundos del clip: ahí casi se calla. O `{"rangos", "volumen": 0.12, "margen": 0.05}` |
| `limite` | — | tope de los picos después del volumen: factor o `"-1dB"` |
| `ducking` | — | regla o lista: `{"con": ["voz"], "factor": 0.4` o `"db": -8, "rampa": 0.4` o `[baja, sube], "umbral": -40, "rangos": [[a, b]]}` |

`con` son los `id` de las pistas que la agachan; las de las plantillas se llaman `voz`, `momentos`, `abajo`, `musica` y
`originales`. Sin `umbral` agacha mientras dura el clip; con él, solo mientras suena por encima de esos dB.
`"rol"` en la pista pone un punto de partida: `voz` (nivelada), `momento` (nivelado, fundidos 0.08/0.12) o `musica`
(loudnorm a -14, volumen 0.05, fundidos 1/1.5).

### Crédito, subtítulos y censura de un clip

Sirven en cualquier clip de video: en `pistas`, `momentos` y `bloques` (en `abajo`, solo el crédito). Van pegados al clip:
duran lo mismo y salen dentro de su caja.

| Clave | Qué es |
|---|---|
| `credito` | `"un texto"` (etiqueta de siempre), o con plataforma: `["kick", "baldu"]` / `{"plataforma", "texto"}` + estilo |
| `subtitulos` | `true`: los oye Whisper. `[[desde, hasta, "texto"], ...]`: a mano, en segundos del clip. O `{...}` con lo de abajo |
| `censura` | `true` o `{...}`: tapa las groserías en los subtítulos («put4», «m13rd4») y baja el volumen en esa palabra |

- **Estilo del crédito** (en `credito` de arriba, para todos): `x` 24, `desde_arriba` (24 con plataforma), `desde_abajo`
  (70 en el de texto) o `posicion`; `letra`, `tam`, `color`. Con plataforma además `fondo` y `plataformas`
  `{"kick": ["color", "color de la letra"]}`: trae youtube, twitch y kick; x, tiktok y las demás van en gris.
- **`subtitulos`**: `lineas`, `palabras` 6 y `max_s` 2.4 (cuándo corta el renglón; también al acabar la frase), `cambios`
  `{"Valdu": "Baldu"}` (`""` quita la palabra), `modelo` `medium`, `idioma` `es`, `vad` `false`, `prompt` (nombres
  propios), `dispositivo` (`"cpu"`: oye lo mismo en cualquier equipo; la GPU puede dar otras palabras), y el estilo de
  **Texto**. Sin `posicion`, centrado al `altura` 0.62 de su clip. Lo común se pone en `subtitulos` de arriba.
- Whisper corre una vez por archivo (`cache/montage/oido/`). `--check` imprime lo que oyó en cada clip ya en el formato de
  las líneas a mano: se copia, se corrige y se pega.
- **`censura`**: usa `assets/formats/groserias_es.txt` (u otra `lista`) más las `palabras` del JSON; `vocales`
  `{"a": "4", "e": "3", "i": "1", "o": "0"}`, `volumen` 0.12, `margen` 0.05 s a cada lado. Oye el clip aunque los subtítulos
  sean a mano; lo que Whisper no oiga se baja con `audio.bajar`.

### Ejemplo: algo encima de una guía

```json
"pistas": [
  {"archivo": "gracias.png", "con": "sy-runas", "tamano": [300, null], "posicion": ["derecha", 760], "entrada": "fade"},
  {"texto": "OJO CON ESTO", "en": "sy-botas", "offset": 2, "dur": 1.5, "posicion": ["centro", 1500], "contorno": true}
]
```

## Plantilla de banda

Las rutas relativas son relativas a la carpeta del JSON. Los segundos son **de la voz** (los de `voz-tiempos.json`); si
hay momentos, el motor los corre solo. Todas las secciones son opcionales (sin `voz` hace falta `duracion`).

| Clave | Qué es y qué más acepta |
|---|---|
| `cola` (0), `duracion` | segundos de más al final (voz + momentos + cola), o la duración exacta |
| `banda` | `{"alto": 680, "lado": "arriba"}` (o `abajo`) |
| `laminas.carpeta`, `.manifest` | los mp4 del deck con su `manifest.json`; `completa: true` llena el lienzo |
| `laminas.tiempos` | ruta de `voz-tiempos.json`, lista `[["id", segundo], ...]`, o por parte de voz `{"p01": [["id", segundo de la parte], ...]}` (ruta o directo; la parte es el nombre del archivo de voz, o su `parte`) |
| `laminas.reposo`, `.cortes` | lámina de reposo (al principio si nada empieza en 0, y bajo un clip si la vigente es completa); `{"id": {"hasta": s, "luego": "id"}}`. Acepta las opciones de «Cómo se ve» (solo en las de banda) |
| `voz` | archivo, o lista de archivos / `{"archivo", "inicio"}` + opciones de audio (por defecto `nivelar: true`) |
| `bloques` | voces y clips en orden (abajo); sustituye a `voz` |
| `abajo` | continuo `{"archivo", "desde"}`, varios seguidos `{"seguidos": [{"archivo", "desde", "hasta"}, ...], "bucle": true}`, o `{"fuentes": {...}, "tramos": [...]}` |
| `abajo.tramos[]` | `{"fuente", "en": id o segundo, "offset", "desde"}`; cada uno dura hasta el siguiente |
| en la fuente y en el tramo | `credito`, `audio`, `velocidad` y «Cómo se ve». Aquí `filtro` **reemplaza** recorte y ajuste |
| `momentos[]` | `{"archivo", "en", "offset", "desde", "dur", "video": "abajo"/"completa"/"ninguno"}` + `credito`, «Cómo se ve» y `audio` (por defecto nivelado, fundidos 0.08/0.12; `false` lo calla): la voz se pausa y suena el clip. Sin `dur`, hasta `hasta` o el final del archivo |
| `musica` | `{"pistas": [ruta o {"archivo","desde"}], "volumen" 0.02, "lufs" -14, "cruce" 3, "bucle" true, "fade_in" 1, "fade_out" 1.5}` + opciones de audio |
| `transicion` | `{"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}` al entrar y salir de pantalla completa, o `null`. `entre`: entre dos completas seguidas (por defecto, corte). `minimo`: si lo que entra dura menos segundos que esto, corte |

El video continuo (uno o `seguidos`) **se detiene** mientras algo lo tapa y sigue donde se quedó; con `bucle`, al
acabarse vuelve al primero. Los tramos van anclados al
tiempo y corren aunque algo los tape. Un tramo que pide más de lo que dura su clip es un error (en `pistas` es un aviso
y se queda en el último cuadro).

### `bloques`: voz, clip, voz, clip…

Una lista en orden, o `{"pausa": 0.3, "voz": {...}, "clip": {...}, "orden": [...]}`: `voz` y `clip` son las opciones comunes
(las de una voz y las de un momento) y cada bloque puede cambiarlas. Un bloque es `{"archivo", ...}` o solo la ruta; si
es audio es voz y si es video es clip. `pausa` son los segundos entre bloques.

No es otro sistema de tiempos: cada voz queda como una de `voz` con su `inicio` y cada clip como un momento
(`momento-1`, `momento-2`…). Las anclas y los segundos de voz funcionan igual (las pausas cuentan como voz).

### Ejemplo: noticia

```json
{
  "nombre": "jinetes-nate", "fps": 30, "cola": 0.6, "salida": "nate.mp4",
  "laminas": {"carpeta": ".../jinetes-nate/video-out/laminas-arriba", "reposo": "j2-reposo", "tiempos": "tiempos.json"},
  "transicion": {"entre": "slideleft"},
  "bloques": {
    "clip": {"ajuste": "contener", "relleno": true, "subtitulos": true, "censura": true},
    "orden": [
      "voz/p01.wav",
      {"archivo": "c01.mp4", "credito": ["kick", "elmiillor"], "subtitulos": [[0.5, 2.5, "Solo ha parado a Nate"]]},
      "voz/p02.wav",
      {"archivo": "c02.mp4", "credito": ["kick", "nateruu"], "audio": {"bajar": [[3.1, 3.6]]}},
      {"archivo": "meme.mp4", "credito": ["x", "@alguien"], "subtitulos": false}
    ]
  },
  "abajo": {"seguidos": [{"archivo": "31.mp4", "hasta": 20}, {"archivo": "28.mp4", "desde": 44, "hasta": 53}]},
  "musica": {"pistas": ["NIGHTFALL.mp3"]},
  "ducking": {"factor": 0}
}
```

Ejemplos completos: `Videos\ReelForge\Motor\noticias\motor\nate.json` y `baldu.json`. Esos llevan `nivelar`, `limite`, fundidos
y `dispositivo` puestos para igualar a `armar_noticia.py`; en un video nuevo no hacen falta.

### Ejemplo: sobrescribir lo de siempre

```json
"voz": {"archivo": "voz.wav", "volumen": "-1dB"},
"abajo": {"archivo": "partida.mp4", "audio": {"volumen": "-30dB"}, "zoom": [[0, 1], [4, 1.2]]},
"musica": {"pistas": ["a.mp3"], "volumen": [[0, 0.06], [5, 0.02]]},
"ducking": [{"con": "voz", "umbral": -40, "db": -6, "rampa": [0.2, 0.8]}],
"credito": {"tam": 34, "x": 40}
```

### Ejemplo: guía de campeón

```json
{
  "nombre": "guia-sylas-mid",
  "salida": "Reel - Guia de Sylas mid.mp4",
  "laminas": {"carpeta": ".../mejor-sylas/video-out/laminas-arriba", "tiempos": ".../mejor-sylas/voz-tiempos.json"},
  "voz": "voz.wav",
  "abajo": {"archivo": ".../replay_otp/Sylas_2026-12-15/vertical_sin_escritorio.mp4"},
  "musica": {"volumen": 0.02, "pistas": ["Passengers.mp3", "Sage.mp3"]}
}
```

### Ejemplo: «Hoy toca»

```json
{
  "nombre": "erde-hoy-toca", "fps": 30, "lufs": -16, "cola": 0.83,
  "salida": "erde.mp4",
  "laminas": {"carpeta": ".../erde-hoy-toca/video-out/laminas-arriba",
              "tiempos": [["er-portada", 0], ["er-academia", 16.65], ["er-final-comentarios", 203.8]]},
  "voz": "voz_completa.wav",
  "abajo": {
    "fuentes": {"lev": {"archivo": "leviatan-2024.mp4", "filtro": "crop=760:873:1060:100,scale=1080:1240",
                        "credito": "LEVIATAN · 2024"}},
    "tramos": [{"fuente": "lev", "en": 0, "desde": 60}, {"fuente": "lev", "en": "er-academia", "offset": 13.26, "desde": 308.1}]
  },
  "musica": {"pistas": ["NIGHTFALL.mp3"], "volumen": 0.03, "fade_out": 2},
  "ducking": {"factor": 0.4, "rangos": [[29.91, 42.91]]},
  "transicion": null
}
```

## Cómo se expresaría el diario (todavía no se recrea aquí)

El diario es banda + bloques de voz y momentos + un recopilatorio con la cámara en recuadro. Con el modelo:

```json
{
  "fps": 60, "lufs": -14, "cola": 0.5, "voz": ["p1.wav", "p2.wav"],
  "laminas": {"carpeta": ".../video-out/laminas-arriba", "tiempos": [["d20-portada", 0], ["d20-elo", 14.2]]},
  "abajo": {"fuentes": {"saiz": {"archivo": "saiz.mp4", "audio": {"volumen": 0.07}},
                        "yag": {"archivo": "yag.mp4", "audio": {"volumen": 0.07}}},
            "tramos": [{"fuente": "saiz", "en": 0}, {"fuente": "yag", "en": 12.22, "desde": 3}]},
  "momentos": [{"archivo": "alpax.mp4", "en": 34.8, "desde": 2, "dur": 11}],
  "pistas": [
    {"id": "camaras", "tamano": [430, null], "posicion": [24, 790], "borde": {"ancho": 4, "color": "#ff4655"}, "clips": [
      {"archivo": "saiz.mp4", "en": 0, "fin": 12.22, "recorte": [480, 310, 50, 100]},
      {"archivo": "yag.mp4", "en": 12.22, "desde": 3, "fin": {"final": 34.8}, "recorte": [450, 334, 0, 76]},
      {"archivo": "alpax.mp4", "con": "momento-1", "desde": 2, "recorte": [500, 330, 0, 0],
       "escala": [[4, 1], [4.2, 2, "suave"], [5.8, 2], [6, 1, "suave"]]}]},
    {"tipo": "texto", "tam": 64, "contorno": true, "posicion": ["centro", 1700], "tiempo": "final",
     "subtitulos": [[35.1, 37.4, "no me lo puedo creer"]]}
  ],
  "musica": {"pistas": ["NIGHTFALL.mp3"], "volumen": 0.05},
  "ducking": {"con": ["momentos"], "factor": 0}
}
```

Faltan las comodidades que hoy da `modules/formats`: que la cámara vaya pegada a la fuente sin repetirla,
buscar solo el pico del clip y los zooms de la reacción, las tarjetas HTML, los
colores de marca y el manifest. Un Top N es lo mismo con los clips encadenados en una pista (cada uno entra después del
anterior).

## Plantilla anime narrado (`"tipo": "anime"`)

Los «Día N. Recordando lo cruel que es el anime». Mismo CLI, mismo QA y vista previa; sin `tipo` el JSON es el
montaje de banda y gameplay de arriba. La elección de toma la hace la persona (o Claude); **todos los tiempos salen
de la duración de la voz**. Lienzo 1080×1920 a 24000/1001 (una fuente a 60 fps se convierte sola).

Usa el mismo render que todo lo demás. Lo propio del formato es **cómo se llega a los clips**: cortar cada toma en los
cambios de plano, alternar encuadres y agrupar las palabras. Cada segmento es un solo clip de video cuyo encuadre es su
`geometria` (fondo desenfocado y cuadro salen de UNA decodificación: con dos clips la fuente AV1 se leería dos veces), y
el texto son clips con `mezcla: "diferencia"`, que también sirven en cualquier otro video.

```
python -m core.montage planos <episodio.mkv> <planos.json>           # cambios de plano de una fuente
python -m core.montage hojas <video.json> <carpeta> --fuente e53 --desde 17:30 --hasta 18:30
python -m core.montage palabras <carpeta-voz> <palabras.json> --prompt "nombres propios"
python -m core.montage <video.json> --check                          # tomas, tiempos y avisos
python -m core.montage <video.json>                                  # render + vista previa + QA
python -m core.montage portada <video.json>
```

| Clave | Qué es |
|---|---|
| `fuentes.<k>` | `archivo`; `planos` (ruta, o `{"archivo","base"}` para listas con tiempo global = base + segundo); `recorte` `[w,h,x,y]` (quita subtítulos quemados); `pista` de audio (`0:a:0`); `subtitulos` `[[desde, hasta, texto]]` o `ass` (traducción .ass), en tiempo de la fuente |
| `voz` | `carpeta` con los `<bloque>.mp3`; `palabras` (`carpeta/palabras.json`); `lead` 0.15; `colchon` 0.30; opciones de audio |
| `originales` | opciones de audio de los audios originales (por defecto fundidos de 0.04) |
| `bloques[]` con voz | `{"voz": "a01", "tomas": [["e53 17:10", 3.8], ["e53 17:16"]]}`: el número es el segundo **de la voz** donde corta; la última toma llena el resto. `colchon`, y `desemboca` (los últimos N s muestran lo que viene justo antes del siguiente original) |
| `bloques[]` original | `{"original": ["e51 5:12.2", "5:17.3"]}`; `imagen` `[[toma, segundos], [toma]]` cambia la imagen sin cortar el audio |
| por toma o bloque | `{"toma", "hasta", "encuadre": "A"/"B"/"C", "foco": 0–1, "bn": true}` |
| `encuadres[]`, `base`, `partir` | encuadre por rango de la fuente; proporción de B (1.0 = 1080×1080; 0.8 = 4:5); segmento que se parte en B/C (5.5 s) |
| `texto` | `arreglos` (palabra mal oída → correcta, `·` une dos) y `frases_arreglo`; `narracion` y `originales`: estilo de cada texto (`letra`, `tam`, `posicion`, `sombra`…) |
| `musica` | `archivo`, `volumen` 0.05, `lufs` -14, `rampa` 0.4, `fade_out` 2, `cubrir` true; opciones de audio |
| `cierre` | `lamina` (mp4 de la tira), `voz` (cta.mp3), `voz_en` 0.35, `volumen` 0.05. Sin él sale solo el cuerpo |
| `portada` | `carpeta`, `dia`, `nombre`, `variantes[]` `{"id","toma","foco","oscuro" 0.8,"y" 1290,"ratio" 0.75}` |
| `qa` | además: `repetidos_ok`; `congelado_min` vale 3 s (el anime sostiene dibujos ~2.6 s) |

- Encuadres: **B** es la base (recorte sobre el mismo cuadro desenfocado), C el 16:9 entero, A vertical completo.
  Cada cambio de plano es un corte; un segmento de más de 5.5 s alterna B y C.
- Texto con mezcla Diferencia: la narración al centro (palabra agrupada) y la traducción de los originales abajo.
- Audio en pasada aparte: cama original (muda bajo la voz), música que se pausa en los originales y voces; -16 LUFS.
  El cierre tiene su propia pasada de volumen.
- `cubrir`: si la pieza de música es más corta que el video, salta atrás durante un original. `false` reproduce los
  scripts viejos, que se quedaban sin música al final.
- `--check` avisa: voz por debajo del 70 %, originales seguidos o sin subtítulo, tomas que pasan de su plano.
  Un plano repetido hace fallar el QA.

Ejemplo completo: `docs/ejemplos/anime.json`.

```json
{
  "tipo": "anime", "salida": "Dia 12.mp4",
  "fuentes": {"e53": {"archivo": ".../S03E16.mkv", "planos": "planos-e53.json", "ass": "es-e53.ass"}},
  "voz": {"carpeta": "audio/voz-clon"},
  "bloques": [
    {"voz": "a01", "tomas": [["17:10.1", 3.8], ["17:16.4"]]},
    {"original": ["17:47", "18:13"]}
  ],
  "musica": {"archivo": ".../Nocturno.flac"},
  "cierre": {"lamina": ".../cruel-final.mp4", "voz": "audio/voz-clon/cta.mp3"}
}
```
