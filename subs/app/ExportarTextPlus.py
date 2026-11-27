"""
ExportarTextPlus.py — SCRIPT INDEPENDIENTE para sacar los Text+ YA CORREGIDOS.

Para qué sirve
--------------
La app genera un SRT y lo inserta como clips Text+ en Resolve. Si después
acomodás los textos, los tiempos o las palabras a mano en la timeline, el SRT
que quedó en disco ya NO representa tu versión final. Este script lee la
timeline tal como está HOY y reconstruye el SRT con tus correcciones, que es
la «verdad» contra la que hay que comparar y calibrar el generador.

Se puede usar de tres formas:
  1. Desde Resolve: Fusion → Scripts → ExportarTextPlus (sin argumentos).
  2. Con doble clic en EXPORTAR_TEXTPLUS.bat (Windows).
  3. Por consola:
       python ExportarTextPlus.py
       python ExportarTextPlus.py --salida "D:/video/mi_corregido.srt"
       python ExportarTextPlus.py --pistas 2,3 --sin-subtitulos

Salida (carpeta por defecto)
----------------------------
  Windows : %LOCALAPPDATA%\\IndieDL\\textplus_exportados\\
  Linux   : $XDG_DATA_HOME/IndieDL/textplus_exportados/  (~/.local/share/...)

  <timeline>_TEXTPLUS_CORREGIDO.srt           ← el que hay que pasar al asistente
  <timeline>_TEXTPLUS_CORREGIDO.timeline.txt  ← mapa completo de la timeline
  <timeline>_TEXTPLUS_CORREGIDO.timeline.json ← los mismos datos en JSON
  _ultima_exportacion.txt                     ← rutas + instrucciones del flujo

Cómo se cierra el círculo
-------------------------
Pasale al asistente ESTE SRT (tu corrección) junto con el SRT ORIGINAL que
generó la app. Con `comparar_srt.py` se obtiene el informe y un pack de
correcciones (glosario + offset por motor) que se puede volcar en la config
para que las siguientes generaciones salgan cada vez más parecidas:

  python comparar_srt.py generado.srt <timeline>_TEXTPLUS_CORREGIDO.srt ^
      --html informe.html --pack correcciones.json
  python comparar_srt.py generado.srt <timeline>_TEXTPLUS_CORREGIDO.srt ^
      --aplicar-pack --motor whisper

No importa subtitulos.py y no necesita la interfaz: solo stdlib y
exportar_textplus.py en esta misma carpeta. Funciona en Windows y Linux.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
if str(AQUI) not in sys.path:
    sys.path.insert(0, str(AQUI))


def _asegurar_rutas():
    """Si el script se copió al menú de Scripts de Resolve, el módulo
    exportar_textplus.py queda en la carpeta de la app, no al lado. Agregamos
    las ubicaciones de instalación conocidas para que igual se pueda importar.
    """
    candidatos = [AQUI]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidatos.append(Path(local) / "IndieDL" / "subs")
    else:
        xdg = Path(os.environ.get("XDG_DATA_HOME")
                   or Path.home() / ".local" / "share")
        candidatos += [xdg / "Subs-Now", xdg / "IndieDL" / "subs"]
    for c in candidatos:
        if (c / "exportar_textplus.py").is_file() and str(c) not in sys.path:
            sys.path.append(str(c))


_asegurar_rutas()


def _carpeta_por_defecto():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA")
                    or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME")
                    or Path.home() / ".local" / "share")
    return base / "IndieDL" / "textplus_exportados"


def _nombre_seguro(texto):
    limpio = re.sub(r"[^\wáéíóúñÁÉÍÓÚÑ _-]", "", str(texto or "")).strip()
    return (limpio or "timeline")[:60].replace(" ", "_")


def _contexto():
    """Devuelve (resolve, proyecto, timeline), dentro o fuera de Resolve."""
    try:
        import DaVinciResolveScript as dvr
    except ImportError:
        # Fuera de Resolve: exportar_textplus ya sabe dónde está la API de
        # scripting en Windows y en Linux (/opt/resolve).
        import exportar_textplus as modulo
        return modulo._conectar()
    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise RuntimeError("No se pudo conectar con DaVinci Resolve.")
    proyecto = resolve.GetProjectManager().GetCurrentProject()
    timeline = proyecto.GetCurrentTimeline() if proyecto else None
    if not timeline:
        raise RuntimeError("Abrí un proyecto con una timeline activa en Resolve.")
    return resolve, proyecto, timeline


def _fps(timeline):
    crudo = timeline.GetSetting("timelineFrameRate")
    try:
        valor = float(crudo)
        return valor if 0 < valor < 1000 else 24.0
    except (TypeError, ValueError):
        pass
    try:  # Resolve a veces devuelve "24000/1001"
        a, b = str(crudo).split("/")
        return float(a) / float(b)
    except Exception:
        return 24.0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Exporta los Text+ de la timeline a un SRT con tus correcciones.")
    ap.add_argument("--salida", default="",
                    help="Ruta completa del .srt (por defecto, carpeta de exportación)")
    ap.add_argument("--sin-subtitulos", action="store_true",
                    help="No leer las pistas de subtítulos nativas de Resolve")
    ap.add_argument("--pistas", default="",
                    help="Solo estas pistas de video, separadas por coma")
    ap.add_argument("--sin-negrita", action="store_true",
                    help="Escribir el SRT sin etiquetas <b>")
    ap.add_argument("--sin-separar", action="store_true",
                    help="Mantener cada Text+ en un solo cue, sin partirlo en palabras")
    ap.add_argument("--muletillas", default="",
                    help="Palabras a descartar, separadas por coma (opt-in)")
    # parse_known_args: el intérprete de scripting de Resolve puede pasar
    # argumentos propios y no queremos que argparse los rechace.
    a, _ = ap.parse_known_args(argv)

    import exportar_textplus as modulo

    _resolve, proyecto, timeline = _contexto()
    nombre = str(timeline.GetName() or "timeline")
    proyecto_nombre = str(proyecto.GetName() or "")
    try:
        tl_start = int(timeline.GetStartFrame() or 0)
    except (TypeError, ValueError):
        tl_start = 0
    fps = _fps(timeline)

    ruta = (Path(a.salida) if a.salida
            else _carpeta_por_defecto() /
            f"{_nombre_seguro(nombre)}_TEXTPLUS_CORREGIDO.srt")
    if ruta.suffix.lower() != ".srt":
        raise ValueError("La --salida tiene que terminar en .srt")
    ruta.parent.mkdir(parents=True, exist_ok=True)

    pistas = {int(x) for x in a.pistas.split(",") if x.strip()} or None
    res = modulo.exportar(
        timeline, fps, tl_start, nombre, proyecto_nombre, str(ruta),
        incluir_subtitulos=not a.sin_subtitulos, solo_pistas=pistas,
        negrita=not a.sin_negrita, separar_palabras=not a.sin_separar,
        muletillas=a.muletillas)

    meta = res["meta"]
    log = ruta.parent / "_ultima_exportacion.txt"
    lineas = [
        "EXPORTACIÓN DE TEXT+ CON CORRECCIONES",
        "=" * 70,
        f"Fecha     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Proyecto  : {proyecto_nombre or '(sin nombre)'}",
        f"Timeline  : {nombre}",
        f"FPS       : {fps} · frame de inicio {tl_start}",
        f"Duración  : {meta['duracion_s']:.3f} s · "
        f"{meta['pistas_video']} pistas de video",
        f"Text+     : {meta.get('cues_exportadas', meta['cues'])} cues en el SRT "
        f"({meta['cues']} Text+ originales) · "
        f"{meta['clips_descartados']} clips sin texto descartados",
        "",
        "SRT (TU VERSIÓN CORREGIDA, la que hay que pasar al asistente):",
        f"  {res['srt']}",
        "Mapa completo de la timeline:",
        f"  {res['txt']}",
        "Datos estructurados:",
        f"  {res['json']}",
        "",
        "CÓMO IGUALAR LA GENERACIÓN CON TU CORRECCIÓN",
        "-" * 70,
        "Pasale al asistente este SRT + el SRT ORIGINAL que generó la app.",
        "O ejecutá vos mismo:",
        '  python comparar_srt.py "generado.srt" "' + str(ruta) + '" \\',
        "      --html informe.html --pack correcciones.json",
        '  python comparar_srt.py "generado.srt" "' + str(ruta) + '" \\',
        "      --aplicar-pack --motor whisper",
        "",
        "El SRT se escribe con <b> por palabra y en tiempo relativo al inicio",
        "de la timeline, igual que el que genera la app: la comparación es directa.",
    ]
    log.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))
    print("\nRegistro:", log)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        # En el menú de Scripts de Resolve no siempre hay consola visible:
        # dejar constancia en un archivo al lado del script.
        try:
            (AQUI / "_error_exportar_textplus.txt").write_text(
                f"{datetime.now().isoformat()}\n{type(exc).__name__}: {exc}\n",
                encoding="utf-8")
        except Exception:
            pass
        sys.exit(1)
