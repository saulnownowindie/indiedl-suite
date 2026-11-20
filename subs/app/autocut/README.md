# Auto-corte (`subs/app/autocut`)

Genera los cortes base siguiendo el guion, con la regla del proyecto:

> **El audio manda en los tiempos; el guion manda en el texto**
> (nombres propios, siglas, números, ortografía, claquetas y palabras de enlace).

No importa DaVinci Resolve ni tkinter: se puede usar desde cualquier Python
con `numpy` y `ffmpeg`.

## Flujo

```bash
cd subs/app

# 1) Transcribir la grabación cruda (faster-whisper, GPU)
python -m autocut.transcribir --wav grabacion.wav --salida words.json

# 2) Auto-cortar usando el guion (SRT con el texto correcto)
python -m autocut \
  --wav grabacion.wav --words words.json \
  --guion guion.srt --salida Cortes-Auto/proyecto \
  --ref corte_manual.srt        # opcional: informe WER
```

## Salidas

| Archivo | Contenido |
| --- | --- |
| `cortes.srt` | Texto del **guion** con tiempos del **ASR** |
| `cortes.csv` | Entrada/salida/duración/texto por corte (para importar en Resolve) |
| `cortes.json` | Igual que el CSV, en JSON |
| `seleccion.json` | Índices de palabras del ASR elegidas |
| `informe.txt` | Estadísticas y, si se pasa `--ref`, comparación con el corte manual |

## Cómo decide

1. **Alineación DP global** de todas las palabras del guion contra toda la
   transcripción (`align.py`). No hay ventanas ni heurísticas por frase.
2. Entre tomas repetidas gana la **última**: un bonus `tarde * j` creciente
   con el índice del ASR. Es la regla del usuario, sin casos especiales.
3. `--volumen` añade el RMS por palabra para favorecer la toma mejor grabada
   (descarta lecturas en bajo nivel).
4. Los cortes caen donde hay pausa > `--gap` (0.40 s) o al terminar una frase
   con pausa > `--fin-gap` (0.12 s), con margen `--pre`/`--post`.

## Validación en los proyectos del 18/11

Comparando la secuencia seleccionada contra los SRT de los cortes manuales:

| Proyecto | Coincidencia | WER |
| --- | --- | --- |
| Cuarteto | 96,9 % | 3,1 % |
| URSS | 98,8 % | 1,2 % |

El 100 % del texto final se consigue porque la salida usa las palabras del
guion: las diferencias residuales del ASR (`noz`, `40`, `90`, `7`, `8`,
`sovietica`) desaparecen sin alterar ningún punto de corte.

Nota: el flujo manual del usuario aplica después una compresión de tiempo de
~1,33x en Resolve. Eso no es parte del auto-corte: los puntos de corte están
en tiempo de la grabación cruda.
