"""Reemplazos aprendidos de correcciones manuales del usuario.

El usuario corrige los SRT a mano; este módulo convierte SOLO los pares
confiables en reglas palabra-por-palabra para la próxima generación. Nunca
toca tiempos, nunca inserta ni borra palabras y nunca reemplaza números,
claquetas ni textos multi-palabra. Es puro y no depende de Tk/Resolve.

Uso típico:
    comparar_srt.py generado.srt corregido.srt --pack pack.json
    comparar_srt.py generado.srt corregido.srt --aplicar-pack --motor whisper

Las reglas se guardan en `subtitulos_config.json` como:
    "reemplazos": [["contrapersonal", "recontrapersonal", 2], ...]
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_CLAQUETAS = {
    "corte",
    "corten",
    "seguimos",
    "play",
    "action",
    "claqueta",
    "toma",
}
_TOKEN = re.compile(r"^[^\W\d_]+(?:['’][^\W\d_]+)*$", re.UNICODE)
_MIN_SIM = 0.50
_MAX_SIM = 0.98
_MIN_VECES = 2
_TOPE = 200


def normalizar(texto):
    s = str(texto or "").strip()
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    ).lower()


def _palabra_valida(texto):
    s = str(texto or "").strip()
    return (
        3 <= len(s) <= 40 and bool(_TOKEN.match(s)) and normalizar(s) not in _CLAQUETAS
    )


def _similitud(mal, bien):
    return SequenceMatcher(None, normalizar(mal), normalizar(bien)).ratio()


def aprender_de_pares(pares, min_veces=_MIN_VECES, tope=_TOPE):
    """Aprende reglas de una lista de tuplas (generado, corregido).

    Filtra alineaciones erróneas, números, claquetas y palabras de una sola
    aparición. Devuelve reglas [modelo, correcto, veces, similitud].
    """
    vistos = {}
    for mal, bien in pares:
        mal, bien = str(mal or "").strip(), str(bien or "").strip()
        if mal == bien or not _palabra_valida(mal) or not _palabra_valida(bien):
            continue
        if any(c.isdigit() for c in mal + bien):
            continue
        sim = _similitud(mal, bien)
        if not (_MIN_SIM <= sim <= _MAX_SIM):
            continue
        clave = (normalizar(mal), normalizar(bien))
        actual = vistos.get(clave)
        if actual:
            actual[2] += 1
        else:
            vistos[clave] = [mal, bien, 1, round(sim, 3)]
    reglas = [r for r in vistos.values() if r[2] >= min_veces]
    reglas.sort(key=lambda r: (-r[2], -r[3], r[0]))
    return reglas[:tope]


def aprender_de_diff(diff, min_veces=_MIN_VECES, tope=_TOPE):
    """Igual que ``aprender_de_pares`` pero con el `diff` de comparar_srt."""
    pares = []
    for d in diff or []:
        if str(d.get("op") or "") != "sust":
            continue
        pares.append((d.get("hip"), d.get("ref")))
    return aprender_de_pares(pares, min_veces=min_veces, tope=tope)


def normalizar_reglas(reglas, tope=_TOPE):
    """Acepta la forma de config (listas de 2-4 elementos) y la sanea."""
    out = []
    vistos = set()
    for r in reglas or []:
        if not isinstance(r, (list, tuple)) or len(r) < 2:
            continue
        mal, bien = str(r[0] or "").strip(), str(r[1] or "").strip()
        if not _palabra_valida(mal) or not _palabra_valida(bien) or mal == bien:
            continue
        if any(c.isdigit() for c in mal + bien):
            continue
        clave = (normalizar(mal), normalizar(bien))
        if clave in vistos:
            continue
        vistos.add(clave)
        try:
            veces = max(1, int(r[2]))
        except (TypeError, ValueError, IndexError):
            veces = 1
        try:
            sim = float(r[3])
        except (TypeError, ValueError, IndexError):
            sim = _similitud(mal, bien)
        out.append([mal, bien, veces, round(sim, 3)])
    return out[:tope]


def fusionar_reglas(actuales, nuevas, tope=_TOPE):
    """Suma apariciones de reglas ya aprendidas sin duplicarlas."""
    base = {tuple(r[:2]): list(r) for r in normalizar_reglas(actuales, tope)}
    for mal, bien, veces, sim in normalizar_reglas(nuevas, tope):
        clave = (normalizar(mal), normalizar(bien))
        if clave in base:
            base[clave][2] += veces
            base[clave][3] = max(base[clave][3], sim)
        else:
            base[clave] = [mal, bien, veces, sim]
    out = sorted(base.values(), key=lambda r: (-r[2], -r[3], r[0]))
    return out[:tope]


def corregir_gramatica_basica(palabras):
    """Reglas deterministas del español que el usuario tuvo que corregir.

    Hoy solo ``al + la/las`` → ``a la/a las``. No toca tiempos ni decide
    cuándo juntar los cues en uno (eso es estilo, no gramática).
    """
    out = [list(p) for p in palabras]
    for i, palabra in enumerate(out[:-1]):
        if len(palabra) < 3 or normalizar(palabra[0]) != "al":
            continue
        siguiente = out[i + 1]
        if normalizar(siguiente[0]) not in ("la", "las"):
            continue
        palabra[0] = _adaptar_mayusculas(palabra[0], "a")
    return out


def quitar_muletillas(palabras, muletillas):
    """Descarta palabras configuradas como muletillas (OPT-IN).

    No toca tiempos y no hace nada si `muletillas` está vacío, que es el
    valor por defecto. Se usa tanto en la generación desde Whisper/Parakeet
    como en la exportación de Text+ desde Resolve.
    """
    if not muletillas:
        return [list(p) for p in palabras or []]
    if isinstance(muletillas, str):
        partes = re.split(r"[,;|]", muletillas)
    elif isinstance(muletillas, (list, tuple, set)):
        partes = list(muletillas)
    else:
        partes = [str(muletillas)]
    prohibidas = {
        normalizar(re.sub(r"^[^\w]+|[^\w]+$", "", str(x), flags=re.UNICODE))
        for x in partes
    }
    prohibidas.discard("")
    if not prohibidas:
        return [list(p) for p in palabras or []]
    salida = []
    for p in palabras or []:
        texto = normalizar(
            re.sub(r"^[^\w]+|[^\w]+$", "", str(p[0]), flags=re.UNICODE)
        ) if p else ""
        if texto in prohibidas:
            continue
        salida.append(list(p))
    return salida


def cuantizar_a_frames(palabras, fps, frame_inicio, frame_fin=None):
    """Ajusta inicio/fin al frame de la timeline y recorta al fin declarado.

    ``frame_inicio`` es el frame donde arranca el audio extraído y ``frame_fin``
    el último frame de la timeline. El usuario hizo exactamente esto a mano en
    `mac copy`: 197/242 timestamps no eran frame-exactos y el último cue se
    pasaba 260 ms. No cambia ningún texto.
    """
    if not fps or fps <= 0:
        return palabras
    try:
        f_ini = int(frame_inicio)
    except (TypeError, ValueError):
        return palabras
    try:
        f_fin = int(frame_fin) if frame_fin is not None else None
    except (TypeError, ValueError):
        f_fin = None
    out = []
    ultimo = -1
    for palabra in palabras:
        if len(palabra) < 3:
            out.append(palabra)
            continue
        try:
            ini, fin = float(palabra[1]), float(palabra[2])
        except (TypeError, ValueError):
            out.append(palabra)
            continue
        fi = f_ini + round(ini * fps)
        ff = max(fi + 1, f_ini + round(fin * fps))
        if fi < ultimo:
            fi = ultimo
        if f_fin is not None:
            if fi >= f_fin:
                # Fuera del rango: no se emite un cue que lo cruce.
                continue
            ff = min(ff, f_fin)
        if ff <= fi:
            ff = fi + 1
            if f_fin is not None and ff > f_fin:
                continue
        nueva = list(palabra)
        nueva[1] = (fi - f_ini) / fps
        nueva[2] = (ff - f_ini) / fps
        out.append(nueva)
        ultimo = ff
    return out


def _adaptar_mayusculas(original, nuevo):
    if original.isupper():
        return nuevo.upper()
    if original[:1].isupper():
        return nuevo[:1].upper() + nuevo[1:]
    return nuevo


def aplicar_reemplazos(palabras, reglas):
    """Reemplaza el TEXTO de cada palabra, conservando inicio/fin/grupo.

    Solo coincide la palabra completa (normalizada). Nunca cambia la lista
    original ni sus tiempos, para no romper la alineación con el audio.
    """
    if not reglas:
        return palabras
    mapa = {}
    for mal, bien, _veces, _sim in normalizar_reglas(reglas):
        mapa[normalizar(mal)] = bien
    if not mapa:
        return palabras
    out = []
    for palabra in palabras:
        if len(palabra) < 3:
            out.append(palabra)
            continue
        texto = str(palabra[0])
        clave = normalizar(texto.strip().strip(".,;:!?¿¡\"'“”‘’*"))
        if clave in mapa:
            reemplazo = _adaptar_mayusculas(texto, mapa[clave])
            out.append([reemplazo] + list(palabra[1:]))
        else:
            out.append(palabra)
    return out
