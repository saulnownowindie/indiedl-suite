"""Estilos avanzados para Text+ (DaVinci Resolve / Fusion).

Dos utilidades independientes, pensadas para no romper el flujo actual:

* ``aplicar_write_on``: anima el *Write On* nativo de Text+ (input ``End``)
  de 0 a 1 en un porcentaje de la duración del subtítulo.
* ``aplicar_intercalado``: permite marcar palabras en el texto con un
  delimitador (``*palabra*``) y crear un Text+ por palabra con dos fuentes
  distintas (A = la de la plantilla, B = la configurable).

Todo es defensivo: si falta Resolve, Pillow, una fuente o un input, se
devuelve ``0``/``False`` y el texto queda como estaba. No se toca ningún
archivo del usuario ni se guarda el proyecto.
"""

from __future__ import annotations

import os
import re
import subprocess
from functools import lru_cache

DEFAULT_DELIM = "*"
DEFAULT_WRITE_ON_PCT = 0.7

# A hereda el look de la plantilla; B es el estilo alterno configurable.
DEFAULT_STYLES = {
    "A": {"font": "", "style": "", "size": 0.0},
    "B": {"font": "Inter", "style": "Regular", "size": 0.0},
}

# Inputs de estilo que se copian de la plantilla a cada Text+ creado.
_ESTILO_INPUTS = (
    "Font",
    "Style",
    "Size",
    "CharacterSpacingClone",
    "LineSpacingClone",
    "HorizontalLeftCenterRight",
    "VerticalTopCenterBottom",
    "HorizontallyJustified",
    "VerticallyJustified",
    "Underline",
    "Strikeout",
    "Red1",
    "Green1",
    "Blue1",
    "Alpha1",
    "LayoutSize",
)


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------


def _delimitador_valido(delimitador):
    d = str(delimitador or DEFAULT_DELIM)
    if len(d) != 1 or d.isalnum() or d.isspace():
        return DEFAULT_DELIM
    return d


def normalizar_estilos(estilos):
    """Acepta dicts parciales y devuelve A/B con claves ``font/style/size``."""
    resultado = {k: dict(v) for k, v in DEFAULT_STYLES.items()}
    if not isinstance(estilos, dict):
        return resultado
    for letra in ("A", "B"):
        entrada = estilos.get(letra)
        if not isinstance(entrada, dict):
            continue
        destino = resultado[letra]
        for clave in ("font", "style"):
            valor = entrada.get(clave)
            if valor is not None and str(valor).strip():
                destino[clave] = str(valor).strip()
        if entrada.get("size") is not None:
            try:
                tam = float(entrada["size"])
                if 0 < tam <= 1 and tam == tam:
                    destino["size"] = tam
            except (TypeError, ValueError):
                pass
    return resultado


def leer_opciones(cfg):
    """Traduce las claves de ``subtitulos_config.json`` a opciones del módulo.

    Valores ausentes o inválidos caen a los defaults, así que una config vieja
    sigue funcionando exactamente igual que antes.
    """
    cfg = cfg or {}
    try:
        pct = float(cfg.get("write_on_pct", 0.0) or 0.0)
    except (TypeError, ValueError):
        pct = 0.0
    if pct > 1:  # viene como porcentaje (70) en vez de fracción (0.7)
        pct /= 100.0
    if not (pct == pct) or pct < 0 or pct > 1:
        pct = 0.0
    estilos = normalizar_estilos(cfg.get("intercalado_estilos"))
    for letra in ("A", "B"):
        prefijo = f"intercalado_font_{letra.lower()}"
        if str(cfg.get(prefijo) or "").strip():
            estilos[letra]["font"] = str(cfg[prefijo]).strip()
        prefijo = f"intercalado_style_{letra.lower()}"
        if str(cfg.get(prefijo) or "").strip():
            estilos[letra]["style"] = str(cfg[prefijo]).strip()
        # Tamaño: acepta 0.08 o 8 (como porcentaje de ancho del frame).
        prefijo = f"intercalado_size_{letra.lower()}"
        crudo = str(cfg.get(prefijo) or "").strip().replace(",", ".")
        if crudo:
            try:
                tam = float(crudo)
                if tam > 1:
                    tam /= 100.0
                if 0 < tam <= 1 and tam == tam:
                    estilos[letra]["size"] = tam
            except ValueError:
                pass
    return {
        "write_on_pct": pct,
        "intercalado": {
            "activo": bool(cfg.get("intercalado_activo", False)),
            "delimitador": _delimitador_valido(
                cfg.get("intercalado_delim", DEFAULT_DELIM)
            ),
            "estilos": estilos,
        },
    }


# ---------------------------------------------------------------------------
# Marcas en el texto
# ---------------------------------------------------------------------------


def _contar_marcas(texto, delim):
    n = 0
    i = 0
    while i < len(texto):
        if texto[i] == "\\" and i + 1 < len(texto) and texto[i + 1] == delim:
            i += 2
            continue
        if texto[i] == delim:
            n += 1
        i += 1
    return n


def parsear_intercalado(texto, delimitador=DEFAULT_DELIM):
    """Devuelve ``[{'texto': str, 'estilo': 'A'|'B'}, ...]``.

    El delimitador alterna entre A y B. ``\\*`` es un asterisco literal.
    Si las marcas no están balanceadas, se devuelve el texto completo como
    literal estilo A: mejor perder el efecto que mostrar un ``*`` fantasma.
    """
    texto = str(texto or "")
    delim = _delimitador_valido(delimitador)
    if _contar_marcas(texto, delim) % 2:
        literal = re.sub(r"\\([" + re.escape(delim) + r"])", r"\1", texto)
        return [{"texto": literal, "estilo": "A"}]

    partes = []
    actual = []
    estilo = "A"
    i = 0
    while i < len(texto):
        ch = texto[i]
        if ch == "\\" and i + 1 < len(texto) and texto[i + 1] == delim:
            actual.append(delim)
            i += 2
            continue
        if ch == delim:
            if actual:
                partes.append({"texto": "".join(actual), "estilo": estilo})
                actual = []
            estilo = "B" if estilo == "A" else "A"
            i += 1
            continue
        actual.append(ch)
        i += 1
    if actual:
        partes.append({"texto": "".join(actual), "estilo": estilo})
    return partes or [{"texto": "", "estilo": "A"}]


def limpiar_marcas(texto, delimitador=DEFAULT_DELIM):
    """Texto listo para SRT/guion: sin marcas, sin arteros escapes."""
    texto = str(texto or "")
    delim = _delimitador_valido(delimitador)
    desbalanceado = _contar_marcas(texto, delim) % 2
    salida = []
    i = 0
    while i < len(texto):
        if texto[i] == "\\" and i + 1 < len(texto) and texto[i + 1] == delim:
            salida.append(delim)
            i += 2
            continue
        if texto[i] == delim and not desbalanceado:
            i += 1
            continue
        salida.append(texto[i])
        i += 1
    return "".join(salida)


# ---------------------------------------------------------------------------
# Medición de fuentes
# ---------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _ruta_fuente(familia):
    """Resuelve una familia de fuente con fc-match; Devuelve '' si no hay."""
    nombre = str(familia or "").strip()
    if not nombre:
        return ""
    try:
        salida = subprocess.run(
            ["fc-match", "-f", "%{file}", nombre],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        ruta = (salida.stdout or "").strip()
        if ruta and os.path.isfile(ruta):
            return ruta
    except Exception:
        pass
    return ""


@lru_cache(maxsize=512)
def _ancho_texto(texto, familia, size_px):
    """Ancho en píxeles. Pillow si está; si no, una estimación razonable."""
    if not texto:
        return 0.0
    ruta = _ruta_fuente(familia)
    if ruta:
        try:
            from PIL import ImageFont

            fuente = ImageFont.truetype(ruta, max(4, int(round(size_px))))
            Ancho = fuente.getlength(texto)
            return float(Ancho)
        except Exception:
            pass
    # Fallback: promedio de caracteres; suficiente para centrar la línea.
    return len(texto) * max(4.0, float(size_px)) * 0.5


def _palabras_de_segmentos(segmentos):
    """Separa los segmentos en palabras conservando el estilo de cada una."""
    palabras = []
    for seg in segmentos:
        for pieza in re.split(r"(\s+)", seg["texto"] or ""):
            if not pieza or not pieza.strip():
                continue
            palabras.append({"texto": pieza, "estilo": seg["estilo"]})
    return palabras


def posiciones_por_palabra(
    texto, estilos, delimitador=DEFAULT_DELIM, resolucion=(1920, 1080), ancho_max=0.98
):
    """Centros normalizados [0..1] de cada palabra, con word-wrap simple."""
    ancho, alto = float(resolucion[0]), float(resolucion[1])
    palabras = _palabras_de_segmentos(parsear_intercalado(texto, delimitador))
    if not palabras:
        return []

    px_por_size = {}
    for letra, estilo in estilos.items():
        px_por_size[letra] = max(4.0, float(estilo.get("size") or 0.08) * ancho)

    anchos = [
        _ancho_texto(
            p["texto"],
            estilos[p["estilo"]].get("font") or "Open Sans",
            px_por_size[p["estilo"]],
        )
        for p in palabras
    ]
    espacio = max(4.0, 0.20 * min(px_por_size.values()))
    limite = ancho * float(ancho_max)

    lineas = []
    linea_actual = []
    ancho_actual = 0.0
    for palabra, ancho_palabra in zip(palabras, anchos):
        extra = espacio if linea_actual else 0.0
        if linea_actual and ancho_actual + extra + ancho_palabra > limite:
            lineas.append((linea_actual, ancho_actual))
            linea_actual, ancho_actual = [], 0.0
            extra = 0.0
        linea_actual.append((palabra, ancho_palabra))
        ancho_actual += extra + ancho_palabra
    if linea_actual:
        lineas.append((linea_actual, ancho_actual))

    resultados = []
    alto_linea = min(alto * 0.12, min(px_por_size.values()) * 1.3)
    y_centro = 0.5 - (len(lineas) - 1) * (alto_linea / alto) / 2.0
    for index, (linea, total) in enumerate(lineas):
        x = max(0.0, (ancho - total) / 2.0)
        y = y_centro + index * (alto_linea / alto)
        for palabra, ancho_palabra in linea:
            resultados.append(
                {
                    "texto": palabra["texto"],
                    "estilo": palabra["estilo"],
                    "centro": [
                        min(1.0, max(0.0, (x + ancho_palabra / 2.0) / ancho)),
                        min(1.0, max(0.0, y)),
                    ],
                    "ancho_px": ancho_palabra,
                }
            )
            x += ancho_palabra + espacio
    return resultados


# ---------------------------------------------------------------------------
# Efectos en Fusion
# ---------------------------------------------------------------------------


def _copiar_estilo(origen, destino):
    for nombre in _ESTILO_INPUTS:
        try:
            valor = origen.GetInput(nombre)
        except Exception:
            continue
        if valor is None or isinstance(valor, (list, tuple, dict)):
            continue
        try:
            destino.SetInput(nombre, valor)
        except Exception:
            pass


def aplicar_write_on(comp, tool, duracion_frames, pct=None):
    """Anima ``End`` de 0 a 1 y termina al ``pct`` del clip (0..1).

    Los frames son *locales al clip* (el comp de un ítem de timeline arranca
    en 0), no frames absolutos de la timeline. ``pct=0`` desactiva el efecto.
    Nunca lanza: si el nodo no expone Write On, devuelve False.
    """
    if tool is None or comp is None:
        return False
    try:
        pct = float(DEFAULT_WRITE_ON_PCT if pct is None else pct)
    except (TypeError, ValueError):
        pct = DEFAULT_WRITE_ON_PCT
    if pct > 1:
        pct /= 100.0
    if pct <= 0:
        return False
    pct = min(1.0, max(0.01, pct))
    try:
        duracion = max(1, int(duracion_frames))
        fin = max(1, int(round(duracion * pct)))
        # La forma verificada en Fusion es asignar la spline al input y
        # escribir las keys a través del proxy del tool (tool.End[frame]).
        # SetInput('End', spline) NO conecta la spline en la API remota.
        setattr(tool, "End", comp.BezierSpline())
        curva = getattr(tool, "End")
        curva[0.0] = 0.0
        curva[float(fin)] = 1.0
        setattr(tool, "Start", 0.0)
        return True
    except Exception:
        return False


def aplicar_intercalado(comp, tool, texto, opciones=None, resolucion=(1920, 1080)):
    """Crea un Text+ por palabra alternando las fuentes A y B.

    Devuelve el número de palabras creadas. ``0`` = no se aplicó nada (por
    ejemplo, porque no había marcas o porque algo falló).
    """
    if comp is None or tool is None:
        return 0
    opciones = opciones or {}
    inter = opciones.get("intercalado") or {}
    if not inter.get("activo"):
        return 0
    delim = _delimitador_valido(inter.get("delimitador", DEFAULT_DELIM))
    if _contar_marcas(str(texto or ""), delim) == 0:
        return 0

    estilos = normalizar_estilos(inter.get("estilos"))
    # A hereda el tamaño/fuente de la plantilla si el JSON no los fija.
    try:
        if not estilos["A"]["font"]:
            estilos["A"]["font"] = str(tool.GetInput("Font") or "Open Sans")
        if not estilos["A"]["style"]:
            estilos["A"]["style"] = str(tool.GetInput("Style") or "Regular")
    except Exception:
        pass
    try:
        size_original = float(tool.GetInput("Size") or 0.08)
    except (TypeError, ValueError):
        size_original = 0.08
    for letra in ("A", "B"):
        if not estilos[letra]["size"]:
            estilos[letra]["size"] = size_original

    posiciones = posiciones_por_palabra(texto, estilos, delim, resolucion)
    if not posiciones:
        return 0

    creados = []
    merges = []
    try:
        anterior = None
        for indice, pos in enumerate(posiciones, 1):
            nueva = comp.AddTool("TextPlus")
            creados.append(nueva)
            _copiar_estilo(tool, nueva)
            estilo = estilos[pos["estilo"]]
            nueva.SetInput("StyledText", pos["texto"])
            nueva.SetInput("Font", estilo["font"])
            nueva.SetInput("Style", estilo["style"])
            nueva.SetInput("Size", estilo["size"])
            try:
                nueva.SetInput("LayoutType", 0)  # Point: ignora cajas de la plantilla
                nueva.SetInput("Center", list(pos["centro"]))
                nueva.SetInput("Start", 0.0)
                nueva.SetInput("End", 1.0)
            except Exception:
                pass

            merge = comp.AddTool("Merge")
            creados.append(merge)
            merges.append(merge)
            if anterior is None:
                merge.SetInput("Background", nueva.Output)
            else:
                merge.SetInput("Background", anterior)
            merge.SetInput("Foreground", nueva.Output)
            anterior = merge.Output

        comp.Output = merges[-1]
        # El original ya no está en la salida; lo blanqueamos para que no
        # quede texto duplicado si alguien lo referencia desde otro nodo.
        tool.SetInput("StyledText", "")
        return len(posiciones)
    except Exception:
        for nodo in reversed(creados):
            try:
                nodo.Nuke()
            except Exception:
                pass
        return 0


__all__ = [
    "DEFAULT_DELIM",
    "DEFAULT_WRITE_ON_PCT",
    "DEFAULT_STYLES",
    "parsear_intercalado",
    "limpiar_marcas",
    "normalizar_estilos",
    "leer_opciones",
    "posiciones_por_palabra",
    "aplicar_write_on",
    "aplicar_intercalado",
]
