#!/usr/bin/env python3
"""Selector nativo de carpetas vía XDG Desktop Portal (Plasma / GTK).

Se ejecuta con el python3 del sistema (el que tiene PyGObject), no con el venv.
Uso: python3 native_filechooser.py "Título" "/ruta/inicial"
Imprime SOLO la ruta elegida en stdout. Cancela o error => salida vacía.
"""

import os
import sys


def a_ruta(uri):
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


def main():
    titulo = sys.argv[1] if len(sys.argv) > 1 else "Seleccionar carpeta"
    inicial = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~")
    if not os.path.isdir(inicial):
        inicial = os.path.expanduser("~")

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
    token = "tk%d" % (abs(hash((titulo, os.getpid()))) % 10**9)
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
                elegida["path"] = a_ruta(str(uris[0]))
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
        "directory": GLib.Variant("b", True),
        "modal_dialog": GLib.Variant("b", True),
        "accept_label": GLib.Variant("s", "Elegir esta carpeta"),
    }
    opciones["current_folder"] = GLib.Variant("ay", os.fsencode(inicial) + b"\0")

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
    if ruta and os.path.isdir(ruta):
        print(ruta)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
