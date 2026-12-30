# 001 — Subtitulación original de 1/2/3 palabras y calibración offset+deriva

## Contexto
El SRT original de `ciudad mansa` generado por Whisper salió con 448 cues de
una sola palabra (mediana 0.26 s, 35% por debajo de 0.2 s). La versión
corregida a mano tiene cues de 1, 2 y 3 palabras y una alineación que sigue al
audio. Además, el desfase no es constante: crece de ~0.36 s al inicio a
~0.87 s al final de los 178 s, así que un offset fijo no lo corrige.

## Decisión
- `palabras_por_cue` (1/2/3/4, default 1) controla **solo la pista original**.
  La pista traducida sigue con `estilo_trad` y Text+ no se toca.
- Los modos 2/3 agrupan palabras consecutivas **sin comillas** con topes de
  pausa (0.8 s) y duración (3.0 s), y pegan el último grupo incompleto al
  anterior para no dejar palabras sueltas.
- El modo 4 (`conectores.py`) une hasta 3 palabras si una es conector, el gap
  ≤ 33 ms, no hay fin de frase ni cambio de hablante y caben en 16 caracteres.
  Diccionario híbrido: ~50 conectores fijos + capa dinámica opt-in aprendida
  de los SRT corregidos del disco (mín 3 apariciones, ratio ≥ 0,8, tope 20).
  Rechazado: agrupar ciegamente por N (rompía la lectura y ponía comillas).
- `aprendizaje.py` guarda reemplazos palabra-por-palabra con filtros estrictos
  (≥2 apariciones, similitud 0,50–0,98, sin números ni claquetas). Se aplican
  después del audio/forced alignment y nunca tocan tiempos. Correcciones
  dependientes del audio (`de→instrumental`, `Pero→y`) NO se globalizan.
- `cuantizar_frames` y `corregir_gramatica` (defaults `true`) automatizan lo
  que el usuario hacía a mano en Resolve: frame-quantización con `GetEndFrame()`
  y `al la → a la`. Rechazado: aplicar offsets grandes (en 49 s la deriva real
  es solo +63 ms).
- La calibración por motor pasa a ser `offset + deriva * t / t_ref`
  (`t_ref` = fin de la última palabra). `comparar_srt.py` mide ambos con
  regresión lineal y los escribe en la config con `--aplicar-offset`.
- `duracion_min_cue_s` (default 0.6 s, 0 = desactiva) estira los cues cortos
  con el hueco vecino sin solapar. Idea tomada de `schedule_min_duration` de
  AutoSubs (tmoroney/auto-subs).
- `usar_forced_alignment` (default false) habilita el port de `align.rs` de
  AutoSubs: CTC MMS sobre el texto ya corregido para afinar cada palabra.
  Los pesos son CC BY-NC 4.0 (no comercial + atribución); Saúl confirmó que el
  uso es **proyecto personal**, así que la licencia no bloquea. Si el modelo no
  está o falla, se conservan los timestamps anteriores.

## Consecuencia
- Los valores por defecto siguen siendo 1 palabra y 0.0 s de calibración:
  nadie cambia de comportamiento sin optar explícitamente.
- Con los SRTs reales, el MAE de alineación baja de 0.6712 s a 0.3168 s con
  offset fijo y a 0.1957 s con offset+deriva.
- En `ciudad mansa` (habla continua) la duración mínima casi no cambia la
  mediana: modo 1 0.234→0.252 s, modo 2 0.555→0.600 s, modo 3 sin cambio.
  Sirve sobre todo en material con pausas; para habla continua el remedio es
  agrupar 2 o 3 palabras.
- El forced alignment sobre las 480 palabras de `ciudad mansa` da MAE de
  inicio 0.140 s y mediana 0.053 s contra los tiempos corregidos a mano
  (confianza media 0.703; los outliers son textos sobre silencios largos).
  Es opt-in: no cambia nada si no se marca la casilla.
- `plantilla_maquina_escribir` (default vacío) limita el write-on a una sola
  plantilla del Media Pool y a cues con >1 palabra; la pista traducida nunca se
  anima. El efecto replica la plantilla del usuario (`efecto maq escribnir`:
  `End` 0→1 lineal, key final al 81,6% del clip) y calcula el frame final como
  `round(duracion_frames * write_on_pct)`. Recomendación: 80% y 5 palabras/cue;
  el 50% deja poca cola de lectura.
- Al copiar archivos del repo a `~/.local/share/Subs-Now/` hay que reaplicar
  `cachyos/subs/parche.py`; si no, se rompe el import de `DaVinciResolveScript`.
- Queda pendiente investigar la causa raíz del desfase creciente (posible
  retime/VAD); el control manual permite compensarlo mientras tanto.

## Anexo — Migración Tauri, fase 1 «todo visible»

### Contexto
La app Tk ya tiene ~20 opciones y el spike Tauri sólo mostraba 1 editable y
~4 de lectura. AutoSubs (tmoroney/auto-subs) usa una sola ventana con dos
paneles redimensionables, scroll interno y pestañas dentro de cada sección;
no prescribe una estética Tauri oficial. El usuario quiere la base Python,
mejorada visualmente, sin amarillo y con todas las opciones visibles.

### Decisión
- Spike Tauri con tres zonas (Entrada, Motor y texto, Resolve y entrega),
  paleta oscura del Indie Now Lead Finder sin ámbar, iconos SVG y jerarquía
  Oswald/Inter/mono. Se descartaron pestañas grandes y el acordeón como
  navegación principal.
- `GET /opciones` y `POST /opciones` editan un dict **en memoria del worker**,
  con allowlist y los mismos límites que `cargar_config()`. Nunca se llama a
  `guardar_config()`: la config real de la app Python queda intacta.
- Las opciones que escriben disco, usan red o leen SRT del usuario (traducción,
  forced alignment, diccionario dinámico, reemplazos, rutas, exportar,
  comparar) y los extras de AutoSubs (VAD, DTW, diarización, censor,
  mayúsculas, puntuación, líneas, prompt) se muestran deshabilitadas hasta
  pasar paridad byte-a-byte contra Python.
- Antes de generar, `_cfg_generacion()` impone los inmutables de seguridad
  después de combinar las opciones: `srt` en `runtime/`, `solo_srt=True`,
  `plantilla=None`, sin traducción ni forced alignment. `pistas` y `rango`
  llegan validados desde la UI (`full` se normaliza a `todo`) porque son
  necesarios para la paridad. El guardián exige proyecto
  `Subs Now Spike Prueba` y timeline `Spike Test`.

### Consecuencia
- Cualquier opción nueva se considera terminada sólo cuando su salida es
  idéntica al motor Python en el corpus (diff=0).
- Paridad verificada el 2026-11-25 con `tests/harness_paridad.py` en 12
  familias (base, 1/2/3/4 palabras, duración 0 y 1.2 s, sin cuantización, sin
  gramática, offset/deriva, `rango=inout`, `idioma=auto`): sha256 idéntico en
  todas. El harness fija el cfg efectivo del worker y compara bytes contra el
  motor Python directo, sin normalizar nada.
- A 1440×900 caben las tres zonas sin scroll; por debajo de 1200×720 o con
  escala ≥125% se apilan y el scroll es mínimo.
- Los IDs del contrato y los 9 comandos se mantienen; Rust sigue siendo DTO +
  HTTP sin lógica de negocio.

## Anexo: fase 3 — canal paralelo `tauri-app/` (2026-11-25)

### Contexto
Promover el spike in-place no era reversible y empaquetar el motor Python
ocuparía ~8,9 GB (venv + modelos). La revisión adversarial encontró además
serialización con `default=str`, paths en respuestas y dependencia de
`CARGO_MANIFEST_DIR`.

### Decisión
- Mantener Tauri como **canal paralelo opt-in**, no app default. Copia de
  producción en `~/indiedl-suite/subs/tauri-app/`, sin `target/`, `runtime/` ni
  token; rollback en `/tmp/opencode/rollback/spike-tauri-20261125-174033`.
- Rust usa `app_config_dir()`, `app_local_data_dir()`, `app_cache_dir()` y
  `runtime_dir()`; inyecta `SUBS_SPIKE_*` al bridge. El worker asigna las `SUBS_*`
  por env propio (nunca `setdefault`) para no congelar la config real.
- `bundle.resources` incluye los dos scripts; `resource_dir()` los encuentra en
  la app instalada. Python se resuelve `SUBS_SPIKE_PYTHON` → venv → `python3`.
- Las opciones se persisten en `opciones.json` versionado con escritura
  atómica; `motor.guardar_config()` sigue prohibido.
- `_salir()` sanitiza todo el payload (incluido `result`); se eliminó
  `default=str`. `generar_estado()` no filtra paths ni tracebacks.
- Comandos Rust async con `reqwest::Client` y `startup_error` visible en el
  chip, sin ventana en blanco.

### Consecuencia
- Paridad 12/12 y 14 tests verdes en la copia; `cargo check` y
  `tauri build --debug --no-bundle` con XDG aislado OK.
- La config real queda con el mismo sha256; ningún SRT del usuario se toca.
- Queda para un ticket separado decidir si Tauri pasa a ser la app default.
  No se commitea ni se toca `.git/` sin permiso explícito.

### Anexo: cancelación cooperativa del job (2026-11-25)

#### Contexto
El spike permitía generar SRT en un proyecto de prueba pero no cancelar: cerrar
la app mataba al worker y el trabajo se perdía sin estado. El motor Python ya
tiene `_cancelar_procesos` y `cerrar_procesos()`, pero el worker lo llamaba
directo a `generar()`, así que el flag quedaba activo para siempre.

#### Decisión
- `POST /cancelar` (comando Rust `cancelar`, botón «Cancelar generación»)
  señala un Event propio, llama a `motor.cerrar_procesos()` y devuelve
  `cancelando` en <1 s. El worker NO se reinicia (`reiniciar=False`) y el bridge
  sigue respondiendo `generar_estado`.
- El flag del motor se limpia al iniciar cada job, bajo `_trabajo_lock`, antes
  de `start()`. Así un cancel no envenena la siguiente generación.
- Los estados terminales son inmutables: `corriendo → cancelando → cancelado`;
  un cancel tardío devuelve 409 `job_no_activo` y nunca sobrescribe `listo`.
  Si se canceló, el SRT parcial se borra; los `.bak` del motor no se tocan.
- `TMPDIR` se fija al `runtime/` aislado y el worker arranca con grupo de
  proceso propio, para no dejar ffmpeg/ffprobe huérfanos al matarlo.
- `generar_estado` mantiene su superficie sanitizada de cinco claves. El
  bridge mapea `job_no_activo` a 409 y `GET/PUT /cancelar` a 405.

#### Consecuencia
- 29/29 tests y paridad 12/12 byte-a-byte siguen verdes; `py_compile`,
  `node --check` y `cargo check` OK.
- Límite aceptado: cerrar la app durante un job continúa siendo kill, no
  cancelación cooperativa. El fallback del motor a `~/Documents` no se modifica;
  se mitiga con preflight, `TMPDIR` aislado y postcondición.
- E2E real contra Resolve en `Subs Now Spike Prueba`/`Spike Test`: `VEREDICTO=ok`
  con ack de cancelación `0.004 s`, estado `cancelado` al 5 %, worker PID estable,
  sin SRT/`.tmp`/ffmpeg residuales, timeline y `~/Documents` intactos, y segundo
  job hasta `listo` (`/tmp/opencode/cancel_e2e.log`).
- La config real queda con sha256 `084fb92c…2611` y ningún SRT del usuario se
  toca. El default sigue siendo Tk.

### Anexo: arranque real del AppImage (2026-11-25)

- Contexto: la UI mostraba «Sin Resolve» aunque Resolve estuviera abierto. El
  `AppRun` del AppImage exporta `PYTHONHOME`/`PYTHONPATH`/`LD_LIBRARY_PATH` hacia
  el AppDir; el venv externo moría antes de imprimir `PORT`, y además
  `resource_dir().join("bridge.py")` no encuentra el recurso empaquetado, que
  está en `_up_/bridge.py`.
- Decisión: limpiar `PYTHONHOME`, `PYTHONPATH`, `PYTHONEXECUTABLE`,
  `PYTHONSTARTUP`, `LD_LIBRARY_PATH` y `LD_PRELOAD` antes de lanzar el bridge;
  resolverlo con `BaseDirectory::Resource`, exigir `backend_worker.py` hermano,
  prohibir el fallback a la fuente en release y volcar el stderr a
  `bridge-startup.log`.
- Consecuencia: AppImage instalado `e4334cf9…24a75`, con Resolve abierto y XDG
  aislado, ejecuta `_up_/bridge.py` y `_up_/backend_worker.py`; el log registra
  `GET /health`, `/opciones`, `/plantillas`, `/timeline` y `/pistas` con 200.
  29/29 tests y `cargo check` OK; config real y default Tk intactos.

### Anexo: rediseño de acabado (2026-11-25)

- Contexto: la ventana parecía una demo: pestañas decorativas, numerales,
  iconos SVG, etiquetas «fase 2» y la palabra «Spike» en título y launcher.
- Decisión: dos paneles honestos, **Preparar** (entrada, motor y texto) y
  **Entregar** (resumen, progreso y botones); sin controles inertes, sin
  pestañas y sin prometer capacidades aún no verificadas. Se conservan los IDs
  y `data-clave` que usa `app.js`, se elimina el `unsafe-inline` de la CSP y se
  renombra el producto visible a «Subs Now · Subtitulación» (el identifier XDG
  queda por compatibilidad).
- Consecuencia: revisión ciega #14 aprobada en 8 tamaños sin P0/P1; el P2 de
  contraste del detalle de pistas se corrigió. AppImage `a2ace075…865c7`
  instalado con backup; smoke real bajo Xvfb muestra la ventana y los cinco
  endpoints con 200. Las capacidades que faltan (traducción, forced alignment,
  diccionario, rutas y aplicación en timeline) siguen sin habilitarse y el
  default sigue siendo la app Tk.

### Anexo: salida TXT opcional (2026-11-26)

- Contexto: la app Tk puede escribir `<base>_transcripcion.txt` junto al SRT, y
  la config real del usuario trae `txt=true`. Copiar ese valor a la app Tauri
  sería peligroso: `txt` no está en el esquema versionado y heredaría una ruta
  ajena al sandbox.
- Decisión: `txt` es una opción **efímera** gobernada por la UI: se acepta por
  `POST /opciones`, aparece en `GET /opciones`, nunca se escribe en
  `opciones.json` y se fuerza a `False` al iniciar y al `/reconectar`, después
  de todos los loaders. El motor escribe el TXT en la misma carpeta XDG que el
  SRT; la cancelación borra ambos outputs del job (dejando los `.bak` del motor).
- Consecuencia: 31/31 tests y 12/12 `matriz` SRT + 12/12 `matriz_txt` byte-a-byte
  contra el motor Python. Revisión ciega #16 aprobada en 8 tamaños sin P0/P1.
  AppImage release `2c8482b…52005f` instalado con backup y smoke real bajo Xvfb;
  config real sha256 `084fb92c…2611` y default Tk intactos. Siguen sin habilitarse
  traducción, forced alignment, diccionario, rutas de usuario y aplicación en timeline.


### Anexo: guion por handle opaco (2026-11-26)

- Contexto: la app Tk admite `.txt/.docx/.odt` como guion, pero la config real trae una ruta ajena al sandbox. Copiarla a Tauri saltaría los inmutables.
- Decisión: el usuario elige el archivo con un diálogo nativo (`zenity`) invocado desde Rust sin parámetros de ruta; el bridge valida y copia dentro de `state/importados/` y entrega un handle opaco; el worker resuelve ese handle a la copia aislada. Nunca se persiste la ruta ni el handle; se libera al terminar el job.
- Consecuencia: 37/37 tests, 12/12 SRT + 12/12 TXT + 2/2 guion byte-a-byte; AppImage `e91eab2f…55a9f` (acciones de entrega sticky al apilar); config real y default Tk intactos. Sigue sin habilitarse traducción, forced alignment, diccionario y aplicación en timeline.

### Anexo: duración mínima real y MMS instalado (2026-12-11)

#### Contexto
El SRT real de *Gaia – Dopamina* (436 palabras, una por cue) tenía mediana
0,267 s y 385 cues bajo 0,6 s: en habla continua el estirado por huecos no
alcanza y el tope antiguo `0,6 + 0,08*n` recortaba palabras cortas. El
forced alignment estaba activado pero faltó el modelo MMS, así que se
conservaban los tiempos del ASR. También se revisó `tmoroney/auto-subs`:
su `schedule_min_duration` solo usa huecos (misma limitación) y su modo
`single_word` emite una cue por palabra; su lógica útil es agrupar por
duración/pausa y el VAD snap de `post_process/vad_snap.rs`.

#### Decisión
- `duracion_min_cue_s` pasa a 1,0 s. Nueva `_ajustar_duracion_minima()`: por
  cue, usa el hueco posterior y luego el anterior; si sigue corto y no hay
  hueco, une palabras vecinas hasta 6 palabras / 42 caracteres (ancho de
  pista) y repite. No cruza pausas > 0,8 s ni crea cues de más de 42
  caracteres. El último cue puede crecer hasta el objetivo.
- Se elimina el tope `0,6 + 0,08*n`; el tope ahora es 8 s para evitar cues
  absurdos sin recortar palabras legítimas.
- El modelo MMS `onnx-community/mms-300m-1130-forced-aligner-ONNX`
  (`onnx/model_int8.onnx`, 317 MB, CC BY-NC 4.0, uso personal) se instala en
  `~/.local/share/Subs-Now/models/mms-forced-aligner/`.
- En `get_spans` la primera palabra no se estira hasta 0 y la última hasta
  el fin del audio; el relleno de silencios se limita a 0,2 s por lado. En
  `alinear_palabras`, cada palabra se valida contra su tiempo original
  (±0,8 s, duración máx. 3× o 1,5 s, límites con vecinas y confianza ≥ 0,20);
  si es sospechosa se conserva el original y se reporta cuántas.
- La app Tk muestra el nuevo valor y un aviso de que une palabras cuando
  hace falta para leerlas.

#### Consecuencia
Con las 436 palabras reales: 100 cues, mediana 1,433 s, mínimo 0,933 s,
sin solapes (antes 436 cues, mediana 0,267 s). Con las 119 palabras de la
canción y MMS: 47 cues, mínimo 1,0 s, mediana 1,38 s, sin solapes; 13
palabras se conservan por sospechosas y el desplazamiento mediano es
0,02 s (p90 0,36 s). 120/120 tests verdes. La lectura continua ya no
produce cues de 0,2 s: cuando no hay hueco, la unión de palabras es la única
forma honesta de alcanzar la duración; el usuario puede bajar el mínimo a
0,6 o 0 para conservar más cues de una palabra, a costa de lectura.
