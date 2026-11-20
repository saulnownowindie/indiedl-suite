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
`subtitulos_config.json`; `generar()` los aplica por motor antes de armar los
bloques. Por defecto valen `0.0`, así que no cambia nada hasta calibrar. El
informe da dos valores: la mediana robusta (la que se guarda) y el offset que
minimiza el MAE; con `--offset -0.17` podés guardar ese segundo valor.
Calibrá siempre con un SRT generado de tu propio proyecto: un offset medido
sobre otro audio no es transferible.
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
lo que corregiste»), las palabras que sobran/faltan, el offset medido y las
recomendaciones. `--aplicar-pack` vuelca esos términos en `terminos` y el
offset del motor en `subtitulos_config.json`. La app usa `terminos` para el
glosario/hotwords de Whisper y el offset antes de armar los bloques, así que
**la generación siguiente** ya arranca corregida. Repetí el ciclo con cada
proyecto: cuanto más corregido esté el SRT que le pases, más se ajusta.

En CachyOS el mismo script se invoca con `exportar-textplus`
(en `~/.local/bin`).

## Audio vs. guion y memoria de la GPU

`app/palabras_es.txt.gz` es el diccionario que decide cuándo tiene razón el
audio: si lo que se oyó es una palabra española real («piscina»), se escribe
eso aunque el guion diga «pileta»; el guion sigue mandando en nombres propios,
siglas, números, claquetas y palabras de enlace. El archivo se genera a partir
de listas de frecuencias y se distribuye con la app (el instalador de Windows y
el de CachyOS lo copian juntos). Si falta, se respeta el audio siempre que
parezca una palabra y no haya entrado en esos casos especiales.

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
guion, con la misma regla que el resto del suite: **el audio manda en los
tiempos, el guion manda en el texto, los nombres, los números y la ortografía**.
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

Salidas: `cortes.srt` (texto del guion con los tiempos del ASR), `cortes.csv`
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
