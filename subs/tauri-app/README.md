# Subs Now · Subtitulación (Tauri)

Migración v1 de la UI de Subs-Now a **Tauri 2 + Rust + JS plano**. El motor Python
sigue intacto detrás de un bridge HTTP local: lectura de Resolve, opciones
persistentes en XDG propio y generación aislada del SRT en el proyecto de prueba.

Este directorio es el **canal paralelo opt-in**: NO reemplaza la app Tk por
default. `spike-tauri/` sigue siendo el laboratorio; acá está la copia de
producción con rutas XDG, recursos empaquetados y arranque tolerante a fallos.

## Estado actual

- ✅ UI de dos paneles: **Preparar** (proyecto, pistas, idioma, motor, texto, plantilla y estilos) y **Entregar** (resumen, progreso, `Generar SRT` y `Cancelar generación`). Paleta oscura del Indie Now Lead Finder, un solo acento ámbar en el punto/foco, sin pestañas ni controles falsos.
- ✅ Fase 1 «todo visible»: las opciones seguras se editan y se guardan en `opciones.json` del XDG propio (`GET/POST /opciones`). Las capacidades aún no verificadas no se anuncian como disponibles: no hay fieldsets falsos ni etiquetas «fase 2».
- ✅ **Paridad byte-a-byte verificada** en 12 familias (`tests/harness_paridad.py`): `base`, 1/2/3/4 palabras, duración mínima 0 y 1.2 s, sin cuantización, sin gramática, offset/deriva, `rango=inout` e `idioma=auto`. Harness: `python tests/harness_paridad.py matriz`.
- ✅ Rust genera un token de 32 bytes y lo envía al bridge **por stdin** (nunca por argv, disco ni WebView).
- ✅ Bridge en `127.0.0.1` con puerto efímero, `Host` y token validados, sin CORS, `Cache-Control: no-store`; whitelist de `GET`, `POST /opciones`, `POST /reconectar`, `POST /generar` y `POST /cancelar`.
- ✅ Worker Python hijo es el único que importa `subtitulos`, con config/log/caché/lock redirigidos al XDG propio y `DISPLAY=""`/`WAYLAND_DISPLAY=""`; el protocolo JSON va por un fd duplicado, separado de los `print` del motor. El logger del worker se rota a 1 MB.
- ✅ Once comandos expuestos: `health`, `config`, `opciones`, `actualizar_opciones`, `timeline`, `pistas`, `plantillas`, `reconectar`, `generar`, `generar_estado`, `cancelar`. Todos son `#[tauri::command(async)]`.
- ✅ Generación **asíncrona** (`solo_srt=True`, `plantilla=None`): escribe sólo `app_local_data_dir()/salida/generado_prueba.srt`, sin guardar config ni tocar la timeline; exige proyecto `Subs Now Spike Prueba` y timeline `Spike Test`.
- ✅ Rust resuelve Python con `SUBS_SPIKE_PYTHON` → venv instalado → `python3` del PATH, usa `resource_dir()` para los scripts y muestra `startup_error` en el chip si el bridge no arranca.
- ✅ Ningún path, traceback ni `default=str` llega al WebView: `_salir()` sanitiza todo el payload, incluido `result`.

## Fase 1: opciones visibles

Editables (allowlist del worker, mismos límites que `cargar_config()`): `idioma`,
`usar_parakeet`, `palabras_por_cue` (1-4), `duracion_min_cue_s` (0-3),
`cuantizar_frames`, `corregir_gramatica`, `offset_*_s` (±2), `deriva_*_s` (±5),
`write_on_pct` (0-100), `intercalado_activo`, `intercalado_delim`, `rango`
(`todo|inout`), `plantilla_maquina_escribir` (validada contra el Media Pool) y
`pistas` (subconjunto de las pistas reales) y los seis campos de estilo
intercalado A/B (`intercalado_font_a/style_a/size_a` y `_b`).

Visibles pero deshabilitadas hasta paridad: traducción, forced alignment,
diccionario dinámico, reemplazos, guion/SRT/TXT, exportar/comparar, y los
extras de AutoSubs (VAD, DTW, diarización, censor, mayúsculas, puntuación,
líneas, prompt). Ninguna de éstas modifica la config real ni lee archivos del
usuario. Los inmutables se aplican **después** de combinar las opciones en
`_cfg_generacion()`: `srt` en `STATE_DIR/salida/`, `solo_srt=True`, `plantilla=None`,
`pistas` y `rango` **ya no se fuerzan** (llegan validados desde la UI; `full`
se normaliza a `todo`), sin traducción ni forced alignment. `idioma` usa el
mismo vocabulario que Python (`auto`, `es`, …) y `intercalado_delim` default
`*`. `reconectar` reinicia el worker si Resolve se
abrió después de arrancar la app.

## Cancelación del job

- `POST /cancelar` (comando Rust `cancelar`, botón «Cancelar generación»)
  señala `_cancelar_job`, llama a `motor.cerrar_procesos()` para terminar
  ffmpeg/ffprobe registrados y devuelve `{"estado":"cancelando"}` en <1 s.
  **Nunca reinicia el worker ni toca Resolve**: `bridge._llamworker(...,
  reiniciar=False)`.
- El estado pasa `corriendo → cancelando → cancelado`. Los estados terminales
  son inmutables: un cancel tardío devuelve 409 `job_no_activo` y no sobrescribe
  un `listo`. El SRT parcial se borra (misma regla que la app Tk: «lo ya
  generado no se guarda»); los `.bak` del motor no se tocan.
- El flag del motor se limpia al iniciar cada job, así que se puede relanzar
  otra generación en la misma sesión. `TMPDIR` apunta al `runtime/` aislado y
  el worker arranca en grupo de proceso propio: al matarlo se mata también
  cualquier ffmpeg huérfano.
- `GET /cancelar` y los demás verbos devuelven 405; sin job, 409; token malo,
  401. `generar_estado` sigue proyectando sólo `{id, estado, progreso, mensaje,
  error}` sanitizados.
- Límite conocido: **cerrar la app durante un job sigue siendo kill**, no
  cancelación cooperativa (no se promete lo contrario). El motor original tiene
  fallback a `~/Documents` si falla su escritura atómica; el spike lo mitiga
  con preflight, `TMPDIR` aislado y postcondición, pero no modifica ese
  comportamiento del motor.
- Evidencia real (2026-11-25): `/tmp/opencode/probar_cancelacion_tauri_app.py`
  bajo scope `cancel-e2e` → `VEREDICTO=ok`; ack `0.004 s`, `cancelado` al 5 %,
  worker PID estable, sin SRT/`.tmp`/ffmpeg residuales, `~/Documents` y timeline
  intactos, y job 2 hasta `listo`. Log: `/tmp/opencode/cancel_e2e.log`.

**C2 — config real (2026-11-25):** no se migra. Catorce claves quedan fijas por
diseño: `srt`, `guion`, `subs`, `comparar`, `solo_srt`, `traducir`,
`idioma_destino`, `estilo_trad`, `reemplazos`, `diccionario_dinamico`,
`diccionario_srt_dirs`, `usar_forced_alignment`, `modelo_forced_alignment` y
`terminos`. `txt` salió de ese bloque como **opción efímera gobernada**: se
puede activar desde «Salida», pero el worker arranca siempre con `txt=false`
(la config real del usuario tiene `txt=true`) y la elección NO se persiste: se
olvida al cerrar o al llamar a `/reconectar`. La ruta se deriva del SRT aislado
(`<base>_transcripcion.txt`), nunca llega como path desde la UI. La config real
no tiene campo `version`, así que copiarla a `opciones.json` sería descartado
por el loader; además `rango=full` se degradaría a `todo` y los inmutables
descartarían el resto. `tests/test_gates.py` verifica que las catorce claves no
aparecen ni en `opciones.json` ni en `GET /opciones`, y que `txt` aparece en
`GET /opciones` pero nunca en `opciones.json`.

**Salida TXT opcional (paridad funcional):** con el checkbox activo, el motor
escribe también `<base>_transcripcion.txt` junto al SRT, dentro del directorio
XDG aislado. Se verifica byte-a-byte contra el motor Python puro con
`python tests/harness_paridad.py matriz_txt` (12/12 en
`tests/fixtures/reportes_txt/`). La postcondición cubre ambos archivos y, si se
cancela, se borran el SRT y el TXT parciales; no se tocan los `.bak` que el
motor rota dentro de `runtime/`. Riesgo conocido y cubierto: `_guardar_texto()`
del motor cae a `~/Documents` si falla la escritura atómica; el preflight y la
postcondición del worker lo detectan y marcan el job como error antes de
reportar éxito.

## Arranque

```sh
cd ~/indiedl-suite/subs/tauri-app
PATH="$HOME/indie-now-lead-finder/desktop/node_modules/.bin:$PATH" tauri dev
```

La config real `~/.local/share/Subs-Now/subtitulos_config.json` **no se toca**.
La app usa `app_config_dir()/opciones.json`, `app_local_data_dir()` (logs y
`salida/`), `app_cache_dir()` y `runtime_dir()` bajo
`~/.config/com.indienow.subsnow.spike/` y `~/.local/share/com.indienow.subsnow.spike/`.

## Canal paralelo (fase 3)

- Rollback del spike: `/tmp/opencode/rollback/spike-tauri-20261125-174033` (tmpfs; NO borrar sin confirmación) y copia persistente en `~/indiedl-suite/subs/.rollback-tauri-20261125-174033`.
- Copia de producción creada sin `src-tauri/target/`, sin `runtime/` y sin token.
- `bundle.resources` incluye `bridge.py` y `backend_worker.py`, así que el binario
  instalado no depende de `CARGO_MANIFEST_DIR`. En el bundle viven en `_up_/` y
  `main.rs` los resuelve con `BaseDirectory::Resource`; en release no hay fallback
  al árbol fuente. `AppRun` inyecta `PYTHONHOME`/`PYTHONPATH`/`LD_LIBRARY_PATH`
  hacia el AppDir, así que antes de lanzar el venv se limpian esas variables y
  el stderr se guarda en `bridge-startup.log`.
- Las opciones se persisten con escritura atómica y versionado (`version: 1`);
  nunca se llama a `motor.guardar_config()`.

## Verificación ya ejecutada

- `cargo check` OK y `tauri build --debug --no-bundle` OK con XDG aislado.
- 31 tests: allowlist, sanitización, paridad de opciones, TXT efímero, cancelación y compuertas XDG (`tests/test_gates.py`).
- Paridad byte-a-byte 12/12 en SRT (`matriz`) y 12/12 en TXT (`matriz_txt`).
- Bridge: 200 en los endpoints; 401 con token/host malo; 405 en POST; 404 en path desconocido.
- Arranque real del binario con XDG aislado: se crearon `config/`, `data/salida/`, `cache/` y `bridge-worker.log` bajo el identificador `com.indienow.subsnow.spike`.
- Arranque real del AppImage instalado con Resolve abierto: `bridge.py` y `backend_worker.py` ejecutados desde `_up_/`, `bridge-startup.log` con `GET /health|/opciones|/plantillas|/timeline|/pistas → 200`, config real intacta. El artefacto instalado hoy es `2c8482b…52005f` (el fix de arranque se verificó con `e4334cf9…24a75`).
- Revisión ciega #16 aprobada en 8 tamaños sin P0/P1; smoke real bajo Xvfb :110 con el AppImage `2c8482b…52005f` mostró la ventana «Subs Now · Subtitulación».
- `sha256` y `stat` de la config real idénticos antes y después.

## Puerta abierta (aprobada por Saúl)

El endpoint de **generación** está habilitado contra el proyecto de Resolve
**`Subs Now Spike Prueba` / `Spike Test`**, nunca el real. Escribe únicamente
`app_local_data_dir()/salida/generado_prueba.srt` (`solo_srt=True`): no guarda configuración, no
importa el SRT en el Media Pool y no agregá clips a la timeline. El guardián se
revalida dentro del hilo antes de llamar al motor.

Sin cancelación real: si se cierra la app, el worker muere y el job se pierde;
el SRT destino queda entero o no existe (escritura atómica), y los `.tmp`
huérfanos se limpian al arrancar el bridge.


**Guion por handle opaco (paridad funcional):** el botón «Elegir guion…» abre un diálogo `zenity` en Rust; el path nunca vuelve al WebView ni se escribe en logs ni en `opciones.json`. El bridge valida/copia el archivo a `state/importados/` (0600, dir 0700) y devuelve sólo `{handle,bytes}` con un handle `g-<32 hex>`; el worker guarda UNA copia activa en memoria, con TTL y revoke al terminar el job. `guion` nunca es una clave pública ni persistida: `/opciones` expone sólo `guion_cargado`. Verificado con `python tests/harness_paridad.py matriz_guion` (2/2 byte-a-byte, con y sin guion; el guion cambia `AI`→`A.I.` y cambia el hash), `tests/test_guion.py` y `tests/test_gates.py`. AppImage release actual `e91eab2f…55a9f` (incluye las acciones de entrega fijas en la parte inferior cuando el panel se apila).
