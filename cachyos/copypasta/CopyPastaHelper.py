#!/usr/bin/env python3
"""Asistente de portapapeles de Copy Pasta V2 para Linux (CachyOS / Arch).

La versión original usa ``CopyPastaHelper.ps1`` (Windows Forms). Este archivo
implementa el mismo protocolo de archivos petición/respuesta, pero con
Python + Pillow + wl-clipboard/xclip:

  petición  (clave=valor por línea): mode, filePath, saveDir, keepOriginal,
            keepAlpha, flatten, format.
  respuesta (líneas separadas por tab): FILE, OK, ERR.

Uso:
  CopyPastaHelper.py --request /tmp/CopyPastaV2/req.txt --response .../resp.txt
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    from PIL import Image
except Exception as exc:  # pragma: no cover - se informa en el protocolo
    Image = None
    _PIL_ERROR = exc
else:
    _PIL_ERROR = None


# ─────────────────────────────────────────────────────────────
# Protocolo petición / respuesta
# ─────────────────────────────────────────────────────────────
class Respuesta:
    def __init__(self, path: str):
        self.path = Path(path)
        self.lineas: list[str] = []

    def add(self, linea: str) -> None:
        self.lineas.append(linea)

    def error(self, mensaje: object) -> None:
        texto = " ".join(str(mensaje).replace("\r", " ").replace("\n", " ").split())
        self.add("ERR\t" + (texto or "Error desconocido"))

    def archivo(self, ruta: str, alpha: bool, ext: str, ancho: int, alto: int) -> None:
        self.add(
            "FILE\t%s\t%d\t%s\t%d\t%d"
            % (ruta, 1 if alpha else 0, ext, int(ancho), int(alto))
        )

    def escribir(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text("\n".join(self.lineas) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)


def leer_peticion(path: str) -> dict[str, str]:
    datos: dict[str, str] = {}
    try:
        texto = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return datos
    for linea in texto.splitlines():
        if "=" in linea:
            clave, valor = linea.split("=", 1)
            datos[clave.strip()] = valor
    return datos


# ─────────────────────────────────────────────────────────────
# Portapapeles: Wayland (wl-clipboard) y X11 (xclip)
# ─────────────────────────────────────────────────────────────
WL_COPY = shutil.which("wl-copy")
WL_PASTE = shutil.which("wl-paste")
XCLIP = shutil.which("xclip")
TIENE_WAYLAND = bool(os.environ.get("WAYLAND_DISPLAY"))
TIENE_X11 = bool(os.environ.get("DISPLAY"))


def _ejecutar(cmd: list[str], datos: bytes | None = None, timeout: int = 25,
              capturar: bool = True, nueva_sesion: bool = False):
    # wl-copy/xclip se quedan en segundo plano sirviendo la selección e
    # heredan los descriptores: si stdout/stderr son pipes, run() espera
    # hasta el timeout aunque el proceso padre ya haya terminado.
    salida = subprocess.PIPE if capturar else subprocess.DEVNULL
    errores = subprocess.PIPE if capturar else subprocess.DEVNULL
    try:
        return subprocess.run(
            cmd,
            input=datos,
            stdout=salida,
            stderr=errores,
            timeout=timeout,
            start_new_session=nueva_sesion,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _backend_lectura() -> list[str]:
    """Wayland primero (KWin sincroniza con XWayland); X11 como respaldo."""
    backends = []
    if TIENE_WAYLAND and WL_PASTE:
        backends.append("wl")
    if TIENE_X11 and XCLIP:
        backends.append("x")
    if not backends:
        if WL_PASTE:
            backends.append("wl")
        if XCLIP:
            backends.append("x")
    return backends


def tipos_portapapeles() -> list[str]:
    tipos: list[str] = []
    for backend in _backend_lectura():
        if backend == "wl":
            res = _ejecutar([WL_PASTE, "--list-types"])
            if res and res.returncode == 0:
                texto = res.stdout.decode("utf-8", "replace").replace("\r", "\n")
                tipos += [t.strip() for t in texto.split("\n") if t.strip()]
        else:
            res = _ejecutar([XCLIP, "-selection", "clipboard", "-o", "-t", "TARGETS"])
            if res and res.returncode == 0:
                texto = res.stdout.decode("utf-8", "replace").replace("\x00", "\n")
                tipos += [t.strip() for t in texto.split("\n") if t.strip()]
    vistos: set[str] = set()
    unicos: list[str] = []
    for tipo in tipos:
        if tipo not in vistos:
            vistos.add(tipo)
            unicos.append(tipo)
    return unicos


def leer_portapapeles(mime: str) -> bytes | None:
    for backend in _backend_lectura():
        if backend == "wl":
            res = _ejecutar([WL_PASTE, "--no-newline", "--type", mime])
        else:
            res = _ejecutar([XCLIP, "-selection", "clipboard", "-o", "-t", mime])
        if res and res.returncode == 0 and res.stdout:
            return res.stdout
    return None


def _escribir_png_x11(datos: bytes) -> None:
    if not XCLIP:
        raise RuntimeError("Falta xclip para escribir en el portapapeles X11.")
    res = _ejecutar([XCLIP, "-selection", "clipboard", "-t", "image/png", "-i"], datos,
                    capturar=False, nueva_sesion=True)
    if res is None or res.returncode != 0:
        raise RuntimeError("xclip no pudo escribir la imagen en el portapapeles.")


def _escribir_png_wayland(datos: bytes) -> None:
    if not WL_COPY:
        raise RuntimeError("Falta wl-copy para escribir en el portapapeles Wayland.")
    res = _ejecutar([WL_COPY, "--type", "image/png"], datos, capturar=False, nueva_sesion=True)
    if res is None or res.returncode != 0:
        raise RuntimeError("wl-copy no pudo escribir la imagen en el portapapeles.")


def escribir_png(datos: bytes) -> None:
    """Escribe image/png.

    Resolve corre en XWayland, así que el portapapeles X11 es el que lee de
    verdad. KWin sincroniza X11 ↔ Wayland, por lo que las apps nativas también
    ven la imagen (probado en Plasma 6).
    """
    errores: list[str] = []
    if TIENE_X11 and XCLIP:
        try:
            _escribir_png_x11(datos)
            return
        except Exception as exc:
            errores.append(str(exc))
    if WL_COPY:
        try:
            _escribir_png_wayland(datos)
            return
        except Exception as exc:
            errores.append(str(exc))
    if TIENE_X11 and XCLIP:
        try:
            _escribir_png_x11(datos)
            return
        except Exception as exc:
            errores.append(str(exc))
    if not WL_COPY and not XCLIP:
        raise RuntimeError("Instalá wl-clipboard (Wayland) o xclip (X11).")
    raise RuntimeError(" | ".join(errores) or "No se pudo escribir el portapapeles.")


# ─────────────────────────────────────────────────────────────
# Imágenes
# ─────────────────────────────────────────────────────────────
EXT_POR_MIME = {
    "image/png": ".png",
    "image/x-png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/x-bmp": ".bmp",
    "image/webp": ".webp",
    "image/tiff": ".tif",
    "image/avif": ".avif",
}
MIMES_IMAGEN = list(EXT_POR_MIME.keys())
EXT_IMAGENES = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".avif",
    ".jfif", ".ico",
}
FIRMAS = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".bmp": b"BM",
    ".webp": b"RIFF",
}


def _ext(mime: str) -> str:
    return EXT_POR_MIME.get(mime.lower(), ".png")


def _firma_ok(datos: bytes, ext: str) -> bool:
    firma = FIRMAS.get(ext)
    return True if firma is None else datos.startswith(firma)


def _sanear(nombre: str) -> str:
    nombre = (nombre or "").strip()
    nombre = re.sub(r'[\\/:*?"<>|]', "_", nombre)
    if len(nombre) > 60:
        nombre = nombre[:60]
    return nombre or "clipboard"


def _nuevo_destino(save_dir: Path, ext: str, base: str, seq: int) -> Path:
    sello = time.strftime("%Y%m%d_%H%M%S") + "_%03d" % int(time.time() * 1000 % 1000)
    if not ext.startswith("."):
        ext = "." + ext
    return save_dir / ("clipboard_%s_%02d_%s%s" % (sello, seq, _sanear(base), ext))


def _flatten_blanco(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    fondo = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(fondo, rgba).convert("RGB")


def _estado_alpha(img: Image.Image) -> tuple[Image.Image, bool, bool]:
    """Devuelve (RGBA, tiene_alpha_real, alpha_roto)."""
    rgba = img.convert("RGBA")
    minimo, maximo = rgba.getchannel("A").getextrema()
    if maximo == 0:
        return rgba, False, True
    return rgba, minimo < 255, False


def _guardar_png(img: Image.Image, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    img.save(destino, "PNG")


def _guardar_jpeg(img: Image.Image, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    _flatten_blanco(img).save(destino, "JPEG", quality=95, subsampling=0)


def exportar_imagen(
    img: Image.Image, save_dir: Path, base: str, formato: str, conservar_alpha: bool,
    seq: int,
) -> tuple[Path, bool, str]:
    """Replica Export-Image de CopyPastaHelper.ps1."""
    rgba, tiene_alpha, roto = _estado_alpha(img)

    if roto:
        # Alpha todo en cero: conservamos el RGB y lo volvemos opaco.
        opaca = rgba.copy()
        opaca.putalpha(255)
        destino = _nuevo_destino(save_dir, ".png", base, seq)
        _guardar_png(opaca, destino)
        return destino, False, ".png"

    if formato == "jpeg":
        destino = _nuevo_destino(save_dir, ".jpg", base, seq)
        _guardar_jpeg(rgba, destino)
        return destino, False, ".jpg"

    if (not conservar_alpha) or (not tiene_alpha):
        destino = _nuevo_destino(save_dir, ".png", base, seq)
        _flatten_blanco(rgba).save(destino, "PNG")
        return destino, False, ".png"

    destino = _nuevo_destino(save_dir, ".png", base, seq)
    _guardar_png(rgba, destino)
    return destino, True, ".png"


def _alpha_png(img: Image.Image) -> tuple[bool, bool]:
    """(tiene_alpha, alpha_roto) para un PNG ya abierto."""
    if "transparency" in img.info:
        rgba = img.convert("RGBA")
        _, maximo = rgba.getchannel("A").getextrema()
        return (maximo > 0, maximo == 0)
    if img.mode in ("RGBA", "LA", "PA"):
        _, tiene, roto = _estado_alpha(img)
        return tiene, roto
    return False, False


# ─────────────────────────────────────────────────────────────
# Modo copiar (frame → portapapeles)
# ─────────────────────────────────────────────────────────────
def modo_copiar(req: dict[str, str], resp: Respuesta) -> None:
    if Image is None:
        resp.error("Falta Pillow: %s" % _PIL_ERROR)
        return
    ruta = req.get("filePath", "")
    if not ruta:
        resp.error("No se indicó el archivo a copiar.")
        return
    origen = Path(ruta)
    if not origen.is_file():
        resp.error("No existe el archivo: %s" % origen)
        return

    conservar_alpha = req.get("keepAlpha") == "1"
    aplanar = req.get("flatten") == "1"

    try:
        with Image.open(origen) as img:
            img.load()
            if aplanar or not conservar_alpha:
                preparada = _flatten_blanco(img)
            else:
                rgba, _tiene, roto = _estado_alpha(img)
                preparada = rgba
                if roto:
                    preparada = rgba.copy()
                    preparada.putalpha(255)

        carpeta = Path(tempfile.gettempdir()) / "CopyPastaV2"
        carpeta.mkdir(parents=True, exist_ok=True)
        temp = carpeta / ("clip_%d_%d.png" % (int(time.time()), os.getpid()))
        preparada.save(temp, "PNG")
        datos = temp.read_bytes()
        escribir_png(datos)
        resp.add("OK\t" + str(temp))
    except Exception as exc:
        resp.error("No se pudo copiar la imagen: %s" % exc)


# ─────────────────────────────────────────────────────────────
# Modo pegar (portapapeles → archivos + timeline)
# ─────────────────────────────────────────────────────────────
def _archivos_de_uri_list(datos: bytes) -> list[Path]:
    salida: list[Path] = []
    for linea in datos.decode("utf-8", "replace").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or linea in ("copy", "cut"):
            continue
        if linea.startswith("file://"):
            try:
                ruta = unquote(urlparse(linea).path)
            except Exception:
                continue
        elif linea.startswith("/"):
            ruta = linea
        else:
            continue
        p = Path(ruta)
        if p.is_file() and p not in salida:
            salida.append(p)
    return salida


def _copiar_bytes(origen: Path, save_dir: Path, seq: int) -> tuple[Path, bool, str]:
    ext = origen.suffix.lower() or ".png"
    destino = _nuevo_destino(save_dir, ext, origen.stem, seq)
    if origen.resolve().parent == save_dir.resolve():
        return origen, False, ext
    destino.write_bytes(origen.read_bytes())
    return destino, False, ext


def _procesar_archivo(
    origen: Path, save_dir: Path, req: dict[str, str], seq: int, resp: Respuesta,
) -> None:
    if Image is None:
        resp.error("Falta Pillow: %s" % _PIL_ERROR)
        return
    formato = (req.get("format") or "auto").lower()
    keep_original = req.get("keepOriginal") == "1"
    keep_alpha = req.get("keepAlpha") == "1"
    flatten = req.get("flatten") == "1"
    conservar_alpha = keep_alpha and not flatten

    ext = origen.suffix.lower()
    es_imagen = ext in EXT_IMAGENES

    bruto = False
    if not flatten:
        if formato == "auto" and keep_original:
            bruto = True
        elif formato == "png" and keep_original and ext == ".png":
            bruto = True
        elif formato == "jpeg" and keep_original and ext in (".jpg", ".jpeg"):
            bruto = True

    if bruto or not es_imagen:
        destino, _alpha, ext_salida = _copiar_bytes(origen, save_dir, seq)
        tiene_alpha = False
        ancho = alto = 0
        if ext_salida == ".png":
            try:
                with Image.open(destino) as im:
                    ancho, alto = im.size
                    tiene_alpha, roto = _alpha_png(im)
                    if roto:
                        rgba = im.convert("RGBA")
                        rgba.putalpha(255)
                        rgba.save(destino, "PNG")
                        tiene_alpha = False
            except Exception as exc:
                resp.error("PNG omitido (%s): %s" % (origen.name, exc))
                return
        elif es_imagen:
            try:
                with Image.open(destino) as im:
                    ancho, alto = im.size
            except Exception:
                pass
        resp.archivo(str(destino), tiene_alpha, ext_salida, ancho, alto)
        return

    try:
        with Image.open(origen) as img:
            img.load()
            destino, tiene_alpha, ext_salida = exportar_imagen(
                img, save_dir, origen.stem, formato, conservar_alpha, seq
            )
            ancho, alto = img.size
        resp.archivo(str(destino), tiene_alpha, ext_salida, ancho, alto)
    except Exception as exc:
        resp.error("Archivo omitido (%s): %s" % (origen.name, exc))


def modo_pegar(req: dict[str, str], resp: Respuesta) -> None:
    if Image is None:
        resp.error("Falta Pillow: %s" % _PIL_ERROR)
        return
    save_dir = Path(req.get("saveDir", "")).expanduser()
    if not req.get("saveDir"):
        resp.error("No se indicó la carpeta de destino.")
        return
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        resp.error("No se pudo crear la carpeta de destino: %s" % exc)
        return

    tipos = tipos_portapapeles()
    if not tipos:
        resp.error(
            "No se pudo leer el portapapeles. Instalá wl-clipboard (Wayland) "
            "o xclip (X11)."
        )
        return

    # 1) Archivos copiados desde el gestor de archivos
    archivos: list[Path] = []
    for mime in ("text/uri-list", "x-special/gnome-copied-files"):
        if mime in tipos:
            datos = leer_portapapeles(mime)
            if datos:
                archivos = _archivos_de_uri_list(datos)
                if archivos:
                    break
    if archivos:
        for i, origen in enumerate(archivos, 1):
            _procesar_archivo(origen, save_dir, req, i, resp)
        return

    # 2) Imagen codificada en el portapapeles
    formato = (req.get("format") or "auto").lower()
    keep_original = req.get("keepOriginal") == "1"
    keep_alpha = req.get("keepAlpha") == "1"
    flatten = req.get("flatten") == "1"
    conservar_alpha = keep_alpha and not flatten

    for mime in MIMES_IMAGEN:
        if mime not in tipos:
            continue
        datos = leer_portapapeles(mime)
        if not datos:
            continue
        ext = _ext(mime)
        if not _firma_ok(datos, ext):
            continue
        try:
            with Image.open(__import__("io").BytesIO(datos)) as im:
                im.load()
                ancho, alto = im.size
        except Exception:
            continue

        bruto = False
        if not flatten:
            if formato == "auto" and keep_original:
                bruto = True
            elif formato == "png" and keep_original and ext == ".png":
                bruto = True
            elif formato == "jpeg" and keep_original and ext in (".jpg", ".jpeg"):
                bruto = True

        if bruto:
            destino = _nuevo_destino(save_dir, ext, "image", 1)
            destino.write_bytes(datos)
            tiene_alpha = False
            if ext == ".png":
                try:
                    with Image.open(destino) as im:
                        tiene_alpha, roto = _alpha_png(im)
                        if roto:
                            rgba = im.convert("RGBA")
                            rgba.putalpha(255)
                            rgba.save(destino, "PNG")
                            tiene_alpha = False
                except Exception as exc:
                    resp.error("No se pudo reparar el alpha: %s" % exc)
                    return
            resp.archivo(str(destino), tiene_alpha, ext, ancho, alto)
            return

        try:
            with Image.open(__import__("io").BytesIO(datos)) as im:
                im.load()
                destino, tiene_alpha, ext_salida = exportar_imagen(
                    im, save_dir, "image", formato, conservar_alpha, 1
                )
            resp.archivo(str(destino), tiene_alpha, ext_salida, ancho, alto)
            return
        except Exception as exc:
            resp.error("No se pudo convertir la imagen: %s" % exc)
            return

    # 3) Cualquier otro tipo de imagen que hayamos podido abrir
    for mime in tipos:
        if not mime.lower().startswith("image/"):
            continue
        datos = leer_portapapeles(mime)
        if not datos:
            continue
        try:
            with Image.open(__import__("io").BytesIO(datos)) as im:
                im.load()
                destino, tiene_alpha, ext_salida = exportar_imagen(
                    im, save_dir, "image", formato, conservar_alpha, 1
                )
                ancho, alto = im.size
            resp.archivo(str(destino), tiene_alpha, ext_salida, ancho, alto)
            return
        except Exception:
            continue

    resp.error("No hay ninguna imagen compatible en el portapapeles.")


# ─────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--request", "-r", required=True)
    parser.add_argument("--response", "-o", required=True)
    args = parser.parse_args(argv)

    resp = Respuesta(args.response)
    try:
        req = leer_peticion(args.request)
        if not req:
            resp.error("No se pudo leer la petición del plugin.")
            return 1
        modo = req.get("mode", "")
        if modo == "copy":
            modo_copiar(req, resp)
        elif modo == "paste":
            modo_pegar(req, resp)
        else:
            resp.error("Modo desconocido: %s" % modo)
        if not resp.lineas:
            resp.error("No se generó ningún resultado.")
    except Exception as exc:  # último recurso: el plugin debe recibir ERR
        resp.error(exc)
    finally:
        resp.escribir()
    return 0


if __name__ == "__main__":
    sys.exit(main())
