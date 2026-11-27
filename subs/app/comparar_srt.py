"""
Comparador de SRT: generado vs. corregido a mano.

Uso:
    python comparar_srt.py generado.srt corregido.srt \
        --html informe.html --json metricas.json --txt resumen.txt

También se puede importar:
    from comparar_srt import comparar, parsear_srt, informe_html

Sin dependencias externas (solo stdlib). Multiplataforma.

Qué mide
--------
* WER / CER / precisión / recall sobre el flujo de palabras normalizado
  (minúsculas, sin tildes, sin puntuación), con alineación de Levenshtein
  y backtrace para saber qué palabras se sustituyeron, borraron o insertaron.
* Desvíos de tiempo por PALABRA, no por bloque: reparte el intervalo de cada
  cue entre sus palabras según su longitud. Así se puede comparar un SRT
  generado por frases contra un SRT corregido palabra por palabra.
* Cobertura, huecos, solapes, duraciones y caracteres por segundo.
* Recomendaciones concretas de ajuste para Parakeet / Whisper.

La segmentación distinta NO invalida la comparación de texto: se compara el
flujo de palabras completo. En tiempos, las cues con varias palabras se
reparten de forma proporcional (se indica en el informe).
"""

from __future__ import annotations

import argparse
import html as _html
import json
import math
import re
import statistics
import sys
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

__all__ = [
    "parsear_srt",
    "comparar",
    "informe_html",
    "informe_txt",
    "normalizar",
    "alinear",
    "escribir_srt",
    "paquete_correcciones",
    "informe_pack",
    "aplicar_pack",
    "aplicar_offset",
]

_RE_TIEMPO = re.compile(
    r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_RE_ETIQUETA = re.compile(r"<[^>]*>")


def _segundos(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def tc(t):
    ms = int(round(max(0.0, float(t)) * 1000))
    return (
        f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    )


def limpiar_markup(texto):
    """Quita <b>/<i>/<font>/marcado tipo Resolve y deshace entidades HTML."""
    return _html.unescape(_RE_ETIQUETA.sub("", str(texto or "")))


def parsear_srt(origen):
    """Devuelve [{'n', 'start', 'end', 'texto'}].

    Acepta ruta, texto crudo o iterable de líneas. Tolera BOM, CRLF, índices
    ausentes, cues sin número, líneas en blanco dentro del texto y timecodes
    con coma o punto.
    """
    if isinstance(origen, Path) or (
        isinstance(origen, str) and "\n" not in origen and len(origen) < 4096
    ):
        try:
            p = Path(origen)
            if p.is_file():
                origen = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            pass
    texto = origen if isinstance(origen, str) else "\n".join(origen)
    texto = texto.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lineas = texto.split("\n")

    cues = []
    i = 0
    while i < len(lineas):
        m = _RE_TIEMPO.search(lineas[i])
        if not m:
            i += 1
            continue
        start = _segundos(*m.group(1, 2, 3, 4))
        end = _segundos(*m.group(5, 6, 7, 8))
        i += 1
        partes = []
        while i < len(lineas) and lineas[i].strip() != "":
            if _RE_TIEMPO.search(lineas[i]):
                break
            # Un número solo es índice de la cue siguiente si va seguido de un
            # timecode; si no, es texto (p. ej. el subtítulo "11").
            if (
                re.fullmatch(r"\d+", lineas[i].strip())
                and i + 1 < len(lineas)
                and _RE_TIEMPO.search(lineas[i + 1])
            ):
                break
            partes.append(lineas[i].strip())
            i += 1
        crudo = "\n".join(partes).strip()
        if crudo:
            cues.append(
                {
                    "n": len(cues) + 1,
                    "start": start,
                    "end": max(end, start),
                    "texto": limpiar_markup(crudo.replace("\n", " ")),
                }
            )
    return cues


def escribir_srt(cues, ruta, negrita=False):
    partes = []
    for n, c in enumerate(cues, 1):
        texto = str(c["texto"]).strip()
        if negrita:
            texto = f"<b>{texto}</b>"
        partes.append(f"{n}\n{tc(c['start'])} --> {tc(c['end'])}\n{texto}\n\n")
    Path(ruta).write_text("".join(partes), encoding="utf-8")
    return str(ruta)


def normalizar(texto, mantener_puntuacion=False):
    t = unicodedata.normalize("NFKD", limpiar_markup(texto))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.lower().replace("\u2019", "'").replace("\u2018", "'")
    if not mantener_puntuacion:
        t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    t = t.replace("_", " ")
    return re.sub(r"\s+", " ", t).strip()


def alinear(ref, hip):
    """Levenshtein con backtrace. Devuelve (S, D, I, ops).

    ops = [('igual'|'sust'|'borra'|'inserta', i_ref|None, i_hip|None), ...]
    """
    n, m = len(ref), len(hip)
    if n == 0:
        return 0, 0, m, [("inserta", None, j) for j in range(m)]
    if m == 0:
        return 0, n, 0, [("borra", i, None) for i in range(n)]
    # Memoria O(min(n,m)) para el coste, pero necesitamos backtrace completo.
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    padre = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
        padre[i][0] = "borra"
    for j in range(1, m + 1):
        dp[0][j] = j
        padre[0][j] = "inserta"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            coste = 0 if ref[i - 1] == hip[j - 1] else 1
            opciones = (
                (dp[i - 1][j] + 1, "borra"),
                (dp[i][j - 1] + 1, "inserta"),
                (dp[i - 1][j - 1] + coste, "sust" if coste else "igual"),
            )
            mejor, mov = min(opciones, key=lambda x: x[0])
            dp[i][j], padre[i][j] = mejor, mov
    i, j, ops = n, m, []
    while i > 0 or j > 0:
        mov = padre[i][j]
        if mov == "igual" or mov == "sust":
            ops.append((mov, i - 1, j - 1))
            i -= 1
            j -= 1
        elif mov == "borra":
            ops.append(("borra", i - 1, None))
            i -= 1
        else:
            ops.append(("inserta", None, j - 1))
            j -= 1
    ops.reverse()
    s = sum(1 for o in ops if o[0] == "sust")
    d = sum(1 for o in ops if o[0] == "borra")
    ins = sum(1 for o in ops if o[0] == "inserta")
    return s, d, ins, ops


def _palabras_con_tiempo(cues, mantener_puntuacion=False):
    """Expande cada cue a palabras con su subintervalo proporcional."""
    out = []
    for c in cues:
        texto = normalizar(c["texto"], mantener_puntuacion)
        palabras = texto.split()
        if not palabras:
            continue
        dur = max(0.0, c["end"] - c["start"])
        pesos = [max(1, len(p)) for p in palabras]
        total = sum(pesos)
        t = c["start"]
        for p, w in zip(palabras, pesos):
            paso = dur * w / total
            out.append(
                {"w": p, "start": t, "end": t + paso, "dur": paso, "cue": c["n"]}
            )
            t += paso
    return out


def _pct(valores, q):
    if not valores:
        return 0.0
    v = sorted(valores)
    k = min(len(v) - 1, max(0, int(math.ceil(q * len(v))) - 1))
    return v[k]


def _estadisticas_tiempo(ref_w, hip_w, ops):
    d_ini, d_fin, d_dur, d_abs = [], [], [], []
    pares = []
    for op, i, j in ops:
        if op not in ("igual", "sust") or i is None or j is None:
            continue
        r, h = ref_w[i], hip_w[j]
        di = h["start"] - r["start"]
        df = h["end"] - r["end"]
        dd = h["dur"] - r["dur"]
        d_ini.append(di)
        d_fin.append(df)
        d_dur.append(dd)
        d_abs.append(abs(di))
        pares.append(
            {
                "ref": r["w"],
                "hip": h["w"],
                "op": op,
                "t": r["start"],
                "d_inicio": round(di, 3),
                "d_fin": round(df, 3),
            }
        )
    sesgo = statistics.fmean(d_ini) if d_ini else 0.0
    # La MEDIANA (no la media) es robusta frente a palabras muy desplazadas.
    # correccion_generado_s es lo que hay que SUMARLE al SRT generado para
    # que sus inicios cuadren con la referencia.
    correccion = -statistics.median(d_ini) if d_ini else 0.0
    # La mediana es robusta, pero si el desfase no es constante conviene
    # también el offset que minimiza el error absoluto medio. Se busca en una
    # grilla de 10 ms entre -0,4 s y +0,4 s (coste despreciable: ~80*N).
    mejor_mae, mejor_off = float("inf"), 0.0
    if d_ini:
        for paso in range(-40, 41):
            off = paso / 100.0
            mae = statistics.fmean(abs(x + off) for x in d_ini)
            if mae < mejor_mae:
                mejor_mae, mejor_off = mae, off
    # Deriva: si el desfase crece con el tiempo, un offset fijo no basta.
    # Regresión lineal de (tiempo, d_inicio) sobre las palabras coincidentes.
    # La corrección es -d, así que la deriva a sumar al final es -pendiente.
    pendiente = 0.0
    t_span = 0.0
    offset_lineal = 0.0
    if len(pares) >= 5:
        xs = [p["t"] for p in pares]
        ys = [p["d_inicio"] for p in pares]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        den = sum((x - mx) ** 2 for x in xs)
        if den > 0:
            pendiente = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
            t_span = max(xs) - min(xs)
            offset_lineal = -(my - pendiente * mx)
    return {
        "pares": len(pares),
        "correccion_generado_s": round(correccion, 4),
        "correccion_mae_s": round(mejor_off, 4),
        "deriva_s": round(-pendiente * t_span, 4),
        "offset_lineal_s": round(offset_lineal, 4),
        "mae_tras_correccion_s": round(mejor_mae, 4) if d_ini else 0.0,
        "sesgo_inicio_s": round(sesgo, 4),
        "mae_inicio_s": round(statistics.fmean(d_abs), 4) if d_abs else 0.0,
        "mediana_inicio_s": round(statistics.median(d_abs), 4) if d_abs else 0.0,
        "p90_inicio_s": round(_pct(d_abs, 0.90), 4),
        "max_inicio_s": round(max(d_abs), 4) if d_abs else 0.0,
        "sesgo_fin_s": round(statistics.fmean(d_fin), 4) if d_fin else 0.0,
        "sesgo_duracion_s": round(statistics.fmean(d_dur), 4) if d_dur else 0.0,
        "fuera_200ms": sum(1 for x in d_abs if x > 0.20),
        "fuera_500ms": sum(1 for x in d_abs if x > 0.50),
        "detalle": pares,
    }


def _forma(cues):
    if not cues:
        return {
            "cues": 0,
            "duracion_total_s": 0.0,
            "cobertura_s": 0.0,
            "cobertura_pct": 0.0,
            "duracion_media_s": 0.0,
            "cps_medio": 0.0,
            "solapes": 0,
            "huecos": [],
            "inicio": 0.0,
            "fin": 0.0,
        }
    orden = sorted(cues, key=lambda c: c["start"])
    inicio = min(c["start"] for c in orden)
    fin = max(c["end"] for c in orden)
    cobertura = 0.0
    ultimo = inicio
    solapes = 0
    huecos = []
    for c in orden:
        if c["start"] < ultimo - 1e-6:
            solapes += 1
        else:
            hueco = c["start"] - ultimo
            if hueco > 0.5:
                huecos.append(
                    {
                        "desde": round(ultimo, 3),
                        "hasta": round(c["start"], 3),
                        "duracion": round(hueco, 3),
                    }
                )
        cobertura += max(0.0, c["end"] - max(c["start"], ultimo))
        ultimo = max(ultimo, c["end"])
    dur_total = max(0.0, fin - inicio)
    durs = [c["end"] - c["start"] for c in orden]
    cps = [len(normalizar(c["texto"])) / max(0.08, d) for c, d in zip(orden, durs)]
    return {
        "cues": len(orden),
        "duracion_total_s": round(dur_total, 3),
        "cobertura_s": round(cobertura, 3),
        "cobertura_pct": round(100 * cobertura / dur_total, 2) if dur_total else 0.0,
        "duracion_media_s": round(statistics.fmean(durs), 3),
        "cps_medio": round(statistics.fmean(cps), 2),
        "solapes": solapes,
        "huecos": huecos,
        "inicio": round(inicio, 3),
        "fin": round(fin, 3),
    }


def _recomendaciones(m):
    r = []
    t = m["tiempos"]
    txt = m["texto"]
    if abs(t["sesgo_inicio_s"]) >= 0.12:
        signo = "+" if t["sesgo_inicio_s"] > 0 else ""
        r.append(
            f"Desplazamiento sistemático de {signo}{t['sesgo_inicio_s']:.3f} s en los inicios. "
            f"Sumar {t['correccion_generado_s']:+.3f} s (mediana) o "
            f"{t['correccion_mae_s']:+.3f} s (mínimo MAE) al SRT generado. "
            "Revisar también el offset (`off = (f_ini - TL_START)/FPS`), el "
            "`speech_pad_ms` del VAD y el mapeo de retime; un valor constante se "
            "corrige de una vez con "
            "`comparar_srt.py generado.srt corregido.srt --aplicar-offset --motor ...`, "
            "no palabra por palabra."
        )
    if t["p90_inicio_s"] >= 0.35 or t["fuera_500ms"] > t["pares"] * 0.1:
        r.append(
            f"p90 del desvío de inicio = {t['p90_inicio_s']:.3f} s y "
            f"{t['fuera_500ms']} palabras pasan de 0,5 s: los timestamps por token "
            "no siguen al audio real. En Parakeet conviene ajustar `paso`/`hueco` en "
            "`_palabras_de_tokens`; en Whisper, revisar `ajustar_a_voz` y `recuperar_huecos`."
        )
    if txt["wer"] >= 0.12:
        r.append(
            f"WER {txt['wer'] * 100:.1f} %: reforzar `hotwords`/glosario con los nombres del guion "
            "y subir el umbral de la corrección conservadora solo si el guion es fiable."
        )
    if txt["ins"] > txt["del"] * 1.5 and txt["ins"] >= 5:
        r.append(
            f"{txt['ins']} inserciones frente a {txt['del']} borrados. Antes de culpar al "
            "VAD, confirmá que el SRT corregido no haya omitido muletillas ('te', 'es', "
            "'que', repeticiones de toma): un subtítulo editado a mano produce "
            "inserciones legítimas y fija un piso de WER que no es error del modelo. "
            "Si además aparece texto inventado sobre música/silencio, subir "
            "`min_speech_duration_ms` del VAD y mantener "
            "`condition_on_previous_text=False` y el filtro de alucinaciones."
        )
    if txt["del"] > txt["ins"] * 1.5 and txt["del"] >= 5:
        r.append(
            f"{txt['del']} borrados frente a {txt['ins']} inserciones: se pierden palabras. "
            "Bajar `min_silence_duration_ms`, revisar `recuperar_huecos` y no cortar cues "
            "demasiado agresivamente en `armar_bloques`."
        )
    if t["sesgo_duracion_s"] <= -0.08:
        r.append(
            f"Las palabras duran {abs(t['sesgo_duracion_s']):.3f} s menos que la referencia: "
            "aumentar el margen mínimo de duración en `armar_bloques` / `_palabras_de_tokens`."
        )
    elif t["sesgo_duracion_s"] >= 0.08:
        r.append(
            f"Las palabras duran {t['sesgo_duracion_s']:.3f} s de más: reducir el `paso` "
            "estimado de tokens y el `0.6 + 0.08*len(texto)` de `armar_bloques`."
        )
    if m["corregido"]["forma"]["cues"] and m["generado"]["forma"]["cues"]:
        ratio = m["generado"]["forma"]["cues"] / m["corregido"]["forma"]["cues"]
        if ratio < 0.6 or ratio > 1.7:
            r.append(
                f"Segmentación muy distinta ({m['generado']['forma']['cues']} cues generadas "
                f"vs {m['corregido']['forma']['cues']} corregidas, ratio {ratio:.2f}). "
                "El texto se comparó por flujo de palabras, pero conviene revisar "
                "`ajustar_ritmo` y el agrupado de frases para que la lectura sea comparable."
            )
    if not r:
        r.append(
            "Sin desvíos sistemáticos claros: el cuello de botella es el modelo, "
            "no el postproceso. Priorizar el motor con mejor WER/RTF del benchmark."
        )
    return r


def comparar(generado, corregido, mantener_puntuacion=False, nombres=None):
    """Compara dos SRT (rutas, texto o listas de cues) y devuelve un dict."""
    g = generado if isinstance(generado, list) else parsear_srt(generado)
    c = corregido if isinstance(corregido, list) else parsear_srt(corregido)
    ref_w = _palabras_con_tiempo(c, mantener_puntuacion)
    hip_w = _palabras_con_tiempo(g, mantener_puntuacion)
    ref = [x["w"] for x in ref_w]
    hip = [x["w"] for x in hip_w]
    s, d, ins, ops = alinear(ref, hip)
    n = len(ref)
    aciertos = n - s - d
    wer = (s + d + ins) / n if n else (1.0 if hip else 0.0)
    precision = aciertos / (aciertos + s + ins) if (aciertos + s + ins) else 0.0
    recall = aciertos / n if n else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    cr = "".join(ref)
    ch = "".join(hip)
    if len(cr) * len(ch) <= 4_000_000:
        cs, cd, ci, _ = alinear(list(cr), list(ch))
        cer = (cs + cd + ci) / len(cr) if cr else (1.0 if ch else 0.0)
    else:
        cer = None  # corpus demasiado grande para la alineación de caracteres

    diffs = []
    for op, i, j in ops:
        diffs.append(
            {
                "op": op,
                "ref": ref[i] if i is not None else "",
                "hip": hip[j] if j is not None else "",
            }
        )

    m = {
        "nombres": nombres
        or {
            "generado": str(generado) if isinstance(generado, str) else "generado",
            "corregido": str(corregido) if isinstance(corregido, str) else "corregido",
        },
        "texto": {
            "palabras_ref": n,
            "palabras_hip": len(hip),
            "sust": s,
            "del": d,
            "ins": ins,
            "aciertos": aciertos,
            "wer": round(wer, 5),
            "cer": round(cer, 5) if cer is not None else None,
            "precision": round(precision, 5),
            "recall": round(recall, 5),
            "f1": round(f1, 5),
        },
        "tiempos": _estadisticas_tiempo(ref_w, hip_w, ops),
        "generado": {"forma": _forma(g), "cues": g},
        "corregido": {"forma": _forma(c), "cues": c},
        "diff": diffs,
        "mantener_puntuacion": bool(mantener_puntuacion),
    }
    m["recomendaciones"] = _recomendaciones(m)
    return m


# ────────────────────────────── informes ──────────────────────────────

_CSS = """
:root{color-scheme:light dark}
*{box-sizing:border-box}
body{font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
 margin:0;padding:28px;background:#f6f7f9;color:#1b1f24}
@media(prefers-color-scheme:dark){body{background:#14171c;color:#e8eaed}
 .card,.lane{background:#1d2128;border-color:#313742}
 table td,table th{border-color:#313742} .muted{color:#9aa4b2} .bar{opacity:.85}}
h1{font-size:22px;margin:0 0 4px} h2{font-size:16px;margin:26px 0 10px}
.muted{color:#6b7280;font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:12px;margin:18px 0}
.card{background:#fff;border:1px solid #e4e7ec;border-radius:12px;padding:14px}
.card b{display:block;font-size:24px;line-height:1.2;margin-bottom:2px}
.card span{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#6b7280}
.win{color:#0a7d3c} @media(prefers-color-scheme:dark){.win{color:#4ade80}}
.warn{color:#b45309} @media(prefers-color-scheme:dark){.warn{color:#fbbf24}}
table{border-collapse:collapse;width:100%;font-size:12px}
td,th{border-bottom:1px solid #e4e7ec;padding:7px 9px;text-align:left;vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#6b7280}
.lane{background:#fff;border:1px solid #e4e7ec;border-radius:10px;padding:10px;margin:8px 0;
 position:relative;overflow-x:auto}
.lane .track{position:relative;height:34px;min-width:640px;margin-top:4px}
.lane .cue{position:absolute;top:2px;height:28px;border-radius:4px;background:#3b82f6;
 color:#fff;font-size:10px;padding:3px 4px;overflow:hidden;white-space:nowrap}
.lane.gen .cue{background:#ef4444}
.ruler{display:flex;justify-content:space-between;font-size:10px;color:#6b7280;min-width:640px}
.diff span{display:inline-block;padding:2px 6px;margin:2px;border-radius:4px;font-size:12px}
.ok{background:#dcfce7;color:#14532d}.sub{background:#fef3c7;color:#78350f}
.del{background:#fee2e2;color:#7f1d1d}.ins{background:#dbeafe;color:#1e3a8a}
@media(prefers-color-scheme:dark){.ok{background:#14532d;color:#bbf7d0}
 .sub{background:#78350f;color:#fde68a}.del{background:#7f1d1d;color:#fecaca}
 .ins{background:#1e3a8a;color:#bfdbfe}}
ul{font-size:13px} li{margin:5px 0}
code{background:#eef1f5;padding:1px 4px;border-radius:3px;font-size:12px}
@media(prefers-color-scheme:dark){code{background:#2a303a}}
"""


def _barra_lane(cues, fin, clase):
    fin = max(fin, 1.0)
    bloques = []
    for c in cues:
        left = 100.0 * c["start"] / fin
        width = max(0.35, 100.0 * (c["end"] - c["start"]) / fin)
        titulo = f"{tc(c['start'])} → {tc(c['end'])}  {c['texto']}"
        bloques.append(
            f'<div class="cue" style="left:{left:.3f}%;width:{width:.3f}%" '
            f'title="{_html.escape(titulo)}">{_html.escape(c["texto"][:28])}</div>'
        )
    marcas = "".join(f"<span>{tc(fin * k / 8)[3:7]}</span>" for k in range(9))
    return (
        f'<div class="lane {clase}"><div class="ruler">{marcas}</div>'
        f'<div class="track">{"".join(bloques)}</div></div>'
    )


def informe_html(m, ruta=None):
    t, x = m["tiempos"], m["texto"]
    fg, fc = m["generado"]["forma"], m["corregido"]["forma"]
    fin = max(fg["fin"], fc["fin"], 1.0)
    dif = "".join(
        f'<span class="{ {"igual": "ok", "sust": "sub", "borra": "del", "inserta": "ins"}[d["op"]] }">'
        f"{_html.escape(d['hip'] or d['ref'])}"
        f"{'→' + _html.escape(d['ref']) if d['op'] == 'sust' else ''}</span>"
        for d in m["diff"]
    )
    recs = "".join(f"<li>{_html.escape(r)}</li>" for r in m["recomendaciones"])
    tabla = "".join(
        f"<tr><td>{k}</td><td>{fg[k]}</td><td>{fc[k]}</td></tr>"
        for k in (
            "cues",
            "duracion_total_s",
            "cobertura_pct",
            "duracion_media_s",
            "cps_medio",
            "solapes",
        )
    )
    doc = f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Comparación de subtítulos</title><style>{_CSS}</style></head><body>
<h1>SRT generado vs. SRT corregido</h1>
<div class="muted">{_html.escape(str(m["nombres"]["generado"]))} &nbsp;vs&nbsp;
{_html.escape(str(m["nombres"]["corregido"]))} · comparación por flujo de palabras,
sin tildes ni puntuación</div>
<div class="grid">
 <div class="card"><b class="{"win" if x["wer"] < 0.1 else "warn"}">{x["wer"] * 100:.1f}%</b><span>WER</span></div>
 <div class="card"><b>{(x["cer"] * 100 if x["cer"] is not None else 0):.1f}%</b><span>CER</span></div>
 <div class="card"><b>{t["sesgo_inicio_s"]:+.3f}s</b><span>sesgo de inicio</span></div>
 <div class="card"><b>{t["p90_inicio_s"]:.3f}s</b><span>p90 |Δinicio|</span></div>
  <div class="card"><b>{t.get("deriva_s", 0.0):+.3f}s</b><span>deriva al final</span></div>
 <div class="card"><b>{x["aciertos"]}/{x["palabras_ref"]}</b><span>palabras exactas</span></div>
 <div class="card"><b>{x["sust"]}/{x["del"]}/{x["ins"]}</b><span>sust / borra / inserta</span></div>
</div>
<h2>Línea de tiempo completa</h2>
<div class="muted">Rojo = generado · Azul = corregido. Cada bloque conserva su posición y duración real.</div>
{_barra_lane(m["generado"]["cues"], fin, "gen")}
{_barra_lane(m["corregido"]["cues"], fin, "ref")}
<h2>Forma de los subtítulos</h2>
<table><tr><th>Métrica</th><th>Generado</th><th>Corregido</th></tr>{tabla}</table>
<div class="muted">Huecos &gt;0,5 s: generado {len(fg["huecos"])} · corregido {len(fc["huecos"])}.
Solapes: generado {fg["solapes"]} · corregido {fc["solapes"]}.</div>
<h2>Diferencias palabra por palabra</h2>
<div class="diff">{dif}</div>
<h2>Diagnóstico y ajustes sugeridos</h2>
<ul>{recs}</ul>
<div class="muted">Desvíos calculados sobre {t["pares"]} pares alineados.
MAE inicio {t["mae_inicio_s"]:.3f}s · mediana {t["mediana_inicio_s"]:.3f}s ·
máx {t["max_inicio_s"]:.3f}s · fuera de 0,2s: {t["fuera_200ms"]} ·
fuera de 0,5s: {t["fuera_500ms"]}. Cuando una cue tiene varias palabras,
su intervalo se reparte proporcionalmente a la longitud de cada palabra.</div>
</body></html>"""
    if ruta:
        Path(ruta).write_text(doc, encoding="utf-8")
    return doc


def informe_txt(m):
    t, x = m["tiempos"], m["texto"]
    L = [
        "COMPARACIÓN DE SUBTÍTULOS",
        f"Generado : {m['nombres']['generado']}",
        f"Corregido: {m['nombres']['corregido']}",
        "",
        f"WER {x['wer'] * 100:.2f}%  (S={x['sust']} D={x['del']} I={x['ins']} "
        f"de {x['palabras_ref']} palabras)",
        f"CER {(x['cer'] or 0) * 100:.2f}%   Precisión {x['precision'] * 100:.1f}%  "
        f"Recall {x['recall'] * 100:.1f}%  F1 {x['f1'] * 100:.1f}%",
        "",
        f"Sesgo de inicio {t['sesgo_inicio_s']:+.3f}s · MAE {t['mae_inicio_s']:.3f}s · "
        f"p90 {t['p90_inicio_s']:.3f}s · máx {t['max_inicio_s']:.3f}s",
        f"Corrección recomendada para el SRT generado: "
        f"{t['correccion_generado_s']:+.3f}s (mediana robusta)",
        f"Corrección que minimiza el MAE: {t['correccion_mae_s']:+.3f}s "
        f"(MAE resultante {t['mae_tras_correccion_s']:.3f}s)",
        (
            f"Deriva detectada: {t.get('deriva_s', 0.0):+.3f}s al final · "
            f"offset en t=0: {t.get('offset_lineal_s', 0.0):+.3f}s "
            "→ si el desfase crece, usa offset + deriva en vez de un offset fijo"
            if abs(t.get("deriva_s", 0.0)) >= 0.05
            else "Deriva: despreciable (un offset fijo basta)"
        ),
        f"Pares alineados {t['pares']} · |Δ|>0,2s {t['fuera_200ms']} · "
        f"|Δ|>0,5s {t['fuera_500ms']}",
        f"Sesgo de fin {t['sesgo_fin_s']:+.3f}s · de duración {t['sesgo_duracion_s']:+.3f}s",
        "",
        f"Cues: generado {m['generado']['forma']['cues']} / "
        f"corregido {m['corregido']['forma']['cues']}",
        f"Cobertura: {m['generado']['forma']['cobertura_pct']}% / "
        f"{m['corregido']['forma']['cobertura_pct']}%",
        "",
        "AJUSTES SUGERIDOS",
    ]
    L += [f"  - {r}" for r in m["recomendaciones"]]
    return "\n".join(L) + "\n"


# ══════════════════════ PACK DE CORRECCIONES ══════════════════════


def paquete_correcciones(m, motor=""):
    """Convierte una comparación en cambios aplicables a la GENERACIÓN.

    Flujo pensado: exportar los Text+ ya corregidos desde Resolve → comparar
    contra el SRT que generó la app → usar las diferencias para alimentar el
    glosario/hotwords y el offset por motor. No reescribe el SRT: devuelve
    datos para que la PRÓXIMA generación salga más parecida a la corrección.
    """
    sust, ins, bor, sims = Counter(), Counter(), Counter(), {}
    for d in m.get("diff", []):
        op = d.get("op")
        if op == "sust":
            bien = str(d.get("ref", "") or "").strip()  # SRT corregido
            mal = str(d.get("hip", "") or "").strip()  # lo que dijo el modelo
            if bien and mal and bien != mal and len(bien) >= 2 and len(mal) >= 2:
                # Un desplazamiento de la alineación empareja palabras sin
                # relación ("las" ↔ "rock"). Esos pares no sirven como
                # glosario, así que se descartan por similitud.
                sim = SequenceMatcher(None, mal, bien).ratio()
                # Además, las palabras cortas ("de", "un", "en") suelen ser
                # artefactos de alineación y no aportan al glosario.
                if sim < 0.45 or (len(bien) < 4 and sim < 0.75):
                    continue
                sust[(mal, bien)] += 1
                sims[(mal, bien)] = round(sim, 2)
        elif op == "inserta":
            w = str(d.get("hip", "") or "").strip()
            if w:
                ins[w] += 1
        elif op == "borra":
            w = str(d.get("ref", "") or "").strip()
            if w:
                bor[w] += 1
    glosario = [
        {
            "modelo": mal,
            "correcto": bien,
            "veces": n,
            "similitud": sims.get((mal, bien), 0.0),
        }
        for (mal, bien), n in sust.most_common()
    ]
    terminos = []
    for g in glosario:
        for w in re.findall(r"[a-z0-9]+", g["correcto"].lower()):
            if len(w) >= 3 and w not in terminos:
                terminos.append(w)
    try:
        from aprendizaje import aprender_de_pares

        reglas = aprender_de_pares([(g["modelo"], g["correcto"]) for g in glosario])
    except Exception:
        reglas = []
    t = m["tiempos"]
    return {
        "motor": motor,
        "generado": m["nombres"]["generado"],
        "corregido": m["nombres"]["corregido"],
        "wer": m["texto"]["wer"],
        "cer": m["texto"]["cer"],
        "glosario": glosario,
        "reemplazos": reglas,
        "terminos_sugeridos": ", ".join(terminos[:40]),
        "inserciones_frecuentes": [
            {"palabra": w, "veces": n} for w, n in ins.most_common(20)
        ],
        "borrados_frecuentes": [
            {"palabra": w, "veces": n} for w, n in bor.most_common(20)
        ],
        "offset_s": t["correccion_generado_s"],
        "offset_mae_s": t["correccion_mae_s"],
        "offset_lineal_s": t.get("offset_lineal_s", 0.0),
        "deriva_s": t.get("deriva_s", 0.0),
        "recomendaciones": list(m["recomendaciones"]),
    }


def informe_pack(pack, ruta_json=""):
    """Escribe el pack como JSON (machine-readable) y TXT (legible)."""
    ruta = Path(ruta_json or "correcciones.json")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    L = [
        "PACK DE CORRECCIONES PARA LA GENERACIÓN",
        "=" * 70,
        f"Generado : {pack['generado']}",
        f"Corregido: {pack['corregido']}",
        f"Motor    : {pack['motor'] or '(sin especificar)'}",
        f"WER {pack['wer'] * 100:.2f} % · CER {(pack['cer'] or 0) * 100:.2f} %",
        "",
        f"OFFSET a aplicar: {pack['offset_s']:+.3f} s "
        f"(alternativa de mínimo MAE: {pack['offset_mae_s']:+.3f} s)",
        f"DERIVA a aplicar: {pack.get('deriva_s', 0.0):+.3f} s al final "
        f"(offset lineal en t=0: {pack.get('offset_lineal_s', 0.0):+.3f} s)",
        "",
        "GLOSARIO (lo que dijo el modelo → lo que corregiste)",
        "-" * 70,
    ]
    filas = [
        f"  {g['modelo']:<20} → {g['correcto']:<20} "
        f"({g['veces']}x · sim {g.get('similitud', 0):.2f})"
        for g in pack["glosario"]
    ]
    L += filas or ["  (sin sustituciones)"]
    L += [
        "",
        "TÉRMINOS para el glosario / hotwords de la app",
        "-" * 70,
        "  " + (pack["terminos_sugeridos"] or "(ninguno)"),
    ]
    for clave, titulo in (
        ("inserciones_frecuentes", "INSERCIONES (el modelo agregó de más)"),
        ("borrados_frecuentes", "BORRADOS (al guion le faltan palabras)"),
    ):
        L += ["", titulo, "-" * 70]
        filas = [f"  {x['palabra']:<20} {x['veces']}x" for x in pack[clave]]
        L += filas or ["  (ninguna)"]
    L += ["", "RECOMENDACIONES", "-" * 70]
    L += [f"  - {r}" for r in pack["recomendaciones"]] or ["  (ninguna)"]
    L += [
        "",
        "Para volcarlo en la configuración:",
        "  python comparar_srt.py generado.srt corregido.srt \\",
        "      --aplicar-pack --motor whisper",
        "  (guarda 'terminos' y offset_<motor>_s en subtitulos_config.json)",
    ]
    txt = ruta.with_suffix(".txt")
    txt.write_text("\n".join(L) + "\n", encoding="utf-8")
    return ruta, txt


def aplicar_pack(pack, motor, ruta_config=None):
    """Vuelca el glosario y el offset del pack en subtitulos_config.json."""
    if motor not in ("parakeet", "whisper"):
        raise ValueError("El motor debe ser 'parakeet' o 'whisper'.")
    ruta = Path(ruta_config or Path(__file__).with_name("subtitulos_config.json"))
    cfg = {}
    if ruta.is_file():
        try:
            cfg = json.loads(ruta.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            cfg = {}
    actuales = [
        x.strip() for x in str(cfg.get("terminos", "") or "").split(",") if x.strip()
    ]
    vistos = {x.lower() for x in actuales}
    agregados = 0
    for x in str(pack.get("terminos_sugeridos", "") or "").split(","):
        x = x.strip()
        if x and x.lower() not in vistos:
            actuales.append(x)
            vistos.add(x.lower())
            agregados += 1
    cfg["terminos"] = ", ".join(actuales)
    if pack.get("reemplazos"):
        try:
            from aprendizaje import fusionar_reglas

            cfg["reemplazos"] = fusionar_reglas(
                cfg.get("reemplazos") or [], pack["reemplazos"]
            )
        except Exception:
            pass
    clave = "offset_parakeet_s" if motor == "parakeet" else "offset_whisper_s"
    cfg[clave] = round(float(pack.get("offset_s", 0.0) or 0.0), 4)
    cfg[f"deriva_{motor}_s"] = round(float(pack.get("deriva_s", 0.0) or 0.0), 4)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta, clave, cfg[clave], agregados


def aplicar_offset(motor, valor, ruta_config=None, deriva=None):
    """Guarda offset y deriva del motor en subtitulos_config.json.

    `subtitulos.generar()` los aplica automáticamente a las palabras antes de
    armar los bloques. Es opt-in: sin este paso los valores quedan en 0.0.
    """
    ruta = Path(ruta_config or Path(__file__).with_name("subtitulos_config.json"))
    cfg = {}
    if ruta.is_file():
        try:
            cfg = json.loads(ruta.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            cfg = {}
    clave = "offset_parakeet_s" if motor == "parakeet" else "offset_whisper_s"
    cfg[clave] = round(float(valor), 4)
    if deriva is not None:
        cfg[f"deriva_{motor}_s"] = round(float(deriva), 4)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta, clave, cfg[clave]


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Compara un SRT generado con el corregido a mano."
    )
    ap.add_argument("generado")
    ap.add_argument("corregido")
    ap.add_argument("--html", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--txt", default="")
    ap.add_argument(
        "--puntuacion",
        action="store_true",
        help="Conservar la puntuación al comparar (por defecto se ignora)",
    )
    ap.add_argument(
        "--aplicar-offset",
        action="store_true",
        help="Guardar la corrección de tiempo en la config de la app",
    )
    ap.add_argument(
        "--motor",
        choices=["parakeet", "whisper"],
        default="",
        help="Motor que generó el SRT (para --aplicar-offset)",
    )
    ap.add_argument(
        "--config",
        default="",
        help="Ruta de subtitulos_config.json (por defecto, junto a este archivo)",
    )
    ap.add_argument(
        "--offset",
        type=float,
        default=None,
        help="Valor exacto a guardar con --aplicar-offset (por defecto: "
        "offset lineal en t=0 si hay deriva, si no la mediana robusta)",
    )
    ap.add_argument(
        "--deriva",
        type=float,
        default=None,
        help="Deriva exacta a guardar con --aplicar-offset (por defecto: la "
        "calculada por regresión sobre las palabras coincidentes)",
    )
    ap.add_argument(
        "--pack",
        default="",
        help="Escribe un pack de correcciones (glosario + offset) en este .json",
    )
    ap.add_argument(
        "--aplicar-pack",
        action="store_true",
        help="Vuelca 'terminos' y el offset del pack en la config (requiere --motor)",
    )
    a = ap.parse_args(argv)
    m = comparar(
        a.generado,
        a.corregido,
        mantener_puntuacion=a.puntuacion,
        nombres={"generado": a.generado, "corregido": a.corregido},
    )
    print(informe_txt(m))
    if a.html:
        informe_html(m, a.html)
        print("HTML:", a.html)
    if a.json:
        Path(a.json).write_text(
            json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("JSON:", a.json)
    if a.txt:
        Path(a.txt).write_text(informe_txt(m), encoding="utf-8")
        print("TXT :", a.txt)
    if a.pack or a.aplicar_pack:
        pack = paquete_correcciones(m, a.motor)
        if a.pack:
            rj, rt = informe_pack(pack, a.pack)
            print("PACK:", rj, "|", rt)
        if a.aplicar_pack:
            if not a.motor:
                ap.error("--aplicar-pack necesita --motor parakeet|whisper")
            ruta, clave, valor, n = aplicar_pack(pack, a.motor, a.config or None)
            print(
                f"Pack aplicado: {clave} = {valor:+.3f} s · "
                f"{n} términos nuevos en 'terminos' → {ruta}"
            )
    if a.aplicar_offset:
        if not a.motor:
            ap.error("--aplicar-offset necesita --motor parakeet|whisper")
        t = m["tiempos"]
        deriva_elegida = a.deriva if a.deriva is not None else t.get("deriva_s", 0.0)
        if a.offset is not None:
            valor_elegido = a.offset
        elif abs(deriva_elegida) >= 0.05:
            # Con deriva, offset y deriva son los extremos de una misma recta:
            # usar la mediana aquí dejaría un sesgo constante en toda la línea.
            valor_elegido = t.get("offset_lineal_s", t["correccion_generado_s"])
        else:
            valor_elegido = t["correccion_generado_s"]
        ruta, clave, valor = aplicar_offset(
            a.motor, valor_elegido, a.config or None, deriva=deriva_elegida
        )
        print(
            f"Calibración guardada en {ruta}: {clave} = {valor:+.3f} s · "
            f"deriva_{a.motor}_s = {deriva_elegida:+.3f} s al final"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
