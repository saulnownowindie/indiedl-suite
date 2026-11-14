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
| `app/cortes.py` | Conexión con Resolve y transcripción (usada por `verificar.py`) |
| `app/verificar.py` / `app/verificacion.py` | Verificación de la timeline |
| `app/mezcla_audio.py` | Mezcla/extracción de audio |
| `app/traduccion_google.py` | Traducción de subtítulos |
| `app/SubsSaul.py` | Lanzador para el menú de Resolve |
| `app/exportar_textplus.py` | Reconstruye un SRT desde los nodos Text+ de la timeline + mapa completo de la línea de tiempo |
| `app/comparar_srt.py` | Compara el SRT generado con el corregido a mano (WER/CER, desvíos de tiempo, informe HTML) y calcula la calibración |
| `app/benchmark_asr.py` | Benchmark Parakeet vs Whisper (RAM/VRAM, RTF, WER, tirones y score de eficiencia) |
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

## Datos locales

La configuración (`subtitulos_config.json`), los logs y los SRT generados no
se versionan. Hay un `app/subtitulos_config.json.example` como referencia.
