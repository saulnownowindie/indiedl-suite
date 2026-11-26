# Subs Now · Spike Tauri

Migración v1 de la UI de Subs-Now a **Tauri 2 + Rust + JS plano**. El motor Python
sigue intacto detrás de un bridge HTTP local: lectura de Resolve, opciones en
memoria y generación aislada del SRT en el proyecto de prueba.

## Estado actual

- ✅ UI con 3 zonas (`01 Entrada · 02 Motor y texto · 03 Resolve y entrega`), paleta oscura del Indie Now Lead Finder sin ámbar, jerarquía tipográfica e iconos SVG.
- ✅ Fase 1 «todo visible»: las opciones seguras se editan y viven **sólo en memoria del worker** (`GET/POST /opciones`). Las que escriben/usan red/leen archivos del usuario siguen visibles pero deshabilitadas.
- ✅ **Paridad byte-a-byte verificada** en 12 familias (`tests/harness_paridad.py`): `base`, 1/2/3/4 palabras, duración mínima 0 y 1.2 s, sin cuantización, sin gramática, offset/deriva, `rango=inout` e `idioma=auto`. Harness: `python tests/harness_paridad.py matriz`.
- ✅ Rust genera un token de 32 bytes y lo envía al bridge **por stdin** (nunca por argv, disco ni WebView).
- ✅ Bridge en `127.0.0.1` con puerto efímero, `Host` y token validados, sin CORS, `Cache-Control: no-store`; whitelist de `GET`, `POST /opciones`, `POST /reconectar` y `POST /generar`.
- ✅ Worker Python hijo es el único que importa `subtitulos`, con config/log/caché/lock redirigidos a `runtime/` y `DISPLAY=""`; el protocolo JSON va por un fd duplicado, separado de los `print` del motor.
- ✅ Diez comandos expuestos: `health`, `config`, `opciones`, `actualizar_opciones`, `timeline`, `pistas`, `plantillas`, `reconectar`, `generar`, `generar_estado`. Todos son `#[tauri::command(async)]`.
- ✅ Generación **asíncrona** (`solo_srt=True`, `plantilla=None`): escribe sólo `runtime/generado_prueba.srt`, sin guardar config ni tocar la timeline; exige proyecto `Subs Now Spike Prueba` y timeline `Spike Test`.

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
`_cfg_generacion()`: `srt` en `runtime/`, `solo_srt=True`, `plantilla=None`,
`pistas` y `rango` **ya no se fuerzan** (llegan validados desde la UI; `full`
se normaliza a `todo`), sin traducción ni forced alignment. `idioma` usa el
mismo vocabulario que Python (`auto`, `es`, …) y `intercalado_delim` default
`*`. `reconectar` reinicia el worker si Resolve se
abrió después de arrancar la app.

## Arranque

```sh
cd ~/indiedl-suite/subs/spike-tauri
PATH="$HOME/indie-now-lead-finder/desktop/node_modules/.bin:$PATH" tauri dev
```

La config real `~/.local/share/Subs-Now/subtitulos_config.json` **no se toca**: el
worker lee/escribe solo `runtime/`.

## Verificación ya ejecutada

- `cargo check` OK.
- Bridge: 200 en los 5 endpoints; 401 con token/host malo; 405 en POST; 404 en path desconocido.
- Latencia en caliente: `/health` 0,5 ms, `/config` 0,6 ms, `/timeline` 1,6 ms, `/pistas` 8 ms, `/plantillas` ~1,3 s (frío).
- `sha256` y `stat` de la config real idénticos antes y después.

## Puerta abierta (aprobada por Saúl)

El endpoint de **generación** está habilitado contra el proyecto de Resolve
**`Subs Now Spike Prueba` / `Spike Test`**, nunca el real. Escribe únicamente
`runtime/generado_prueba.srt` (`solo_srt=True`): no guarda configuración, no
importa el SRT en el Media Pool y no agregá clips a la timeline. El guardián se
revalida dentro del hilo antes de llamar al motor.

Sin cancelación real: si se cierra la app, el worker muere y el job se pierde;
el SRT destino queda entero o no existe (escritura atómica), y los `.tmp`
huérfanos se limpian al arrancar el bridge.
