# Indie Now — Subtítulos

Genera subtítulos desde un guion con Whisper/Parakeet y los inserta en
DaVinci Resolve: SRT, pista de subtítulos, plantilla Text+ y traducción.

## Instalar (Windows)

```bat
INSTALAR.bat
```

El instalador:

- crea/reutiliza `%LOCALAPPDATA%\IndieDL\venv`;
- instala `requirements.txt` (faster-whisper, ctranslate2, av, tokenizers…);
- copia la app a `%LOCALAPPDATA%\IndieDL\subs`;
- agrega `SubsSaul.py` al menú **Fusion → Scripts → Edit** de Resolve;
- crea el acceso directo **Indie Now Subtítulos**.

## Ejecutar

- Desde Resolve: **Fusion → Scripts → Edit → SubsSaul**.
- O con **Iniciar Subtitulos.bat** / el acceso directo.

Necesita Resolve abierto, con un proyecto y una timeline.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `app/subtitulos.py` | Lógica principal (Whisper/Parakeet, alineación, SRT, Resolve) |
| `app/subtitulos_ui.py` | Interfaz |
| `app/indie_ui.py` | Kit visual |
| `app/verificacion.py` | Verificación de la timeline contra el guion |
| `app/ExportarTextPlus.py` | Script independiente: exporta los Text+ ya corregidos a SRT (+ mapa) |
| `app/estilos_textplus.py` | Efectos opcionales de Text+: write-on calculado e intercalado de fuentes por palabra |
| `app/mezcla_audio.py` | Mezcla/extracción de audio |
| `app/traduccion_google.py` | Traducción de subtítulos |
| `app/SubsSaul.py` | Lanzador para el menú de Resolve |
| `app/exportar_textplus.py` | Reconstruye un SRT desde los nodos Text+ de la timeline + mapa completo de la línea de tiempo |
| `app/comparar_srt.py` | Compara el SRT generado con el corregido a mano (WER/CER, desvíos de tiempo, informe HTML) y calcula la calibración |
| `app/benchmark_asr.py` | Benchmark Parakeet vs Whisper (RAM/VRAM, RTF, WER, tirones y score de eficiencia) |
| `EXPORTAR_TEXTPLUS.bat` | Doble clic: corre el script independiente sin abrir la interfaz |
| `tests/` | Tests de alineación y traducción |
| `compilar.bat` | Build del ejecutable con PyInstaller |

## Comparar, calibrar y medir

Desde la interfaz, en **4. DÓNDE GUARDAR**:

- **EXPORTAR TEXT+ → SRT** lee todos los nodos Text+ de todas las pistas de
  video y escribe un SRT limpio (sin `<b>`), más `.timeline.txt` (mapa de
  pistas, huecos, solapes y timecodes) y `.timeline.json`.
- **COMPARAR CON CORREGIDO…** genera un informe HTML con la línea de tiempo
  completa, WER/CER, desvíos por palabra y recomendaciones de ajuste.

También se pueden usar por consola:

```bash
python exportar_textplus.py --salida desde_timeline.srt
python comparar_srt.py generado.srt corregido.srt --html informe.html --json metricas.json
python comparar_srt.py generado.srt corregido.srt --aplicar-offset --motor parakeet
python benchmark_asr.py --wav voz.wav --referencia corregido.srt --salida ./bench
```

`--aplicar-offset` guarda `offset_parakeet_s` / `offset_whisper_s` en
`subtitulos_config.json`, junto con `deriva_parakeet_s` /
`deriva_whisper_s`; `generar()` los aplica por motor antes de armar los
bloques. Por defecto valen `0.0`, así que no cambia nada hasta calibrar.

Cuando el desfase **crece con el tiempo** (no es un offset fijo), el informe
calcula una recta: `offset` es la corrección en t=0 y `deriva` es la corrección
extra al final de la línea; en cualquier instante se aplica
`offset + deriva * t / duración_total`. `--aplicar-offset` guarda el par
emparejado (offset lineal + deriva) para no dejar un sesgo constante. Forzá
valores propios con `--offset -0.17 --deriva 0.5`. Calibrá siempre con un SRT
generado de tu propio proyecto: un offset medido sobre otro audio no es
transferible.

En la interfaz, **Palabras por subtítulo (pista original)** permite 1, 2, 3
o **Inteligente**. El modo 1 deja una palabra por subtítulo: **no agrupa por
el guion y no agrega comillas**. Los modos 2 y 3 agrupan palabras consecutivas
**sin comillas** con límite de pausa (0.8 s) y duración (3 s), evitando dejar
una palabra suelta al final. Ningún modo mezcla palabras de clips distintos.

El modo **Inteligente** (4) une hasta 3 palabras cuando una es conector
(`de`, `la`, `y`, `en`, `que`, `un`, `con`, `por`, `para`...), no hay silencio
real (gap ≤ 33 ms, un frame a 30 fps), no cierra frase (`. ! ?`) ni cambia de
hablante. La lista fija se amplía automáticamente al generar con los tokens
que aparecen como palabra suelta en los SRT corregidos del disco
(`diccionario_srt_dirs`, `diccionario_dinamico`). Umbrales calibrados con
132 SRT: el 98,3 % de los pares de conectores tiene gap ≤ 33 ms. Medido sobre
`ciudad mansa_textplus.srt`: cues de 481 → 298, duración mediana 233 → 467 ms,
cues < 300 ms 63,8 % → 22,1 %; en `creep_textplus.srt`: 129 → 90, 333 → 533 ms,
43,4 % → 14,4 %.

Afecta solo a la pista original: la pista traducida sigue usando **Estilo de
traducción** (`estilo_trad`) y los Text+ visuales no cambian.

### Aprendizaje de correcciones (modo seguro)

Al exportar los Text+ corregidos y compararlos con el SRT generado
(`comparar_srt.py generado.srt corregido.srt --pack pack.json --aplicar-pack --motor whisper`)
la app puede guardar **reemplazos palabra por palabra**, pero solo si la
palabra aparece al menos 2 veces, es similar (0,50–0,98), no es número ni
claqueta. Se aplican DESPUÉS del ajuste por audio y del forced alignment:
nunca cambian tiempos ni insertan/borran palabras. `de → instrumental` o
`Pero → y` (correcciones dependientes del audio) **no** se globalizan.

Además, dos correcciones que sí son deterministas se aplican solas:

- `cuantizar_frames` (default `true`): redondea cada inicio/fin al frame de la
  timeline y recorta el último cue a `GetEndFrame()`. En `mac copy` los
  timestamps generados solo eran frame-exactos el 18,6 % de las veces y el
  último cue se pasaba 260 ms.
- `corregir_gramatica` (default `true`): `al + la/las → a la/a las`, sin
  tocar tiempos. Es el único cambio gramatical que el usuario repitió a mano.

La comparación con `mac copy` confirmó que el audio manda: el guion solo
corrige forma y nombres, y el texto corregido sigue al audio cuando difieren.

### Alineación forzada con MMS (opcional)

La casilla **🎯 Alinear con audio (MMS forced alignment)** afina los tiempos
palabra por palabra contra el audio real. Es un port del algoritmo de
[tmoroney/auto-subs](https://github.com/tmoroney/auto-subs) (`align.rs`):
normalización media/varianza, emisiones del modelo MMS en ventanas de 30 s con
2 s de contexto, `log_softmax` con token `star` sintético, y CTC DP de
2N+1 estados para mapear cada letra a frames de 20 ms.

- Modelo: `~/.local/share/Subs-Now/models/mms-forced-aligner/` (`model_int8.onnx`, 303 MB).
- Requiere `onnxruntime` (ya instalado en `~/.local/share/Subs-Now/venv`).
- Solo se activa si la casilla está marcada. Si falta el modelo, falla onnxruntime
  o la ruta CTC no es válida, **se conservan los timestamps anteriores**: nunca
  empeora el SRT.
- Los pesos MMS son **CC BY-NC 4.0**: uso personal **no comercial** y con
  atribución (Meta / MahmoudAshraf / onnx-community). Un cliente que paga por
  el subtitulado ya no entra en esa licencia.
- Se aplica *después* de `corregir()` (texto ya corregido) y *antes* de
  `armar_bloques()`, así que también puede darle tiempos reales a palabras que
  el ASR omitió.
- Config: `usar_forced_alignment` (false por defecto) y `modelo_forced_alignment`
  (vacío = ruta por defecto).

Evidencia con el SRT corregido de *ciudad mansa* (480 palabras): MAE de inicio
**0,140 s** y mediana **0,053 s** contra los tiempos corregidos a mano, con
confianza media 0,703. Los valores extremos se dan en textos sobre silencios
largos (por ejemplo «GRAPHICS» al inicio).

### Máquina de escribir solo en una plantilla

Además del `write_on_pct` global, hay un selector **Plantilla con máquina de
escribir**. Al elegir una plantilla, el efecto se aplica **solo a esa** y **solo
a cues de más de una palabra**; las demás plantillas y los subtítulos de una
palabra quedan intactos. La pista traducida nunca se anima.

El efecto es el mismo que usaste en tu plantilla `efecto maq escribnir`:
animar el input `End` del Text+ de 0→1 con dos keyframes lineales. Tu plantilla
tiene el keyframe final en el frame 226 de 277 (81,6% de la duración, cola de
1,7 s). En la app el final se calcula como
`max(1, round(duración_frames * write_on_pct))`:

- **50%** = más rápido, conviene solo en pruebas; deja poca cola de lectura.
- **80%** = cómodo, casi todo el clip y termina un poco antes de que corte.

La comparación con el SRT real (481 palabras) y el consejo de los agentes dan
**80% y 5 palabras por cue** como punto de partida; el 50% sube la velocidad de
lectura a ~38 CPS y suele ser ilegible. Config: `plantilla_maquina_escribir`
(vacío = desactivado) junto a `write_on_pct`.

Al sincronizar el repo a la app instalada hay que ejecutar
`python3 ~/indiedl-suite/cachyos/subs/parche.py ~/.local/share/Subs-Now/`, si no
se pierde el parche que agrega el módulo de scripting de Resolve al `sys.path`.

Coste medido en 178 s de audio: ~45 s de proceso (4× más rápido que el audio)
y **~1,5 GiB de RAM pico**; en equipos con menos de 2 GiB libres puede fallar,
en cuyo caso se conservan los timestamps anteriores. Si la confianza media es
< 0,5 tampoco se aplica el resultado.

**Duración mínima del subtítulo** (`duracion_min_cue_s`, default 0,5 s) se
aplica **sólo hacia adelante**: un subtítulo nunca empieza antes de su audio
ni invade el clip vecino. Primero estira con el hueco posterior dentro del
mismo clip; si sigue corto, en modo 1 une como máximo **dos palabras** y sólo
cuando forman una pareja natural (`de los`, `la canción`, `Y eso`,
`sos vos`...). Nunca junta 3 o 4 palabras, nunca pega una palabra de contenido
con un conector suelto (`obsesión` + `Y` quedan separados), respeta cierres de
frase (`. ! ? …`), no confunde pronombres acentuados con artículos
(`Él vampiro` no se une), mide la pausa con el audio real antes de estirar el
cue y nunca cruza pausas mayores a 0,8 s ni cortes de clip. En los modos 2-4
sólo se estira la duración y se mantiene el agrupado propio de cada modo. El
viejo tope de `0,6 + 0,08*n` se eliminó
porque recortaba palabras cortas. Con `0.0` se desactiva. Los clips de audio
se leen **sólo de las pistas seleccionadas**, con los bordes pegados
conservados, y cada Text+ se recorta a su intervalo.
El benchmark corre cada motor en un subproceso limpio y mide el pipeline real
`subtitulos.transcribir()` (VAD, timestamps y postproceso incluidos). El
informe declara el dispositivo de cada motor: si `onnxruntime` no tiene
proveedor CUDA, Parakeet corre en CPU mientras Whisper usa CUDA, y la
comparación de rapidez/VRAM queda condicionada al hardware (el informe lo
advierte). El WER se mide contra un SRT corregido a mano que suele omitir
muletillas: existe un piso editorial que no es error del modelo.

## Círculo de corrección: de tus Text+ a la generación

La opción de la interfaz y el script aparte son complementarios:

1. Corregí los Text+ a mano en Resolve hasta que la timeline quede como quieras.
2. Ejecutá **EXPORTAR_TEXTPLUS.bat** (o `python ExportarTextPlus.py`, o desde
   *Fusion → Scripts*). No pide nada: escribe
   `<timeline>_TEXTPLUS_CORREGIDO.srt` en
   `%LOCALAPPDATA%\IndieDL\textplus_exportados\`, más el mapa `.timeline.txt`,
   el `.timeline.json` y `_ultima_exportacion.txt`.
3. Pasale ese SRT **y el SRT original que generó la app** al asistente, o
   comparalos vos mismo:

```bash
python comparar_srt.py generado.srt "<timeline>_TEXTPLUS_CORREGIDO.srt" \
    --html informe.html --pack correcciones.json
python comparar_srt.py generado.srt "<timeline>_TEXTPLUS_CORREGIDO.srt" \
    --aplicar-pack --motor whisper
```

`--pack` produce un JSON + TXT con el **glosario** («lo que dijo el modelo →
lo que corregiste»), las palabras que sobran/faltan, el offset medido, la
deriva y las recomendaciones. `--aplicar-pack` vuelca esos términos en
`terminos` y el offset/deriva del motor en `subtitulos_config.json`. La app usa `terminos` para el
glosario/hotwords de Whisper y el offset antes de armar los bloques, así que
**la generación siguiente** ya arranca corregida. Repetí el ciclo con cada
proyecto: cuanto más corregido esté el SRT que le pases, más se ajusta.

En CachyOS el mismo script se invoca con `exportar-textplus`
(en `~/.local/bin`).

## Audio vs. guion y memoria de la GPU

`app/palabras_es.txt.gz` es el diccionario que decide cuándo tiene razón el
audio: si lo que se oyó es una palabra española real («piscina»), se escribe
eso aunque el guion diga «pileta» —y lo mismo vale para un enlace: si se dijo
«bien» donde el guion ponía «muy», se escribe «bien»—. El guion solo manda en
nombres propios, siglas, números, claquetas y en la ortografía de una palabra
que ya se oyó. NUNCA agrega palabras que no se dijeron ni borra palabras que sí
se dijeron (improvisaciones o cambios de idea al grabar). El archivo se genera
a partir de listas de frecuencias y se distribuye con la app (el instalador de
Windows y el de CachyOS lo copian juntos). Si falta, se respeta el audio
siempre que parezca una palabra y no haya entrado en esos casos especiales.

El diccionario deriva de *FrequencyWords* (hermitdave/FrequencyWords, datos
OpenSubtitles), bajo licencia **CC BY-SA 4.0**: se tomaron las 50 000 palabras
más frecuentes del español, se descartaron las más frecuentes en inglés y se
normalizaron igual que `norm()` (sin tildes). Créditos y licencia originales:
https://github.com/hermitdave/FrequencyWords

Whisper usa `large-v3-turbo`. Si la GPU tiene poca VRAM libre (por ejemplo,
Resolve ocupando 3-4 GB en una RTX 2060 de 8 GB), el primer intento en
`int8_float16` puede fallar con `CUDA failed with error out of memory`. La app
reeintenta automáticamente en `int8` (mucho menor consumo) antes de caer a CPU;
en el log queda registrado el cambio de modo.

## Datos locales

La configuración (`subtitulos_config.json`), los logs y los SRT generados no
se versionan. Hay un `app/subtitulos_config.json.example` como referencia.

## Auto-corte desde el guion (experimental)

`app/autocut/` genera los **cortes base** a partir de la grabación cruda y el
guion, con la misma regla que el resto del suite: **el audio manda en qué se
dice y en los tiempos; el guion solo corrige la forma** (nombres, números,
ortografía y errores del ASR). Un tramo del guion que no se oyó no genera
subtítulo.
También decide qué ocurrencia es la **toma real** y no una lectura corrida,
usando nivel, ritmo y pausas (`--calidad`).

### Sin escribir comandos (recomendado)

- **Windows:** doble clic en `Iniciar Auto-Corte.bat`.
- **Linux / CachyOS:** `./ejecutar_autocut.sh`.

Se abre una ventana con el mismo estilo que Subtítulos. Elegí la grabación
cruda, el SRT del guion y —si querés medir— un SRT de referencia, y apretá
**HACER CORTES**. La app transcribe, alinea, elige tomas, escribe los archivos
en la carpeta de salida y muestra el informe. No hace falta pasar nada por
terminal.

### Desde la terminal (avanzado)

1. Transcribir el crudo (faster_whisper `large-v3-turbo`, VAD, palabra por
   palabra):

   ```bash
   python -m autocut.transcribir --wav "<crudo.wav>" --salida palabras.json
   ```

2. Alinear y decidir los cortes:

   ```bash
   cd app
   python -m autocut --wav "<crudo.wav>" --words palabras.json \
       --guion "<guion.srt>" --salida ./Cortes-Auto \
       [--ref "<corte_manual.srt>"] [--calidad] [--volumen]
   ```

Salidas: `cortes.srt` (texto oído en la toma elegida con los tiempos del ASR), `cortes.csv`
(entrada/salida/duración/texto), `cortes.json`, `seleccion.json` e
`informe.txt` (WER contra el corte manual, si se pasa `--ref`).

Cómo decide: alineación DP global palabra a palabra. Por defecto, entre tomas
repetidas gana la **última**. **`--calidad` (recomendado)** decide la toma por
nivel, ritmo y pausas: una lectura corrida no tiene pausa antes ni después y va
a ritmo parejo, mientras que la toma real arranca tras una pausa; las frases se
reasignan en bloque para no mezclar dos tomas. `--volumen` es la variante
simple que sólo mira el nivel. Los cortes caen en pausas mayores a 0,40 s y al
final de frase, con 0,10 s antes y 0,20 s después de margen.

Validado sobre los proyectos del 18/11: coincidencia de texto de **224/224**
palabras (Cuarteto) y **257/257** (URSS) contra los SRT cortados a mano. Los
tiempos están en la escala del archivo crudo: si aplicás *time compression* en
Resolve, hacelo después de importar estos cortes. El módulo no importa
DaVinci Resolve ni tkinter, así que funciona con cualquier Python con
`numpy` y un venv que tenga `faster_whisper`.

### Modo práctica (entrenar con un proyecto ya editado)

`app/autocut/practice.py` y `app/autocut_practice_ui.py` permiten iterar sin
tocar el algoritmo final: abrís un proyecto terminado en Resolve, se crea una
**copia** de la timeline (`..._AUTOCUT_iN`), se traen los cortes del algoritmo
como marcadores, comparás con tu corte manual, escribís el feedback en
`feedbackN.md` y se aplica para el siguiente intento. Nunca borra marcadores
existentes. Para probar sin Resolve:

```bash
python -m autocut.practice --dry-run --raiz ./practica --ref ./corte_manual.srt
```

Ver `app/autocut/practice.md` para el flujo y las palabras clave del feedback.

## Efectos opcionales de Text+ (write-on e intercalado)

En la sección **PLANTILLA** de la interfaz hay dos controles nuevos. Ambos son
opt-in: con los valores por defecto (`write_on_pct = 0`,
`intercalado_activo = false`) la generación es idéntica a la de siempre.

### Máquina de escribir (Write On)

`Write On % del clip` anima el input nativo `End` de Text+ de `0` a `1`.
Los keyframes son **locales al clip** (frame 0 = inicio del subtítulo) y la
animación termina al porcentaje indicado de la duración: con `70`, un
subtítulo de 48 frames termina de escribirse en el frame 34. Se aplica a todo
el subtítulo, no palabra por palabra, y no hace falta marcar inicio ni fin a
mano. Si se combina con intercalado, la misma curva se aplica a cada Text+
creado.

### Intercalado de fuentes

Activá **Intercalar fuentes** y escribí el texto con marcas:

```text
esta *canción* es *increíble*
```

Lo que está entre marcas usa el **estilo B**; lo demás usa el **estilo A**
(por defecto, la fuente/tamaño de la plantilla). Por cada palabra se crea un
Text+ con su propia fuente, posicionado con `Center` y compuesto con nodos
`Merge`. El SRT se escribe **sin las marcas**, para que no aparezcan asteriscos
en el resultado ni en el exportador inverso.

Reglas del parser (`app/estilos_textplus.py`):

- `\*` es un asterisco literal (escapá el delimitador si querés mostrarlo).
- El delimitador se configura en `intercalado_delim` (por defecto `*`).
- Si las marcas están desbalanceadas, se imprime el texto tal cual y no se
  aplica el efecto: mejor perder el estilo que mostrar un `*` fantasma.

Claves en `subtitulos_config.json`:

| Clave | Default | Qué hace |
|---|---|---|
| `write_on_pct` | `0.0` | 0 = apagado; `0.7` o `70` = termina al 70 % del clip |
| `intercalado_activo` | `false` | Activa el intercalado |
| `intercalado_delim` | `"*"` | Delimitador de un carácter (no alfanumérico) |
| `intercalado_font_a` / `_style_a` | `""` | Vacío = hereda de la plantilla |
| `intercalado_font_b` / `_style_b` | `Inter` / `Regular` | Estilo alterno |
| `intercalado_size_a` / `_size_b` | `""` | Vacío = hereda el tamaño de la plantilla; admiten `0.08` u `8` |

Los campos **Fuente A/B** y **Estilo A/B** son desplegables editables: listan
las fuentes realmente instaladas (`tkfont.families()` + `fc-list`), con las
recomendadas primero. Para `Oswald Bold` en A (palabras clave), B (complemento)
queda bien con **Inter**, **Lato**, **Open Sans**, **Roboto**, **Barlow**,
**Hind**, **Fira Sans** o **Cantarell**: todas están instaladas y aportan el
contraste de ancho que Oswald, al ser condensada, necesita. Evitá otra fuente
condensada en B (Anton, Bebas Neue, Bahnschrift) porque se pelean en pantalla.
Si querés un aire editorial, **EB Garamond** o **Cormorant Garamond** funcionan
pero son más riesgosas en tamaños pequeños.

Notas: las fuentes se resuelven con `fc-match` y se miden con Pillow (si no
está, se usa una estimación); una fuente no instalada cae a la fuente por defecto
en el render de Resolve. El intercalado reemplaza la salida del comp por los
Text+ nuevos, así que los decorados que vivan fuera del Text+ original pueden
no aparecer: usalo con plantillas de título simple. Correr con
`python -m unittest tests.test_estilos_textplus` valida el parser y los efectos
con mocks, sin abrir Resolve.
