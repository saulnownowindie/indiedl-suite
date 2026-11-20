#!/usr/bin/env python3
"""Lanzador de Indie Now Subtítulos para el menú Scripts de DaVinci Resolve.

En Windows el lanzador busca ``%LOCALAPPDATA%\\IndieDL\\subs\\subtitulos.py``
y ``pythonw.exe``. En Linux la app vive en ``~/.local/share/Subs-Now`` y usa
``venv/bin/python``. Este archivo reemplaza al de Windows en:

    ~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/Indie Now - Subtitulos.py

y también en cualquier copia vieja que haya quedado en otras carpetas de
scripts de Resolve (por ejemplo ``Scripts/Edit/SubsSaul.py``).

Marcador: indiedl-resolve-launcher-v1
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MARCADOR = "indiedl-resolve-launcher-v1"

HOME = Path.home()
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (HOME / ".local" / "share"))


def _candidatos():
    vistos = []
    extra = os.environ.get("SUBS_NOW_DIR")
    if extra:
        vistos.append(Path(extra).expanduser())
    vistos += [
        DATA_HOME / "Subs-Now",
        HOME / ".local" / "share" / "Subs-Now",
        HOME / "IndieDL" / "subs",
        HOME / ".local" / "share" / "IndieDL" / "subs",
    ]
    return vistos


def _app_dir():
    for carpeta in _candidatos():
        try:
            if (carpeta / "subtitulos.py").is_file():
                return carpeta
        except OSError:
            continue
    return None


def _python(app_dir: Path) -> str:
    for nombre in ("bin/python3", "bin/python"):
        candidato = app_dir / "venv" / nombre
        if candidato.is_file() and os.access(candidato, os.X_OK):
            return str(candidato)
    for nombre in ("python3", "python"):
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    return sys.executable


def _entorno_limpio() -> dict:
    env = os.environ.copy()
    for var in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "PYTHONSTARTUP"):
        env.pop(var, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _log(app_dir: Path | None, mensaje: str) -> None:
    try:
        base = app_dir or (DATA_HOME / "Subs-Now")
        base.mkdir(parents=True, exist_ok=True)
        with open(base / "lanzador.log", "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), mensaje))
    except OSError:
        pass


def _console(mensaje: str) -> None:
    """Escribe en la consola de Resolve sin romperse con el stdout de Fusion.

    Dentro de Resolve, ``sys.stdout`` puede ser el módulo ``fu_stdout``, que
    no tiene ``flush()``. Llamarlo directo aborta el launcher con
    ``AttributeError`` antes de abrir la app.
    """
    try:
        print("[Indie Now] " + str(mensaje))
    except Exception:
        pass
    try:
        flush = getattr(sys.stdout, "flush", None)
        if callable(flush):
            flush()
    except Exception:
        pass


def _avisar(mensaje: str) -> None:
    """Aviso visible desde Resolve (sin depender de tkinter)."""
    _console("ERROR: " + mensaje)
    for cmd in (
        ["kdialog", "--title", "Indie Now - Subtítulos", "--error", mensaje],
        ["zenity", "--error", "--title=Indie Now - Subtítulos", "--text=" + mensaje],
        ["xmessage", "-center", mensaje],
    ):
        if not shutil.which(cmd[0]):
            continue
        try:
            subprocess.run(cmd, timeout=60, check=False)
            return
        except Exception:
            continue
    try:
        import tkinter as tk
        from tkinter import messagebox

        raiz = tk.Tk()
        raiz.withdraw()
        messagebox.showerror("Indie Now - Subtítulos", mensaje, parent=raiz)
        raiz.destroy()
    except Exception:
        pass


def _cola(path: Path, max_lineas: int = 30) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - 12000))
            texto = f.read().decode("utf-8", "replace")
        lineas = [l.rstrip() for l in texto.splitlines() if l.strip()]
        return "\n".join(lineas[-max_lineas:])
    except OSError:
        return ""


def main() -> int:
    app_dir = _app_dir()
    if app_dir is None:
        buscados = "\n".join("  - %s" % (c / "subtitulos.py") for c in _candidatos())
        mensaje = (
            "Indie Now Subtítulos no está instalado o no se encontró.\n\n"
            "Buscado en:\n" + buscados +
            "\n\nInstalalo con:\n"
            "  cd cachyos && ./subs/instalar.sh\n"
            "o abrí el menú: Indie Now Subtítulos."
        )
        _log(None, "ERROR: no se encontró subtitulos.py.\n" + buscados)
        _avisar(mensaje)
        return 1

    script = app_dir / "subtitulos.py"
    python = _python(app_dir)
    errlog = app_dir / "lanzador_error.log"
    _log(app_dir, "Lanzando: %s %s (cwd=%s)" % (python, script, app_dir))
    _console("Abriendo Indie Now - Subtitulos...")

    salida = None
    try:
        if errlog.is_file() and errlog.stat().st_size > 2_000_000:
            errlog.write_text("", encoding="utf-8")
        salida = open(errlog, "ab")
        salida.write(("\n===== %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode())
        salida.flush()
    except OSError:
        salida = None

    try:
        proc = subprocess.Popen(
            [python, str(script)],
            cwd=str(app_dir),
            env=_entorno_limpio(),
            stdin=subprocess.DEVNULL,
            stdout=salida if salida else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if salida else subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except Exception as exc:
        _log(app_dir, "ERROR al iniciar: %r" % (exc,))
        _avisar("No se pudo abrir Indie Now Subtítulos:\n\n%r" % (exc,))
        return 1
    finally:
        if salida:
            salida.close()

    _log(app_dir, "Proceso iniciado: %d" % proc.pid)

    # Si se cae en los primeros segundos, mostramos el error real.
    limite = time.time() + 3.0
    while time.time() < limite and proc.poll() is None:
        time.sleep(0.1)

    if proc.poll() is not None:
        detalle = _cola(errlog) or _cola(app_dir / "lanzador.log")
        _log(app_dir, "El proceso terminó al iniciar (código %s).\n%s"
             % (proc.returncode, detalle))
        mensaje = "Indie Now Subtítulos se cerró al iniciar (código %s).\n" % proc.returncode
        mensaje += ("\nÚltimas líneas:\n\n" + detalle[-1500:]) if detalle else (
            "\nRevisá: " + str(errlog))
        _avisar(mensaje)
        return 1

    _log(app_dir, "Ventana en marcha (proceso %d)" % proc.pid)
    _console("Subtitulos iniciado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
