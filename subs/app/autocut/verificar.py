"""Comparación del texto seleccionado contra un SRT corregido a mano."""

from difflib import SequenceMatcher


def comparar_texto(auto, manual):
    a, b = auto.split(), manual.split()
    sm = SequenceMatcher(None, a, b, autojunk=False)
    iguales = sum(bl.size for bl in sm.get_matching_blocks())
    la = max(len(a), 1)
    lineas = [
        f"Auto: {len(a)} palabras | Manual: {len(b)} palabras",
        f"Coincidencia: {iguales}/{len(b)} = {100 * iguales / max(len(b), 1):.1f}%",
        f"WER aproximado: {100 * (la - iguales) / la:.1f}%",
    ]
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            lineas.append(
                f"  {tag}: auto[{i1}:{i2}]={a[i1:i2]} manual[{j1}:{j2}]={b[j1:j2]}"
            )
    return "\n".join(lineas)
