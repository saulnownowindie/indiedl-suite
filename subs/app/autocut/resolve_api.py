"""Puente con DaVinci Resolve para el modo práctica.

Lógica copiada de ``subs/app/subtitulos.py`` (líneas ~214-290) pero SIN
tkinter y SIN efectos al importar: acá no se conecta, no se abre nada y no se
muestra ningún diálogo hasta que se llama explícitamente a ``conectar()``.

Importar ``subtitulos.py`` ejecuta ``_iniciar_resolve()`` al importar y puede
terminar en ``SystemExit``; por eso este módulo es independiente.
"""

import os
import re
import sys
import time
from pathlib import Path

# En Linux el SDK viene con Resolve; en Windows/macOS se respeta la lógica
# original basada en variables de entorno.
_LINUX_API = Path("/opt/resolve/Developer/Scripting")
_LINUX_LIB = Path("/opt/resolve/libs/Fusion/fusionscript.so")
_MAC_API = Path(
    "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Developer/Scripting"
)


class SinResolve(RuntimeError):
    """Resolve no está disponible (no abierto, sin scripting o sin SDK)."""


def preparar(registrar=None):
    """Prepara RESOLVE_SCRIPT_API / RESOLVE_SCRIPT_LIB y el sys.path.

    Equivale a ``_preparar_resolve()`` de subtitulos.py, con rutas XDG/Linux.
    """
    log = registrar or (lambda _msg: None)
    prog_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")

    api = os.environ.get("RESOLVE_SCRIPT_API")
    if not api:
        if _LINUX_API.is_dir():
            api = str(_LINUX_API)
        elif _MAC_API.is_dir():
            api = str(_MAC_API)
        else:
            api = os.path.join(
                prog_data,
                "Blackmagic Design",
                "DaVinci Resolve",
                "Support",
                "Developer",
                "Scripting",
            )

    lib = os.environ.get("RESOLVE_SCRIPT_LIB")
    if not lib:
        if _LINUX_LIB.is_file():
            lib = str(_LINUX_LIB)
        elif sys.platform.startswith("darwin"):
            lib = str(_MAC_API.parent / "Libraries" / "Fusion" / "fusionscript.dylib")
        else:
            lib = os.path.join(
                os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                "Blackmagic Design",
                "DaVinci Resolve",
                "fusionscript.dll",
            )

    os.environ["RESOLVE_SCRIPT_API"] = api
    os.environ["RESOLVE_SCRIPT_LIB"] = lib
    modulos = os.path.join(api, "Modules")
    if modulos not in sys.path:
        sys.path.insert(0, modulos)
    if hasattr(os, "add_dll_directory"):  # sólo Windows
        try:
            os.add_dll_directory(os.path.dirname(lib))
        except Exception:
            pass
    log(f"SDK de Resolve: {api}")
    return api, lib


def conectar(intentos=12, espera=0.5, registrar=None):
    """Conecta con Resolve reintentando; lanza ``SinResolve`` si no puede."""
    log = registrar or (lambda _msg: None)
    preparar(registrar=log)
    try:
        import DaVinciResolveScript as dvr
    except Exception as exc:
        raise SinResolve(
            "No se encontró el módulo de scripting de DaVinci Resolve.\n"
            "Revisá 'External scripting using' en Preferencias > Sistema > General."
            f"\nDetalle: {exc!r}"
        ) from exc

    ultimo = None
    for intento in range(1, intentos + 1):
        try:
            app = dvr.scriptapp("Resolve")
        except Exception as exc:
            ultimo = exc
            app = None
        if app:
            log(f"Conectado con DaVinci Resolve (intento {intento}).")
            return app
        if intento == 1:
            log("Conectando con DaVinci Resolve…")
        if espera:
            time.sleep(espera)
    detalle = f"\nDetalle: {ultimo!r}" if ultimo else ""
    raise SinResolve(
        "No se pudo conectar con DaVinci Resolve. Abrilo, cargá un proyecto "
        "con una timeline y volvé a intentar." + detalle
    )


def estado(resolve, proyecto=None):
    """Devuelve un dict con proyecto/mediaPool/timeline activos y su FPS."""
    gestor = resolve.GetProjectManager()
    proyecto = proyecto or gestor.GetCurrentProject()
    if not proyecto:
        raise RuntimeError("Resolve está abierto pero no hay ningún proyecto cargado.")
    media_pool = proyecto.GetMediaPool()
    timeline = proyecto.GetCurrentTimeline()
    if not timeline:
        raise RuntimeError("El proyecto está abierto pero no hay una timeline activa.")
    return {
        "resolve": resolve,
        "gestor": gestor,
        "proyecto": proyecto,
        "media_pool": media_pool,
        "timeline": timeline,
        "fps": float(timeline.GetSetting("timelineFrameRate") or 24.0),
        "inicio": int(timeline.GetStartFrame()),
        "nombre": timeline.GetName(),
    }


def _nombre_seguro(texto):
    """Nombre de archivo/proyecto sin caracteres raros ni path traversal."""
    limpio = re.sub(r"[^A-Za-z0-9ÁÉÍÓÚáéíóúÑñ._-]+", "_", str(texto)).strip("_")
    return limpio or "PROYECTO"


def abrir_proyecto(resolve, ruta, registrar=None):
    """Abre un proyecto .drp o carga uno por nombre, SIN pisar el original.

    En Resolve 21.2 no existe ``Resolve.OpenProject``: se usa
    ``ProjectManager.ImportProject(path, nombre_unico)`` y después
    ``LoadProject(nombre_unico)``. Así el .drp del usuario queda intacto y el
    trabajo de práctica ocurre en una COPIA con nombre con timestamp.
    """
    log = registrar or (lambda _msg: None)
    if not ruta:
        return None
    ruta = Path(ruta).expanduser()
    gestor = resolve.GetProjectManager()

    if ruta.suffix.lower() == ".drp" or ruta.is_file():
        # Versiones antiguas: OpenProject si está disponible.
        abrir = getattr(resolve, "OpenProject", None)
        if callable(abrir):
            try:
                if abrir(str(ruta)):
                    log(f"Proyecto abierto con OpenProject: {ruta}")
                    return gestor.GetCurrentProject()
            except Exception as exc:
                log(f"OpenProject falló ({exc!r}); probando ImportProject.")

        nombre = (
            f"{_nombre_seguro(ruta.stem)}_PRACTICA_{time.strftime('%Y%m%d_%H%M%S')}"
        )
        if not gestor.ImportProject(str(ruta), nombre):
            raise RuntimeError(f"No se pudo importar el .drp: {ruta}")
        proyecto = gestor.LoadProject(nombre)
        if not proyecto:
            raise RuntimeError(f"No se pudo cargar la copia importada: {nombre}")
        log(f"Proyecto importado como COPIA: {nombre} (original intacto).")
        return proyecto

    # No es .drp: se interpreta como nombre de proyecto ya existente.
    for candidato in (ruta.name, ruta.stem, str(ruta)):
        proyecto = gestor.LoadProject(candidato)
        if proyecto:
            log(f"Proyecto cargado: {candidato}")
            return proyecto
    raise RuntimeError(f"No se encontró el proyecto '{ruta}' en la base de Resolve.")


def _existe_timeline(proyecto, nombre):
    try:
        for i in range(int(proyecto.GetTimelineCount())):
            tl = proyecto.GetTimelineByIndex(i + 1)
            if tl and tl.GetName() == nombre:
                return True
    except Exception:
        pass
    return False


def duplicar_timeline(proyecto, nombre=None, registrar=None):
    """Duplica la timeline actual y devuelve el objeto Timeline nuevo.

    Estrategias (en orden): ``Project.DuplicateTimeline`` (21.2),
    ``Timeline.Duplicate`` y, como último recurso, crear timeline vacía y
    copiar los ítems con ``AppendToTimeline``. NUNCA se edita la original.
    """
    log = registrar or (lambda _msg: None)
    original = proyecto.GetCurrentTimeline()
    if not original:
        raise RuntimeError("No hay timeline activa para duplicar.")

    base = nombre or f"{original.GetName()}_AUTOCUT_i1"
    nombre = base
    if _existe_timeline(proyecto, nombre):
        nombre = f"{base}_{time.strftime('%H%M%S')}"
        log(f"Ya existía '{base}'; uso '{nombre}' para no sobrescribir.")

    # 1) API moderna: Project.DuplicateTimeline(nombre)
    duplicar = getattr(proyecto, "DuplicateTimeline", None)
    if callable(duplicar):
        try:
            nueva = duplicar(nombre)
            if nueva:
                try:
                    proyecto.SetCurrentTimeline(nueva)
                except Exception as exc:
                    log(f"Aviso: no pude activar la copia: {exc!r}")
                log(f"Timeline duplicada: {nombre}")
                return nueva
        except Exception as exc:
            log(f"DuplicateTimeline falló ({exc!r}); probando alternativas.")

    # 2) Timeline.Duplicate (según versión)
    duplicar = getattr(original, "Duplicate", None)
    if callable(duplicar):
        try:
            nueva = duplicar()
            if nueva:
                try:
                    nueva.SetName(nombre)
                except Exception:
                    pass
                try:
                    proyecto.SetCurrentTimeline(nueva)
                except Exception:
                    pass
                log(f"Timeline duplicada con Timeline.Duplicate: {nombre}")
                return nueva
        except Exception as exc:
            log(f"Timeline.Duplicate falló ({exc!r}); probando copia de ítems.")

    # 3) Copia manual de ítems a una timeline nueva (sin tocar la original).
    media_pool = proyecto.GetMediaPool()
    crear = getattr(media_pool, "CreateEmptyTimeline", None)
    adjuntar = getattr(media_pool, "AppendToTimeline", None)
    if not (crear and adjuntar):
        raise RuntimeError("Esta versión de Resolve no permite duplicar timelines.")
    nueva = crear(nombre)
    if not nueva:
        raise RuntimeError(f"No se pudo crear la timeline '{nombre}'.")
    proyecto.SetCurrentTimeline(nueva)
    fps = float(original.GetSetting("timelineFrameRate") or 24.0)
    copiados = 0
    for tipo in ("video", "audio"):
        try:
            pistas = int(original.GetTrackCount(tipo))
        except Exception:
            continue
        for i in range(1, pistas + 1):
            try:
                items = original.GetItemListInTrack(tipo, i)
            except Exception:
                continue
            for item in items or []:
                try:
                    mpi = item.GetMediaPoolItem()
                    if not mpi:
                        continue
                    info = {
                        "mediaPoolItem": mpi,
                        "startFrame": item.GetSourceStartFrame(),
                        "endFrame": item.GetSourceEndFrame(),
                        "trackIndex": i,
                        "recordFrame": round(float(item.GetStart()) * fps),
                    }
                    adjuntar([info])
                    copiados += 1
                except Exception as exc:
                    log(f"No se pudo copiar un ítem ({exc!r}); sigo con el resto.")
    log(f"Timeline nueva '{nombre}' con {copiados} ítem(s) copiados.")
    return nueva


def _orden_addmarker():
    """Detecta el orden real de AddMarker leyendo el .pyi del SDK.

    En Resolve 21.2 es ``AddMarker(frameId, color, name, note, duration)``;
    la documentación vieja usa ``(frame, name, color, note)``. Devolvemos el
    orden detectado y el código prueba alternativas si la primera falla.
    """
    rutas = [
        Path(os.environ.get("RESOLVE_SCRIPT_API", "")) / "DaVinciResolveScript.pyi",
        _LINUX_API / "DaVinciResolveScript.pyi",
    ]
    for ruta in rutas:
        try:
            texto = ruta.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"def AddMarker\(self,\s*frameId:\s*int,\s*(\w+):", texto)
        if m:
            return "color" if m.group(1) == "color" else "nombre"
    return "color"  # Resolve moderno


def _color_marker(resolve, nombre):
    """Color como string (21.x) o constante MARKER_* (versiones viejas)."""
    return getattr(resolve, "MARKER_" + nombre.upper(), nombre)


def agregar_marcadores(timeline, marcas, resolve=None, registrar=None):
    """Agrega markers SIN borrar los existentes; falla una, sigue el resto.

    ``marcas`` = [{'frame': int, 'nombre': str, 'nota': str, 'color': str}].
    Devuelve la cantidad de markers creados.
    """
    log = registrar or (lambda _msg: None)
    orden = _orden_addmarker()
    creados = 0
    for marca in marcas:
        frame = int(marca["frame"])
        nombre, nota = str(marca["nombre"]), str(marca["nota"])
        color = marca.get("color", "Green")
        colores = [color]
        if resolve is not None:
            constante = _color_marker(resolve, color)
            if constante != color:
                colores.append(constante)
        intentos = []
        for col in colores:
            if orden == "color":
                intentos.append((frame, col, nombre, nota, 1))
            else:
                intentos.append((frame, nombre, col, nota, 1))
            intentos.append((frame, nombre, col, nota))  # firma vieja de 4 args
        ultimo = None
        bien = False
        for args in intentos:
            try:
                if timeline.AddMarker(*args):
                    bien = True
                    break
            except Exception as exc:
                ultimo = exc
        if bien:
            creados += 1
        else:
            log(
                f"Aviso: no pude agregar marker '{nombre}' en frame {frame}: {ultimo!r}"
            )
    return creados
