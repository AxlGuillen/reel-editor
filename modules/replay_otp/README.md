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

Opciones: `--cola solo|flex|ambas`, `--antes`/`--despues` (segundos alrededor de cada evento: 10 y 4), `--min`/`--max` (duración del plan: 240 y 300 s), `--eventos kill,assist[,death]`, `--look` (los de `modules/editing/effects.py`; por omisión `vivid`), `--lut` (un `.cube` de `assets/luts`), `--realce` (el realce de vertical_convert, 0–100; por omisión 0 porque el color ya lo pone el look), `--muestra-s`, `--dejar-abierta`, `--monitor`, `--zoom` (el `fieldOfView` de la cámara: el juego usa 40, por omisión 28; más alto, más mapa) y `--grabadora pantalla|juego` (ver abajo; `juego` exige `--sin-bordes`, y `--restaurar-ventana` devuelve `WindowMode` a mano si una corrida se cortó).

## Cómo funciona

1. **El jugador.** Con `--riot-id`, ese. Sin él, el ranking por campeón de op.gg en LAN (`lol-api-summoner.op.gg/api/LAN/rankings/champions/{championId}`, sin llave): de los 10 que más partidas tienen con el campeón, el de mejor rango en Solo/Dúo (tier, división y LP).
2. **La partida.** La API local del cliente (LCU; puerto y contraseña del `lockfile`, usuario `riot`, HTTPS sin verificar): el `puuid` por Riot ID, las últimas 20 partidas del historial y, de las de Solo/Dúo (420) o Flex (440) con ese campeón y en esa posición, el detalle con los diez jugadores. La posición sale del `lane`/`role` del historial (`mid` = `MIDDLE`, `adc` = `BOTTOM`+`CARRY`…).
3. **El plan.** De la línea de tiempo de la partida, cada `CHAMPION_KILL` donde el jugador mató o asistió (con `--eventos`, también sus muertes). Una ventana de 10 s antes y 4 s después de cada una; las que se tocan se unen. Si el total queda bajo el mínimo, las ventanas se abren hacia atrás (hasta 30 s); si pasa del máximo, se quitan los tramos más flojos (una kill pesa 2, una asistencia 1) y el resto queda en orden.
4. **La repetición.** `POST …/metadata/{gameId}/create/…`, y con el estado `download`, `POST /rofls/{gameId}/download`; con `watch`, `POST /rofls/{gameId}/watch`. El juego abre la repetición y su **Replay API** (`127.0.0.1:2999`) responde cuando terminó de cargar.
5. **La cámara.** La Replay API acepta `selectionName` + `cameraAttached` pero la cámara **no sigue** (medido el 05/12 y el 06/12: queda a miles de unidades), y `cameraMode` `tps`/`fps` cerró el juego. Lo que sí sigue es el bloqueo propio de la repetición: la tecla del jugador apretada dos veces (`1`–`5` el equipo azul, `Q W E R T` el rojo, en el orden de `/liveclientdata/playerlist`), tecleada con `SendInput` y solo si la ventana del juego está al frente (si no, no se teclea nada y la corrida se detiene). Tres cosas que lo rompían:
   - **El cursor en un borde de la pantalla** mueve la cámara hacia ese borde y le gana al bloqueo y a `cameraPosition` (06/12: el cursor en la barra de tareas dejó la cámara pegada abajo, z = −769, en todas las repeticiones). Mientras la repetición está abierta, el cursor queda **encerrado en un cuadro de 40 px en el centro del juego** (`keys.ParkedCursor`, `ClipCursor` reaplicado cada 0,3 s) y al terminar vuelve a donde estaba. Mientras graba no se puede usar el mouse.
   - **Teclas de jugador sin asignar.** Si en `PersistedSettings.json` alguna de las diez está en `[<Unbound>]` (las de Axl: `OrderPlayer3`–`5`), se le pone la de fábrica solo mientras graba, con el valor original guardado en `PersistedSettings.json.reelforge-original.json`, y se devuelve con el juego ya cerrado (lo reescribe al salir).
   - **El orden de la lista no siempre es el de las teclas** (Seraphine, 06/12). La tecla se **mide**: con la sugerida y después las otras cuatro del equipo, en los dos cuadros de la línea de tiempo (posiciones por minuto) más cercanos al primer tramo, el centro de la pantalla (`cameraPosition` corrida `y / tan 56°` hacia arriba) tiene que quedar a menos de 500 u del jugador y más cerca de él que de cualquier otro. Si ninguna pasa, se cierra el juego sin grabar. Si el Riot ID cambió desde la partida, el jugador se busca por campeón dentro de su equipo; antes se espera a que la lista traiga a los diez.
6. **La grabación.** Se apaga la interfaz que estorba: controles de la repetición, chat, anuncios y kill feed (traen Riot IDs de otros jugadores), marcador, línea de tiempo y minimapa. Quedan las barras de vida. Por cada tramo: salto 1,5 s antes, la cámara se vuelve a fijar (un salto la suelta), la repetición sigue y FFmpeg graba la pantalla con `ddagrab` + `h264_nvenc` a 1920×1080 y 60 fps. Los segundos de la línea de tiempo se pasan a segundos de la repetición con el desfase que se mide al abrirla (`gameTime` contra `time`).
   Con `--grabadora juego`, en lugar de la pantalla graba la propia repetición (`POST /replay/recording`: webm sin pérdida, 1920×1080, 60 fps, `startTime`/`endTime` por tramo) y después lo pasa a h264. Pide `WindowMode=2` (sin bordes) mientras graba, con copia y restauración, porque en pantalla completa el juego se minimiza si otra ventana pasa al frente.
7. **La salida**, en `outputs/replay_otp/<Campeón>_<fecha de la partida>/`:
   - `maestro_1920x1080.mp4`: los tramos unidos sin recodificar;
   - `vertical_1080x1240.mp4`: el grafo de **vertical_convert** con el clip llenando los 1240 px de alto (zoom 1,15 sobre el original, centrado: la cámara fija deja al campeón en medio) y el **color de editing** (`--look` y `--lut`);
   - `credito.json`: Riot ID, rango y LP, campeón, posición, gameId, fecha, cola, resultado, KDA, CS, rival de línea y rivales (solo campeones), parche, de dónde salió el jugador (`riot_id` u `opgg`) y los tramos. También la cámara: zoom, tecla, la distancia medida y la grabadora.
   Con `--muestra`, los mismos archivos con el prefijo `muestra_` y los tramos sueltos en `tramos/`.

**Corridas:** 05/12, Lux mid de eapc#LAN (13/6/21 vs Viktor): 16 tramos, 5:12, 58 fps de media en la captura. 06/12, con zoom 42: Seraphine de SirGuiller#LAN (tecla T, la cámara a 49 u; 13 tramos, 4:26) y Akali de Forestband#LAN (tecla 3, que Axl tiene sin asignar; a 128 u; 13 tramos, 4:38).

## Límites

- **Solo LAN**: la región de la cuenta del cliente. El historial y las repeticiones las da el cliente de Axl.
- **Solo el parche actual**: las repeticiones de parches anteriores salen `incompatible`.
- **El cliente abierto y fuera de partida**: la repetición abre el juego.
- **La grabación es en tiempo real** (un plan de 5 min tarda 5 min más la carga), y graba **el monitor entero**: mientras graba, la repetición tiene que estar en pantalla completa y sin ventanas encima.
- **Sin audio**: en las guías el gameplay va callado.
- **Se graba lo que se ve en el monitor**, encimas incluidas: Insights Capture (Overwolf) también graba la repetición y su recuadro sale abajo a la izquierda del maestro. Si está abierto, el módulo **avisa y espera** (hasta 15 min) a que se cierre antes de abrir la repetición.
- **No usar la PC mientras graba**: el cursor queda encerrado en el centro y las teclas van a la ventana del juego.
- **Pesos medidos** (Lux, 5:12): el maestro sale a ~38 Mbps (1.5 GB, tope de 40 Mbps) y el vertical, con tope de 16 Mbps, a 15.4 Mbps (600 MB).
- `EnableReplayApi=1` en `game.cfg`. Sin eso, la grabación se niega con el mensaje para activarla.
- `outputs/` es temporal: **«Limpiar archivos» lo borra**. El vertical se copia a la carpeta del video cuando se usa.

## Tests

`tests/replay_otp/` (sin cliente ni red): filtros por campeón, cola y posición; resumen y crédito; eventos y plan de tramos; elección del OTP; comandos de FFmpeg; el cambio de `game.cfg` con su copia; la búsqueda del jugador y de su tecla, la distancia de la cámara, el punto donde espera el cursor, las teclas de jugador asignadas y devueltas byte a byte, el cuerpo de la grabadora del juego, y la validación.
