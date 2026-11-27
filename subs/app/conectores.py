"""Unión inteligente de conectores para la pista original de subtítulos.

Nació de una queja concreta de Saúl: los modos de 2/3 palabras ponían
comillas y los subtítulos de una palabra corta («de», «la», «y», «en»...)
duran demasiado poco para leerse. Este módulo decide cuándo dos o tres
palabras sueltas pueden ir en un mismo cue.

No transcribe ni traduce: solo reagrupa palabras ya corregidas. Es puro
(no Tk, no Resolve) para poder probarse sin abrir la aplicación.

Umbrales calibrados con 132 SRT del disco de Saúl (18.828 cues únicos):
- el 93,1% de los cues es de una palabra;
- los conectores son el 25,6% de las palabras;
- el 98,3% de los pares de conectores consecutivos tiene gap <= 33 ms
  (un frame a 30 fps);
- la duración combinada mediana de un par es 320 ms y la de un trío 439 ms.

No se unen palabras separadas por silencio real, apósitos finales
(`. ! ?`) ni cambios de hablante.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from pathlib import Path

# Conectores y palabras cortas que aparecen una y otra vez en los SRT
# corregidos a mano. La capa dinámica (ver ``diccionario_dinamico``) agrega
# los tokens que el corpus del usuario confirme como conectores.
CONECTORES_BASE = frozenset(
    """
    de que y la en el a un con por para como o ser una es del los las al su se
    no me te lo le nos mi tu cuando porque pero si ya así más también hay
    este esta eso estos estas ese esa sin sobre bajo hasta desde entre muy
    nosotras vosotros ellas ellos esto aquel aquella como cual
    """.split()
)

MAX_PALABRAS_UNION = 3
MAX_CHARS_UNION = 16
MAX_GAP_UNION_S = 0.033  # 1 frame @ 30 fps
MAX_DUR_PAR_S = 0.7
MAX_DUR_TRIO_S = 0.8

DIRS_SRT_POR_DEFECTO = (
    "/mnt/SSD500/2026",
    "/home/saulgoodman/Documentos",
)

_TAG = re.compile(r"<[^>]*>|\{[^}]*\}")
_TOKEN = re.compile(r"\b[\w']+\b", re.UNICODE)
_FIN_FRACE = ".!?…"


def normalizar_token(texto):
    """Minúsculas sin tildes ni marcas, sin etiquetas SRT, listo para comparar."""
    s = _TAG.sub("", str(texto or "")).strip().strip("*").strip().lower()
    s = "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )
    return s.strip("“”‘’\"'.,;:!?()[]¡¿-")


def tokens_de(texto):
    """Tokens normalizados de un texto (vídeo, SRT, lo que sea)."""
    return [normalizar_token(t) for t in _TOKEN.findall(_TAG.sub("", str(texto or "")))]


def es_conector(texto, diccionario=None):
    token = normalizar_token(texto)
    if not token:
        return False
    if diccionario is None:
        return token in CONECTORES_BASE or len(token) <= 3
    return token in diccionario


def _leer_cues(ruta):
    """Cues de texto de un SRT simple, sin depender de librerías externas."""
    try:
        crudo = Path(ruta).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    cues = []
    for bloque in re.split(r"\n\s*\n", crudo):
        lineas = [ln.strip() for ln in bloque.splitlines() if ln.strip()]
        if not lineas:
            continue
        i = 0
        if lineas[0].isdigit():
            i = 1
        if i >= len(lineas) or "-->" not in lineas[i]:
            continue
        i += 1
        texto = " ".join(lineas[i:]).strip()
        if texto:
            cues.append(texto)
    return cues


def frecuencias_desde_srts(rutas):
    """Devuelve (veces que aparece cada token, veces que va solo en un cue)."""
    total = Counter()
    suelto = Counter()
    for ruta in rutas:
        for cue in _leer_cues(ruta):
            toks = [t for t in tokens_de(cue) if t]
            if not toks:
                continue
            total.update(toks)
            if len(toks) == 1:
                suelto[toks[0]] += 1
    return total, suelto


def descubrir_rutas_srt(dirs=None):
    """SRTs del disco del usuario, sin duplicados y con orden estable."""
    vistos = set()
    rutas = []
    for base in dirs if dirs is not None else DIRS_SRT_POR_DEFECTO:
        try:
            raiz = Path(base).expanduser()
        except (TypeError, ValueError, OSError):
            continue
        if raiz.is_file():
            candidatos = [raiz]
        elif raiz.is_dir():
            candidatos = raiz.rglob("*.srt")
        else:
            continue
        for ruta in candidatos:
            try:
                clave = str(ruta.resolve())
            except OSError:
                continue
            if clave not in vistos:
                vistos.add(clave)
                rutas.append(ruta)
    return sorted(rutas, key=lambda p: str(p))


def diccionario_dinamico(
    rutas, min_apariciones=3, ratio_minimo=0.8, tope=20, excluir=()
):
    """Tokens que el corpus confirma como conectores (palabras sueltas).

    Un token entra si aparece al menos ``min_apariciones`` veces y al menos
    ``ratio_minimo`` de esas apariciones es como cue de una sola palabra.
    Se ordena por frecuencia y se corta en ``tope`` para no inflar la lista.
    """
    excluidos = {normalizar_token(x) for x in excluir}
    total, suelto = frecuencias_desde_srts(rutas)
    elegidos = []
    for token, veces in total.items():
        if veces < min_apariciones or len(token) > 7 or token.isdigit():
            continue
        if token in excluidos or suelto[token] / veces < ratio_minimo:
            continue
        elegidos.append((veces, token))
    elegidos.sort(key=lambda par: (-par[0], par[1]))
    return {token for _, token in elegidos[:tope]}


_cache = {}


def construir_diccionario(dirs=None, dinamico=True, usar_cache=True):
    """Lista base + conectores descubiertos en los SRT del usuario.

    Se llama una vez por generación (no por cue). ``rutas=[]`` en las
    funciones puras permite probar sin tocar el disco.
    """
    rutas = descubrir_rutas_srt(dirs) if dinamico else []

    def _firma_archivo(ruta):
        try:
            st = ruta.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (0, 0)

    firma = (
        tuple(str(r) for r in rutas),
        tuple(_firma_archivo(r) for r in rutas),
    )
    if usar_cache and _cache.get("firma") == firma:
        return set(_cache["diccionario"])
    extra = diccionario_dinamico(rutas, excluir=CONECTORES_BASE) if rutas else set()
    diccionario = set(CONECTORES_BASE) | extra
    if usar_cache:
        _cache.clear()
        _cache["firma"] = firma
        _cache["diccionario"] = set(diccionario)
    return diccionario


def _termina_frase(texto):
    limpio = _TAG.sub("", str(texto or "")).strip()
    return bool(limpio) and limpio[-1] in _FIN_FRACE


def _grupo_de(palabra):
    return palabra[3] if len(palabra) > 3 else None


def motivo_no_unir(
    actual, siguiente, diccionario, max_chars=MAX_CHARS_UNION, max_gap=MAX_GAP_UNION_S
):
    """Devuelve el motivo por el que NO se unen, o ``None`` si se pueden unir."""
    a, b = normalizar_token(actual[-1][0]), normalizar_token(siguiente[0])
    if not a or not b:
        return "vacío"
    if not (
        es_conector(actual[-1][0], diccionario)
        or es_conector(siguiente[0], diccionario)
    ):
        return "sin conector"
    if _termina_frase(actual[-1][0]):
        return "fin de frase"
    ga, gb = _grupo_de(actual[-1]), _grupo_de(siguiente)
    if ga is not None and gb is not None and ga != gb:
        return "cambio de hablante"
    try:
        gap = float(siguiente[1]) - float(actual[-1][2])
        dur = float(siguiente[2]) - float(actual[0][1])
    except (TypeError, ValueError, IndexError):
        return "timestamps inválidos"
    if gap > max_gap:
        return "silencio"
    limite = MAX_DUR_TRIO_S if len(actual) >= 2 else MAX_DUR_PAR_S
    if dur > limite:
        return "demasiado largo"
    if len(" ".join(normalizar_token(x[0]) for x in actual + [siguiente])) > max_chars:
        return "demasiadas letras"
    return None


def unir_conectores(
    palabras,
    diccionario=None,
    max_palabras=MAX_PALABRAS_UNION,
    max_chars=MAX_CHARS_UNION,
    max_gap=MAX_GAP_UNION_S,
):
    """Agrupa 2-3 palabras sueltas cuando la union es segura y legible."""
    dic = CONECTORES_BASE if diccionario is None else diccionario
    grupos = []
    actual = []
    for palabra in palabras:
        if len(palabra) < 3:
            continue
        if not actual:
            actual = [palabra]
            continue
        motivo = (
            "límite de palabras"
            if len(actual) >= max_palabras
            else motivo_no_unir(actual, palabra, dic, max_chars, max_gap)
        )
        if motivo:
            grupos.append(actual)
            actual = [palabra]
        else:
            actual.append(palabra)
    if actual:
        grupos.append(actual)
    return grupos
