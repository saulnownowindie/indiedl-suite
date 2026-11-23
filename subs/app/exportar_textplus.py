"""
Exporta los Text+ de la timeline de DaVinci Resolve a un SRT y a un mapa
completo de la línea de tiempo.

Por qué existe
--------------
La app genera un SRT y, si se elige una plantilla, además inserta los textos
como clips Text+ en una pista de video. Si después se corrigen a mano en
Resolve (o se reacomodan los tiempos), el SRT en disco ya no representa lo
que realmente está en la timeline. Este módulo hace el camino inverso:
lee TODOS los nodos Text+ de TODAS las pistas de video, con su frame de
entrada/salida, y reconstruye un SRT limpio (sin etiquetas <b>) más un
informe con la línea de tiempo entera: pistas, huecos, solapes, duraciones
y timecodes. Con esos dos archivos se puede comparar contra el SRT
corregido a mano usando comparar_srt.py.

Uso desde la app
----------------
    from exportar_textplus import exportar
    res = exportar(timeline, FPS, TL_START, TL_NAME, ruta_srt)

Uso como CLI (requiere Resolve abierto con scripting externo activado)
---------------------------------------------------------------------
    python exportar_textplus.py --salida "C:/.../desde_timeline.srt"

Diseño
------
* No importa subtitulos.py: recibe la timeline por parámetro. Eso permite
  probarlo con un Resolve falso en cualquier SO, sin abrir Resolve.
* Solo stdlib. No llama a os.startfile, ctypes.windll ni rutas Windows.
* El SRT se escribe en tiempo de timeline (0 = frame de inicio de la
  timeline), igual que escribir_srt() de subtitulos.py, para que la
  comparación sea directa.
"""

from __future__ import annotations

import argparse
import html as _html
import json
import math
import re
import sys
from pathlib import Path

__all__ = ["leer_cues", "exportar", "escribir_srt", "informe_timeline", "tc"]

_RE_ETIQUETA = re.compile(r"<[^>]*>")


def tc(t):
    ms = int(round(max(0.0, float(t)) * 1000))
    return (
        f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    )


def limpiar_texto(styled):
    """Text+ guarda StyledText; puede traer <b>, entidades y saltos de línea."""
    t = str(styled or "")
    t = _html.unescape(_RE_ETIQUETA.sub("", t))
    t = t.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", t).strip()


def _numero(valor, defecto=0.0):
    try:
        v = float(valor)
        return v if math.isfinite(v) else defecto
    except (TypeError, ValueError):
        return defecto


def _textplus_de_item(item):
    """Primer nodo Text+ del clip, revisando todas sus Fusion compositions."""
    try:
        cantidad = int(item.GetFusionCompCount() or 0)
    except Exception:
        cantidad = 1
    for indice in range(1, min(max(cantidad, 1), 64) + 1):
        try:
            comp = item.GetFusionCompByIndex(indice)
            if not comp:
                continue
            tools = comp.GetToolList(False, "TextPlus") or {}
            if tools:
                return next(iter(tools.values()), None)
        except Exception:
            continue
    return None


def _leer_input(tool, nombre):
    """Lee un input del tool Text+.

    En Resolve para Linux, getattr(tool, 'StyledText') devuelve un
    PyRemoteObject, NO un str: el texto real está en
    tool.GetInput('StyledText'). Sin esto, el exportador descarta todos los
    clips por 'sin texto' y escribe un SRT vacío.
    """
    try:
        getter = getattr(tool, "GetInput", None)
        valor = getter(nombre) if callable(getter) else None
    except Exception:
        valor = None
    if isinstance(valor, str) and valor.strip():
        return valor
    if isinstance(valor, (list, tuple, dict)):
        partes = valor.values() if isinstance(valor, dict) else valor
        unido = " ".join(str(p) for p in partes if p is not None)
        if unido.strip():
            return unido
    # Otras versiones exponen la tabla de estilos como objeto indexable.
    if valor is not None and not isinstance(valor, str):
        for i in (1, 2, 3):
            try:
                parte = valor[i]
            except Exception:
                break
            if isinstance(parte, str) and parte.strip():
                return parte
    try:
        valor = getattr(tool, nombre, None)
    except Exception:
        return ""
    return valor if isinstance(valor, str) else ""


def _texto_de_item(item):
    tool = _textplus_de_item(item)
    if tool is None:
        return "", None
    for nombre in ("StyledText", "Text", "Input"):
        valor = _leer_input(tool, nombre)
        if valor and valor.strip():
            return limpiar_texto(valor), tool
    return "", tool


def _pistas(timeline, tipo):
    try:
        return int(timeline.GetTrackCount(tipo) or 0)
    except Exception:
        return 0


def leer_cues(
    timeline,
    fps,
    tl_start=0,
    incluir_subtitulos=True,
    solo_pistas=None,
    incluir_vacios=False,
):
    """Devuelve (cues, meta).

    cues = [{'n','track','tipo','frame_in','frame_out','start','end',
             'duracion','texto','nombre'}]
    meta incluye el total de pistas (aunque estén vacías), la duración de la
    timeline y cuántos clips se descartaron.
    """
    fps = float(fps) if float(fps or 0) > 0 else 24.0
    tl_start = int(tl_start or 0)
    total_video = _pistas(timeline, "video")
    total_sub = _pistas(timeline, "subtitle") if incluir_subtitulos else 0
    crudos = []
    descartados = 0

    for pista in range(1, total_video + 1):
        if solo_pistas and pista not in solo_pistas:
            continue
        try:
            items = timeline.GetItemListInTrack("video", pista) or []
        except Exception:
            items = []
        for item in items:
            texto, tool = _texto_de_item(item)
            if not texto and not incluir_vacios:
                descartados += 1
                continue
            try:
                fi = int(_numero(item.GetStart(), tl_start))
                fo = int(_numero(item.GetEnd(), fi))
            except Exception:
                continue
            try:
                nombre = str(item.GetName() or "")
            except Exception:
                nombre = ""
            crudos.append(
                {
                    "track": pista,
                    "tipo": "Text+",
                    "frame_in": fi,
                    "frame_out": max(fo, fi + 1),
                    "texto": texto,
                    "nombre": nombre,
                    "editable": tool is not None,
                }
            )

    # Las pistas de subtítulos nativas de Resolve no tienen nodo Text+; se
    # incluyen como cortesía si la API las expone (Resolve 18+).
    for pista in range(1, total_sub + 1):
        try:
            items = timeline.GetItemListInTrack("subtitle", pista) or []
        except Exception:
            items = []
        for item in items:
            try:
                texto = limpiar_texto(item.GetName())
            except Exception:
                texto = ""
            if not texto:
                descartados += 1
                continue
            try:
                fi = int(_numero(item.GetStart(), tl_start))
                fo = int(_numero(item.GetEnd(), fi))
            except Exception:
                continue
            crudos.append(
                {
                    "track": pista,
                    "tipo": "Subtitle",
                    "frame_in": fi,
                    "frame_out": max(fo, fi + 1),
                    "texto": texto,
                    "nombre": texto,
                    "editable": False,
                }
            )

    crudos.sort(key=lambda c: (c["frame_in"], c["track"]))
    cues = []
    for n, c in enumerate(crudos, 1):
        start = (c["frame_in"] - tl_start) / fps
        end = (c["frame_out"] - tl_start) / fps
        if end <= start:
            end = start + 1.0 / fps
        cues.append(
            {
                "n": n,
                "track": c["track"],
                "tipo": c["tipo"],
                "frame_in": c["frame_in"],
                "frame_out": c["frame_out"],
                "start": round(start, 4),
                "end": round(end, 4),
                "duracion": round(end - start, 4),
                "start_tc": tc(start),
                "end_tc": tc(end),
                "texto": c["texto"],
                "nombre": c["nombre"],
                "editable": c["editable"],
            }
        )

    try:
        fin_frame = int(_numero(timeline.GetEndFrame(), tl_start))
    except Exception:
        fin_frame = max([c["frame_out"] for c in crudos] or [tl_start])
    duracion = max(0.0, (fin_frame - tl_start) / fps)
    meta = {
        "fps": fps,
        "tl_start_frame": tl_start,
        "end_frame": fin_frame,
        "duracion_s": round(duracion, 3),
        "pistas_video": total_video,
        "pistas_subtitulo": total_sub,
        "clips_descartados": descartados,
        "cues": len(cues),
    }
    return cues, meta


def escribir_srt(cues, ruta, negrita=False):
    """SRT limpio: sin <b> para que la comparación de texto no tenga ruido."""
    partes = []
    for n, c in enumerate(cues, 1):
        texto = c["texto"] or "…"
        if negrita:
            texto = f"<b>{texto}</b>"
        partes.append(f"{n}\n{tc(c['start'])} --> {tc(c['end'])}\n{texto}\n\n")
    p = Path(ruta)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(partes), encoding="utf-8")
    return str(p)


def _densidad(cues, pista, duracion, ancho=76, tipo=None):
    """Una 'barra' por pista: '#' texto, '▒' solape, '·' hueco."""
    celda = [0] * ancho
    escala = ancho / max(duracion, 0.001)
    for c in cues:
        if c["track"] != pista or (tipo and c["tipo"] != tipo):
            continue
        a = max(0, min(ancho - 1, int(c["start"] * escala)))
        b = max(a, min(ancho - 1, int(c["end"] * escala)))
        for k in range(a, b + 1):
            celda[k] += 1
    return "".join("▒" if v > 1 else ("#" if v else "·") for v in celda)


def informe_timeline(cues, meta, nombre_timeline="", proyecto=""):
    """Mapa legible de TODA la línea de tiempo, no solo de los subtítulos."""
    dur = meta["duracion_s"] or 1.0
    L = [
        "LÍNEA DE TIEMPO COMPLETA · Text+ → SRT",
        "=" * 78,
        f"Timeline : {nombre_timeline or '(sin nombre)'}",
        f"Proyecto : {proyecto or '(sin nombre)'}",
        f"FPS      : {meta['fps']}   frame inicio {meta['tl_start_frame']} · "
        f"frame fin {meta['end_frame']}",
        f"Duración : {tc(dur)}  ({dur:.3f} s)",
        f"Pistas   : {meta['pistas_video']} de video"
        + (
            f" · {meta['pistas_subtitulo']} de subtítulos"
            if meta["pistas_subtitulo"]
            else ""
        ),
        f"Text+    : {meta['cues']} cues exportadas · "
        f"{meta['clips_descartados']} clips sin texto descartados",
        "",
        "MAPA (cada carácter ≈ %.3f s; '#' texto, '▒' solape, '·' hueco)" % (dur / 76),
    ]
    marcas = "".join(tc(dur * k / 8)[3:8].ljust(9) for k in range(9))
    L.append("     " + marcas)
    total_pistas = max(meta["pistas_video"], 1)
    for pista in range(1, total_pistas + 1):
        L.append(f"V{pista:<2} |{_densidad(cues, pista, dur, tipo='Text+')}|")
    if meta["pistas_subtitulo"]:
        for pista in range(1, meta["pistas_subtitulo"] + 1):
            L.append(f"S{pista:<2} |{_densidad(cues, pista, dur, tipo='Subtitle')}|")

    L += ["", "CUES (tiempos relativos al inicio de la timeline)", "-" * 78]
    L.append(f"{'#':>4} {'P':>3} {'IN':>12} {'OUT':>12} {'DUR':>7} {'GAP':>7}  TEXTO")
    anterior_por_pista = {}
    solapes, huecos = 0, []
    for c in cues:
        prev = anterior_por_pista.get(c["track"])
        gap = c["start"] - prev["end"] if prev else c["start"]
        if prev and gap < -1e-4:
            solapes += 1
        elif gap > 0.5:
            huecos.append((c["track"], c["n"], round(gap, 3)))
        anterior_por_pista[c["track"]] = c
        txt = c["texto"]
        if len(txt) > 52:
            txt = txt[:49] + "…"
        L.append(
            f"{c['n']:>4} {c['track']:>3} {c['start_tc']:>12} "
            f"{c['end_tc']:>12} {c['duracion']:>7.3f} {gap:>7.3f}  {txt}"
        )

    L += [
        "",
        "DIAGNÓSTICO",
        "-" * 78,
        f"Solapes entre cues de una misma pista: {solapes}",
        f"Huecos mayores a 0,5 s: {len(huecos)}",
    ]
    for pista, n, g in huecos[:12]:
        L.append(f"  · pista V{pista}, antes de la cue {n}: {g:.3f} s")
    if len(huecos) > 12:
        L.append(f"  · … y {len(huecos) - 12} más")
    fuera = [c for c in cues if c["start"] < 0 or c["end"] > dur + 0.5]
    if fuera:
        L.append(
            f"Cues fuera de la duración de la timeline: {len(fuera)} "
            "(revisar retime o frame de inicio)."
        )
    if not cues:
        L.append(
            "No se encontraron nodos Text+ con texto en ninguna pista de video. "
            "Si los subtítulos están como pista de subtítulos nativa de Resolve, "
            "usá Archivo > Exportar subtítulos desde el propio Resolve."
        )
    L += [
        "",
        "El SRT asociado se escribió SIN etiquetas <b> para poder compararlo "
        "directamente con el SRT corregido (comparar_srt.py).",
    ]
    return "\n".join(L) + "\n"


def exportar(
    timeline,
    fps,
    tl_start=0,
    tl_name="",
    proyecto="",
    ruta_srt="",
    incluir_subtitulos=True,
    solo_pistas=None,
    incluir_vacios=False,
):
    """Exporta SRT + informe .timeline.txt + datos .timeline.json.

    Devuelve {'srt', 'txt', 'json', 'cues', 'meta'}.
    """
    cues, meta = leer_cues(
        timeline,
        fps,
        tl_start,
        incluir_subtitulos=incluir_subtitulos,
        solo_pistas=solo_pistas,
        incluir_vacios=incluir_vacios,
    )
    if not ruta_srt:
        raise ValueError("Falta la ruta del SRT de salida.")
    base = Path(ruta_srt).with_suffix("")
    ruta_txt = str(base) + ".timeline.txt"
    ruta_json = str(base) + ".timeline.json"
    escribir_srt(cues, ruta_srt)
    informe = informe_timeline(cues, meta, tl_name, proyecto)
    Path(ruta_txt).write_text(informe, encoding="utf-8")
    Path(ruta_json).write_text(
        json.dumps(
            {"timeline": tl_name, "proyecto": proyecto, "meta": meta, "cues": cues},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "srt": ruta_srt,
        "txt": ruta_txt,
        "json": ruta_json,
        "cues": cues,
        "meta": meta,
        "informe": informe,
    }


def _conectar():
    """Conexión mínima a Resolve para el modo CLI (Windows y Linux)."""
    import os

    if os.name == "nt":
        api = os.environ.get("RESOLVE_SCRIPT_API") or os.path.join(
            os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
            "Blackmagic Design",
            "DaVinci Resolve",
            "Support",
            "Developer",
            "Scripting",
        )
        lib = os.environ.get("RESOLVE_SCRIPT_LIB") or os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            "Blackmagic Design",
            "DaVinci Resolve",
            "fusionscript.dll",
        )
        os.environ.setdefault("RESOLVE_SCRIPT_API", api)
        os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)
    else:
        api = os.environ.get("RESOLVE_SCRIPT_API") or (
            "/opt/resolve/Developer/Scripting"
        )
        lib = (
            os.environ.get("RESOLVE_SCRIPT_LIB")
            or "/opt/resolve/libs/Fusion/fusionscript.so"
        )
        os.environ.setdefault("RESOLVE_SCRIPT_API", api)
        os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)
    mod = os.path.join(api, "Modules")
    if mod not in sys.path:
        sys.path.insert(0, mod)
    import DaVinciResolveScript as dvr

    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise RuntimeError("No se pudo conectar con DaVinci Resolve.")
    project = resolve.GetProjectManager().GetCurrentProject()
    timeline = project.GetCurrentTimeline() if project else None
    if not timeline:
        raise RuntimeError("Abrí un proyecto con una timeline activa.")
    return resolve, project, timeline


def main(argv=None):
    ap = argparse.ArgumentParser(description="Exporta los Text+ de la timeline a SRT.")
    ap.add_argument("--salida", required=True, help="Ruta del .srt a generar")
    ap.add_argument(
        "--sin-subtitulos",
        action="store_true",
        help="No leer las pistas de subtítulos nativas de Resolve",
    )
    ap.add_argument(
        "--pistas", default="", help="Solo estas pistas de video, separadas por coma"
    )
    a = ap.parse_args(argv)
    _, project, timeline = _conectar()
    pistas = {int(x) for x in a.pistas.split(",") if x.strip()} or None
    res = exportar(
        timeline,
        float(timeline.GetSetting("timelineFrameRate")),
        timeline.GetStartFrame(),
        timeline.GetName(),
        project.GetName(),
        a.salida,
        incluir_subtitulos=not a.sin_subtitulos,
        solo_pistas=pistas,
    )
    print(f"{res['meta']['cues']} cues exportadas en {res['srt']}")
    print(f"Mapa de timeline: {res['txt']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
