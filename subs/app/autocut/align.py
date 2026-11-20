"""Alineación global DP: guion ↔ transcripción cruda (sin dependencias externas).

Cada palabra del guion se alinea con una del ASR (o queda sin par, y se le
interpola el tiempo). El bonus ``tarde`` hace que, entre dos tomas iguales,
gane la ÚLTIMA: es la regla del usuario sin codificar casos especiales.
``dbs`` permite además favorecer la toma con mejor nivel sonoro.
"""

import re
from difflib import SequenceMatcher

PUNT = ("á", "é", "í", "ó", "ú", "ñ", "ü")
PLAIN = ("a", "e", "i", "o", "u", "n", "u")


def norm(t):
    t = t.lower()
    for a, b in zip(PUNT, PLAIN):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9']", "", t)


def sim(a, b):
    if a == b:
        return 3.0
    r = SequenceMatcher(None, a, b, autojunk=False).ratio()
    return 2.0 if r >= 0.8 else (1.0 if r >= 0.6 else -2.0)


def alinear(
    guion,
    raw,
    skip_raw=-0.4,
    skip_guion=-1.6,
    tarde=0.002,
    dbs=None,
    vol_weight=0.0,
    calidad=None,
):
    """Devuelve (pares, score). pares = [(índice_guion, índice_raw|None)]."""
    n, m = len(guion), len(raw)
    S = [[0.0] * (m + 1) for _ in range(n + 1)]
    B = [[0] * (m + 1) for _ in range(n + 1)]  # 1=match 2=skip_raw 3=skip_guion
    for i in range(1, n + 1):
        S[i][0] = S[i - 1][0] + skip_guion
        B[i][0] = 3
    for j in range(1, m + 1):
        S[0][j] = S[0][j - 1] + skip_raw
        B[0][j] = 2
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            extra = 0.0
            if dbs is not None and vol_weight:
                extra = vol_weight * (dbs[j - 1] + 60.0)  # dB típicos -60..0
            if calidad is not None:
                # nivel + ritmo + pausas: penaliza lecturas arrastradas,
                # vacilantes o demasiado bajas frente a la toma hablada.
                extra += calidad[j - 1]
            ops = [
                (
                    S[i - 1][j - 1] + sim(guion[i - 1], raw[j - 1]) + tarde * j + extra,
                    1,
                ),
                (S[i][j - 1] + skip_raw, 2),
                (S[i - 1][j] + skip_guion, 3),
            ]
            S[i][j], B[i][j] = max(ops)
    pares, i, j = [], n, m
    while i > 0 or j > 0:
        if i == 0:
            j -= 1
        elif j == 0:
            pares.append((i - 1, None))
            i -= 1
        else:
            b = B[i][j]
            if b == 1:
                pares.append((i - 1, j - 1))
                i -= 1
                j -= 1
            elif b == 2:
                j -= 1
            else:
                pares.append((i - 1, None))
                i -= 1
    pares.reverse()
    return pares, S[n][m]
