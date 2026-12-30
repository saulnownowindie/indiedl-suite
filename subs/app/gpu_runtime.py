"""Detección del dispositivo y preparación opcional de CUDA para faster-whisper."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _app_dir() -> Path:
    return Path(__file__).resolve().parent


def _precargar_libs_linux(rutas: list[Path]) -> list:
    """Carga las librerías CUDA 12 antes de que ctranslate2 las busque.

    En Linux, cambiar LD_LIBRARY_PATH con ``os.environ`` después de arrancar
    Python no afecta a ``dlopen()``: el cargador guarda la variable al inicio
    del proceso. Por eso, aunque los paquetes nvidia-*-cu12 estén instalados en
    el venv, ctranslate2 fallaba con "Library libcublas.so.12 is not found".
    Precargarlas con ctypes (RTLD_GLOBAL) las registra por SONAME y después
    ``dlopen("libcublas.so.12")`` las encuentra.
    """
    import ctypes

    manejadores = []
    # ctranslate2 4.x está compilado contra CUDA 12 y cuDNN 9.
    for nombre in ("libcublasLt.so.12", "libcublas.so.12", "libcudnn.so.9"):
        for ruta in rutas:
            candidato = ruta / nombre
            if not candidato.is_file():
                continue
            try:
                manejadores.append(
                    ctypes.CDLL(str(candidato), mode=ctypes.RTLD_GLOBAL))
                break
            except OSError:
                continue
    return manejadores


def preparar_cuda() -> list[str]:
    """Registra librerías CUDA del instalador o de los paquetes NVIDIA."""
    app = _app_dir()
    bases = [app / "cuda-runtime", app.parent / "cuda-runtime"]
    bases.extend(Path(p) / "nvidia" for p in sys.path if p and Path(p).is_dir())
    # El ejecutable empaquetado no conserva el sys.path de Python; en la PC
    # donde se instala, CUDA puede estar en la instalación de Python 3.12.
    local = os.environ.get("LOCALAPPDATA")
    if local:
        bases.append(Path(local) / "Programs" / "Python" / "Python312"
                     / "Lib" / "site-packages" / "nvidia")

    rutas = []
    for base in bases:
        if not base.is_dir():
            continue
        if base.name.lower() == "nvidia":
            for sub in base.iterdir():
                if not sub.is_dir() or "cu11" in sub.name.lower():
                    continue
                for libdir in ("bin", "lib"):
                    if (sub / libdir).is_dir():
                        rutas.append(sub / libdir)
        else:
            rutas.append(base)
            rutas.extend(p for p in base.rglob("*") if p.is_dir())
    rutas = list(dict.fromkeys(p for p in rutas if p.is_dir()))
    if not rutas:
        return []
    cargadores = []
    for ruta in rutas:
        try:
            if hasattr(os, "add_dll_directory"):
                cargadores.append(os.add_dll_directory(str(ruta)))
        except (AttributeError, OSError):
            pass
    os.environ["PATH"] = os.pathsep.join(
        [str(p) for p in rutas] + [os.environ.get("PATH", "")])
    if os.name != "nt":
        os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(
            [str(p) for p in rutas] + [os.environ.get("LD_LIBRARY_PATH", "")])
        cargadores.extend(_precargar_libs_linux(rutas))
    # Mantiene vivos los objetos que registran las librerías (Windows DLL
    # directories y CDLL de Linux).
    global _DLL_HANDLES
    _DLL_HANDLES = cargadores
    return [str(p) for p in rutas]


def _nvidia_smi_exe() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe and os.name == "nt":
        candidatos = [
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
        ]
        exe = next((str(p) for p in candidatos if p.is_file()), None)
    return exe


def _consultar_smi(argumentos: list[str]) -> str | None:
    exe = _nvidia_smi_exe()
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, *argumentos],
            capture_output=True,
            text=True,
            timeout=8,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def nvidia_info() -> str | None:
    """Devuelve el nombre de una GPU NVIDIA disponible o None si no se detecta."""
    salida = _consultar_smi(["--query-gpu=name", "--format=csv,noheader"])
    if not salida:
        return None
    nombre = next((line.strip() for line in salida.splitlines()
                   if line.strip()), "")
    return nombre or None


def vram_libre_mb() -> int | None:
    """VRAM libre de la primera GPU NVIDIA, en MiB, o None si no se sabe."""
    salida = _consultar_smi(
        ["--query-gpu=memory.free", "--format=csv,noheader,nounits"])
    if not salida:
        return None
    for linea in salida.splitlines():
        try:
            return int(float(linea.strip()))
        except ValueError:
            continue
    return None


def procesos_gpu(limite: int = 4) -> list[str]:
    """Procesos que más VRAM usan en la GPU (para diagnosticar OOM)."""
    salida = _consultar_smi(
        ["--query-compute-apps=pid,process_name,used_memory",
         "--format=csv,noheader,nounits"])
    if not salida:
        return []
    procesos = []
    for linea in salida.splitlines():
        partes = linea.rsplit(",", 2)
        if len(partes) != 3:
            continue
        pid, nombre, usado = (p.strip() for p in partes)
        try:
            mb = int(float(usado))
        except ValueError:
            continue
        nombre = Path(nombre).name or nombre or f"pid {pid}"
        procesos.append((mb, f"{nombre} {mb} MB"))
    procesos.sort(reverse=True)
    return [texto for _, texto in procesos[:limite]]


_DLL_HANDLES = []
