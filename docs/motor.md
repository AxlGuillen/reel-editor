# Motor de montaje (`core/montage/`)

Un video = un archivo JSON de datos, no un script. Lienzo 1080×1920: banda de láminas arriba (680) y video
abajo (1240), o una lámina a pantalla completa (`completa: true` en el `manifest.json` del deck).

```
python -m core.montage <video.json> --check     # valida y escribe la línea de tiempo
python -m core.montage <video.json>             # render + vista previa + QA
python -m core.montage <video.json> --qa        # solo revisa la salida
python -m core.montage <video.json> --sobrescribir
python -m core.montage tiempos <voz.wav> <guion-marcado.txt> <voz-tiempos.json>   # Whisper large-v3
```

Salida: 0 bien · 1 falló el QA o FFmpeg · 2 el JSON o un insumo está mal (se listan todos los que faltan).

## Cómo trabaja

- `timeline.py` (puro) decide qué se ve en cada cuadro; todo se corta en cuadros enteros.
- `render.py` hace el video **por piezas** (NVENC, o libx264 si no hay), las une con `-c copy`, mezcla el audio
  en **una pasada aparte** y junta con `-c:v copy`. Audio y video nunca comparten `filter_complex`: en videos
  largos eso corta la voz.
- `qa.py`: duración de video y audio, número de cuadros, `freezedetect` en la zona de abajo (lo congelado solo
  se acepta en las pantallas completas), RMS cada 5 s y vista previa de menos de 30 MB. Informe en
  `<trabajo>/qa.json`.

## El JSON

Las rutas relativas son relativas a la carpeta del JSON. Los segundos son **de la voz** (los de
`voz-tiempos.json`); si hay momentos, el motor los corre solo.

| Clave | Qué es |
|---|---|
| `salida` | mp4 final (no se sobrescribe sin `--sobrescribir`) |
| `nombre`, `preview`, `trabajo` | opcionales; por defecto `cache/montage/<nombre>/` |
| `fps` (60), `lufs` (-20) | cuadros por segundo y volumen final |
| `cola` (0) | segundos de más al final; el total es la voz + momentos + cola |
| `laminas.carpeta` | los mp4 del deck con su `manifest.json` |
| `laminas.tiempos` | ruta de `voz-tiempos.json` o lista `[["id", segundo], ...]` |
| `laminas.reposo`, `laminas.cortes` | lámina de reposo; `{"id": {"hasta": s, "luego": "id"}}` |
| `voz` | archivo, o lista de archivos / `{"archivo", "inicio"}` |
| `abajo` | continuo `{"archivo", "desde"}` o `{"fuentes": {...}, "tramos": [...]}` |
| por fuente | `recorte` `[w,h,x,y]`, `filtro` (cadena FFmpeg, manda sobre lo demás), `credito` |
| `abajo.tramos[]` | `{"fuente", "en": id o segundo, "offset", "desde"}`; cada uno dura hasta el siguiente |
| `momentos[]` | `{"archivo", "en", "offset", "desde", "dur", "video": "abajo"/"completa"/"ninguno"}`: la voz se pausa y suena el clip |
| `musica` | `{"pistas": [ruta o {"archivo","desde"}], "volumen" 0.02, "lufs" -14, "cruce" 3, "bucle", "fade_in", "fade_out"}` |
| `ducking` | `{"rangos": [[a,b]], "factor" 0.4, "rampa" 0.4}`; los momentos agachan la música solos |
| `transicion` | `{"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}` (nombres de xfade) o `null` |
| `qa` | `{"congelados_ok": [[a,b]], "congelado_min": 2, "rms_min": -35}` |

El video continuo **se detiene** mientras hay pantalla completa y sigue donde se quedó. Los tramos van
anclados al tiempo y corren aunque algo los tape. Un tramo que pide más de lo que dura su clip es un error.

## Ejemplo: guía de campeón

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

## Ejemplo: «Hoy toca»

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

## Plantilla anime narrado (`"tipo": "anime"`)

Los «Día N. Recordando lo cruel que es el anime». Mismo CLI, mismo QA y vista previa; sin `tipo` el JSON es el
montaje de banda y gameplay de arriba. La elección de toma la hace la persona (o Claude); **todos los tiempos salen
de la duración de la voz**. Lienzo 1080×1920 a 24000/1001 (una fuente a 60 fps se convierte sola).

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
| `voz` | `carpeta` con los `<bloque>.mp3`; `palabras` (`carpeta/palabras.json`); `lead` 0.15; `colchon` 0.30 |
| `bloques[]` con voz | `{"voz": "a01", "tomas": [["e53 17:10", 3.8], ["e53 17:16"]]}`: el número es el segundo **de la voz** donde corta; la última toma llena el resto. `colchon`, y `desemboca` (los últimos N s muestran lo que viene justo antes del siguiente original) |
| `bloques[]` original | `{"original": ["e51 5:12.2", "5:17.3"]}`; `imagen` `[[toma, segundos], [toma]]` cambia la imagen sin cortar el audio |
| por toma o bloque | `{"toma", "hasta", "encuadre": "A"/"B"/"C", "foco": 0–1, "bn": true}` |
| `encuadres[]`, `base`, `partir` | encuadre por rango de la fuente; proporción de B (1.0 = 1080×1080; 0.8 = 4:5); segmento que se parte en B/C (5.5 s) |
| `texto` | `arreglos` (palabra mal oída → correcta, `·` une dos) y `frases_arreglo` |
| `musica` | `archivo`, `volumen` 0.05, `lufs` -14, `rampa` 0.4, `fade_out` 2, `cubrir` true |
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

Ejemplo completo: `Videos\ReelForge\Motor\anime-dia11\dia11.json`.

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
