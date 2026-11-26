# 002 — Tauri como app por defecto de subtitulación

## Estado

Cerrado. Saúl decidió el 2026-11-25: **mantener Tauri como canal paralelo opt-in**. No se activa el cambio de default; la decisión puede reabrirse cuando Tauri incluya las funciones hoy deshabilitadas.

Hoy Tauri es un **canal paralelo opt-in**. La app por defecto sigue siendo la Tk instalada:

```ini
# ~/.local/share/applications/indiesub.desktop
Exec="/home/saulgoodman/.local/share/Subs-Now/venv/bin/python" "/home/saulgoodman/.local/share/Subs-Now/subtitulos.py"
```

También sigue Tk `~/.local/bin/subs-now`. Alcance decidido para el eventual switch: **ambos**, `.desktop` y CLI, para no dejar dos entradas con comportamientos distintos. No se activa nada todavía.

## Contexto

La fase 3 de la migración (ver `docs/adr/001-subtitulacion-palabras-y-calibracion.md`, anexo «fase 3 — canal paralelo») decidió mantener Tauri como paralelo: promover el spike in-place no era reversible y empaquetar el motor Python costaría ~8,9 GB (venv + modelos). La copia de producción quedó en `~/indiedl-suite/subs/tauri-app/`, con rutas XDG propias, recursos empaquetados y arranque tolerante a fallos.

Desde entonces se cerraron las verificaciones técnicas: paridad byte-a-byte del SRT contra el motor Python, 14 tests, compilación, bundles y un E2E contra Resolve real. La UI fue aprobada por revisión ciega #9.

El bloqueo para promoverla **no es técnico sino funcional y de negocio**:

1. El generador tenía un guardián que sólo autorizaba `Subs Now Spike Prueba` / `Spike Test`. C1 lo sustituyó por una allowlist versionada (`CONFIG_DIR/c1-allowlist.json` o `SUBS_SPIKE_C1_ALLOW`), cerrada por defecto: sin entrada autorizada sigue dando `503`, pero ya se probó generando en `mac copy` y `ciudad mansa` con inmutables. Falta decidir si esa política se usa en la app diaria.
2. La config real no se escribe (correcto) pero **se ignora**: tiene ~38 claves (SRT real, guion, `rango=full`, `usar_parakeet=false`, traducción, forced alignment, diccionario, reemplazos). En Tauri esas opciones están visibles pero deshabilitadas o con defaults distintos.
3. Los bundles antiguos son de **debug**; ya existe un build release (2026-11-25). El rollback original vive en `/tmp` (tmpfs), pero hay copia persistente en `/home`.

## Decisión propuesta

**Decisión aceptada: NO activar Tauri como default.** Mantener `indiesub.desktop` → Tk y publicar Tauri como segundo launcher opt-in. Aunque C1–C8 están verdes y el rollback se ensayó en 11 ms, la config real se ignora y traducción, forced alignment, diccionario dinámico, reemplazos y rutas siguen deshabilitados en Tauri; el default se reevaluará cuando esas funciones estén disponibles.

El gate de uso real, sin relajar los inmutables de seguridad, es:

1. Habilitar generación en proyecto real manteniendo `solo_srt=True`, `plantilla=None`, SRT dentro del XDG de la app, sin traducción ni forced alignment, sin guardar `subtitulos_config.json`, sin importar el SRT al Media Pool y sin agregar clips a la timeline.
2. ~~Repetir la comparación byte-a-byte del SRT generado en proyecto real contra el motor Python directo, en el corpus real, con `diff = 0`.~~ **Hecho en C1**: `resumen=2/2 byte_a_byte diff=0 restauracion=ok`.
3. Verificar arranque desde el `.desktop` real (no `tauri dev`), con binario instalado y bridge levantado, confirmando sha256 y stat de la config real.
4. Recién entonces reemplazar `Exec`, con backup y rollback ensayado.

Promover antes sería cambiar la herramienta diaria por una que no hace el trabajo diario.

**C2 resuelto (2026-11-25, ajustado por fase TXT): no migrar la config real.** La migración es no-operativa por diseño: la config real no tiene `version` (el loader la descartaría), 18 de sus 38 claves no están en la allowlist y 14 quedan fijas por los inmutables (`srt`, `guion`, `subs`, `comparar`, `solo_srt`, `traducir`, `idioma_destino`, `estilo_trad`, `reemplazos`, `diccionario_dinamico`, `diccionario_srt_dirs`, `usar_forced_alignment`, `modelo_forced_alignment`, `terminos`). `txt` pasó a ser **opción efímera gobernada**: se activa desde «Salida», arranca siempre `false` (la config real tiene `txt=true`), nunca se persiste en `opciones.json` ni se hereda, y se apaga al reiniciar el worker. Migrar `rango=full` lo degradaría en silencio a `todo`. `tests/test_gates.py` verifica que las 14 claves no aparecen en `opciones.json` ni en `GET /opciones`, y que `txt` aparece en la proyección pública pero jamás en el archivo persistido. La opción de migración queda como prerrequisito condicionado a un futuro default con paridad re-medida.

## Evidencia verificada (2026-11-25)

| Verificación | Resultado |
| --- | --- |
| Paridad en `subs/spike-tauri/tests/harness_paridad.py` | 12/12 familias, sha256 idéntico |
| Paridad en `subs/tauri-app/tests/harness_paridad.py` | 12/12 familias |
| Tests en `subs/tauri-app/tests/` | 23/23 (`test_gates` 2, `test_opciones` 8, `test_sanitizacion` 4, `test_c1` 9) |
| `py_compile` de `backend_worker.py` y `bridge.py` | OK |
| `node --check ui/app.js` | OK |
| `cargo check` / `tauri build --debug` | OK |
| Bundles debug (históricos) | `deb/…_0.1.0_amd64.deb` 56.812.918 B (18:13), `appimage/…_0.1.0_amd64.AppImage` 160.070.136 B (18:14) |
| Build release (2026-11-25) | Binario `target/release/subs-now-spike` 14.180.008 B, sha256 `52295a486e20a9f8a915fae58c9da36f7b4db0405c6839945b30914219a8fd29`; AppImage 113.973.752 B, sha256 `a663817c9dc4107710e5a952da6489bbb0026bcf41415c0d13e1d774d9fa7980`; deb release 3.913.938 B (no usar en CachyOS) |
| Smoke AppImage release | `XDG_*` aislado en `/tmp/opencode/subs-release-smoke`; ejecutado 15 s con `--appimage-extract-and-run`, exit 124 por timeout esperado; creó `cache/com.indienow.subsnow.spike`, `data/.../WebKitCache`, `CacheStorage` y `salida/`; sin procesos residuales; config real sigue con sha256 `084fb92c…2611`. Smoke con `agent-desktop` en Wayland: app y ventana reales, pero ATSPI `hidden/disabled` y sin captura. Smoke X11 real (Saúl instaló `xorg-server-xvfb`): `xvfb-run -a --server-args="-screen 0 1440x900x24"` + `GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 WEBKIT_DISABLE_COMPOSITING_MODE=1 XDG_RUNTIME_DIR=/tmp/opencode/xdg-runtime`, binario release, ventana `Subs Now · Spike` 1280×800 en `(80,50)`, captura `/tmp/opencode/c7_xvfb_real.png` (120.562 B). Se ven las 3 zonas, selector de motor oscuro, segmented 1/2/3/4, pistas, proyecto/timeline y CTA; sin amarillo ni pestañas. |
| E2E `/tmp/opencode/probar_generacion_tauri_app.py` | TODO OK; guardián `503` en proyecto real; job `listo` 100 % en proyecto de prueba |
| SRT generado en E2E | 3438 bytes en `state/salida/generado_prueba.srt` |
| Timeline de prueba / `~/Documents` | Intactos; sin llamadas de timeline en el log |
| Corpus C1 real (2026-11-25) | `tests/harness_paridad.py corpus --manifest tests/fixtures/corpus_real.json` bajo scope con `OMP_NUM_THREADS=2 ORT_NUM_THREADS=2`: `mac` y `ciudad_mansa` byte-a-byte, sha worker==python, `diff=""`, `resumen=2/2 byte_a_byte diff=0 restauracion=ok`, exit 0 en `/tmp/opencode/c1_corpus_ok.log`. Config real sha256 `084fb92c…2611` intacta. |
| Launcher opt-in (2026-11-25) | `~/.local/share/applications/subs-now-tauri-spike.desktop` creado y validado con `desktop-file-validate`; `Name=Subs Now · Tauri (spike)`, `Exec` apunta al AppImage release con `--appimage-extract-and-run`, `Icon` en `subs/tauri-app/src-tauri/icons/icon.png`, `StartupWMClass=subs-now-spike` (WM_CLASS sondeado con `xprop` bajo Xvfb). `update-desktop-database` ejecutado. NO toca `indiesub.desktop` ni `~/.local/bin/subs-now`. |
| Cancelación del job (2026-11-25) | `POST /cancelar` → `cancelando` en <1 s y `cancelado` en ≤5 s; `motor.cerrar_procesos()` llamado 1 vez; SRT parcial borrado; worker y PID estables; `job_no_activo` → 409, `GET/PUT /cancelar` → 405, token malo → 401; flag del motor limpio para el siguiente job. 29/29 tests y matriz 12/12. **E2E real contra Resolve** (`/tmp/opencode/probar_cancelacion_tauri_app.py`, scope `cancel-e2e`, log `/tmp/opencode/cancel_e2e.log`): `VEREDICTO=ok`; ack `0.004 s`, terminal `cancelado` al 5 %, worker PID `299793` estable, sin SRT/`.tmp`, sin ffmpeg/ffprobe, `~/Documents` y timeline intactos; job 2 llegó a `listo` 100 %. Límite documentado: cerrar la app sigue siendo kill; fallback del motor a `~/Documents` no se modifica. |
| Salida TXT opcional (2026-11-26) | Opción efímera `txt`: visible en `GET /opciones`, nunca en `opciones.json`, se apaga al `/reconectar`, aunque la config real traiga `txt=true`. El motor escribe `<base>_transcripcion.txt` junto al SRT en XDG; pre/postcondición cubre ambos archivos y la cancelación borra ambos outputs (incluso si había un TXT previo, cuyo `.bak` queda). 12/12 `matriz_txt` byte-a-byte en `tests/fixtures/reportes_txt/` y 12/12 `matriz` SRT sin regresión. 31/31 tests. |
| Negativos del bridge | 401 token/host, 405 método, 404 path, 400 payload inválido |
| Config real `~/.local/share/Subs-Now/subtitulos_config.json` | sha256 `084fb92c0f929db78f3e74679f239bc2b9df2efe9177b0eecc008c9971102611`; 1105 bytes; mtime `2026-11-25 18:27:15 -0300` (medido el 25/11). Cambió fuera del spike respecto al backup de las 18:21:19 |
| Rollback del spike | Original `/tmp/opencode/rollback/spike-tauri-20261125-174033` (3,1 GB, tmpfs) y copia persistente `~/indiedl-suite/subs/.rollback-tauri-20261125-174033` (3,1 GB, verificada el 25/11; sin tokens) |
| Backups preventivos | `indiesub.desktop`, `~/.local/bin/subs-now` y `subtitulos_config.json`, sufijo `.bak-20261125-182119`. El backup de config conserva sha256 `6897d6bf30cf3ba8301eb989cbfd66c96c25dfbdcf323c46eaf93684af5646f4`, 1163 bytes, mtime `16:38:16`; la config real sigue cambiando por la app/sesión del usuario, no por Tauri |
| Revisión ciega de la UI | Aprobada (#9) |
| `.git` | Commits acotados `4668a24` (tag `subs-tauri-fase3-20261125`) y `0d4de34` (tag `subs-tauri-c2c3-20261125`); 45 archivos iniciales + 4 de C2/C3. Sin `target/`, `runtime/` ni tokens. Sin push. `subs/spike-tauri/` sigue untracked |

Nota de cronología: los bundles se generaron a las 18:13/18:14, después del README que daba por ejecutada la verificación sin bundle. No presentarlos como parte de esa verificación anterior.

## Criterios de aceptación (medibles)

| # | Criterio | Estado hoy |
| --- | --- | --- |
| C1 | Generar en proyecto/timeline reales con paridad `diff = 0` en corpus real | **PASS**: allowlist opt-in; `mac` y `ciudad_mansa` byte-a-byte, `resumen=2/2`, `restauracion=ok`; sin default |
| C2 | Migrar config real a `opciones.json` o declarar esas opciones fuera de alcance | **DECLARADO**: no se migra; 15 claves fijas, aviso en UI y test de no-filtrado |
| C3 | Definir alcance del «default`: `indiesub.desktop`, `~/.local/bin/subs-now` o ambos | **DEFINIDO**: ambos; no activado todavía |
| C4 | Rollback persistente fuera de `/tmp`, con backups de desktop, CLI y config | **HECHO**: copia persistente en `/home` (3,1 GB), backups `.bak-20261125-182119` de los 3 archivos y ensayo cronometrado el 2026-11-25 21:25:04: switch 12 ms, restore **11 ms**, hashes idénticos y `desktop-file-validate` OK |
| C5 | Código versionado (commit + tag de `subs/tauri-app/`) | **HECHO**: commits `4668a24` / `0d4de34`, tags `subs-tauri-fase3-20261125` / `subs-tauri-c2c3-20261125` |
| C6 | Build release e instalación reversible en user-space | **HECHO**: AppImage release instalado en `~/.local/share/Subs-Now-Tauri/Subs-Now-Spike.AppImage` (sha256 `a663817c…7980`), icono junto a él y launcher opt-in validado; smoke bajo Xvfb abrió ventana 1280×800. Sigue sin ser default. `.deb` descartado en CachyOS |
| C7 | Smoke test GUI en Wayland/KDE real | **PASS (con X11/Xvfb)**: la UI real se ve correcta en ventana 1280×800 (`/tmp/opencode/c7_xvfb_real.png`); en Wayland el árbol ATSPI no sirve y la captura está bloqueada, pero en X11 se verifican las 3 zonas, controles y CTA. Requiere `GDK_BACKEND=x11`, `LIBGL_ALWAYS_SOFTWARE=1`, `WEBKIT_DISABLE_COMPOSITING_MODE=1` y `XDG_RUNTIME_DIR`; `xorg-server-xvfb` instalado por Saúl. `POST /reconectar` verificado en variante abierta y en `down→up` real con timeline de prueba (logs `/tmp/opencode/reconectar_safe2.log` y `/tmp/opencode/reconectar_downup2.log`): worker reiniciado, `resolve:up`, `/timeline` real y config intacta |
| C8 | Re-corre 14 tests + 12/12 y verificar sha256 de config real tras el switch | **PASS (pre-switch, post-instalación y post-cancelación)**: 29/29 tests, `py_compile`, `node --check`, `cargo check`, matriz 12/12 y `desktop-file-validate` OK; config real sha256 `084fb92c…2611`, stat `1795642524 1105`. El primer intento fue bloqueado correctamente porque Resolve estaba en `Untitled Project`; se cambió a `Subs Now Spike Prueba`/`Spike Test` y se repitió tras instalar el AppImage. Queda re-ejecutar **después** del switch real |

Criterios de ejecución obligatoria antes de tocar el launcher:

1. Sin `503` en proyecto real y con paridad `diff = 0` en corpus real.
2. Suites en verde en `~/indiedl-suite/subs/tauri-app/`:

   ```sh
   python -m py_compile backend_worker.py bridge.py
   node --check ui/app.js
   (cd src-tauri && cargo check)
   python -m unittest discover -s tests -q
   python tests/harness_paridad.py matriz
   ```

   Esperado: 14 passed y 12/12. Si falla algo, rollback antes de seguir.

3. Inmutables intactos tras el E2E real: `solo_srt=True`, `plantilla=None`, sin traducción ni forced alignment, SRT sólo en `app_local_data_dir()/salida/`, timeline sin mutaciones, `~/Documents` sin archivos nuevos.
4. `sha256sum` y `stat -c '%Y %s'` de `subtitulos_config.json` anotados justo antes del switch e idénticos justo después (la app/sesión la reescribe fuera del spike, así que no se reutilizan valores de este ticket).
5. Launcher: `grep '^Exec=' ~/.local/share/applications/indiesub.desktop` apunta al binario decidido, que existe y es ejecutable; el bundle incluye `bridge.py` y `backend_worker.py` como recursos.
6. Arranque desde el menú: chip sin `startup_error`, `/health` 200, bridge en `127.0.0.1` con puerto efímero.
7. Tk sigue disponible: el `.desktop` de respaldo abre la app Tk con la misma config real.
8. Rollback cronometrado en ≤15 min y anotado: **11 ms** (2026-11-25 21:25:04), muy por debajo del objetivo.

## Pasos de activación (sólo con C1–C8 verdes y OK de Saúl)

1. Paso 0 **ejecutado el 2026-11-25**: copia persistente del rollback a `/home`, sin borrar el original. Verificado: 3,1 GB en ambas rutas, mismos archivos clave y sin tokens.

   ```sh
   du -sh /tmp/opencode/rollback/spike-tauri-20261125-174033 \
          ~/indiedl-suite/subs/.rollback-tauri-20261125-174033
   ```

2. Backups **ejecutados el 2026-11-25 18:21:19** con `cp -a`, nunca `rm`: `indiesub.desktop`, `~/.local/bin/subs-now`, `subtitulos_config.json`. Sufijo `.bak-20261125-182119`; originales intactos.
3. Código congelado el 2026-11-25: commits `4668a24` / `0d4de34` / `e1ee039` y tags `subs-tauri-fase3-20261125` / `subs-tauri-c2c3-20261125`, acotados a `.gitignore`, ADR, ticket y `subs/tauri-app/` (sin `target/`, `runtime/` ni tokens). Sin push. `subs/spike-tauri/` queda fuera y sigue untracked.
4. Artefacto release ya compilado el 2026-11-25: binario `target/release/subs-now-spike` (14.180.008 B, sha256 `52295a48…fd29`) y AppImage (113.973.752 B, sha256 `a663817c…7980`). **Recomendación: AppImage release** (user-space, sin `/usr`). El `.deb` release se descarta en CachyOS. Launcher opt-in `~/.local/share/applications/subs-now-tauri-spike.desktop` ya creado, validado y registrado con `update-desktop-database`, sin tocar `indiesub.desktop`.
5. Smoke test Wayland/KDE real: abrir, ver chip de health, editar una opción, cerrar/reabrir, confirmar persistencia en `opciones.json` y sha256 real idéntico.
6. Sólo con OK de Saúl: `mv -n indiesub.desktop indiesub.desktop.bak-…`, dejar el nuevo como `indiesub.desktop`, alinear `~/.local/bin/subs-now`, re-verificar hash y arranque.
7. Anotar binario usado, fecha/hora, hash/stat antes-después, resultado del E2E y tiempo invertido.

## Rollback (objetivo ≤15 min)

1. Swap rápido: restaurar los 3 `.bak` con `cp -a`, `update-desktop-database`, `pkill -f subs-now-spike`, validar que el hash de la config real no cambió **respecto al valor anotado justo antes del switch** (no reutilizar los valores de este ticket: la app/sesión la reescribe fuera del spike). Ensayo real del 2026-11-25 21:25:04: switch 12 ms, restore 11 ms; `indiesub.desktop`, `~/.local/bin/subs-now` y `subtitulos_config.json` quedaron byte-idénticos (`sha256sum -c` OK). Log: `/tmp/opencode/rollback_rehearsal.log`; copias temporales: `/tmp/opencode/rollback-rehearsal-20261125-212504/`.
2. Rollback de código, 1–3 min: `cp -a ~/indiedl-suite/subs/.rollback-tauri-… ~/indiedl-suite/subs/tauri-app`. Si se perdió, rebuild debug desde cero: 10–20 min.
3. No restaurar `bridge.token.spike.old`: el token se regenera en memoria en cada arranque.
4. Verificación post-rollback: hash de config, `cat indiesub.desktop`, abrir Tk, 14 tests.

## Riesgos

| Riesgo | Impacto | Mitigación |
| --- | --- | --- |
| Promover con guardián only-test | La app default no genera en proyectos reales | Gate C1 antes del switch; verificar `503` y paridad real |
| Config real ignorada | Cambian silenciosamente rango, motor, idioma, SRT y pistas; desaparecen traducción/forced alignment/diccionario | C2 declarado: aviso en UI + test de no-filtrado; mantener Tk accesible |
| Rollback en tmpfs | Desaparece al reiniciar | Copiar a `/home` como paso 0 |
| Código sin versionar | `git clean -fd` borra la app | Commit + tag con permiso |
| Bundle debug / `.deb` | Fallo de arranque o instalación en `/usr` | Usar AppImage release o binario release; verificar `resource_dir()` y `/health` |
| WebKit en Wayland/KDE sin probar | Ventana en blanco o inputs rotos | Smoke test real C7 |
| Sin fallback a Tk | Si falta el venv, `elegir_python()` usa `python3` y muestra chip de error; no cae a Tk | Decidir fallback explícito o fail-visible documentado |
| Entrada duplicada | `.desktop` y `~/.local/bin/subs-now` apuntan a cosas distintas | C3 definido: alinear ambos en el switch |
| Token/paths al WebView | Exposición del bridge local | `_salir()` sanitiza payload; negativos 401/405/404/400 ya verificados |

## Fuera de alcance

- Autostart de Ofertas: `~/indie-now-lead-finder/desktop/start.sh:21` redirige a `/tmp/opencode/tauri-app.log`. **Por verificar**: no se confirmó que esté roto; no mezclar su revisión con esta promoción.
- No se toca `.git/`, no se commitea y no se publica nada sin aprobación explícita.

## Falta

1. Hecho y decidido: default **no se activa**; se mantiene el canal paralelo opt-in. La allowlist C1 queda cerrada por defecto en Tauri y no se adopta como política de la app diaria.
2. Hechos: C2 declarado fuera de alcance y C3 definido como `.desktop` + CLI, sin activar.
3. Ya no es pendiente: C3 quedó definido arriba.
4. Hechos: copia del rollback a `/home` y backups de los tres archivos; no hace falta switch real porque la decisión fue mantener Tk.
5. Hecho: commits `4668a24` / `0d4de34` y tags `subs-tauri-fase3-20261125` / `subs-tauri-c2c3-20261125`. Sigue pendiente decidir si se versiona `subs/spike-tauri/` (hoy untracked, fuera del commit acotado).
6. Artefacto confirmado e instalado: AppImage release de ese paso `a2ace075…865c7` en `~/.local/share/Subs-Now-Tauri/` (backups `Subs-Now-Spike.AppImage.bak-*`), launcher opt-in validado con `Name=Subs Now · Subtitulación (Tauri)`, smoke bajo Xvfb OK con el botón «Cancelar generación» y C8 verde antes y después de la instalación. El artefacto instalado hoy es el de el ítem 13.
7. Hecho: rollback ensayado y cronometrado (restore 11 ms, hashes idénticos, launcher Tk restaurado). No se ejecutó switch real porque la decisión fue opt-in.
8. C7 cerrado con `xvfb-run` + binario release: captura real en `/tmp/opencode/c7_xvfb_real.png`. `POST /reconectar` verificado el 2026-11-25 en dos variantes: (a) Resolve ya abierto → `200 worker=up resolve=up`, worker PID `277499`→`277524`, `/timeline` real, token malo `401`, config intacta, log `/tmp/opencode/reconectar_safe2.log`; (b) `down→up` real con Resolve cerrado al arrancar → health inicial `resolve:down`, reapertura con `Spike Test`, `/reconectar` `200 worker=up resolve=up`, `/timeline` = `Subs Now Spike Prueba` / `Spike Test` a 24 fps, token malo `401`, config sha256 `084fb92c…2611` idéntica, log `/tmp/opencode/reconectar_downup2.log`. Un primer intento `down→up` falló sólo porque Resolve abrió sin timeline activa (el motor Python exige una); al abrir `Spike Test` pasó. Resolve quedó abierto con esa timeline.
9. Hecho: cancelación cooperativa real con botón «Cancelar generación» y `POST /cancelar`. El worker señala `_cancelar_job`, llama a `motor.cerrar_procesos()`, termina en `cancelado`, borra el SRT parcial y limpia el flag para relanzar; no reinicia ni mata al worker. `TMPDIR` aislado y worker en grupo de proceso propio para no dejar ffmpeg huérfanos. Verificado con 29/29 tests, negativos HTTP, matriz 12/12 y E2E real bajo scope (`VEREDICTO=ok`, ack 0.004 s, `cancelado` al 5 %, PID estable, sin SRT/.tmp/ffmpeg, `~/Documents` y timeline intactos, job 2 `listo`). Límite aceptado: cerrar la app durante un job sigue siendo kill, y el fallback del motor a `~/Documents` no se modifica.
10. Para reabrir el default hace falta que Tauri incluya traducción, forced alignment, diccionario dinámico, reemplazos y rutas de SRT/TXT; el guion ya entró por handle opaco en N4, pero la config real sigue ignorada.
11. Hecho: arranque real del AppImage corregido. `AppRun` inyectaba `PYTHONHOME`/`PYTHONPATH` hacia el AppDir y mataba al venv externo antes de `PORT n`; ahora `main.rs` limpia esas variables (más `PYTHONEXECUTABLE`, `PYTHONSTARTUP`, `LD_LIBRARY_PATH` y `LD_PRELOAD`), resuelve `bridge.py` con `BaseDirectory::Resource` (en el bundle vive en `_up_/`), exige el hermano `backend_worker.py`, deshabilita el fallback a la fuente en release y escribe `bridge-startup.log`. Verificado con AppImage instalado `e4334cf9…24a75`, Resolve abierto y XDG aislado: procesos `…/_up_/bridge.py` y `…/_up_/backend_worker.py`, log con `GET /health|/opciones|/plantillas|/timeline|/pistas → 200`, `cargo check` y 29/29 tests OK; config real sha256 `084fb92c…2611`, stat `1795642524 1105`, default Tk intacto.
12. Hecho: rediseño visual de acabado. La UI pasó a dos paneles **Preparar / Entregar**, se eliminaron pestañas, numerales decorativos, kicker, sprite SVG, fieldsets falsos y la palabra «Spike» del título y del launcher (`Name=Subs Now · Subtitulación (Tauri)`). Se conservan los 37 IDs de contrato y los 16 `data-clave`; el resumen se proyecta antes de copiarse y el estado ya no dice «Sin Resolve». CSP sin `unsafe-inline` en `script-src` ni `style-src`. Revisión ciega #14 aprobada en 8 tamaños sin P0/P1 (sólo un P2 de contraste en el detalle de pistas, corregido subiendo a `--texto-2`). AppImage release reconstruido (`a2ace075…865c7`) e instalado con backup; smoke real bajo Xvfb :106 con el binario release mostró la ventana «Subs Now · Subtitulación» y el log `GET /health|/opciones|/plantillas|/timeline|/pistas → 200`, con config real y default intactos. 29/29 tests, `py_compile`, `node --check` y `cargo check` OK.
13. Hecho: primera capability de paridad funcional, salida TXT opcional. `txt` es efímero: se acepta por `POST /opciones` y se muestra en `GET /opciones`, pero nunca se persiste en `opciones.json` y se fuerza a `False` al arrancar y al `/reconectar`, aunque la config real traiga `txt=true`. El motor escribe `<base>_transcripcion.txt` junto al SRT en XDG; pre/postcondición cubre ambos archivos y la cancelación borra los dos outputs del job (los `.bak` del motor quedan). Verificado con 31/31 tests, 12/12 `matriz` SRT y 12/12 `matriz_txt` byte-a-byte, revisión ciega #16 aprobada en 8 tamaños sin P0/P1, y smoke real Xvfb :110. AppImage release actual `2c8482b…52005f` instalado con backup en `~/.local/share/Subs-Now-Tauri/`; `desktop-file-validate` OK, config real sha256 `084fb92c…2611` y default Tk intactos. No se activó default ni se hizo push.

14. Hecho: selector de guion por handle opaco (N4). Rust invoca `zenity --file-selection` sin recibir paths del WebView; el bridge valida el archivo (regular, sin symlink ni permisos de grupo/otros, ≤5 MiB, `.txt/.docx/.odt`, UTF-8 o ZIP seguro ≤20 MiB descomprimido) y lo copia a `state/importados/` con permisos 0600; el worker guarda una sola copia activa en memoria y la libera al terminar/cancelar/fallar. La ruta nunca se expone en la UI, los logs ni `opciones.json`; `/opciones` sólo publica `guion_cargado`. Verificado con 37/37 tests, 12/12 `matriz` SRT, 12/12 `matriz_txt` y 2/2 `matriz_guion` byte-a-byte (hashes distintos con y sin guion), `py_compile`, `node --check`, `cargo check`, smoke real Xvfb :112 y revisión visual en 8 tamaños. AppImage release `e91eab2f…55a9f` instalado con backup; el revisor ciego aprobó el bloque Guion y los dos CTA en 8 tamaños (`/tmp/opencode/ui_n4_entrega2/`), y se añadió `position:sticky; bottom:0` + padding inferior a las acciones para que «Generar salida» y «Cancelar generación» queden completos en 1024×768 y 375×812. Config real sha256 `084fb92c…2611` y default Tk intactos. Sin push.
