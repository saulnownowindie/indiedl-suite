"""Modo práctica/entrenamiento del auto-corte.

Flujo: se abre un proyecto YA EDITADO en DaVinci, se analiza, se crea una
timeline COPIA, se trae el intento del algoritmo, el editor da feedback y el
sistema ajusta parámetros para la siguiente iteración. Sólo después se decide
si los parámetros pasan al script final.

Este módulo NO importa ``subtitulos.py`` (ése conecta con Resolve al importar
y puede terminar en SystemExit). Use ``--dry-run`` para probar sin Resolve.
"""

import argparse
import difflib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import pipeline, resolve_api, srtio

# Parámetros que aprende el modo práctica. ``max_gap`` se aplica DESPUÉS del
# pipeline (unir_huecos) y ``escala_tiempo`` sólo para ubicar markers en la
# timeline editada (el flujo manual comprime ~1,33x el tiempo del crudo).
PARAMETROS_BASE = {
    "pre": 0.10,
    "post": 0.20,
    "gap": 0.40,
    "fin_gap": 0.12,
    "usar_calidad": False,
    "max_gap": 0.35,
    "escala_tiempo": 1.0,
}

# JSON de ejemplo para el --dry-run (sin Resolve, sin audio y sin ASR).
CORTES_EJEMPLO = [
    {
        "ini": 1.20,
        "fin": 4.80,
        "texto": "Buenas noches, esta es la primera toma",
        "w_ini": 1.22,
        "w_fin": 4.78,
        "g_ini": 0,
        "g_fin": 7,
        "toma": "real",
    },
    {
        "ini": 5.10,
        "fin": 8.60,
        "texto": "y ya en 1994 comenzó el proyecto",
        "w_ini": 5.12,
        "w_fin": 8.58,
        "g_ini": 7,
        "g_fin": 13,
        "toma": "real",
    },
    {
        "ini": 9.40,
        "fin": 13.20,
        "texto": "era una lectura del guion, repetimos",
        "w_ini": 9.42,
        "w_fin": 13.18,
        "g_ini": 13,
        "g_fin": 19,
        "toma": "lectura",
    },
    {
        "ini": 14.10,
        "fin": 17.00,
        "texto": "Listo, corte final",
        "w_ini": 14.12,
        "w_fin": 16.98,
        "g_ini": 19,
        "g_fin": 23,
        "toma": "real",
    },
]

PLANTILLA_FEEDBACK = """# Feedback del intento {numero}

Revisá la timeline `_AUTOCUT_i{numero}` en DaVinci Resolve. No toques la
timeline original: este archivo sólo guía la próxima iteración.

## PREGUNTAS (para revisar en Resolve)

1. ¿Qué corte sobra? (número o texto):
2. ¿Cuál falta?:
3. ¿Dónde hay pausa/gap?:
4. ¿Es toma real o lectura?:
5. ¿Cortó palabra?:

## TUS RESPUESTAS
RELLENÁ ACÁ (escribí abajo; palabras clave: "más cortes", "menos cortes",
"lectura", "gap", "palabra").
"""

RESPUESTAS_EJEMPLO = """1. ¿Qué corte sobra? El corte 3 es una lectura, sobra.
2. ¿Cuál falta? Falta el cierre de la frase del corte 2.
3. ¿Dónde hay pausa/gap? Hay un gap demasiado largo entre el corte 1 y el 2.
4. ¿Es toma real o lectura? El corte 3 es lectura, no toma real.
5. ¿Cortó palabra? Sí, cortó palabra al inicio del corte 3.
"""


def _log(texto):
    """Logger por defecto; se puede reemplazar al crear la sesión."""
    print(texto)


def _nombre_seguro(texto):
    limpio = re.sub(r"[^A-Za-z0-9ÁÉÍÓÚáéíóúÑñ._-]+", "_", str(texto)).strip("_")
    return limpio or "PROYECTO_EJEMPLO"


def _leer_json(ruta, defecto=None):
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def _cargar_mapa(ruta):
    """Convierte un JSON de cortes manuales en segmentos [crudo_ini, crudo_fin, ed_ini].

    Acepta tres formatos: una lista directa, ``{"segmentos": [...]}`` o el
    volcado completo de la timeline de Resolve (``{"items": [...], "fps": ...}``).
    """
    if not ruta:
        return []
    datos = _leer_json(ruta)
    if datos is None:
        raise ValueError(f"No pude leer el mapa de tiempos: {ruta}")
    if isinstance(datos, dict) and "items" in datos:
        fps = float(datos.get("fps") or 30.0)
        audios = [
            i
            for i in datos["items"]
            if i.get("pista") == "audio" and i.get("fuente_inicio_s") is not None
        ]
        datos = [
            [
                float(i["fuente_inicio_s"]),
                float(i["fuente_fin_s"]),
                float(i["inicio_s"]),
            ]
            for i in audios
        ]
    elif isinstance(datos, dict):
        datos = datos.get("segmentos", [])
    segmentos = [(float(s[0]), float(s[1]), float(s[2])) for s in datos if len(s) >= 3]
    return sorted(segmentos)


def a_tiempo_editado(segundos, segmentos, escala=1.0):
    """Pasa un tiempo del crudo al tiempo de la timeline editada.

    La edición manual no es una simple compresión: es una concatenación de
    trozos con silencios eliminados. Por eso se usa un mapa por tramos; si no
    hay mapa, se cae al factor ``escala_tiempo`` histórico.
    """
    t = float(segundos)
    if not segmentos:
        return t * float(escala)
    for k, (ini, fin, ed_ini) in enumerate(segmentos):
        if ini - 0.001 <= t <= fin + 0.001:
            return ed_ini + (t - ini)
    # En un hueco descartado: clavarlo al borde MÁS CERCANO del tramo
    # conservado. Así un corte que cruza un silencio no se invierte.
    if t < segmentos[0][0]:
        return segmentos[0][2]
    if t > segmentos[-1][1]:
        ini, fin, ed_ini = segmentos[-1]
        return ed_ini + (fin - ini)
    for k in range(len(segmentos) - 1):
        fin_actual = segmentos[k][1]
        ini_siguiente = segmentos[k + 1][0]
        if fin_actual <= t <= ini_siguiente:
            ini, fin, ed_ini = segmentos[k]
            fin_editado = ed_ini + (fin - ini)
            if t - fin_actual <= ini_siguiente - t:
                return fin_editado
            return segmentos[k + 1][2]
    return segmentos[-1][2]


def _escribir_json(ruta, datos):
    Path(ruta).write_text(
        json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _libre(ruta):
    """Si ya existe, devuelve un nombre con timestamp: nunca sobrescribe."""
    ruta = Path(ruta)
    if not ruta.exists():
        return ruta
    sufijo = time.strftime("%Y%m%d_%H%M%S")
    nueva = ruta.with_name(f"{ruta.stem}_{sufijo}{ruta.suffix}")
    i = 2
    while nueva.exists():
        nueva = ruta.with_name(f"{ruta.stem}_{sufijo}_{i}{ruta.suffix}")
        i += 1
    return nueva


class PracticeSession:
    """Sesión de entrenamiento: una iteración = un intento + su feedback."""

    def __init__(
        self,
        raiz=None,
        *,
        dry_run=False,
        cortes_json=None,
        proyecto_path=None,
        ref=None,
        registrar=None,
        mapa=None,
    ):
        self.dry_run = bool(dry_run)
        self.raiz = (
            Path(raiz).expanduser()
            if raiz
            else Path(
                os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
            )
            / "Subs-Now"
            / "practica"
        )
        self.raiz.mkdir(parents=True, exist_ok=True)
        self.cortes_json = Path(cortes_json).expanduser() if cortes_json else None
        self.proyecto_path = str(proyecto_path) if proyecto_path else None
        self.ref = Path(ref).expanduser() if ref else None
        self.mapa = _cargar_mapa(mapa)
        self.registrar = registrar or _log

        self.parametros = dict(PARAMETROS_BASE)
        self.historial = []
        self._resolve = None
        self._estado = None
        self._timeline = None
        self._timeline_original = None
        self._nombre_proyecto = _nombre_seguro(
            Path(proyecto_path).stem if proyecto_path else "PROYECTO_EJEMPLO"
        )
        self._numero = 0
        self._marcadores = []
        self._carpeta = None
        self._ultima_salida = None

        if self.dry_run:
            self._preparar_carpeta()

    def _log(self, mensaje):
        self.registrar(str(mensaje))

    def _preparar_carpeta(self):
        self._carpeta = self.raiz / self._nombre_proyecto
        self._carpeta.mkdir(parents=True, exist_ok=True)
        self.historial = _leer_json(self._carpeta / "historial.json", []) or []
        return self._carpeta

    @property
    def carpeta(self):
        if self._carpeta is None:
            self._preparar_carpeta()
        return self._carpeta

    def establecer_referencia(self, ruta):
        """SRT del corte manual, para la comparación por iteración."""
        self.ref = Path(ruta).expanduser() if ruta else None
        return self.ref

    # ── conexión / proyecto ────────────────────────────────────
    def iniciar(self, proyecto_path=None):
        """Abre el .drp (o usa el proyecto actual) SIN tocar la timeline original."""
        if proyecto_path:
            self.proyecto_path = str(proyecto_path)
            self._nombre_proyecto = _nombre_seguro(Path(proyecto_path).stem)

        if self.dry_run:
            self._preparar_carpeta()
            self._timeline = f"{self._nombre_proyecto}_EDITADA"
            self._timeline_original = self._timeline
            self._log(
                "[dry-run] Sin Resolve: proyecto simulado, "
                f"timeline '{self._timeline}'."
            )
            return {
                "dry_run": True,
                "proyecto": self._nombre_proyecto,
                "timeline": self._timeline,
                "fps": 24.0,
            }

        self._log("Conectando con DaVinci Resolve…")
        self._resolve = resolve_api.conectar(registrar=self._log)
        try:
            proyecto = resolve_api.abrir_proyecto(
                self._resolve, self.proyecto_path, registrar=self._log
            )
            self._estado = resolve_api.estado(self._resolve, proyecto=proyecto)
        except Exception:
            self._resolve = None
            raise
        self._timeline = self._estado["timeline"]
        self._timeline_original = self._estado["timeline"]
        self._preparar_carpeta()
        self._log(
            f"Proyecto listo. Timeline original: '{self._estado['nombre']}' "
            f"({self._estado['fps']:.3f} fps). No se modificará."
        )
        return {
            "dry_run": False,
            "proyecto": self._estado["proyecto"].GetName(),
            "timeline": self._estado["nombre"],
            "fps": self._estado["fps"],
        }

    def _siguiente_numero(self):
        numeros = [int(e.get("iteracion", 0)) for e in self.historial]
        if self._carpeta:
            for ruta in self._carpeta.glob("intento*.json"):
                m = re.fullmatch(r"intento(\d+)\.json", ruta.name)
                if m:
                    numeros.append(int(m.group(1)))
        return max(numeros, default=0) + 1

    def duplicar_timeline(self, nombre=None):
        """Crea la copia `<original>_AUTOCUT_i<N>` sobre la que se trabaja."""
        self._numero = self._siguiente_numero()
        origen = self._timeline_original or self._timeline
        base = origen.GetName() if hasattr(origen, "GetName") else str(origen)
        nombre = nombre or f"{base}_AUTOCUT_i{self._numero}"

        if self.dry_run:
            self._timeline = nombre
            self._log(f"[dry-run] Timeline copia creada: '{nombre}'.")
            return nombre

        if not self._estado:
            raise RuntimeError("Primero llamá a iniciar().")
        # Cada copia nace de la ORIGINAL, no de la copia de la iteración previa.
        try:
            self._estado["proyecto"].SetCurrentTimeline(self._estado["timeline"])
        except Exception as exc:
            self._log(f"Aviso: no pude reactivar la original antes de copiar: {exc!r}")
        self._timeline = resolve_api.duplicar_timeline(
            self._estado["proyecto"], nombre=nombre, registrar=self._log
        )
        self._log(f"Trabajando en la copia '{nombre}'. La original sigue intacta.")
        return nombre

    # ── intentos ───────────────────────────────────────────────
    def _cargar_cortes_ejemplo(self):
        if self.cortes_json:
            datos = _leer_json(self.cortes_json)
            if datos is None:
                raise ValueError(f"No pude leer el JSON de cortes: {self.cortes_json}")
        else:
            datos = CORTES_EJEMPLO
        # El JSON puede venir como {'cortes': [...]} o como lista directa.
        return list(datos.get("cortes", []) if isinstance(datos, dict) else datos)

    def traer_intento(self, wav=None, guion_srt=None, salida=None, **params):
        """Ejecuta el pipeline y devuelve los cortes del intento actual.

        En ``dry-run`` no transcribe ni llama a ffmpeg: usa el JSON de ejemplo.
        """
        parametros = dict(self.parametros)
        parametros.update(params)
        self.parametros = parametros

        numero = self._numero or self._siguiente_numero()
        destino = (
            Path(salida).expanduser()
            if salida
            else self.carpeta / f"salida_autocut_i{numero}"
        )

        if self.dry_run:
            cortes = pipeline.unir_huecos(
                self._cargar_cortes_ejemplo(), max_gap=parametros["max_gap"]
            )
            self._ultima_salida = destino
            self._log(
                f"[dry-run] Intento {numero}: {len(cortes)} cortes de ejemplo, "
                f"max_gap={parametros['max_gap']:.2f}."
            )
            return cortes

        if not (wav and guion_srt):
            raise ValueError("Faltan la grabación cruda o el SRT del guion.")
        if not self._estado:
            raise RuntimeError("Primero llamá a iniciar().")
        wav, guion_srt = Path(wav).expanduser(), Path(guion_srt).expanduser()
        destino.mkdir(parents=True, exist_ok=True)
        # La transcripción se comparte entre iteraciones: no pagar el ASR dos veces.
        palabras = self.carpeta / "palabras.json"
        if not palabras.is_file():
            self._log("Transcribiendo la grabación cruda (puede tardar)…")
            from . import transcribir

            words = transcribir.transcribir(str(wav))
            _escribir_json(palabras, words)

        pipeline.run(
            str(wav),
            str(palabras),
            str(guion_srt),
            str(destino),
            ref=str(self.ref) if self.ref and self.ref.is_file() else None,
            pre=parametros["pre"],
            post=parametros["post"],
            gap=parametros["gap"],
            fin_gap=parametros["fin_gap"],
            usar_calidad=bool(parametros["usar_calidad"]),
            mapa=self.mapa,
            max_gap=parametros["max_gap"],
        )
        cortes = _leer_json(destino / "cortes.json", [])
        # pipeline.run ya fusiona con 0.35; acá se aplica el valor aprendido.
        cortes = pipeline.unir_huecos(cortes, max_gap=parametros["max_gap"])
        _escribir_json(destino / "cortes.json", cortes)
        self._ultima_salida = destino
        self._log(f"Intento {numero}: {len(cortes)} cortes en {destino}.")
        return cortes

    def marcar_en_timeline(self, cortes, timeline=None):
        """Pone markers de ENTRADA/SALIDA en la copia; no borra los existentes."""
        tl = timeline or self._timeline
        if tl is None:
            self._log("Aviso: no hay timeline para marcar; se omite.")
            return []

        if self._estado and self._estado.get("fps"):
            fps = self._estado["fps"]
            inicio = self._estado["inicio"]
        else:
            fps, inicio = 24.0, 0
        escala = float(self.parametros.get("escala_tiempo", 1.0))
        marcas = []
        for n, corte in enumerate(cortes, 1):
            texto = str(corte.get("texto", ""))[:180]
            toma = corte.get("toma", "?")
            for tipo, segundos, color in (
                ("ENTRADA", corte["ini"], "Green"),
                ("SALIDA", corte["fin"], "Red"),
            ):
                segundos_edit = a_tiempo_editado(segundos, self.mapa, escala)
                frame = int(round(segundos_edit * fps)) + inicio
                marcas.append(
                    {
                        "frame": frame,
                        "nombre": f"AUTOCUT i{self._numero or 1} · corte {n:02d} · {tipo}",
                        "nota": f"Corte {n}: {texto} [toma: {toma}]",
                        "color": color,
                    }
                )

        if self.dry_run:
            self._marcadores.extend(marcas)
            self._log(
                f"[dry-run] {len(marcas)} markers simulados "
                f"(escala_tiempo={escala}, mapa={bool(self.mapa)}). "
                f"Ejemplo: {marcas[0] if marcas else '-'}"
            )
            return marcas

        try:
            creados = resolve_api.agregar_marcadores(
                tl, marcas, resolve=self._resolve, registrar=self._log
            )
            self._marcadores.extend(marcas)
            self._log(f"Markers creados en la copia: {creados}/{len(marcas)}.")
        except Exception as exc:
            self._log(f"Aviso: no pude marcar la timeline ({exc!r}); sigo igual.")
            return []
        return marcas

    # ── archivos de la práctica ────────────────────────────────
    def _comparar(self, cortes):
        if not self.ref or not self.ref.is_file():
            return (
                "Sin SRT de referencia. Indicá el SRT del corte manual para "
                "comparar entradas, salidas y texto."
            )
        manuales = srtio.leer(self.ref)
        lineas = [
            f"Referencia manual: {self.ref}",
            f"Cues manuales: {len(manuales)} | cortes del algoritmo: {len(cortes)}",
            "",
        ]
        escala = float(self.parametros.get("escala_tiempo", 1.0))
        for n, corte in enumerate(cortes, 1):
            ini = a_tiempo_editado(corte["ini"], self.mapa, escala)
            fin = a_tiempo_editado(corte["fin"], self.mapa, escala)
            mejor, puntaje = None, -1.0
            for cue in manuales:
                solape = max(
                    0.0,
                    min(fin, cue["fin"]) - max(ini, cue["ini"]),
                )
                sim = difflib.SequenceMatcher(
                    None,
                    str(corte.get("texto", "")).lower(),
                    cue["texto"].lower(),
                    autojunk=False,
                ).ratio()
                score = solape + sim
                if score > puntaje:
                    mejor, puntaje = cue, score
            if mejor:
                lineas.append(
                    f"Corte {n}: crudo {corte['ini']:.2f}-{corte['fin']:.2f}s → "
                    f"editado {ini:.2f}-{fin:.2f}s  "
                    f"{corte.get('texto', '')[:90]}"
                )
                lineas.append(
                    f"  manual más cercano: {mejor['ini']:.2f}-{mejor['fin']:.2f}s  "
                    f"{mejor['texto'][:90]}  (puntaje solape+texto {puntaje:.2f})"
                )
            else:
                lineas.append(f"Corte {n}: sin contrapartida manual.")
        return "\n".join(lineas) + "\n"

    def guardar_intento(self, cortes, numero):
        """Escribe intento<N>.json, feedback<N>.md y comparacion<N>.txt."""
        numero = self._numero_libre(numero)
        self._numero = numero
        ruta_intento = self.carpeta / f"intento{numero}.json"
        _escribir_json(
            ruta_intento,
            {
                "iteracion": numero,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "parametros": dict(self.parametros),
                "cortes": cortes,
            },
        )

        ruta_feedback = self.carpeta / f"feedback{numero}.md"
        if ruta_feedback.exists():
            self._log(f"Aviso: {ruta_feedback.name} ya existe; no se sobrescribe.")
        else:
            ruta_feedback.write_text(
                PLANTILLA_FEEDBACK.format(numero=numero), encoding="utf-8"
            )

        ruta_comparacion = _libre(self.carpeta / f"comparacion{numero}.txt")
        ruta_comparacion.write_text(self._comparar(cortes), encoding="utf-8")

        self._registrar(
            {
                "tipo": "intento",
                "iteracion": numero,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "cortes": len(cortes),
                "parametros": dict(self.parametros),
                "archivos": {
                    "intento": ruta_intento.name,
                    "feedback": ruta_feedback.name,
                    "comparacion": ruta_comparacion.name,
                },
            }
        )
        self._numero = numero + 1  # el feedback de N alimenta el intento N+1
        self._log(
            f"Guardado intento {numero}: {ruta_intento.name}, "
            f"{ruta_feedback.name}, {ruta_comparacion.name}."
        )
        return {
            "numero": numero,
            "intento": ruta_intento,
            "feedback": ruta_feedback,
            "comparacion": ruta_comparacion,
        }

    def _numero_libre(self, numero):
        numero = int(numero)
        while any(
            (self.carpeta / f"{prefijo}{numero}.{ext}").exists()
            for prefijo, ext in (
                ("intento", "json"),
                ("feedback", "md"),
                ("comparacion", "txt"),
            )
        ):
            self._log(f"Aviso: el intento {numero} ya existe; uso el {numero + 1}.")
            numero += 1
        return numero

    def _registrar(self, entrada):
        self.historial.append(entrada)
        _escribir_json(self.carpeta / "historial.json", self.historial)

    def aplicar_feedback(self, numero, ruta_feedback=None):
        """Lee feedback<N>.md y devuelve los parámetros para la próxima iteración."""
        ruta = (
            Path(ruta_feedback).expanduser()
            if ruta_feedback
            else self.carpeta / f"feedback{numero}.md"
        )
        if not ruta.is_file():
            raise FileNotFoundError(f"No existe el feedback: {ruta}")

        texto = ruta.read_text(encoding="utf-8", errors="replace")
        if "## TUS RESPUESTAS" in texto:
            texto = texto.split("## TUS RESPUESTAS", 1)[1]
        txt = texto.lower()
        cambios = {}
        p = dict(self.parametros)

        def cambiar(clave, delta, minimo, maximo):
            nuevo = min(maximo, max(minimo, round(float(p[clave]) + delta, 4)))
            if nuevo != p[clave]:
                cambios[clave] = {"antes": p[clave], "despues": nuevo}
                p[clave] = nuevo

        # Palabras clave del flujo: bajar/subir umbrales según el reclamo.
        if "más cortes" in txt or "mas cortes" in txt:
            cambiar("gap", -0.05, 0.05, 3.0)
            cambiar("fin_gap", -0.02, 0.02, 1.0)
        if "menos cortes" in txt:
            cambiar("gap", 0.05, 0.05, 3.0)
            cambiar("fin_gap", 0.02, 0.02, 1.0)
        if "lectura" in txt:
            cambios["usar_calidad"] = {"antes": p["usar_calidad"], "despues": True}
            p["usar_calidad"] = True
        if "gap" in txt or "hueco" in txt:
            cambiar("max_gap", -0.10, 0.05, 2.0)
        if "palabra" in txt:
            cambiar("pre", 0.02, 0.0, 1.0)
            cambiar("post", 0.02, 0.0, 1.0)

        # Extra: valores explícitos tipo "gap: 0.30" tienen prioridad.
        for clave in ("pre", "post", "gap", "fin_gap", "max_gap", "escala_tiempo"):
            m = re.search(rf"\b{clave}\s*[:=]\s*([0-9]+(?:[.,][0-9]+)?)", txt)
            if m:
                valor = float(m.group(1).replace(",", "."))
                if valor != p[clave]:
                    cambios[clave] = {"antes": p[clave], "despues": valor}
                    p[clave] = valor

        self.parametros = p
        self._registrar(
            {
                "tipo": "feedback",
                "iteracion": numero,
                "para_iteracion": numero + 1,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "archivo": ruta.name,
                "ajustes": cambios,
                "parametros": dict(p),
            }
        )
        self._log(f"Feedback {numero} aplicado. Ajustes: {cambios or 'ninguno'}.")
        return dict(p)

    def escribir_respuestas(self, numero, respuestas):
        """Rellena la sección de respuestas del feedback (útil en el demo)."""
        ruta = self.carpeta / f"feedback{numero}.md"
        texto = ruta.read_text(encoding="utf-8")
        if "## TUS RESPUESTAS" not in texto or "RELLENÁ ACÁ" not in texto:
            self._log(f"Aviso: {ruta.name} ya tiene respuestas; no se toca.")
            return ruta
        ruta.write_text(
            texto.split("## TUS RESPUESTAS", 1)[0]
            + "## TUS RESPUESTAS\n"
            + respuestas.strip()
            + "\n",
            encoding="utf-8",
        )
        self._log(f"Respuestas de ejemplo escritas en {ruta.name}.")
        return ruta

    def resumen(self):
        """Devuelve un resumen legible y lo guarda en resumen.md (sin pisar)."""
        lineas = [
            "MODO PRÁCTICA · RESUMEN",
            f"Proyecto: {self._nombre_proyecto}",
            f"Directorio: {self.carpeta}",
            f"Referencia manual: {self.ref or 'no indicada'}",
            "",
        ]
        if not self.historial:
            lineas.append("Todavía no hay iteraciones.")
        for entrada in self.historial:
            if entrada.get("tipo") == "intento":
                par = entrada.get("parametros", {})
                lineas.append(
                    f"Intento {entrada['iteracion']}: {entrada.get('cortes', '?')} cortes | "
                    f"gap={par.get('gap')} fin_gap={par.get('fin_gap')} "
                    f"pre={par.get('pre')} post={par.get('post')} "
                    f"calidad={par.get('usar_calidad')} max_gap={par.get('max_gap')}"
                )
            else:
                lineas.append(
                    f"Feedback {entrada['iteracion']} → intento "
                    f"{entrada.get('para_iteracion')}: {entrada.get('ajustes', {})}"
                )
        lineas.append("")
        lineas.append(
            "Parámetros actuales: " + json.dumps(self.parametros, ensure_ascii=False)
        )
        texto = "\n".join(lineas)
        ruta = _libre(self.carpeta / "resumen.md")
        ruta.write_text(texto + "\n", encoding="utf-8")
        self._log(f"Resumen guardado en {ruta.name}.")
        return texto

    def abrir_carpeta(self):
        """Abre la carpeta de la práctica con xdg-open (nada de os.startfile)."""
        subprocess.Popen(["xdg-open", str(self.carpeta)])


def _demo(sesion, wav=None, guion=None):
    """Secuencia de ejemplo: iniciar → copia → intento 1 → feedback → intento 2."""
    sesion.iniciar()
    sesion.duplicar_timeline()
    cortes1 = sesion.traer_intento(wav, guion)
    sesion.marcar_en_timeline(cortes1)
    guardado1 = sesion.guardar_intento(cortes1, 1)
    sesion.escribir_respuestas(guardado1["numero"], RESPUESTAS_EJEMPLO)
    sesion.aplicar_feedback(guardado1["numero"])
    sesion.duplicar_timeline()  # cada iteración trabaja en su propia copia
    cortes2 = sesion.traer_intento(wav, guion)
    sesion.marcar_en_timeline(cortes2)
    sesion.guardar_intento(cortes2, 2)
    return sesion.resumen()


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="autocut-practice",
        description="Modo práctica del auto-corte (aprende del feedback del editor).",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="sin Resolve: usa cortes de ejemplo"
    )
    p.add_argument(
        "--raiz", help="carpeta base (por defecto XDG_DATA_HOME/Subs-Now/practica)"
    )
    p.add_argument("--proyecto", help=".drp o nombre de proyecto ya abierto en Resolve")
    p.add_argument("--crudo", help="grabación cruda (wav/vídeo)")
    p.add_argument("--guion", help="SRT del guion con el texto final")
    p.add_argument("--ref", help="SRT del corte manual, para comparar")
    p.add_argument(
        "--mapa",
        help="JSON con los tramos crudo→editado (o el volcado de la timeline)",
    )
    p.add_argument("--cortes-json", help="JSON de cortes para el dry-run")
    args = p.parse_args(argv)

    sesion = PracticeSession(
        raiz=args.raiz,
        dry_run=args.dry_run,
        cortes_json=args.cortes_json,
        proyecto_path=args.proyecto,
        ref=args.ref,
        mapa=args.mapa,
    )
    if args.dry_run:
        print(_demo(sesion))
        return 0

    if not (args.crudo and args.guion):
        p.error("Sin --dry-run hacen falta --crudo y --guion")
    sesion.iniciar(args.proyecto)
    sesion.duplicar_timeline()
    cortes = sesion.traer_intento(args.crudo, args.guion)
    sesion.marcar_en_timeline(cortes)
    sesion.guardar_intento(cortes, sesion._numero)
    print(sesion.resumen())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
