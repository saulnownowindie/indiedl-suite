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
| `cortes.srt` | Texto **oído** en la toma elegida, con tiempos del ASR (el guion solo corrige forma) |
| `cortes.csv` | Entrada/salida/duración/texto por corte (para importar en Resolve) |
| `cortes.json` | Igual que el CSV, en JSON |
| `seleccion.json` | Índices de palabras del ASR elegidas |
| `informe.txt` | Estadísticas y, si se pasa `--ref`, comparación con el corte manual |

## Cómo decide

1. **Alineación DP global** de todas las palabras del guion contra toda la
   transcripción (`align.py`). No hay ventanas ni heurísticas por frase.
2. Por defecto, entre tomas repetidas gana la **última** (bonus `tarde * j`).
   Esto es útil para ensayos, pero **no siempre coincide con la toma real**.
3. **`--calidad` (recomendado)** cambia el criterio: mide nivel (RMS), ritmo
   (palabras por segundo) y pausas. Una lectura corrida se detecta porque no
   tiene pausa antes ni después y el ritmo es parejo; la toma real arranca
   después de una pausa. `ajustar_tomas()` reasigna cada frase —o cada salto
   del alineador— a una ventana contigua del crudo con mejor puntaje, así que
   no se mezclan dos tomas dentro de la misma frase. En el proyecto Cuarteto
   esto corrigió «y ya en 1994…», que el corte manual toma de la segunda
   ocurrencia (130,02 s) y no de la primera (121,55 s).
4. `--volumen` es una variante más simple: sólo añade el RMS por palabra para
   favorecer la toma mejor grabada.
5. Los cortes caen donde hay pausa > `--gap` (0.40 s) o al terminar una frase
   con pausa > `--fin-gap` (0.12 s), con margen `--pre`/`--post`.

## Validación en los proyectos del 18/11

Comparando la secuencia seleccionada contra los SRT de los cortes manuales:

| Proyecto | Coincidencia | WER |
| --- | --- | --- |
| Cuarteto | 96,9 % | 3,1 % |
| URSS | 98,8 % | 1,2 % |

El texto final sale de **lo que se oyó en la toma elegida**: el guion solo
corrige la forma (ortografía, nombres, números y errores del ASR como `noz` o
`sovietica`), pero nunca aporta palabras que no se dijeron ni borra
improvisaciones. Por eso la coincidencia ya no se mide solo por WER: un guion
dicho distinto debe reflejarse en el SRT.

Nota: el flujo manual del usuario aplica después una compresión de tiempo de
~1,33x en Resolve. Eso no es parte del auto-corte: los puntos de corte están
en tiempo de la grabación cruda.
