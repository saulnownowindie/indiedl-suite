"""Motor de traduccion de Google con contexto, glosario y memoria.

Pensado para que las traducciones de una misma charla queden coherentes:

  - Ventanas contiguas: las lineas se agrupan en bloques de contexto antes de
    pedir el lote a Google (en vez de frase por frase).
  - Glosario: nombres propios, marcas y terminos del usuario se enmascaran con
    tokens internos (T0, T1...) y se restauran al final, asi un nombre no se
    traduce ni cambia entre bloques.
  - Memoria: se indexa por clave normalizada (minusculas y sin puntuacion de
    relleno) para reutilizar frases ya traducidas (misma frase con mayusculas o
    puntuacion distintas) sin gastar otro viaje a Google.

No reemplaza a un LLM: con estos tres recursos la calidad con Google sube mucho
sin claves ni costo extra.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_TERMINOS = 80
MAX_VENTANA_LINEAS = 20
MAX_VENTANA_CARACTERES = 3400

# El endpoint "client=gtx" es el mismo que usa la web de Google Translate y no
# necesita clave. translate.googleapis.com es el más estable; el otro queda
# como respaldo si el DNS/proxy de una red bloquea el primero.
HOSTS = (
    "https://translate.googleapis.com/translate_a/single",
    "https://translate.google.com/translate_a/single",
)


def clave(texto):
    """Clave normalizada para la memoria de traduccion."""
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    t = t.casefold().strip(" .,;:!?…¡¿\"'`“”‘’()[]{}<>")
    return t


def normalizar_terminos(nombres=(), texto="", extra=""):
    candidatos = list(nombres or [])
    candidatos += [x.strip() for x in re.split(r"[,;\n]", str(extra or "")) if x.strip()]
    vistos, out = set(), []
    for raw in candidatos:
        t = re.sub(r"\s+", " ", str(raw)).strip(" .,;:\"'()¡¿?[]{}<>–—")
        if len(t) < 2:
            continue
        k = t.casefold()
        if k in vistos:
            continue
        vistos.add(k)
        out.append(t)
    out.sort(key=len, reverse=True)
    return out[:MAX_TERMINOS]


def enmascarar(texto, terminos):
    """Reemplaza nombres/terminos por tokens internos (T0, T1, ...)."""
    terminos = list(terminos or [])
    patrones = []
    for i, term in enumerate(terminos):
        patrones.append((re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.IGNORECASE), f"T{i}"))
    out = str(texto or "")
    for pat, token in patrones:
        out = pat.sub(lambda m, token=token: token, out)
    return out, {f"T{i}": term for i, term in enumerate(terminos)}


def desenmascarar(texto, terminos):
    out = str(texto or "")
    for i, term in enumerate(terminos or []):
        out = re.sub(re.escape(f"T{i}") + r"(?![A-Za-z0-9])", lambda m, t=term: t, out)
    return out


def ventanas(lineas, max_lineas=MAX_VENTANA_LINEAS, max_chars=MAX_VENTANA_CARACTERES):
    grupos, actual, chars = [], [], 0
    for l in lineas:
        if actual and (len(actual) >= max_lineas or chars + len(l) + 1 > max_chars):
            grupos.append(actual)
            actual, chars = [], 0
        actual.append(l)
        chars += len(l) + 1
    if actual:
        grupos.append(actual)
    return grupos


def _pedir(host, texto, origen, destino, timeout):
    params = urllib.parse.urlencode(
        {"client": "gtx", "sl": origen or "auto", "tl": destino, "dt": "t"})
    datos = urllib.parse.urlencode({"q": texto}).encode("utf-8")
    req = urllib.request.Request(
        host + "?" + params,
        data=datos,
        headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/124.0 Safari/537.36"),
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def solicitar(texto, origen, destino, timeout=25):
    """Pide una traducción a Google con reintentos y host de respaldo."""
    ultimo = None
    for host in HOSTS:
        for intento in range(3):
            try:
                return _pedir(host, texto, origen, destino, timeout)
            except urllib.error.HTTPError as exc:
                ultimo = exc
                # 429 = demasiadas peticiones: esperar antes de insistir.
                espera = 1.2 * (intento + 1) if exc.code == 429 else 0.5 * (intento + 1)
            except Exception as exc:
                ultimo = exc
                espera = 0.7 * (intento + 1)
            if intento < 2:
                time.sleep(espera)
    raise RuntimeError(f"Google Translate no respondió: {ultimo}")


class TraductorGoogle:
    def __init__(self, cache_path=None, timeout=25):
        self.cache_path = cache_path
        self.timeout = timeout
        self._cache = {}
        self.fallos = 0
        self.ultimo_error = ""
        self._cargar()

    def _cargar(self):
        self._cache = {}
        if not self.cache_path:
            return self._cache
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                datos = json.load(f)
            if isinstance(datos, dict):
                # Descarta "traducciones" idénticas al original: son respuestas
                # fallidas o líneas que Google devolvió sin tocar. Si se
                # guardaran, envenenarían la memoria para futuras corridas.
                self._cache = {
                    k: v for k, v in dict(datos).items()
                    if str(v).strip() and clave(k) != clave(v)
                }
        except Exception:
            self._cache = {}
        return self._cache

    def cache(self):
        return self._cache

    def guardar(self, cache=None):
        """Persiste la memoria de traducción (compatibilidad con la UI)."""
        self._guardar(self._cache if cache is None else cache)

    def _guardar(self, cache):
        self._cache = cache
        if not self.cache_path:
            return
        try:
            recorte = dict(list(cache.items())[-8000:])
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(recorte, f, ensure_ascii=False)
        except Exception:
            pass

    @staticmethod
    def _lineas(data):
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).split("\n")

    def _una(self, texto, origen, destino):
        data = solicitar(texto, origen, destino, timeout=self.timeout)
        lineas = self._lineas(data)
        while lineas and not lineas[-1].strip():
            lineas.pop()
        return lineas[0].strip() if lineas and lineas[0].strip() else str(texto or "").strip()

    def _lote(self, lineas, origen, destino):
        data = solicitar("\n".join(lineas), origen, destino, timeout=self.timeout)
        lineas_out = self._lineas(data)
        while lineas_out and not lineas_out[-1].strip():
            lineas_out.pop()
        if len(lineas_out) == len(lineas):
            return lineas_out
        # Google a veces une varias líneas en una sola frase. En ese caso se
        # pide cada línea por separado para no perder texto.
        salida = []
        for l in lineas:
            try:
                salida.append(self._una(l, origen, destino))
            except Exception as exc:
                self.fallos += 1
                self.ultimo_error = str(exc)
                salida.append(None)
        return salida

    def traducir(self, lineas, origen, destino, terminos=(), progreso=None, umbral=8000):
        lineas = [re.sub(r"\s+", " ", str(x or "")).strip() for x in lineas]
        if not lineas:
            return []
        self.fallos = 0
        self.ultimo_error = ""
        cache = self._cargar()
        salidas = [None] * len(lineas)
        pendientes, vistos = [], set()
        for i, texto in enumerate(lineas):
            if not texto:
                salidas[i] = ""
                continue
            k = clave(texto)
            if k in cache:
                salidas[i] = cache[k]
                continue
            if k in vistos:
                continue
            vistos.add(k)
            pendientes.append((texto, i))
        traducciones = {}
        orden = [p[0] for p in pendientes]
        grupos = ventanas(orden)
        for hecho, ventana in enumerate(grupos, 1):
            masked = [enmascarar(l, terminos)[0] for l in ventana]
            try:
                respuestas = self._lote(masked, origen, destino)
            except Exception as exc:
                self.fallos += len(ventana)
                self.ultimo_error = str(exc)
                respuestas = [None] * len(ventana)
            for l, tr in zip(ventana, respuestas):
                if tr is None:
                    continue
                traducciones[clave(l)] = desenmascarar(tr, terminos)
            if progreso:
                progreso(84 + 4 * hecho / max(1, len(grupos)),
                         f"Traduciendo al {destino or 'idioma'}...")
        if pendientes and not traducciones:
            raise RuntimeError(
                self.ultimo_error or "Google Translate no devolvió ninguna traducción.")
        for texto, i in pendientes:
            traduccion = traducciones.get(clave(texto))
            if traduccion is not None:
                salidas[i] = traduccion
        for i, texto in enumerate(lineas):
            if not texto or salidas[i] is not None:
                continue
            salidas[i] = traducciones.get(clave(texto), texto)
        if traducciones:
            for texto, _ in pendientes:
                traduccion = traducciones.get(clave(texto))
                if traduccion is not None and clave(traduccion) != clave(texto):
                    cache[clave(texto)] = traduccion
            self._guardar(cache)
        return salidas
