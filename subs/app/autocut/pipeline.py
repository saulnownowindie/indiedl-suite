"""Motor de auto-corte: alinea guion con la transcripción y decide los cortes."""

import csv
import json
import re
import subprocess
from pathlib import Path

from .align import alinear, norm, sim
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


def calidad_palabras(words, dbs):
    """Puntaje de 'toma real' por palabra del ASR.

    Una lectura se delata por tres señales: nivel bajo, ritmo arrastrado
    (o precipitado) y pausas internas. La última toma se usa sólo como
    desempate en ``alinear`` (bonus ``tarde``), no como regla absoluta.
    """
    out, anterior_fin = [], None
    for w, db in zip(words, dbs):
        dur = max(float(w["e"]) - float(w["s"]), 1e-3)
        pausa = (
            max(float(w["s"]) - anterior_fin, 0.0) if anterior_fin is not None else 0.0
        )
        nivel = 0.02 * (db + 60.0)
        ritmo = -1.5 * max(0.0, dur - 0.65) - 2.0 * max(0.0, 0.10 - dur)
        vacilacion = -0.4 * min(max(0.0, pausa - 0.35), 2.5)
        out.append(nivel + ritmo + vacilacion)
        anterior_fin = float(w["e"])
    return out


def ajustar_tomas(
    tokens, pg, pw, emparejados, calidad, limites=None, umbral=0.92, raw=None
):
    """Reasigna frases completas a UNA sola toma coherente del crudo.

    La alineación DP puede repartir una frase repetida entre dos ocurrencias.
    Aquí cada frase (palabras hasta .?! ) se reasigna en bloque a la ventana
    contigua del crudo que mejor combine similitud de texto + calidad de
    audio. Así nunca se mezclan dos tomas dentro de la misma frase.
    """
    from difflib import SequenceMatcher

    mapa = {g: r for g, r in emparejados if r is not None}
    if limites is None:
        limites = [0]
        limites += [i + 1 for i, t in enumerate(tokens) if re.search(r"[.?!]$", t)]
        if limites[-1] != len(tokens):
            limites.append(len(tokens))
    else:
        limites = [0] + list(limites)
        if limites[-1] != len(tokens):
            limites.append(len(tokens))
    salida, cursor = {}, 0
    # Unidades = cues del guion. Se fusionan cues consecutivos que en el
    # crudo son contiguos y juntos no superan 14 palabras (una frase), para
    # que una frase partida entre dos tomas se decida como un todo.
    base = list(zip(limites, limites[1:]))
    # El DP puede saltar de una toma a otra DENTRO de un mismo cue (p. ej.
    # raw 93 → raw 102). Si no lo dividimos, el texto del cue ya no coincide
    # con ninguna ventana contigua del crudo y no se puede reasignar.
    trozos = []
    for a, b in base:
        ini = a
        for g in range(a, b - 1):
            r1, r2 = mapa.get(g), mapa.get(g + 1)
            if r1 is not None and r2 is not None and r2 != r1 + 1:
                trozos.append((ini, g + 1))
                ini = g + 1
        trozos.append((ini, b))
    base = trozos
    grupos, i = [], 0
    while i < len(base):
        a, b = base[i]
        while i + 1 < len(base):
            b2 = base[i + 1][1]
            if b2 - a > 14:
                break
            rs = [mapa.get(g) for g in range(a, b2) if mapa.get(g) is not None]
            if not rs or rs != list(range(rs[0], rs[-1] + 1)):
                break
            b, i = b2, i + 1
        grupos.append((a, b))
        i += 1

    def puntuar(inicio_guion, n, j):
        """Puntaje de la ventana [j, j+n) para el texto [inicio_guion, +n)."""
        ratios = [
            3.0
            if pg[g] == pw[j + t]
            else SequenceMatcher(None, pg[g], pw[j + t], autojunk=False).ratio()
            for t, g in enumerate(range(inicio_guion, inicio_guion + n))
        ]
        ratio = sum(ratios) / n
        # Grupos cortos (3-4 palabras) suelen incluir la palabra de enlace
        # siguiente, que no está en esa toma: aflojar el umbral evita que la
        # única ventana que "cierra" sea justo la lectura posterior.
        if ratio < (umbral if n > 4 else 0.75):
            return None
        vals = [calidad[z] for z in range(j, j + n)]
        pts = 0.6 * ratio + 0.4 * (sum(vals) / n) + 0.0008 * j
        # Una toma real arranca tras una pausa; una lectura corrida no tiene
        # pausas ni antes ni después.
        if raw is not None:
            ga = raw[j]["s"] - raw[j - 1]["e"] if j > 0 else 0.0
            gd = raw[j + n]["s"] - raw[j + n - 1]["e"] if j + n < len(raw) else 0.0
            if ga >= 0.5:
                pts += 1.5
            if ga < 0.1 and gd < 0.1:
                pts -= 1.0
        return pts

    for a, b in grupos:
        n = b - a
        ris = [mapa.get(g) for g in range(a, b) if mapa.get(g) is not None]
        origen = ris[len(ris) // 2] if ris else cursor
        mejor = None
        if n >= 3:
            inicio_j = max(cursor, origen - 25)
            fin_j = min(len(pw) - n + 1, origen + 26)
            for j in range(inicio_j, fin_j):
                pts = puntuar(a, n, j)
                if pts is None:
                    continue
                if mejor is None or pts > mejor[0]:
                    mejor = (pts, j)
        if mejor:
            j = mejor[1]
            for t, g in enumerate(range(a, b)):
                salida[g] = j + t
            cursor = j + n
        else:
            for g in range(a, b):
                r = mapa.get(g)
                # Nunca retroceder: eso daba tiempos invertidos.
                salida[g] = r if (r is not None and r >= cursor) else None
    return [(g, salida.get(g)) for g, _ in emparejados]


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
    usar_calidad=False,
):
    salida = Path(salida)
    salida.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(words_json).read_text(encoding="utf-8"))
    tokens = srtio.palabras(guion_srt)
    pg = [norm(t) for t in tokens]
    pw = [norm(w["w"]) for w in raw]
    dbs = None
    calidad = None
    if usar_calidad and wav:
        dbs = db_por_palabra(wav, raw)
        if dbs is not None:
            calidad = calidad_palabras(raw, dbs)
        else:
            usar_calidad = False
    elif vol_weight and wav:
        dbs = db_por_palabra(wav, raw)

    # El DP decide SOLO por texto: si le metemos el nivel por palabra,
    # el bonus numérico gana a la similitud y rompe la alineación.
    # La elección de TOMA se hace después, por frase completa.
    pares, score = alinear(pg, pw, dbs=None, vol_weight=0.0, tarde=tarde, calidad=None)
    if usar_calidad and calidad is not None:
        pares = ajustar_tomas(
            tokens,
            pg,
            pw,
            pares,
            calidad,
            limites=srtio.limites(guion_srt),
            raw=raw,
        )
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
