"""Motor de auto-corte: alinea guion con la transcripción y decide los cortes."""

import csv
import json
import re
import subprocess
from pathlib import Path

from .align import alinear, norm
from . import srtio

SR = 16000


def db_por_palabra(wav, words):
    """RMS en dB por palabra; devuelve None si no se puede leer el audio."""
    try:
        buf = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(wav),
                "-ac",
                "1",
                "-ar",
                str(SR),
                "-f",
                "f32le",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    import numpy as np

    audio = np.frombuffer(buf, dtype="<f4")
    out = []
    for w in words:
        i, j = int(w["s"] * SR), int(w["e"] * SR)
        seg = audio[max(0, i) : min(len(audio), j)]
        rms = float((seg * seg).mean()) ** 0.5 if len(seg) > 32 else 1e-10
        out.append(20 * __import__("math").log10(max(rms, 1e-10)))
    return out


def interpolar(tiempos, n, fallback_end=None):
    """Rellena palabras sin par ASR con tiempos interpolados."""
    for g in range(n):
        if g in tiempos:
            continue
        ant = max((x for x in tiempos if x < g), default=None)
        sig = min((x for x in tiempos if x > g), default=None)
        a = tiempos[ant][1] if ant is not None else 0.0
        b = tiempos[sig][0] if sig is not None else a + 0.25
        tiempos[g] = (a, b, None)


def decidir_cortes(tokens, tiempos, gap=0.40, fin_gap=0.12, pre=0.10, post=0.20):
    """Devuelve (cortes, ini_corte, fin_corte)."""
    n = len(tokens)
    cortes, ini, ini_i = [], tiempos[0][0], 0
    ini_corte, fin_corte = [False] * n, [False] * n
    ini_corte[0] = True
    for g in range(n - 1):
        fin = tiempos[g][1]
        salto = tiempos[g + 1][0] - fin
        fin_frase = bool(re.search(r"[.?!]$", tokens[g]))
        if salto > gap or (fin_frase and salto > fin_gap):
            cortes.append(
                {
                    "ini": round(max(0, ini - pre), 3),
                    "fin": round(fin + post, 3),
                    "texto": " ".join(tokens[ini_i : g + 1]),
                }
            )
            fin_corte[g] = True
            ini = tiempos[g + 1][0]
            ini_i = g + 1
            ini_corte[g + 1] = True
    cortes.append(
        {
            "ini": round(max(0, ini - pre), 3),
            "fin": round(tiempos[n - 1][1] + post, 3),
            "texto": " ".join(tokens[ini_i:]),
        }
    )
    fin_corte[n - 1] = True
    return cortes, ini_corte, fin_corte


def run(
    wav,
    words_json,
    guion_srt,
    salida,
    *,
    ref=None,
    pre=0.10,
    post=0.20,
    gap=0.40,
    fin_gap=0.12,
    vol_weight=0.0,
    tarde=0.002,
):
    salida = Path(salida)
    salida.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(words_json).read_text(encoding="utf-8"))
    tokens = srtio.palabras(guion_srt)
    pg = [norm(t) for t in tokens]
    pw = [norm(w["w"]) for w in raw]
    dbs = None
    if vol_weight and wav:
        dbs = db_por_palabra(wav, raw)

    pares, score = alinear(pg, pw, dbs=dbs, vol_weight=vol_weight, tarde=tarde)
    emparejados = [(g, r) for g, r in pares if r is not None]
    tiempos = {g: (raw[r]["s"], raw[r]["e"], r) for g, r in emparejados}
    interpolar(tiempos, len(pg))

    cortes, ini_corte, fin_corte = decidir_cortes(
        tokens, tiempos, gap=gap, fin_gap=fin_gap, pre=pre, post=post
    )

    (salida / "cortes.json").write_text(
        json.dumps(cortes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (salida / "seleccion.json").write_text(
        json.dumps(
            [
                {"ini": r, "fin": r + 1, "texto_guion": tokens[g]}
                for g, r in emparejados
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # SRT final: TEXTO del guion + TIEMPOS del ASR (regla audio>guión en
    # tiempos, guion>audio en ortografía/nombres/números).
    srtio.escribir(
        salida / "cortes.srt",
        srtio.palabras_a_cues(tokens, tiempos, ini_corte, fin_corte),
    )

    with (salida / "cortes.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["#", "entrada_s", "salida_s", "duracion_s", "texto"])
        for i, c in enumerate(cortes, 1):
            w.writerow(
                [i, c["ini"], c["fin"], round(c["fin"] - c["ini"], 3), c["texto"]]
            )

    informe = [
        f"Guion: {len(pg)} palabras | ASR: {len(pw)} palabras",
        f"Alineadas: {len(emparejados)} | score: {score:.1f}",
        f"Cortes: {len(cortes)}",
        f"Duracion total en crudo: {sum(c['fin'] - c['ini'] for c in cortes):.1f}s",
        "",
    ]
    if ref:
        from .verificar import comparar_texto

        ref_txt = " ".join(norm(t) for t in srtio.palabras(ref))
        auto_txt = " ".join(norm(t) for t in tokens)
        informe.append(comparar_texto(auto_txt, ref_txt))
    (salida / "informe.txt").write_text("\n".join(informe), encoding="utf-8")
    return {
        "cortes": len(cortes),
        "alineadas": len(emparejados),
        "score": score,
        "informe": "\n".join(informe),
    }
