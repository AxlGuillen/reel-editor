# replay_otp — gameplay de un OTP de LAN desde su repetición

Saca gameplay de un OTP (el que más juega un campeón) para las guías del canal, **sin que Axl juegue el campeón**: elige al jugador, baja la repetición de una de sus partidas con el cliente, la reproduce con la cámara fija en él y graba los tramos de sus kills y peleas. De ahí salen el maestro horizontal, la versión vertical con color para la parte de abajo de las guías y un JSON de crédito para la lámina «la partida es de él».

Por ahora es **solo de línea de comandos**; la pestaña en la interfaz viene cuando el flujo esté probado.

## Uso

```
python -m modules.replay_otp Lux --riot-id "eapc#LAN" --posicion mid
    → lista sus partidas de Lux de mid (fecha, cola, resultado, KDA, duración, rival de línea y rivales)
python -m modules.replay_otp Lux --riot-id "eapc#LAN" --partida 1766891518 --muestra
    → graba una muestra de 20 s del primer tramo, para revisar antes de todo
python -m modules.replay_otp Lux --riot-id "eapc#LAN" --partida 1766891518
    → graba el plan entero (4–5 min) y deja el maestro, el vertical con color y el crédito
python -m modules.replay_otp Lux --posicion mid
    → sin --riot-id, el OTP sale del ranking de op.gg en LAN
python -m modules.replay_otp --habilitar-api
    → pone EnableReplayApi=1 en game.cfg (guarda una copia: game.cfg.reelforge.bak)
```

Opciones: `--cola solo|flex|ambas`, `--antes`/`--despues` (segundos alrededor de cada evento: 10 y 4), `--min`/`--max` (duración del plan: 240 y 300 s), `--eventos kill,assist[,death]`, `--look` (los de `modules/editing/effects.py`; por omisión `vivid`), `--lut` (un `.cube` de `assets/luts`), `--realce` (el realce de vertical_convert, 0–100; por omisión 0 porque el color ya lo pone el look), `--muestra-s`, `--dejar-abierta` y `--monitor`.

## Cómo funciona

1. **El jugador.** Con `--riot-id`, ese. Sin él, el ranking por campeón de op.gg en LAN (`lol-api-summoner.op.gg/api/LAN/rankings/champions/{championId}`, sin llave): de los 10 que más partidas tienen con el campeón, el de mejor rango en Solo/Dúo (tier, división y LP).
2. **La partida.** La API local del cliente (LCU; puerto y contraseña del `lockfile`, usuario `riot`, HTTPS sin verificar): el `puuid` por Riot ID, las últimas 20 partidas del historial y, de las de Solo/Dúo (420) o Flex (440) con ese campeón y en esa posición, el detalle con los diez jugadores. La posición sale del `lane`/`role` del historial (`mid` = `MIDDLE`, `adc` = `BOTTOM`+`CARRY`…).
3. **El plan.** De la línea de tiempo de la partida, cada `CHAMPION_KILL` donde el jugador mató o asistió (con `--eventos`, también sus muertes). Una ventana de 10 s antes y 4 s después de cada una; las que se tocan se unen. Si el total queda bajo el mínimo, las ventanas se abren hacia atrás (hasta 30 s); si pasa del máximo, se quitan los tramos más flojos (una kill pesa 2, una asistencia 1) y el resto queda en orden.
4. **La repetición.** `POST …/metadata/{gameId}/create/…`, y con el estado `download`, `POST /rofls/{gameId}/download`; con `watch`, `POST /rofls/{gameId}/watch`. El juego abre la repetición y su **Replay API** (`127.0.0.1:2999`) responde cuando terminó de cargar.
5. **La grabación.** La cámara queda fija en el jugador (`/replay/render` con `cameraAttached` y su nombre) y se apaga la interfaz que estorba: controles de la repetición, chat, anuncios y kill feed (traen Riot IDs de otros jugadores), marcador, línea de tiempo y minimapa. Quedan las barras de vida. Por cada tramo: salto 1,5 s antes, la repetición sigue y FFmpeg graba la pantalla con `ddagrab` + `h264_nvenc` a 1920×1080 y 60 fps. Los segundos de la línea de tiempo se pasan a segundos de la repetición con el desfase que se mide al abrirla (`gameTime` contra `time`).
6. **La salida**, en `outputs/replay_otp/<Campeón>_<fecha de la partida>/`:
   - `maestro_1920x1080.mp4`: los tramos unidos sin recodificar;
   - `vertical_1080x1240.mp4`: el grafo de **vertical_convert** con el clip llenando los 1240 px de alto (zoom 1,15 sobre el original, centrado: la cámara fija deja al campeón en medio) y el **color de editing** (`--look` y `--lut`);
   - `credito.json`: Riot ID, rango y LP, campeón, posición, gameId, fecha, cola, resultado, KDA, CS, rival de línea y rivales (solo campeones), parche, de dónde salió el jugador (`riot_id` u `opgg`) y los tramos.

**Primera corrida (05/12, Lux mid de eapc#LAN, 13/6/21 vs Viktor):** 16 tramos de kills y asistencias, 5:12 de video (los 4:48 del plan más 1,5 s de margen por tramo), 58 fps de media en la captura, sin cuadros negros ni de carga; la cámara siguió a Lux y las barras de vida no muestran nombres.
   Con `--muestra`, los mismos archivos con el prefijo `muestra_` y los tramos sueltos en `tramos/`.

## Límites

- **Solo LAN**: la región de la cuenta del cliente. El historial y las repeticiones las da el cliente de Axl.
- **Solo el parche actual**: las repeticiones de parches anteriores salen `incompatible`.
- **El cliente abierto y fuera de partida**: la repetición abre el juego.
- **La grabación es en tiempo real** (un plan de 5 min tarda 5 min más la carga), y graba **el monitor entero**: mientras graba, la repetición tiene que estar en pantalla completa y sin ventanas encima.
- **Sin audio**: en las guías el gameplay va callado.
- **Se graba lo que se ve en el monitor**, encimas incluidas: Insights Capture (Overwolf) también graba la repetición y su recuadro sale abajo a la izquierda del maestro (el vertical lo deja fuera). Conviene pausarlo mientras se graba.
- **Pesos medidos** (Lux, 5:12): el maestro sale a ~38 Mbps (1.5 GB, tope de 40 Mbps) y el vertical, con tope de 16 Mbps, a 15.4 Mbps (600 MB).
- `EnableReplayApi=1` en `game.cfg`. Sin eso, la grabación se niega con el mensaje para activarla.
- `outputs/` es temporal: **«Limpiar archivos» lo borra**. El vertical se copia a la carpeta del video cuando se usa.

## Tests

`tests/replay_otp/` (sin cliente ni red): filtros por campeón, cola y posición; resumen y crédito; eventos y plan de tramos; elección del OTP; comandos de FFmpeg; el cambio de `game.cfg` con su copia, y la validación.
