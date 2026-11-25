#!/usr/bin/env python3
"""Paridad byte-a-byte entre el worker del spike y el motor Python directo.

Sólo lee/escribe en el runtime XDG del spike (copias) y `/tmp/opencode/`.
Nunca toca la config real ni los SRT del usuario.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
TESTS = SPIKE / "tests"
FIX = TESTS / "fixtures"
REF = FIX / "referencia_tauri" / "generado_prueba.srt"
_RUNTIME = Path(os.environ.get("SUBS_SPIKE_RUNTIME_DIR") or SPIKE / "runtime")
_STATE = Path(os.environ.get("SUBS_SPIKE_STATE_DIR") or _RUNTIME / "state")
_SALIDA = Path(os.environ.get("SUBS_SPIKE_SALIDA_DIR") or _STATE / "salida")
RSRT = _SALIDA / "generado_prueba.srt"
PREFIX = Path.home() / ".local/share/Subs-Now"
PROY, TL = "Subs Now Spike Prueba", "Spike Test"

INMUTABLES = {
    "guion": "",
    "subs": True,
    "txt": False,
    "comparar": False,
    "solo_srt": True,
    "traducir": False,
    "plantilla": None,
    "diccionario_dinamico": False,
    "diccionario_srt_dirs": [],
    "usar_forced_alignment": False,
    "modelo_forced_alignment": "",
    "terminos": "",
    "reemplazos": [],
    "idioma_destino": "es",
    "estilo_trad": "palabras",
}

HIJO = r"""
import json, sys
from pathlib import Path
cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
sys.path.insert(0, sys.argv[2])
import subtitulos as motor
if tuple(motor.leer_timeline_actual()) != (sys.argv[3], sys.argv[4]):
    raise SystemExit("timeline incorrecta en el proceso python-puro")
motor.generar(cfg, lambda pct, mensaje="": None)
"""


def sha(ruta):
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


def jd(ruta):
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def jw(ruta, obj):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def nueva_dir():
    return Path(tempfile.mkdtemp(prefix="paridad-", dir="/tmp/opencode"))


def importar_worker():
    sys.path.insert(0, str(SPIKE))
    import backend_worker as bw

    return bw


def assert_inmutables(cfg):
    for clave, valor in INMUTABLES.items():
        if cfg.get(clave) != valor:
            raise AssertionError(f"inmutable {clave}: {cfg.get(clave)!r} != {valor!r}")


def cmd_snapshot(_args):
    bw = importar_worker()
    if bw.motor is None:
        raise SystemExit("Resolve no disponible")
    actual = tuple(bw.motor.leer_timeline_actual())
    if actual != (PROY, TL):
        raise SystemExit(f"timeline incorrecta: {actual!r}")
    cfg = bw.backend._cfg_generacion()
    assert_inmutables(cfg)
    jw(FIX / "config_generacion.json", cfg)
    jw(
        FIX / "opciones_base.json",
        {k: cfg[k] for k in bw.OPCIONES_PERMITIDAS if k in cfg},
    )
    REF.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(RSRT, REF)
    (REF.parent / "sha256.txt").write_text(
        f"{sha(REF)}  {RSRT.name}\n", encoding="utf-8"
    )
    print(f"ref={REF} sha={sha(REF)}")


def cmd_cfg(args):
    bw = importar_worker()
    base = jd(FIX / "opciones_base.json")
    bw.backend.opciones_actualizar(base)
    bw.backend.opciones_actualizar(jd(FIX / "familias.json")[args.familia])
    cfg = bw.backend._cfg_generacion()
    assert_inmutables(cfg)
    salida = Path(args.dir) / f"{args.familia}.cfg.json"
    jw(salida, cfg)
    print(salida)


def cmd_worker(args):
    directorio = Path(args.dir)
    directorio.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, str(SPIKE / "backend_worker.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        cwd=str(SPIKE),
    )
    numero = 0

    def pedir(metodo, params=None):
        nonlocal numero
        numero += 1
        proc.stdin.write(
            json.dumps({"id": numero, "method": metodo, "params": params}) + "\n"
        )
        proc.stdin.flush()
        while True:
            linea = proc.stdout.readline()
            if not linea:
                raise RuntimeError("el worker cerró stdout")
            respuesta = json.loads(linea)
            if respuesta.get("id") == 0:
                if not respuesta.get("resolve"):
                    raise RuntimeError("worker sin Resolve")
                continue
            if respuesta.get("id") == numero:
                if "error" in respuesta:
                    raise RuntimeError(respuesta["error"])
                return respuesta["result"]

    try:
        pedir("opciones_actualizar", jd(FIX / "opciones_base.json"))
        pedir("opciones_actualizar", jd(FIX / "familias.json")[args.familia])
        pedir("generar_iniciar")
        while True:
            estado = pedir("generar_estado")
            if estado["estado"] == "listo":
                break
            if estado["estado"] == "error":
                raise RuntimeError(estado.get("error") or "generación fallida")
            time.sleep(0.5)
    finally:
        proc.stdin.close()
        proc.terminate()
    destino = directorio / f"{args.familia}.worker.srt"
    shutil.copy2(RSRT, destino)
    print(destino)


def cmd_python(args):
    cfg = dict(jd(args.cfg))
    assert_inmutables(cfg)
    directorio = Path(args.dir)
    salida = directorio / f"{args.familia}.python.srt"
    cfg["srt"] = str(salida)
    sandbox = directorio / "sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    entrada = directorio / f"{args.familia}.cfg.entrada.json"
    jw(entrada, cfg)
    entorno = dict(
        os.environ,
        SUBS_CONFIG_FILE=str(sandbox / "subtitulos_config.json"),
        SUBS_LOG_FILE=str(sandbox / "subtitulos.log"),
        SUBS_CACHE_TRAD_FILE=str(sandbox / "traducciones_cache.json"),
        SUBS_LOCK_FILE=str(sandbox / ".subtitulos.lock"),
        DISPLAY="",
        PYTHONHASHSEED="0",
        PYTHONPATH=str(PREFIX),
    )
    subprocess.run(
        [sys.executable, "-c", HIJO, str(entrada), str(PREFIX), PROY, TL],
        env=entorno,
        cwd=str(PREFIX),
        check=True,
    )
    print(salida)


def primer_diff(a, b):
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def cmd_comparar(args):
    x = Path(args.worker).read_bytes()
    y = Path(args.python_).read_bytes()
    reporte = {
        "familia": args.familia,
        "sha_worker": sha(args.worker),
        "sha_python": sha(args.python_),
        "bytes_worker": len(x),
        "bytes_python": len(y),
        "byte_a_byte": x == y,
        "primer_diff": primer_diff(x, y),
        "diff": "".join(
            difflib.unified_diff(
                x.decode("utf-8", "replace").splitlines(True),
                y.decode("utf-8", "replace").splitlines(True),
                fromfile="worker",
                tofile="python",
                n=2,
            )
        )[:4000],
    }
    jw(FIX / "reportes" / f"{args.familia}.json", reporte)
    jw(FIX / "ultimo_reporte.json", reporte)
    print(json.dumps(reporte, ensure_ascii=False, indent=2))
    return 0 if reporte["byte_a_byte"] else 1


def cmd_matriz(args):
    directorio = nueva_dir()
    print(f"dir={directorio}")
    resultado = 0
    for familia in jd(FIX / "familias.json"):
        print(f"--- {familia} ---", flush=True)
        comunes = argparse.Namespace(familia=familia, dir=str(directorio))
        cmd_worker(comunes)
        cmd_cfg(comunes)
        cmd_python(
            argparse.Namespace(
                familia=familia,
                dir=str(directorio),
                cfg=str(directorio / f"{familia}.cfg.json"),
            )
        )
        codigo = cmd_comparar(
            argparse.Namespace(
                familia=familia,
                worker=str(directorio / f"{familia}.worker.srt"),
                python_=str(directorio / f"{familia}.python.srt"),
            )
        )
        resultado = max(resultado, codigo)
    return resultado


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "accion",
        choices=["snapshot", "cfg", "worker", "python", "comparar", "matriz"],
    )
    parser.add_argument("--familia", default="base")
    parser.add_argument("--dir", default=str(nueva_dir()))
    parser.add_argument("--cfg")
    parser.add_argument("--worker")
    parser.add_argument("--python", dest="python_")
    args = parser.parse_args()
    acciones = {
        "snapshot": cmd_snapshot,
        "cfg": cmd_cfg,
        "worker": cmd_worker,
        "python": cmd_python,
        "comparar": cmd_comparar,
        "matriz": cmd_matriz,
    }
    return acciones[args.accion](args) or 0


if __name__ == "__main__":
    sys.exit(main())
