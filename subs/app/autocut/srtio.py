"""Lectura/escritura de SRT independiente de Resolve."""

import re
from pathlib import Path

TOKEN = re.compile(r"[A-Za-zÁÉÍÓÚáéíóúÑñ0-9']+[.?!,;:]*")


def _seg(s):
    h, m, r = s.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(r)


def _tc(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def leer(ruta):
    """Devuelve [{'ini','fin','texto'}]."""
    txt = Path(ruta).read_text(encoding="utf-8-sig", errors="replace")
    out = []
    for bloque in re.split(r"\n\s*\n", txt.strip()):
        lineas = [l for l in bloque.splitlines() if l.strip()]
        if len(lineas) < 2 or "-->" not in lineas[1]:
            continue
        a, b = lineas[1].split("-->")
        limpio = re.sub(r"<[^>]+>|\\N", "", " ".join(lineas[2:])).strip()
        out.append({"ini": _seg(a), "fin": _seg(b), "texto": limpio})
    return out


def palabras(ruta):
    """Palabras del guion CON puntuación (para detectar fin de oración)."""
    res = []
    for c in leer(ruta):
        res += TOKEN.findall(c["texto"])
    return res


def limites(ruta):
    """Índices de fin de cada cue del guion (frases para elegir toma)."""
    out, acc = [], 0
    for c in leer(ruta):
        acc += len(TOKEN.findall(c["texto"]))
        if not out or acc > out[-1]:
            out.append(acc)
    return out


def escribir(ruta, cues):
    """cues = [{'ini','fin','texto'}]."""
    lineas = []
    for i, c in enumerate(cues, 1):
        lineas += [str(i), f"{_tc(c['ini'])} --> {_tc(c['fin'])}", c["texto"], ""]
    Path(ruta).write_text("\n".join(lineas), encoding="utf-8")


def palabras_a_cues(tokens, tiempos, ini_corte=None, fin_corte=None):
    """Agrupa palabras con tiempos en cues, cortando en pausas/frases."""
    if ini_corte is None:
        ini_corte = [False] * len(tokens)
    if fin_corte is None:
        fin_corte = [False] * len(tokens)
    cues, start, idxs = [], 0, []
    for i, tk in enumerate(tokens):
        idxs.append(i)
        if fin_corte[i] or i == len(tokens) - 1:
            cues.append(
                {
                    "ini": tiempos[idxs[0]][0],
                    "fin": tiempos[idxs[-1]][1],
                    "texto": " ".join(tokens[idxs[0] : i + 1]),
                }
            )
            idxs = []
    return cues
