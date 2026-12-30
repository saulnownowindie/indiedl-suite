"""Forced alignment local con MMS (ONNX int8) para afinar timestamps.

Port directo del algoritmo de `tmoroney/auto-subs`
(AutoSubs-App/src-tauri/crates/transcription-engine/src/align.rs), adaptado
a las palabras que ya usa el pipeline de subtitulación.

La idea es que el texto ya corregido (el que manda el guion) se alinea contra
el audio real: CTC con un token `star` delante de cada palabra permite que
cualquier palabra, incluso una que el ASR omitió, reciba tiempos reales.

El modelo es externo y opcional. Si falta, no hay onnxruntime o el alineamiento
falla, se devuelven las palabras originales sin tocar: nunca empeora un SRT.
"""

from __future__ import annotations

import json
import math
import os
import unicodedata
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000
RATIO = 320  # producto de conv_stride (5 * 2^6)
FRAME_SEC = RATIO / SAMPLE_RATE  # 0.02 s por frame
WINDOW_SAMPLES = 30 * SAMPLE_RATE
CONTEXT_SAMPLES = 2 * SAMPLE_RATE
CLASES = 31  # vocab del modelo (sin contar el token sintético `star`)
MAX_DP_BYTES = 512 * 1024 * 1024
# Correcciones hasta 0.8 s respecto al tiempo original: cubre derivas
# menores sin dejar que el MMS salte a otro segmento del audio.
VENTANA_ALINEACION_S = 0.8

_XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
RUTA_MODELO_POR_DEFECTO = _XDG_DATA / "Subs-Now" / "models" / "mms-forced-aligner"


# ────────────────────────────────────────────────────────────
# TEXTO → TARGETS CTC
# ────────────────────────────────────────────────────────────


def normalizar_palabra(texto, vocab, star_id):
    """Convierte una palabra en IDs del vocab. Equivale a normalize_text_unit + filter_romanized.

    Para español no hace falta uroman (el modelo ya usa alfabeto latino):
    NFKC, minúsculas, sin marcas diacríticas y puntuación como espacio.
    Los dígitos y cualquier carácter fuera del vocab se mapcan a `star`.
    """
    # NFKD separa la letra de su tilde; así 'á' se convierte en 'a' y no
    # se pierde como carácter fuera del vocab.
    t = unicodedata.normalize("NFKD", str(texto or "")).lower()
    t = t.translate(
        {
            0x2018: "'",
            0x2019: "'",
            0x201B: "'",
            0x02BC: "'",
            0x200B: "",
            0x200C: "",
            0x200D: "",
            0x200E: "",
            0x200F: "",
            0x202A: "",
            0x202C: "",
            0x0640: "",
        }
    )
    salida = []
    for ch in t:
        if unicodedata.category(ch).startswith("M"):
            continue
        if ch == "'":
            salida.append("'")
        elif ch.isascii() and ch.isalpha():
            salida.append(ch)
        elif ch.isdigit():
            salida.append("#")  # se transforma en star más abajo
        else:
            salida.append(" ")
    plano = "".join(salida)
    ids = []
    for ch in plano.split():
        for c in ch:
            if c == "#":
                ids.append(star_id)
            elif c in vocab:
                ids.append(vocab[c])
            else:
                ids.append(star_id)
    return ids or [star_id]


def preparar_texto(palabras, vocab, star_id):
    """Devuelve (targets, rangos) con un `star` delante de cada palabra.

    `rangos[i]` es el slice de `targets` que pertenece a la palabra i, sin el
    star: el star es un separador, no parte de la palabra. Si se incluyera, el
    inicio se arrastraría al silencio anterior y la confianza se infla.
    """
    targets, rangos, tokens = [], [], []
    for palabra in palabras:
        texto = palabra[0] if isinstance(palabra, (list, tuple)) else palabra
        ids = normalizar_palabra(texto, vocab, star_id)
        ini = len(targets)
        targets.append(star_id)
        targets.extend(ids)
        rangos.append((ini + 1, len(targets)))
        tokens.append(ids)
    return targets, rangos, tokens


# ────────────────────────────────────────────────────────────
# AUDIO → EMISIONES
# ────────────────────────────────────────────────────────────


def normalizar_muestras(samples):
    """i16 → float32 centrado y normalizado ( igual que normalize_samples )."""
    x = np.asarray(samples, dtype=np.float32) / 32768.0
    if x.size == 0:
        return x
    media = float(np.mean(x.astype(np.float64)))
    varianza = float(np.mean((x.astype(np.float64) - media) ** 2))
    return ((x - media) / math.sqrt(varianza + 1e-7)).astype(np.float32)


def log_softmax(x):
    m = np.max(x, axis=1, keepdims=True)
    return x - m - np.log(np.sum(np.exp(x - m), axis=1, keepdims=True))


def _ejecutar_chunk(sesion, chunk, star_id):
    nombre = "input_values"
    salidas = [s.name for s in sesion.get_outputs()]
    salida = next(
        (n for n in salidas if n in ("logits", "output_0")),
        salidas[0] if salidas else None,
    )
    if not salida:
        raise ValueError("el modelo no tiene salidas")
    logits = sesion.run([salida], {nombre: chunk[None, :].astype(np.float32)})[0]
    if logits.ndim == 3 and logits.shape[0] == 1:
        logits = logits[0]
    if logits.ndim != 2 or logits.shape[1] != CLASES:
        raise ValueError(f"logits con forma inesperada {logits.shape}")
    if not np.isfinite(logits).all():
        raise ValueError("logits no finitos")
    # `star` no tiene columna propia en el modelo: se agrega con log-prob 0
    # (= probabilidad 1), tal cual hace augment_log_probs en el repo.
    emisiones = np.zeros((logits.shape[0], CLASES + 1), dtype=np.float32)
    emisiones[:, :CLASES] = log_softmax(logits.astype(np.float32))
    return emisiones


def generar_emisiones(samples, sesion, star_id=CLASES):
    """Emisiones [T, 32] con la columna `star` sintética al final."""
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size == 0:
        raise ValueError("audio vacío")
    if not np.isfinite(samples).all():
        raise ValueError("audio con muestras no finitas")

    if samples.size >= WINDOW_SAMPLES:
        ventanas = math.ceil(samples.size / WINDOW_SAMPLES)
        extension = ventanas * WINDOW_SAMPLES - samples.size
        relleno = np.zeros(
            ventanas * WINDOW_SAMPLES + 2 * CONTEXT_SAMPLES, dtype=np.float32
        )
        relleno[CONTEXT_SAMPLES : CONTEXT_SAMPLES + samples.size] = samples
        trozos, marco_ctx = [], CONTEXT_SAMPLES // RATIO
        marco_ventana = WINDOW_SAMPLES // RATIO
        for i in range(ventanas):
            ini = i * WINDOW_SAMPLES
            chunk = relleno[ini : ini + WINDOW_SAMPLES + 2 * CONTEXT_SAMPLES]
            logits = _ejecutar_chunk(sesion, chunk, star_id)
            if logits.shape[0] < marco_ctx + marco_ventana:
                raise ValueError("el modelo devolvió menos frames de lo esperado")
            trozos.append(logits[marco_ctx : marco_ctx + marco_ventana])
        emisiones = np.concatenate(trozos, axis=0)
        if extension:
            recorte = math.ceil(extension / RATIO)
            emisiones = emisiones[: max(0, emisiones.shape[0] - recorte)]
    else:
        emisiones = _ejecutar_chunk(sesion, samples, star_id)
    if emisiones.size == 0:
        raise ValueError("no se generaron frames")
    return emisiones.astype(np.float32)


# ────────────────────────────────────────────────────────────
# CTC FORCED ALIGNMENT
# ────────────────────────────────────────────────────────────


def forced_align(probs, targets, blank):
    """Alinea targets a frames con CTC DP. Devuelve (labels, scores)."""
    probs = np.asarray(probs, dtype=np.float32)
    frames, clases = probs.shape
    if frames == 0 or clases == 0 or not targets:
        raise ValueError("emisiones o targets vacíos")
    if not np.isfinite(probs).all():
        raise ValueError("emisiones no finitas")
    if blank >= clases or any(t >= clases or t == blank for t in targets):
        raise ValueError("target o blank fuera de rango")
    repetidos = sum(1 for a, b in zip(targets, targets[1:]) if a == b)
    if frames < len(targets) + repetidos:
        raise ValueError(
            f"{frames} frames no alcanzan para {len(targets)} targets "
            f"con {repetidos} repeticiones"
        )
    n = len(targets)
    estados = 2 * n + 1
    if frames * estados > MAX_DP_BYTES:
        raise ValueError("la matriz de alineamiento supera el límite de memoria")

    indices = np.arange(estados)
    tgt_arr = np.asarray(targets, dtype=np.int64)
    etiquetas = np.where(
        indices % 2 == 0, blank, tgt_arr[np.minimum(indices // 2, n - 1)]
    )
    salto2 = (indices % 2 == 1) & (indices >= 2)
    tgt = np.asarray(targets, dtype=np.int64)
    idx2 = indices[2:]
    pos2 = np.minimum(idx2 // 2, n - 1)
    salto2[2:] &= tgt[pos2 - 1] != tgt[pos2]

    anterior = np.full(estados, -np.inf, dtype=np.float32)
    anterior[0] = probs[0, blank]
    if estados > 1:
        anterior[1] = probs[0, targets[0]]
    actual = np.full(estados, -np.inf, dtype=np.float32)
    backtrace = np.full((frames, estados), 255, dtype=np.uint8)

    prev1 = np.full(estados, -np.inf, dtype=np.float32)
    prev1[1:] = anterior[:-1]
    prev2 = np.full(estados, -np.inf, dtype=np.float32)
    prev2[2:] = anterior[:-2]

    for f in range(1, frames):
        actual.fill(-np.inf)
        tope = min(2 * f + 1, estados - 1)
        mejor = anterior.copy()
        paso = np.zeros(estados, dtype=np.uint8)
        m1 = prev1 > mejor
        mejor = np.where(m1, prev1, mejor)
        paso = np.where(m1, 1, paso)
        m2 = salto2 & (prev2 > mejor)
        mejor = np.where(m2, prev2, mejor)
        paso = np.where(m2, 2, paso)
        actual[: tope + 1] = mejor[: tope + 1] + probs[f, etiquetas[: tope + 1]]
        backtrace[f, : tope + 1] = paso[: tope + 1]
        anterior, actual = actual, anterior
        if f < frames - 1:
            prev1[1:] = anterior[:-1]
            prev1[0] = -np.inf
            prev2[2:] = anterior[:-2]
            prev2[:2] = -np.inf

    # En empate, la referencia (align.rs:512) prefiere el último TOKEN,
    # no el blank: así se conserva mejor el final de la última palabra.
    estado = (
        estados - 2 if anterior[estados - 2] >= anterior[estados - 1] else estados - 1
    )
    if not np.isfinite(anterior[estado]):
        raise ValueError("no existe una ruta CTC válida")
    etiquetas_out = np.empty(frames, dtype=np.int64)
    puntajes = np.empty(frames, dtype=np.float32)
    for f in range(frames - 1, -1, -1):
        etiquetas_out[f] = etiquetas[estado]
        puntajes[f] = probs[f, etiquetas[estado]]
        if f > 0:
            paso = int(backtrace[f, estado])
            if paso == 255 or paso > estado:
                raise ValueError("backtrace CTC inválido")
            estado -= paso
    if estado > 1:
        raise ValueError("el backtrace no llegó a un estado inicial")
    return etiquetas_out, puntajes


def merge_repeats(labels, scores):
    """Agrupa frames consecutivos con la misma etiqueta."""
    segments = []
    ini = 0
    while ini < len(labels):
        fin = ini + 1
        while fin < len(labels) and labels[fin] == labels[ini]:
            fin += 1
        segments.append(
            {
                "label": int(labels[ini]),
                "start": ini,
                "end": fin,
                "score": float(np.mean(scores[ini:fin])),
            }
        )
        ini = fin
    return segments


def get_spans(targets, segments, blank):
    """Frame spans por target, extendidos hasta la mitad de los blanks vecinos."""
    indices, i = [], 0
    for k, seg in enumerate(segments):
        if seg["label"] == blank:
            continue
        if i >= len(targets) or seg["label"] != targets[i]:
            raise ValueError("la ruta CTC no coincide con los targets")
        indices.append(k)
        i += 1
    if i != len(targets):
        raise ValueError("faltan targets en la ruta CTC")

    spans = []
    for n, k in enumerate(indices):
        seg = segments[k]
        start, end = seg["start"], seg["end"]
        peso = seg["score"] * (seg["end"] - seg["start"])
        frames_score = seg["end"] - seg["start"]
        if k > 0 and segments[k - 1]["label"] == blank:
            previo = segments[k - 1]
            if n == 0:
                # No se estira la primera palabra hasta el inicio del audio:
                # con una intro instrumental eso le asignaría 30 s a la
                # primera palabra. Solo se admite un pequeño margen.
                inicio = start
            else:
                medio = (previo["start"] + previo["end"]) // 2
                # Máximo 0.2 s hacia la izquierda, sin pasar del inicio del
                # silencio anterior ni de la palabra.
                limite = max(previo["start"], start - 0.20 / FRAME_SEC)
                inicio = max(limite, min(medio, start))
            if inicio < start:
                peso += previo["score"] * (start - inicio)
                frames_score += start - inicio
                start = inicio
        if k + 1 < len(segments) and segments[k + 1]["label"] == blank:
            siguiente = segments[k + 1]
            if n + 1 == len(targets):
                # Igual con la última palabra: no se estira hasta el final
                # del audio (fin de canción, silencio, outro).
                fin = end
            else:
                medio = (siguiente["start"] + siguiente["end"]) // 2
                limite = min(siguiente["end"], end + 0.20 / FRAME_SEC)
                fin = min(limite, max(medio, end))
            if fin > end:
                peso += siguiente["score"] * (fin - end)
                frames_score += fin - end
                end = fin
        spans.append((start, end, float(peso / max(1, frames_score))))
    return spans


# ────────────────────────────────────────────────────────────
# API PRINCIPAL
# ────────────────────────────────────────────────────────────


def cargar_modelo(ruta=None):
    """Carga el modelo. Importa onnxruntime solo cuando se usa."""
    import onnxruntime as ort

    ruta = Path(ruta) if ruta else RUTA_MODELO_POR_DEFECTO
    vocab = json.loads((ruta / "vocab.json").read_text(encoding="utf-8"))
    vocab = {k.lower(): int(v) for k, v in vocab.items()}
    blank = vocab["<blank>"]
    if (
        len(vocab) != CLASES
        or sorted(vocab.values()) != list(range(CLASES))
        or blank >= CLASES
    ):
        raise ValueError("vocab MMS inesperado: se requieren 31 IDs contiguos 0..30")
    star = len(vocab)
    config = json.loads((ruta / "config.json").read_text(encoding="utf-8"))
    ratio = int(
        config.get("inputs_to_logits_ratio") or math.prod(config["conv_stride"])
    )
    pre = json.loads((ruta / "preprocessor_config.json").read_text(encoding="utf-8"))
    if (
        ratio != RATIO
        or pre.get("sampling_rate") != SAMPLE_RATE
        or not pre.get("do_normalize")
    ):
        raise ValueError("el modelo no es el MMS forced-aligner esperado")
    opciones = ort.SessionOptions()
    opciones.intra_op_num_threads = os.cpu_count() or 1
    try:
        sesion = ort.InferenceSession(
            str(ruta / "onnx" / "model_int8.onnx"),
            opciones,
            providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        )
    except Exception:
        sesion = ort.InferenceSession(
            str(ruta / "onnx" / "model_int8.onnx"),
            opciones,
            providers=["CPUExecutionProvider"],
        )
    return sesion, vocab, blank, star


def modelo_disponible(ruta=None):
    ruta = Path(ruta) if ruta else RUTA_MODELO_POR_DEFECTO
    return all(
        (ruta / rel).exists()
        for rel in (
            "vocab.json",
            "config.json",
            "preprocessor_config.json",
            "onnx/model_int8.onnx",
        )
    )


def muestras_de_segs(segs, carga_wav):
    """Construye un array 16 kHz en tiempo de timeline a partir de los segmentos."""
    trozos = []
    for wav, t0 in segs:
        x = np.asarray(carga_wav(wav), dtype=np.float32)
        trozos.append((float(t0), x))
    if not trozos:
        raise ValueError("no hay segmentos de audio")
    fin = max(t0 + len(x) / SAMPLE_RATE for t0, x in trozos)
    total = int(math.ceil(fin * SAMPLE_RATE))
    out = np.zeros(total, dtype=np.float32)
    for t0, x in trozos:
        ini = int(round(t0 * SAMPLE_RATE))
        ini = max(0, min(ini, total - 1))
        n = min(len(x), total - ini)
        if n > 0:
            # Sumar, nunca np.maximum contra un baseline de ceros: eso
            # rectificaría la media onda y deformaría el waveform.
            out[ini : ini + n] += x[:n]
    return out


def alinear_palabras(palabras, samples, ruta_modelo=None, progreso=None):
    """Alinea `palabras` ([texto, ini, fin, grupo]) contra `samples` (i16 o float).

    Devuelve (palabras_alineadas, informacion). Si algo falla, devuelve
    (None, motivo) y el llamador conserva los timestamps originales.
    """
    if not palabras:
        return None, "sin palabras para alinear"
    if not modelo_disponible(ruta_modelo):
        return None, (
            f"falta el modelo MMS en {ruta_modelo or RUTA_MODELO_POR_DEFECTO}"
        )
    try:
        sesion, vocab, blank, star = cargar_modelo(ruta_modelo)
        if progreso:
            progreso(92, "Alineando palabras con el audio (MMS)…")
        muestras = np.asarray(samples, dtype=np.float32)
        # Tanto i16 como los float de cargar_wav pasan por la misma
        # normalización media/varianza que el aligner de AutoSubs.
        if muestras.size:
            muestras = normalizar_muestras(
                muestras if np.max(np.abs(muestras)) > 1.5 else muestras * 32768.0
            )
        emisiones = generar_emisiones(muestras, sesion, star)
        targets, rangos, _ = preparar_texto(palabras, vocab, star)
        etiquetas, puntajes = forced_align(emisiones, targets, blank)
        segmentos = merge_repeats(etiquetas, puntajes)
        spans = get_spans(targets, segmentos, blank)
        if len(spans) != len(targets):
            return None, f"spans {len(spans)} != targets {len(targets)}"

        duracion = len(muestras) / SAMPLE_RATE
        dur_f = duracion / FRAME_SEC
        originales = [(float(p[1]), float(p[2])) for p in palabras]
        crudas = []
        for idx, (ai, bi) in enumerate(rangos):
            seleccion = spans[ai:bi]
            if not seleccion:
                return None, "una palabra quedó sin spans"
            a = min(s[0] for s in seleccion)
            b = max(s[1] for s in seleccion)
            score = sum(s[2] for s in seleccion) / len(seleccion)
            confianza = math.exp(max(-50.0, min(0.0, score)))
            s_orig, e_orig = originales[idx]
            d_orig = max(0.0, e_orig - s_orig)
            max_dur_f = max(1.5, d_orig * 3.0) / FRAME_SEC
            dentro_ventana = (
                a >= s_orig / FRAME_SEC - VENTANA_ALINEACION_S / FRAME_SEC - 1e-6
                and a <= s_orig / FRAME_SEC + VENTANA_ALINEACION_S / FRAME_SEC + 1e-6
                and b <= e_orig / FRAME_SEC + VENTANA_ALINEACION_S / FRAME_SEC + 1e-6
            )
            plausibile = (
                confianza >= 0.20
                and dentro_ventana
                and (b - a) <= max_dur_f
                and b > a + 0.02 / FRAME_SEC
            )
            crudas.append([a, b, confianza, plausibile, s_orig / FRAME_SEC, e_orig / FRAME_SEC])

        salida = []
        confianzas_mant = []
        descartadas = 0
        ultimo_fin = 0.0
        for idx, (a, b, confianza, plausibile, s_orig_f, e_orig_f) in enumerate(crudas):
            if idx > 0:
                a = max(a, crudas[idx - 1][1] + 0.02 / FRAME_SEC)
            if idx + 1 < len(crudas):
                b = min(b, crudas[idx + 1][0] - 0.02 / FRAME_SEC)
            if (
                a < s_orig_f - VENTANA_ALINEACION_S / FRAME_SEC - 1e-6
                or a > s_orig_f + VENTANA_ALINEACION_S / FRAME_SEC + 1e-6
                or b > e_orig_f + VENTANA_ALINEACION_S / FRAME_SEC + 1e-6
            ):
                a, b = s_orig_f, e_orig_f
                confianza = 0.0
                plausibile = True
                descartadas += 1
            if not plausibile or b <= a:
                a, b = s_orig_f, e_orig_f
                confianza = 0.0
                descartadas += 1
            a = max(0.0, a)
            b = min(dur_f, b)
            if b <= a:
                a = max(0.0, min(s_orig_f, dur_f - 0.02 / FRAME_SEC))
                b = min(dur_f, max(e_orig_f, a + 0.02 / FRAME_SEC))
            if a < ultimo_fin:
                a = ultimo_fin
                b = max(b, a + 0.02 / FRAME_SEC)
            if b > dur_f:
                b = dur_f
                a = max(0.0, b - 0.02 / FRAME_SEC)
            ultimo_fin = b
            nueva = list(palabras[idx])
            nueva[1] = round(a * FRAME_SEC, 3)
            nueva[2] = round(b * FRAME_SEC, 3)
            salida.append(nueva)
            if confianza > 0.0:
                confianzas_mant.append(confianza)
        media = sum(confianzas_mant) / len(confianzas_mant) if confianzas_mant else 0.0
        if not confianzas_mant or media < 0.5:
            # El CTC fuerza el guion incluso sobre ruido: mejor conservar los
            # tiempos originales que reemplazarlos por otros inventados.
            return (
                None,
                f"confianza baja ({media:.3f}); se conservan los tiempos originales",
            )
        return salida, (
            f"{len(salida)} palabras alineadas · confianza media {media:.3f} "
            f"· {len(emisiones)} frames"
            + (f" · {descartadas} conservadas por sospechosas" if descartadas else "")
        )
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"
