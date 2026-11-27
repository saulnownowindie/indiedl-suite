"""Selector de archivos y carpetas con el diálogo nativo del escritorio.

Es la misma solución pulida que ya usa MusoSoup: primero XDG Desktop Portal
(diálogo nativo de Plasma/GTK), después kdialog, zenity y, como último
recurso, el Tk clásico. La ventana Tk padre se oculta mientras el diálogo
nativo está abierto y se restaura al cerrar.

Uso desde la UI:

    from selector_archivos import elegir_archivo, elegir_carpeta

    ruta = elegir_archivo("Grabación cruda", [("Audio o vídeo", "*.wav *.mp4")],
                          inicial="/home/saulgoodman", parent=self.root)
    carpeta = elegir_carpeta("Carpeta de salida", inicial=ruta, parent=self.root)

Cancelar devuelve "" y NO abre otro diálogo.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


_PYTHON_GI = None  # caché del intérprete del sistema que tiene PyGObject


def _python_con_gi():
    """Devuelve un python3 con PyGObject, distinto del venv de la app."""
    global _PYTHON_GI
    if _PYTHON_GI:
        return _PYTHON_GI
    vistos = set()
    candidatos = [
        "/usr/bin/python3",
        "/usr/local/bin/python3",
        shutil.which("python3"),
        sys.executable,
    ]
    for exe in candidatos:
        if not exe or exe in vistos or not os.path.exists(exe):
            continue
        vistos.add(exe)
        try:
            comprobacion = subprocess.run(
                [
                    exe,
                    "-c",
                    "import gi; gi.require_version('Gio', '2.0'); "
                    "from gi.repository import Gio, GLib",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except Exception:
            continue
        if comprobacion.returncode == 0:
            _PYTHON_GI = exe
            return exe
    return None


def _a_ruta(uri):
    """Convierte file:///ruta/con%20espacios en /ruta/con espacios."""
    try:
        from gi.repository import GLib

        nombre, _ = GLib.filename_from_uri(uri)
        if nombre:
            return os.path.normpath(nombre)
    except Exception:
        pass
    from urllib.parse import unquote, urlparse

    return os.path.normpath(unquote(urlparse(uri).path))


def _inicial_como_carpeta(inicial):
    """Para FileChooser.current_folder siempre hace falta una carpeta."""
    inicial = os.path.expanduser(str(inicial or "~"))
    if os.path.isdir(inicial):
        return inicial
    if os.path.isfile(inicial):
        return os.path.dirname(inicial) or os.path.expanduser("~")
    return os.path.expanduser("~")


# ── modo --portal: se ejecuta con el python3 del sistema (tiene gi) ──


def _filtros_portal(filtros):
    """[('Nombre', '*.wav *.mp4')] -> GLib.Variant('a(sa(us))', ...)"""
    from gi.repository import GLib

    salida = []
    for nombre, patrones in filtros:
        simply = []
        for patron in str(patrones).split():
            patron = patron.strip()
            if patron:
                simply.append((0, patron))
        if simply:
            salida.append((str(nombre), simply))
    return GLib.Variant("a(sa(us))", salida)


def _portal(args):
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except Exception as exc:
        print(f"PyGObject no disponible: {exc}", file=sys.stderr)
        return 2

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    proxy = Gio.DBusProxy.new_sync(
        bus,
        Gio.DBusProxyFlags.NONE,
        None,
        "org.freedesktop.portal.Desktop",
        "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.FileChooser",
        None,
    )

    # Handle de la solicitud: /org/freedesktop/portal/desktop/request/<sender>/<token>
    sender = bus.get_unique_name()[1:].replace(".", "_").replace("-", "_")
    token = "tk%d" % (abs(hash((args.titulo, args.modo, os.getpid()))) % 10**9)
    handle = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    elegida = {"path": ""}
    loop = GLib.MainLoop()

    def responder(conn, sender_name, object_path, interface, signal, params, *_):
        if object_path != handle or signal != "Response":
            return
        codigo, resultados = params
        if codigo == 0:
            uris = resultados.get("uris") or []
            if uris:
                elegida["path"] = _a_ruta(str(uris[0]))
        loop.quit()

    suscripcion = bus.signal_subscribe(
        None,
        "org.freedesktop.portal.Request",
        "Response",
        handle,
        None,
        Gio.DBusSignalFlags.NONE,
        responder,
    )

    def expirar():
        loop.quit()
        return False

    GLib.timeout_add_seconds(600, expirar)

    opciones = {
        "directory": GLib.Variant("b", args.modo == "carpeta"),
        "modal_dialog": GLib.Variant("b", True),
        "accept_label": GLib.Variant(
            "s", "Elegir esta carpeta" if args.modo == "carpeta" else "Abrir"
        ),
        "current_folder": GLib.Variant(
            "ay", os.fsencode(_inicial_como_carpeta(args.inicial)) + b"\0"
        ),
    }
    if args.modo == "archivo" and args.filtros:
        try:
            filtros = json.loads(args.filtros)
            opciones["filters"] = _filtros_portal(filtros)
        except Exception as exc:
            print(f"Filtros inválidos: {exc}", file=sys.stderr)

    try:
        proxy.call_sync(
            "OpenFile",
            GLib.Variant("(ssa{sv})", ("", token, opciones)),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        loop.run()
    except Exception as exc:
        print(f"Portal FileChooser falló: {exc}", file=sys.stderr)
        return 3
    finally:
        try:
            bus.signal_unsubscribe(suscripcion)
        except Exception:
            pass

    ruta = elegida["path"]
    if not ruta:
        return 1
    if args.modo == "carpeta" and not os.path.isdir(ruta):
        return 1
    if args.modo == "archivo" and not os.path.isfile(ruta):
        return 1
    print(ruta)
    return 0


# ── modo normal: lo llama la UI dentro del venv ──


def _kdialog_zenity(titulo, inicial, modo, filtros):
    """Prueba kdialog y zenity. Devuelve (ruta, cancelado)."""
    if modo == "carpeta":
        comandos = [
            ["kdialog", "--getexistingdirectory", inicial, titulo],
            [
                "zenity",
                "--file-selection",
                "--directory",
                f"--filename={inicial}/",
                f"--title={titulo}",
            ],
        ]
    else:
        filtro_kdialog = "\n".join(
            " ".join(str(p) for p in str(patrones).split()) + " | " + str(nombre)
            for nombre, patrones in filtros
        )
        comandos = [
            ["kdialog", "--getopenfilename", inicial, filtro_kdialog, titulo],
            [
                "zenity",
                "--file-selection",
                f"--filename={inicial}/",
                f"--title={titulo}",
            ]
            + [
                f"--file-filter={nombre} | "
                + " ".join(str(p) for p in str(patrones).split())
                for nombre, patrones in filtros
            ],
        ]

    for cmd in comandos:
        exe = cmd[0]
        if not shutil.which(exe):
            continue
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=660)
        except Exception:
            continue
        ruta = proc.stdout.strip().splitlines()
        ruta = ruta[0].strip() if ruta else ""
        if not ruta:
            # El usuario canceló: no abrir otro diálogo.
            return "", True
        ruta = os.path.normpath(ruta)
        valido = os.path.isdir(ruta) if modo == "carpeta" else os.path.isfile(ruta)
        return (ruta if valido else ""), True
    return "", False


def _tk(titulo, inicial, modo, filtros, parent):
    from tkinter import filedialog

    try:
        if modo == "carpeta":
            return filedialog.askdirectory(
                title=titulo, initialdir=inicial, parent=parent
            )
        return filedialog.askopenfilename(
            title=titulo, initialdir=inicial, filetypes=filtros, parent=parent
        )
    except Exception:
        return ""


def _elegir(titulo, filtros, inicial, modo, parent):
    """Abre el diálogo y devuelve la ruta, o '' si el usuario cancela.

    La ventana padre NO se oculta en el portal nativo: era modal y, al
    restaurar un withdraw() bajo Wayland/Xwayland, a veces quedaba invisible y
    parecía que la app se había cerrado al cancelar. Sólo se oculta para el
    viejo selector Tk, y cada paso de la restauración va por separado para
    que un fallo de focus_force() nunca deje la ventana escondida.
    """
    inicial = _inicial_como_carpeta(inicial)
    python_gi = _python_con_gi()
    if python_gi:
        cmd = [
            python_gi,
            os.path.abspath(__file__),
            "--portal",
            "--titulo",
            titulo,
            "--inicial",
            inicial,
            "--modo",
            modo,
        ]
        if modo == "archivo" and filtros:
            cmd += ["--filtros", json.dumps(filtros)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=660)
            ruta = proc.stdout.strip().splitlines()
            ruta = ruta[0].strip() if ruta else ""
            if proc.returncode == 0 and ruta:
                return ruta
            if proc.returncode in (1, 0):
                return ""  # canceló: volver al menú, sin abrir otro diálogo
            # 2/3 = portal no disponible o falló: seguir con los respaldos
        except Exception:
            pass

    ruta, cancelado = _kdialog_zenity(titulo, inicial, modo, filtros)
    if cancelado:
        return ruta

    # Último recurso: el Tk clásico. Ahí sí conviene ocultar la ventana
    # principal mientras el diálogo hijo está abierto.
    oculto = False
    if parent is not None:
        try:
            parent.withdraw()
            oculto = True
        except Exception:
            pass
    try:
        return _tk(titulo, inicial, modo, filtros, parent)
    finally:
        if oculto:
            for accion in ("deiconify", "lift", "focus_force"):
                try:
                    getattr(parent, accion)()
                except Exception:
                    pass


def elegir_archivo(titulo="Seleccionar archivo", filtros=None, inicial="", parent=None):
    """Abre el diálogo nativo para elegir un archivo. Devuelve '' si cancela."""
    filtros = filtros or [("Todos", "*.*")]
    return _elegir(titulo, filtros, inicial or "~", "archivo", parent)


def elegir_carpeta(titulo="Seleccionar carpeta", inicial="", parent=None):
    """Abre el diálogo nativo para elegir una carpeta. Devuelve '' si cancela."""
    return _elegir(titulo, [], inicial or "~", "carpeta", parent)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--portal", action="store_true")
    parser.add_argument("--titulo", default="Seleccionar archivo")
    parser.add_argument("--inicial", default="")
    parser.add_argument("--modo", choices=("archivo", "carpeta"), default="archivo")
    parser.add_argument("--filtros", default="")
    args = parser.parse_args()
    if args.portal:
        return _portal(args)
    # Permite probar el helper directamente sin portal():
    #   python3 selector_archivos.py --titulo "Prueba" --modo archivo
    elegir = elegir_archivo if args.modo == "archivo" else elegir_carpeta
    if args.modo == "archivo":
        filtros = json.loads(args.filtros) if args.filtros else [("Todos", "*.*")]
        print(elegir(args.titulo, filtros, args.inicial, None))
    else:
        print(elegir(args.titulo, args.inicial, None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
