"""CLI: python -m autocut --wav ... --words ... --guion ... --salida ..."""

import argparse

from .pipeline import run


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="autocut",
        description="Auto-corte: audio manda en tiempos, guion manda en texto.",
    )
    p.add_argument("--wav", required=True, help="grabación cruda de voz")
    p.add_argument(
        "--words",
        required=True,
        help="JSON de transcripción [{w,s,e,p}] (ver transcribir.py)",
    )
    p.add_argument(
        "--guion",
        required=True,
        help="SRT del guion (texto correcto; se usan sus palabras)",
    )
    p.add_argument("--salida", required=True, help="carpeta de resultados")
    p.add_argument("--ref", help="SRT del corte manual, para informar WER")
    p.add_argument("--pre", type=float, default=0.10)
    p.add_argument("--post", type=float, default=0.20)
    p.add_argument(
        "--gap",
        type=float,
        default=0.40,
        help="pausa mínima para cortar entre palabras (s)",
    )
    p.add_argument(
        "--fin-gap",
        type=float,
        default=0.12,
        help="pausa mínima al terminar una frase (s)",
    )
    p.add_argument(
        "--tarde",
        type=float,
        default=0.002,
        help="bonus por toma tardía (regla: gana la última)",
    )
    p.add_argument(
        "--volumen",
        action="store_true",
        help="usar RMS por palabra para elegir la toma con mejor audio",
    )
    p.add_argument(
        "--calidad",
        action="store_true",
        help=(
            "elegir toma por nivel + ritmo + pausas: evita confundir una "
            "lectura con una toma hablada. La última toma queda como desempate"
        ),
    )
    a = p.parse_args(argv)
    r = run(
        a.wav,
        a.words,
        a.guion,
        a.salida,
        ref=a.ref,
        pre=a.pre,
        post=a.post,
        gap=a.gap,
        fin_gap=a.fin_gap,
        tarde=a.tarde,
        vol_weight=0.02 if a.volumen else 0.0,
        usar_calidad=a.calidad,
    )
    print(r["informe"])
    print(f"Salida: {a.salida}")


if __name__ == "__main__":
    main()
