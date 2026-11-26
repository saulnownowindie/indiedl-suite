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
import re
import secrets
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
REPORTES_CORPUS = FIX / "reportes_corpus"
C1_ENV = "SUBS_SPIKE_C1_ALLOW"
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
# `txt` es gobernado por la UI (opción efímera): la matriz base lo deja
# apagado y la matriz TXT lo enciende; el resto de inmutables no cambia.
INMUTABLES_TXT = {**INMUTABLES, "txt": True}
# Con guion, `cfg["guion"]` es la copia aislada; el resto sigue inmutable.
INMUTABLES_GUION = {k: v for k, v in INMUTABLES.items() if k != "guion"}

HIJO = r"""
import json, sys
from pathlib import Path
cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
sys.path.insert(0, sys.argv[2])
import subtitulos as motor
info = motor.leer_timeline_actual()
# El worker refresca la timeline varias veces antes de generar; sin esos
# refrescos _intervalos_clips() no ve clips largos y ajustar_a_clips() no ancla.
for _ in range(2):
    info = motor.leer_timeline_actual()
if tuple(info) != (sys.argv[3], sys.argv[4]):
    raise SystemExit("timeline incorrecta en el proceso python-puro")
if not motor.timeline or not int(motor.timeline.GetTrackCount("audio") or 0):
    raise SystemExit("timeline sin pistas de audio visibles en el proceso python-puro")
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


def assert_inmutables(cfg, esperado=None):
    for clave, valor in (esperado or INMUTABLES).items():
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
    nombre_familia = getattr(args, "opciones_familia", args.familia)
    bw.backend.opciones_actualizar(jd(FIX / "familias.json")[nombre_familia])
    if getattr(args, "txt", False):
        bw.backend.opciones_actualizar({"txt": True})
    guion = getattr(args, "guion_handle", None)
    if guion:
        bw.backend.registrar_archivo(
            {
                "kind": "guion",
                "handle": guion,
                "ruta": getattr(args, "guion_ruta", ""),
            }
        )
        bw.backend.opciones_actualizar({"guion": guion})
    if getattr(args, "allow", None):
        bw._C1_ENTRADAS = [bw.FIXTURE] + bw._parsear_c1(args.allow)
        entrada = bw._C1_ENTRADAS[-1]
        cfg = bw.backend._cfg_generacion(entrada)
    else:
        cfg = bw.backend._cfg_generacion()
    esperado = (
        INMUTABLES_GUION
        if guion
        else INMUTABLES_TXT
        if getattr(args, "txt", False)
        else INMUTABLES
    )
    assert_inmutables(cfg, esperado)
    if guion and cfg.get("guion") != getattr(args, "guion_ruta", ""):
        raise AssertionError("el guion no resolvió a la copia aislada")
    salida = Path(args.dir) / f"{args.familia}.cfg.json"
    jw(salida, cfg)
    print(salida)


def cmd_worker(args):
    directorio = Path(args.dir)
    directorio.mkdir(parents=True, exist_ok=True)
    entorno = dict(os.environ)
    allow = getattr(args, "allow", None)
    if allow:
        entorno[C1_ENV] = allow
    proc = subprocess.Popen(
        [sys.executable, str(SPIKE / "backend_worker.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        cwd=str(SPIKE),
        env=entorno,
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
        pedir(
            "opciones_actualizar",
            jd(FIX / "familias.json")[getattr(args, "opciones_familia", args.familia)],
        )
        if getattr(args, "txt", False):
            pedir("opciones_actualizar", {"txt": True})
        guion = getattr(args, "guion_handle", None)
        if guion:
            pedir(
                "registrar_archivo",
                {
                    "kind": "guion",
                    "handle": guion,
                    "ruta": getattr(args, "guion_ruta", ""),
                },
            )
            pedir("opciones_actualizar", {"guion": guion})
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
    origen = Path(getattr(args, "salida", None) or RSRT)
    shutil.copy2(origen, destino)
    if getattr(args, "txt", False):
        txt_origen = origen.parent / f"{origen.stem}_transcripcion.txt"
        shutil.copy2(txt_origen, directorio / f"{args.familia}.worker.txt")
    print(destino)


def cmd_python(args):
    cfg = dict(jd(args.cfg))
    # El worker revoca (borra) su copia al terminar: el proceso Python puro
    # necesita su propia copia del MISMO contenido, no la ruta ya borrada.
    guion_python = getattr(args, "guion_python", None)
    if guion_python:
        cfg["guion"] = guion_python
    esperado = (
        INMUTABLES_GUION
        if cfg.get("guion")
        else INMUTABLES_TXT
        if getattr(args, "txt", False)
        else INMUTABLES
    )
    assert_inmutables(cfg, esperado)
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
    proyecto = getattr(args, "proyecto", PROY)
    timeline = getattr(args, "timeline", TL)
    subprocess.run(
        [sys.executable, "-c", HIJO, str(entrada), str(PREFIX), proyecto, timeline],
        env=entorno,
        cwd=str(PREFIX),
        check=True,
    )
    if getattr(args, "txt", False):
        txt_origen = salida.parent / f"{salida.stem}_transcripcion.txt"
        shutil.copy2(txt_origen, directorio / f"{args.familia}.python.txt")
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
    reportes = Path(getattr(args, "reportes", None) or FIX / "reportes")
    jw(reportes / f"{args.familia}.json", reporte)
    jw(FIX / "ultimo_reporte.json", reporte)
    print(json.dumps(reporte, ensure_ascii=False, indent=2))
    return 0 if reporte["byte_a_byte"] else 1


def cmd_comparar_txt(args):
    x = Path(args.worker).read_bytes()
    y = Path(args.python_).read_bytes()
    reporte = {
        "familia": args.familia,
        "salida": "txt",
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
    reportes = FIX / "reportes_txt"
    reportes.mkdir(parents=True, exist_ok=True)
    jw(reportes / f"{args.familia}.json", reporte)
    print(json.dumps(reporte, ensure_ascii=False, indent=2))
    return 0 if reporte["byte_a_byte"] else 1


def _resolve():
    sys.path.append("/opt/resolve/Developer/Scripting/Modules")
    import DaVinciResolveScript as dvr

    return dvr.scriptapp("Resolve")


def _estado_resolve():
    resolve = _resolve()
    if not resolve:
        raise RuntimeError("Resolve no disponible")
    manager = resolve.GetProjectManager()
    proyecto = manager.GetCurrentProject() if manager else None
    timeline = proyecto.GetCurrentTimeline() if proyecto else None
    return (
        proyecto.GetName() if proyecto else None,
        timeline.GetName() if timeline else None,
    )


def _activar_resolve(proyecto, timeline):
    resolve = _resolve()
    manager = resolve.GetProjectManager()
    actual = manager.GetCurrentProject() if manager else None
    if not actual or actual.GetName() != proyecto:
        if not manager.LoadProject(proyecto):
            raise RuntimeError(f"No se pudo cargar el proyecto {proyecto}")
        actual = manager.GetCurrentProject()
    actual_tl = actual.GetCurrentTimeline()
    if not actual_tl or actual_tl.GetName() != timeline:
        for indice in range(1, actual.GetTimelineCount() + 1):
            candidata = actual.GetTimelineByIndex(indice)
            if candidata and candidata.GetName() == timeline:
                if not actual.SetCurrentTimeline(candidata):
                    raise RuntimeError(f"No se pudo abrir la timeline {timeline}")
                break
        else:
            raise RuntimeError(f"No se encontró la timeline {timeline}")
    estado = _estado_resolve()
    if estado != (proyecto, timeline):
        raise RuntimeError(
            f"Resolve quedó en {estado!r}, esperado {(proyecto, timeline)!r}"
        )


def _restaurar_resolve(inicial):
    """Restaura proyecto/timeline sin ocultar el veredicto de paridad."""
    resolve = _resolve()
    if not resolve:
        return "error:Resolve no disponible"
    proyecto, timeline = inicial
    if not proyecto or (proyecto == "Untitled Project" and not timeline):
        return "ok:sin proyecto que restaurar"
    manager = resolve.GetProjectManager()
    actual = manager.GetCurrentProject() if manager else None
    if not actual or actual.GetName() != proyecto:
        if not manager or not manager.LoadProject(proyecto):
            return f"error:no se pudo cargar {proyecto}"
        actual = manager.GetCurrentProject()
    if timeline:
        actual_tl = actual.GetCurrentTimeline() if actual else None
        if not actual_tl or actual_tl.GetName() != timeline:
            encontrada = None
            if actual:
                for indice in range(1, actual.GetTimelineCount() + 1):
                    candidata = actual.GetTimelineByIndex(indice)
                    if candidata and candidata.GetName() == timeline:
                        encontrada = candidata
                        break
            if not encontrada or (actual and not actual.SetCurrentTimeline(encontrada)):
                return f"error:no se pudo abrir {timeline}"
    try:
        final = _estado_resolve()
    except RuntimeError as exc:
        return f"error:{exc}"
    return "ok" if final == inicial else f"error:quedó en {final!r}"


def cmd_corpus(args):
    """Paridad worker vs Python en timelines reales, con C1 opt-in por env."""
    manifest = jd(args.manifest)
    directorio = Path(args.dir)
    directorio.mkdir(parents=True, exist_ok=True)
    REPORTES_CORPUS.mkdir(parents=True, exist_ok=True)
    fallos = 0
    total = 0
    inicial = _estado_resolve()
    print(f"estado_inicial={inicial!r}", flush=True)
    try:
        for caso in manifest["casos"]:
            total += 1
            ident = caso["id"]
            print(
                f"--- {ident} ({caso['proyecto']} / {caso['timeline']}) ---", flush=True
            )
            _activar_resolve(caso["proyecto"], caso["timeline"])
            allow = json.dumps(
                {
                    "version": 1,
                    "allowed": [
                        {
                            "id": f"c1-{ident}",
                            "proyecto": caso["proyecto"],
                            "timeline": caso["timeline"],
                            "salida": caso["salida"],
                        }
                    ],
                }
            )
            salida = _SALIDA / caso["salida"]
            comunes = argparse.Namespace(
                familia=ident,
                dir=str(directorio),
                allow=allow,
                salida=str(salida),
                opciones_familia="base",
            )
            cmd_worker(comunes)
            cmd_cfg(comunes)
            cfg_path = directorio / f"{ident}.cfg.json"
            cmd_python(
                argparse.Namespace(
                    familia=ident,
                    dir=str(directorio),
                    cfg=str(cfg_path),
                    proyecto=caso["proyecto"],
                    timeline=caso["timeline"],
                )
            )
            codigo = cmd_comparar(
                argparse.Namespace(
                    familia=ident,
                    worker=str(directorio / f"{ident}.worker.srt"),
                    python_=str(directorio / f"{ident}.python.srt"),
                    reportes=str(REPORTES_CORPUS),
                )
            )
            if codigo:
                fallos += 1
    finally:
        print(f"restaurando={inicial!r}", flush=True)
        try:
            restauracion = _restaurar_resolve(inicial)
        except Exception as exc:
            restauracion = f"error:{type(exc).__name__}: {exc}"
        print(
            f"resumen={total - fallos}/{total} byte_a_byte diff={fallos} "
            f"restauracion={restauracion}",
            flush=True,
        )
    return fallos | (2 if not restauracion.startswith("ok") else 0)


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


def cmd_matriz_txt(args):
    directorio = nueva_dir()
    print(f"dir={directorio}")
    resultado = 0
    for familia in jd(FIX / "familias.json"):
        print(f"--- {familia} (txt) ---", flush=True)
        comunes = argparse.Namespace(familia=familia, dir=str(directorio), txt=True)
        cmd_worker(comunes)
        cmd_cfg(comunes)
        cmd_python(
            argparse.Namespace(
                familia=familia,
                dir=str(directorio),
                cfg=str(directorio / f"{familia}.cfg.json"),
                txt=True,
            )
        )
        codigo = cmd_comparar_txt(
            argparse.Namespace(
                familia=familia,
                worker=str(directorio / f"{familia}.worker.txt"),
                python_=str(directorio / f"{familia}.python.txt"),
            )
        )
        resultado = max(resultado, codigo)
    return resultado


def cmd_matriz_guion(args):
    """Dos casos: sin guion y con un guion copiado al sandbox por handle."""
    directorio = nueva_dir()
    print(f"dir={directorio}")
    bw = importar_worker()
    bw.IMPORTADOS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Guion REAL del propio audio, con una sola diferencia ortográfica:
    # "AI" -> "A.I.". Así se demuestra que el handle cambia la salida y que
    # ambas vías (worker y motor puro) aplican exactamente la misma corrección.
    lineas = []
    for linea in RSRT.read_text(encoding="utf-8").splitlines():
        limpia = re.sub(r"<[^>]+>", "", linea).strip()
        if not limpia or limpia.isdigit() or "-->" in limpia:
            continue
        lineas.append(limpia)
    contenido = " ".join(" ".join(lineas).split())
    contenido = re.sub(r"\b(?:AI|A\.I\.)\b", "A.I.", contenido)
    if "A.I." not in contenido:
        raise AssertionError("el audio de prueba no contiene la palabra AI")
    resultado = 0
    for nombre, con_guion in (("sin_guion", False), ("con_guion", True)):
        print(f"--- {nombre} ---", flush=True)
        handle, ruta = None, ""
        if con_guion:
            handle = "g-" + secrets.token_hex(16)
            ruta = str(bw.IMPORTADOS_DIR / f"{handle}.txt")
            Path(ruta).write_text(contenido, encoding="utf-8")
        comunes = argparse.Namespace(
            familia="base",
            dir=str(directorio),
            opciones_familia="base",
            guion_handle=handle,
            guion_ruta=ruta,
        )
        # cfg primero: registra el handle en este proceso mientras la copia
        # existe; el worker lo registrará de nuevo y lo revocará al terminar.
        cmd_cfg(comunes)
        cmd_worker(comunes)
        ruta_python = ""
        if con_guion:
            ruta_python = str(directorio / f"{handle}.python-guion.txt")
            Path(ruta_python).write_text(contenido, encoding="utf-8")
        cmd_python(
            argparse.Namespace(
                familia="base",
                dir=str(directorio),
                cfg=str(directorio / "base.cfg.json"),
                guion_handle=handle,
                guion_ruta=ruta,
                guion_python=ruta_python,
            )
        )
        codigo = cmd_comparar(
            argparse.Namespace(
                familia=f"guion_{nombre}",
                worker=str(directorio / "base.worker.srt"),
                python_=str(directorio / "base.python.srt"),
            )
        )
        resultado = max(resultado, codigo)
        if con_guion:
            Path(ruta).unlink(missing_ok=True)
    return resultado


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "accion",
        choices=[
            "snapshot",
            "cfg",
            "worker",
            "python",
            "comparar",
            "matriz",
            "matriz_txt",
            "matriz_guion",
            "corpus",
        ],
    )
    parser.add_argument("--familia", default="base")
    parser.add_argument("--manifest", default=str(FIX / "corpus_real.json"))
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
        "matriz_txt": cmd_matriz_txt,
        "matriz_guion": cmd_matriz_guion,
        "corpus": cmd_corpus,
    }
    return acciones[args.accion](args) or 0


if __name__ == "__main__":
    sys.exit(main())
