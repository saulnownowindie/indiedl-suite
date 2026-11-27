"""Convierte un guion .docx al SRT palabra-por-palabra que usa el auto-corte.

El pipeline no usa los tiempos del SRT del guion: sóLO lee las palabras.
Igual se escriben tiempos reales (del ASR, si se pasa ``words_json``) para
que el archivo sea legible y comparable con el SRT de joa.

    python -m autocut.guion ~/Documentos/vlakat.docx vlakat.srt --words palabras.json
"""

import argparse
import json
from pathlib import Path

from . import srtio


def tokens_de_docx(ruta):
    """Palabras del .docx con la MISMA tokenización que usa el pipeline."""
    import docx

    documento = docx.Document(str(Path(ruta).expanduser()))
    texto = "\n".join(p.text for p in documento.paragraphs if p.text.strip())
    return srtio.TOKEN.findall(texto)


def docx_a_srt(docx_path, srt_path, words_json=None):
    """Escribe un SRT de una palabra por cue. Devuelve la cantidad de tokens."""
    tokens = tokens_de_docx(docx_path)
    tiempos = []
    if words_json:
        palabras = json.loads(Path(words_json).read_text(encoding="utf-8"))
        tiempos = [(float(w["s"]), float(w["e"])) for w in palabras]

    cues, cursor = [], 0.0
    for i, token in enumerate(tokens):
        if i < len(tiempos):
            ini, fin = tiempos[i]
            if fin <= ini:
                fin = ini + 0.05
        else:
            ini, fin = cursor, cursor + 0.20
        if ini < cursor:  # el ASR puede solapar; el SRT debe ser monótono
            ini = cursor
            fin = max(fin, ini + 0.05)
        cues.append(
            {"ini": round(ini, 3), "fin": round(fin, 3), "texto": f"<b>{token}</b>"}
        )
        cursor = fin

    srtio.escribir(srt_path, cues)
    return len(tokens)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("docx")
    p.add_argument("srt")
    p.add_argument("--words", help="JSON de palabras del ASR para poner tiempos reales")
    a = p.parse_args(argv)
    n = docx_a_srt(a.docx, a.srt, a.words)
    print(f"{n} palabras -> {a.srt}")


if __name__ == "__main__":
    main()
