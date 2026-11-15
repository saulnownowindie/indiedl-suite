"""Refresco automático y silencioso de las cookies de YouTube para IndieDL.

Pensado para correr como tarea programada (Windows Task Scheduler) una vez al
dia y al iniciar sesion. No muestra ventanas: usa pythonw. Deja un registro
pequeno en youtube_cookies_refresh.log para que puedas confirmar que funciona
sin tener que auditar nada a mano.

Funciona AUN SI EL NAVEGADOR ESTA ABIERTO: yt_cookies exporta la base de
cookies con una copia SQLite de solo lectura (modo immutable), asi que no
depende de que cierres Helium/Chrome.
"""
import os
import sys
import time
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import yt_cookies

LOG = os.path.join(BASE, "youtube_cookies_refresh.log")


def _log(mensaje):
    linea = "%s  %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), mensaje)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(linea)
    except OSError:
        pass


def main():
    _log("refresco iniciado")
    try:
        ruta, info = yt_cookies.asegurar(log=_log, forzar=True)
    except Exception as exc:
        _log("ERROR: %s: %s" % (type(exc).__name__, exc))
        return 1
    if ruta:
        _log("OK: %s" % info.get("mensaje", ""))
        return 0
    # No se pudo refrescar (p.ej. navegador sin sesion). Se conserva el archivo
    # anterior; no es un error fatal para la tarea.
    _log("sin cambios: %s" % info.get("mensaje", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
