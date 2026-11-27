# Modo práctica / entrenamiento del auto-corte

Objetivo: ajustar el algoritmo con un proyecto **ya editado**, sin arriesgar la
timeline original. El flujo es iterativo; los parámetros aprendidos **no se
aplican al script final** hasta que se decida explícitamente.

## Archivos

| Archivo | Para qué sirve |
| --- | --- |
| `practice.py` | `PracticeSession`: iniciar, duplicar, traer intento, marcar, guardar, aprender y resumir. |
| `resolve_api.py` | Conexión segura con Resolve (sin tkinter, sin efectos al importar). |
| `../autocut_practice_ui.py` | Ventana Tkinter con `indie_ui`. |

## Flujo paso a paso

1. **Abrir el proyecto editado** en DaVinci Resolve (o pasar un `.drp` en el
   campo *Proyecto*). Si se pasa el `.drp`, se **importa como copia** con
   timestamp: el archivo original y el proyecto de la base no se pisan.
2. **Duplicar timeline** → se crea `<nombre>_AUTOCUT_i<N>`. La timeline
   original queda intacta; el trabajo posterior ocurre en la copia.
3. **Traer intento**: se transcribe el crudo (si no existe `palabras.json`) y
   corre `pipeline.run`. Se ponen markers verdes de ENTRADA y rojos de SALIDA
   en la copia, con el texto y el número de cada corte en la nota. Si un marker
   falla, se loguea y se sigue; nunca se borran markers existentes.
4. **Revisar en Resolve** y completar `practica/<proyecto>/feedback<N>.md`,
   sección `## TUS RESPUESTAS`. También se escriben:
   - `intento<N>.json`: cortes y parámetros usados.
   - `comparacion<N>.txt`: cortes contra el SRT del corte manual (si se pasó).
5. **Aplicar feedback**: se leen palabras clave y se guarda el historial en
   `historial.json`. Después volvé al paso 3 con los parámetros nuevos.
6. **Resumen**: `resumen.md` con todas las iteraciones y los ajustes.

## Cómo dar feedback

Escribí respuestas libres; el parser busca sólo dentro de `## TUS RESPUESTAS`:

| Palabra clave | Efecto en los parámetros |
| --- | --- |
| `más cortes` / `mas cortes` | baja `gap` 0,05 s y `fin_gap` 0,02 s |
| `menos cortes` | sube `gap` 0,05 s y `fin_gap` 0,02 s |
| `lectura` | activa `usar_calidad` (elegir toma real por nivel/ritmo/pausas) |
| `gap` / `hueco` | baja `max_gap` 0,10 s (fusiona menos cortes) |
| `palabra` | sube `pre` y `post` 0,02 s |

También se aceptan valores explícitos, p. ej. `gap: 0.30`, `max_gap=0.25`.

## Comandos

```bash
cd subs/app
PY=/home/saulgoodman/.local/share/Subs-Now/venv/bin/python

# Prueba sin Resolve, sin audio y sin ASR: escribe TODO en la carpeta que indiques
$PY -m autocut.practice --dry-run --raiz /tmp/opencode/practice-demo

# Con Resolve abierto (proyecto ya cargado o .drp)
$PY -m autocut.practice --proyecto /ruta/proyecto.drp \
    --crudo /ruta/crudo.wav --guion /ruta/guion.srt \
    --ref /ruta/corte_manual.srt --raiz /tmp/opencode/practice-demo

# Si la edición es una CONCATENACIÓN de trozos (no una compresión uniforme),
# pasar --mapa para que markers y comparación usen el tiempo de la timeline:
$PY -m autocut.practice --crudo /ruta/crudo.wav --guion /ruta/guion.srt \
    --ref /ruta/corte_manual.srt --mapa /ruta/mapa_tiempos.json \
    --raiz /tmp/opencode/practice-demo
# mapa_tiempos.json puede ser {"segmentos": [[crudo_ini, crudo_fin, ed_ini], ...]}
# o el volcado completo de la timeline con "items" y "fps".

# GUI
$PY autocut_practice_ui.py            # o: ... --dry-run
```

## Límites de la API de Resolve 21.2 encontrados

- El `.pyi` de Resolve 21.2 **no declara** `Resolve.OpenProject`, pero el
  objeto en runtime **sí lo expone**: se intenta primero y, si falla, se usa
  `ProjectManager.ImportProject(path, nombre_unico)` + `LoadProject(nombre)`
  para trabajar sobre una copia. Antes de abrir otro proyecto, guardá el
  actual: cargar un proyecto puede descartar cambios sin guardar.
- `Project.DuplicateTimeline(nombre)` sí existe. Hay *fallbacks* a
  `Timeline.Duplicate()` y a `CreateEmptyTimeline` + `AppendToTimeline`.
- `Timeline.AddMarker` recibe `(frame, color, name, note, duration)` en esta
  versión, no `(frame, name, color, note)`. `resolve_api.agregar_marcadores`
  detecta el orden leyendo `DaVinciResolveScript.pyi` y prueba variantes.
- Los cortes están en **tiempo del crudo**; si la timeline editada tiene
  compresión de tiempo (~1,33x), ajustá `escala_tiempo` (p. ej. `1.33`) para
  que los markers caigan donde corresponde. El feedback no cambia este valor
  salvo que lo escribas explícitamente (`escala_tiempo: 1.33`).
- `max_gap` ya es parámetro de `pipeline.run` (fusiona cortes con hueco menor
  a ese valor). `practice.py` también lo pasa y además vuelve a aplicar
  `pipeline.unir_huecos` sobre el resultado para respetar el valor aprendido.

## Ajuste calibrado con `joa`

Con el mapa de los 17 cortes manuales y la transcripción SIN VAD:

```bash
$PY -m autocut --wav /tmp/opencode/joa_crudo_norm.wav \
    --words /tmp/opencode/joa_palabras_novad.json \
    --guion /home/saulgoodman/Documentos/joa.srt \
    --salida /tmp/opencode/autocut-joa-ajustado \
    --ref /home/saulgoodman/Documentos/joa.srt \
    --calidad --mapa /tmp/opencode/joa_mapa_tiempos.json \
    --gap 0.3 --fin-gap 0.1 --pre 0.1 --post 0.15 --max-gap 1.0
```

Resultado verificado: **17 cortes**, 16 de 17 tramos manuales coincidentes,
17 tomas reales, 0 lecturas, 0 problemas de validación y 100 % de texto
coincidente con el SRT. `mapa_tol=1.3` (por defecto) es el margen con el que
se conservan palabras cuyo ASR está desfasado respecto del inicio del clip.

## Seguridad

- No se importa `subtitulos.py` (ejecuta `_iniciar_resolve()` al importar).
- No se borran archivos: si un `intento<N>`, `feedback<N>` o `resumen` ya
  existe, se elige otro número/nombre con timestamp.
- No se ejecutan acciones destructivas en Resolve (no se borran timelines,
  clips ni markers) y no se guarda el proyecto automáticamente.
- La carpeta por defecto es XDG (`$XDG_DATA_HOME/Subs-Now/practica`), nunca
  `.config/`.
