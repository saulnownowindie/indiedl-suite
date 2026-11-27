"""Aplica la receta calibrada v7 del auto-corte sobre una timeline copia.

Flujo (sin modo práctica, sin markers intermedios):

1. conecta con Resolve y elige la timeline copia (por nombre);
2. corre ``pipeline.run`` con los parámetros calibrados en joa v7;
3. crea una timeline NUEVA con clips A/V vinculados y silencios recortados
   (``resolve_api.aplicar_cortes``), sin tocar la copia ni el original.

    python -m autocut.aplicar_v7 --palabras palabras.json --guion vlakat.srt \
        --wav crudo.wav --timeline vlakat_AUTOCUT_i1
"""

import argparse
import json
import sys
from pathlib import Path

from . import pipeline, resolve_api


def _buscar_timeline(proyecto, nombre):
    for i in range(int(proyecto.GetTimelineCount())):
        tl = proyecto.GetTimelineByIndex(i + 1)
        if tl and tl.GetName() == nombre:
            return tl
    return None


def aplicar(args, registrar=print):
    app = resolve_api.conectar(intentos=4, espera=0.5, registrar=registrar)
    gestor = app.GetProjectManager()
    proyecto = gestor.GetCurrentProject()
    if not proyecto:
        raise RuntimeError("Resolve está abierto pero no hay proyecto cargado.")

    original = _buscar_timeline(proyecto, args.timeline)
    if not original:
        nombres = [
            proyecto.GetTimelineByIndex(i + 1).GetName()
            for i in range(int(proyecto.GetTimelineCount()))
        ]
        raise RuntimeError(
            f"No existe la timeline '{args.timeline}'. Tiene: {nombres[-8:]}"
        )

    registrar(f"Proyecto: {proyecto.GetName()}")
    registrar(f"Copia de trabajo: {original.GetName()} (NO se modifica)")
    proyecto.SetCurrentTimeline(original)

    salida = Path(args.salida).expanduser()
    salida.mkdir(parents=True, exist_ok=True)
    registrar(f"Corriendo pipeline v7 -> {salida}")
    pipeline.run(
        args.wav,
        args.palabras,
        args.guion,
        salida,
        pre=args.pre,
        post=args.post,
        gap=args.gap,
        fin_gap=args.fin_gap,
        max_gap=args.max_gap,
        usar_calidad=not args.sin_calidad,
    )
    cortes = json.loads((salida / "cortes.json").read_text(encoding="utf-8"))
    registrar(f"Cortes generados: {len(cortes)}")

    nombre = args.nombre or f"{original.GetName()}_AUTOCUT_v7_PRUEBA"
    # La copia sigue siendo la activa: aplicar_cortes toma sus MediaPoolItem.
    proyecto.SetCurrentTimeline(original)
    nueva = resolve_api.aplicar_cortes(
        proyecto,
        cortes,
        nombre=nombre,
        registrar=registrar,
    )
    registrar(f"TIMELINE FINAL: {nueva.GetName()}")
    return nueva


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--palabras", required=True, help="words.json del ASR")
    p.add_argument("--guion", required=True, help="SRT del guion (docx convertido)")
    p.add_argument("--wav", required=True, help="audio crudo")
    p.add_argument("--salida", required=True, help="carpeta para cortes.json, etc.")
    p.add_argument("--timeline", default="vlakat_AUTOCUT_i1", help="copia de trabajo")
    p.add_argument("--nombre", default="", help="nombre de la timeline final")
    # Valores calibrados en joa v7 (practice.md).
    p.add_argument("--gap", type=float, default=0.3)
    p.add_argument("--fin-gap", type=float, default=0.1)
    p.add_argument("--pre", type=float, default=0.1)
    p.add_argument("--post", type=float, default=0.15)
    p.add_argument("--max-gap", type=float, default=1.0)
    p.add_argument("--sin-calidad", action="store_true")
    a = p.parse_args(argv)
    try:
        aplicar(a)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
