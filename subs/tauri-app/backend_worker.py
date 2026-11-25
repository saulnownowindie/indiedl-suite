#!/usr/bin/env python3
"""Worker de SOLO LECTURA para el spike Tauri de Subs-Now.

Este proceso es el único que importa `subtitulos`. Lo hace con TODAS las rutas
redirigidas a `spike-tauri/runtime/` ANTES del import, y con DISPLAY vacío para
que un fallo de Resolve no abra un messagebox modal de Tk.

Comunicación: JSON lines por stdin/stdout. Un request:
    {"id": 1, "method": "config"}
Una respuesta:
    {"id": 1, "result": {...}}
o
    {"id": 1, "error": {"code": "...", "message": "..."}}

El canal de protocolo es un fd duplicado (PROTO_OUT): los prints del motor van
a stderr desde el inicio para que nunca se mezclen con el JSON.

NO expone guardar/correr/exportar/comparar/cancelar. La generación es un job
asíncrono que sólo escribe el SRT en runtime/, sin tocar la timeline (solo_srt).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import threading
import traceback
from pathlib import Path

# Canal exclusivo del protocolo, antes de cualquier redirección de stdout.
PROTO_OUT = os.dup(1)
sys.stdout = sys.stderr  # los prints de `subtitulos` jamás van al protocolo

APP = Path(__file__).resolve().parent

# Rutas XDG inyectadas por Rust. Los defaults sólo sirven para pruebas locales:
# la app instalada SIEMPRE trae SUBS_SPIKE_* y no escribe en las rutas del motor.
RUNTIME = Path(os.environ.get("SUBS_SPIKE_RUNTIME_DIR") or APP / "runtime")
CONFIG_DIR = Path(os.environ.get("SUBS_SPIKE_CONFIG_DIR") or RUNTIME / "config")
STATE_DIR = Path(os.environ.get("SUBS_SPIKE_STATE_DIR") or RUNTIME / "state")
CACHE_DIR = Path(os.environ.get("SUBS_SPIKE_CACHE_DIR") or RUNTIME / "cache")
LOCK_DIR = Path(os.environ.get("SUBS_SPIKE_LOCK_DIR") or RUNTIME)
SALIDA_DIR = Path(os.environ.get("SUBS_SPIKE_SALIDA_DIR") or STATE_DIR / "salida")
PREFIX = Path(
    os.environ.get("SUBS_SPIKE_MOTOR_PREFIX") or Path.home() / ".local/share/Subs-Now"
)
for _directorio in (RUNTIME, CONFIG_DIR, STATE_DIR, CACHE_DIR, LOCK_DIR, SALIDA_DIR):
    _directorio.mkdir(parents=True, exist_ok=True)

_cfg_lock = threading.Lock()

# Generación: SOLO este proyecto de Resolve. Nunca el real del usuario.
PROYECTO_PRUEBA = "Subs Now Spike Prueba"
TIMELINE_PRUEBA = "Spike Test"
SRT_PRUEBA = SALIDA_DIR / "generado_prueba.srt"
OPCIONES_FILE = CONFIG_DIR / "opciones.json"

# Redirección ANTES de importar: _TG congela CACHE_TRAD_FILE durante el import.
# Asignación DIRECTA, no setdefault: si la shell trae SUBS_* heredado, el motor
# congelaría la ruta real al importar y rompería el aislamiento de runtime/.
os.environ["SUBS_CONFIG_FILE"] = str(RUNTIME / "subtitulos_config.json")
os.environ["SUBS_LOG_FILE"] = str(STATE_DIR / "subtitulos.log")
os.environ["SUBS_CACHE_TRAD_FILE"] = str(CACHE_DIR / "traducciones_cache.json")
os.environ["SUBS_LOCK_FILE"] = str(LOCK_DIR / ".subtitulos.lock")
# Si Resolve no responde, _avisar_fallo crea Tk; sin DISPLAY falla rápido y se
# traga la excepción en vez de colgar el hilo.
os.environ["DISPLAY"] = ""

sys.path.insert(0, str(PREFIX))

_import_ruido = io.StringIO()
_motor_error = None
try:
    with (
        contextlib.redirect_stdout(_import_ruido),
        contextlib.redirect_stderr(_import_ruido),
    ):
        import subtitulos as motor  # noqa: E402
except BaseException as exc:  # SystemExit incluido: Resolve cerrado no mata al bridge
    motor = None
    _motor_error = f"{type(exc).__name__}: {exc}"[:300]

# Estado editable de la fase 1: SOLO memoria del worker. Nunca se llama a
# motor.guardar_config(), así que la config de la app Python no se toca.
if motor is not None:
    _cfg_spike = dict(motor.cargar_config())
else:
    # Sin Resolve, las opciones siguen siendo legibles/editables en memoria.
    # Los defaults viven en el ejemplo, jamás en la config real del usuario.
    try:
        _cfg_spike = json.loads(
            (PREFIX / "subtitulos_config.json.example").read_text(encoding="utf-8")
        )
    except Exception:
        _cfg_spike = {"idioma": "es", "palabras_por_cue": 1, "duracion_min_cue_s": 0.6}


def _sin_ruido(fn):
    """Los prints del motor no pueden mezclarse con el JSON de stdout."""

    def envolver(*args, **kwargs):
        with (
            contextlib.redirect_stdout(sys.stderr),
            contextlib.redirect_stderr(sys.stderr),
        ):
            return fn(*args, **kwargs)

    return envolver


def _booleano(valor):
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)):
        return bool(valor)
    return str(valor or "").strip().lower() in {"1", "si", "sí", "true", "on", "yes"}


def _numero(valor, minimo, maximo):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        raise ValueError(f"se esperaba un número entre {minimo} y {maximo}")
    if numero != numero:
        raise ValueError("NaN no permitido")
    return min(maximo, max(minimo, numero))


def _texto(valor, maximo=120):
    return str(valor or "").strip()[:maximo]


def _sin_rutas(texto):
    """Evita que paths absolutos o tracebacks lleguen al bridge y al WebView."""
    primero = str(texto or "").strip().splitlines()
    limpio = primero[0] if primero else ""
    return re.sub(r"(?:/[\w.\-]+){2,}", "[ruta]", limpio)


# Espejo de `subtitulos.IDIOMAS_VALIDOS`. Si el motor está disponible se usa
# esa tupla; si no, este fallback mantiene el mismo vocabulario.
IDIOMAS_VALIDOS = (
    "auto",
    "es",
    "en",
    "pt",
    "fr",
    "it",
    "de",
    "ja",
    "ko",
    "zh",
    "ru",
    "ar",
    "hi",
    "tr",
)


def _idioma(valor):
    idioma = _texto(valor, 20).lower()
    return idioma if idioma in IDIOMAS_VALIDOS else "auto"


def _palabras_cue(valor):
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        return 1
    return numero if numero in (1, 2, 3, 4) else 1


def _delimitador(valor):
    texto = _texto(valor, 1)
    return texto if texto and not texto.isalnum() else "*"


def _tamano_estilo(valor):
    if valor is None or str(valor).strip() == "":
        return 0.0
    numero = _numero(valor, 0.0, 100.0)
    return round(numero / 100.0, 4) if numero > 1.0 else numero


# Fase 1: allowlist espejo de las reglas de `cargar_config()`. Las claves que
# escriben disco, usan red, leen SRT del usuario o tocan la timeline NO aparecen.
OPCIONES_PERMITIDAS = {
    "idioma": _idioma,
    "usar_parakeet": _booleano,
    "palabras_por_cue": _palabras_cue,
    "duracion_min_cue_s": lambda v: _numero(v, 0.0, 3.0),
    "cuantizar_frames": _booleano,
    "corregir_gramatica": _booleano,
    "offset_parakeet_s": lambda v: _numero(v, -2.0, 2.0),
    "deriva_parakeet_s": lambda v: _numero(v, -5.0, 5.0),
    "offset_whisper_s": lambda v: _numero(v, -2.0, 2.0),
    "deriva_whisper_s": lambda v: _numero(v, -5.0, 5.0),
    "write_on_pct": lambda v: _numero(v, 0.0, 100.0),
    "intercalado_activo": _booleano,
    "intercalado_delim": _delimitador,
    # Estilos A/B del intercalado: el delimitador alterna entre ambos.
    "intercalado_font_a": lambda v: _texto(v, 80),
    "intercalado_style_a": lambda v: _texto(v, 40),
    "intercalado_size_a": _tamano_estilo,
    "intercalado_font_b": lambda v: _texto(v, 80),
    "intercalado_style_b": lambda v: _texto(v, 40),
    "intercalado_size_b": _tamano_estilo,
    "rango": lambda v: (
        "inout" if str(v or "").strip().lower() in {"inout", "in-out"} else "todo"
    ),
}
# Proyección pública: NUNCA se devuelve el dict completo (contiene paths del
# usuario en `diccionario_srt_dirs`, `srt`, `guion`, etc.).
CLAVES_PUBLICAS = set(OPCIONES_PERMITIDAS) | {
    "plantilla",
    "plantilla_maquina_escribir",
    "pistas",
}


def _publicas():
    with _cfg_lock:
        return {k: v for k, v in _cfg_spike.items() if k in CLAVES_PUBLICAS}


def _cargar_opciones_guardadas():
    """Sólo allowlist versionada; un archivo raro se ignora sin romper el arranque."""
    try:
        datos = json.loads(OPCIONES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(datos, dict) or datos.get("version") != 1:
        return {}
    opciones = datos.get("opciones")
    return opciones if isinstance(opciones, dict) else {}


def _guardar_opciones():
    """Escritura atómica de las opciones permitidas, nunca de la config real."""
    try:
        OPCIONES_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporal = OPCIONES_FILE.with_name(OPCIONES_FILE.name + ".tmp")
        temporal.write_text(
            json.dumps(
                {"version": 1, "opciones": _publicas()},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(temporal, OPCIONES_FILE)
    except OSError:
        pass


# Las opciones persistidas se aplican DESPUÉS de los defaults y antes de exponer
# el worker. Nunca pueden introducir claves fuera de la proyección pública.
for _clave, _valor in _cargar_opciones_guardadas().items():
    if _clave in OPCIONES_PERMITIDAS:
        try:
            _cfg_spike[_clave] = OPCIONES_PERMITIDAS[_clave](_valor)
        except (ValueError, TypeError):
            pass
    elif _clave in {"plantilla", "plantilla_maquina_escribir", "pistas"}:
        _cfg_spike[_clave] = _valor


class ReadOnlyBackend:
    """Fachada engañosa a propósito: sólo cuatro métodos de lectura."""

    @_sin_ruido
    def config(self):
        # `/config` se mantiene por compatibilidad; refleja el estado editable
        # del spike, no la config real de la app Python.
        return _publicas()

    @_sin_ruido
    def opciones(self):
        return _publicas()

    @_sin_ruido
    def opciones_actualizar(self, params):
        if not isinstance(params, dict):
            raise ValueError("se esperaba un objeto con opciones")
        extras = {"plantilla_maquina_escribir", "pistas"}
        desconocidas = sorted(set(params) - set(OPCIONES_PERMITIDAS) - extras)
        if desconocidas:
            raise ValueError(f"opciones no permitidas: {', '.join(desconocidas)}")
        with _trabajo_lock:
            if _trabajo.get("estado") == "corriendo":
                raise RuntimeError(
                    "job_en_curso: no se pueden cambiar opciones mientras genera"
                )
        cambios = {}
        for clave, valor in params.items():
            if clave in OPCIONES_PERMITIDAS:
                cambios[clave] = OPCIONES_PERMITIDAS[clave](valor)
        # La plantilla de máquina de escribir se valida contra el Media Pool;
        # nunca contra una ruta libre.
        if "plantilla_maquina_escribir" in params:
            elegida = _texto(params["plantilla_maquina_escribir"], 120)
            if elegida and elegida not in self.plantillas():
                raise ValueError("esa plantilla no existe en el Media Pool")
            cambios["plantilla_maquina_escribir"] = elegida
        if "pistas" in params:
            numero = params["pistas"]
            if not isinstance(numero, list) or not numero:
                raise ValueError("pistas debe ser una lista no vacía")
            permitidas = {int(p.get("n")) for p in self.pistas() if isinstance(p, dict)}
            elegidas = []
            for valor in numero[:16]:
                try:
                    n = int(valor)
                except (TypeError, ValueError):
                    raise ValueError("número de pista inválido")
                if n not in permitidas:
                    raise ValueError(f"la pista A{n} no existe en la timeline")
                if n not in elegidas:
                    elegidas.append(n)
            cambios["pistas"] = elegidas
        with _cfg_lock:
            _cfg_spike.update(cambios)
        _guardar_opciones()
        return _publicas()

    @_sin_ruido
    def info_timeline(self):
        if motor is None:
            raise RuntimeError(f"Resolve no disponible: {_motor_error}")
        snap = _snapshot_durante_generacion()
        if snap:
            return dict(snap["timeline"])
        info = motor.leer_timeline_actual()
        if not info:
            return None
        proyecto, nombre = info
        return {"nombre": nombre, "proyecto": proyecto, "fps": float(motor.FPS)}

    @_sin_ruido
    def pistas(self):
        if motor is None:
            return []
        snap = _snapshot_durante_generacion()
        if snap:
            return [dict(p) for p in snap["pistas"]]
        try:
            total = int(motor.timeline.GetTrackCount("audio") or 0)
        except Exception:
            total = 0
        salida = []
        for n in range(1, total + 1):
            try:
                items = motor.timeline.GetItemListInTrack("audio", n) or []
            except Exception:
                items = []
            nombres, primer_inicio = [], None
            for it in items:
                try:
                    mpi = it.GetMediaPoolItem()
                    nombre = (mpi.GetName() if mpi else "") or ""
                except Exception:
                    nombre = ""
                if nombre and nombre not in nombres:
                    nombres.append(nombre)
                try:
                    inicio = int(it.GetStart())
                    if primer_inicio is None or inicio < primer_inicio:
                        primer_inicio = inicio
                except Exception:
                    pass
            titulo = (
                ", ".join(nombres[:2]) + f" +{len(nombres) - 2}"
                if len(nombres) > 2
                else ", ".join(nombres)
            )
            if primer_inicio is not None:
                seg = max(0.0, (primer_inicio - motor.TL_START) / motor.FPS)
                cuando = f"{int(seg // 60):02d}:{int(seg % 60):02d}"
                detalle = f"{len(items)} clip{'s' if len(items) != 1 else ''} · desde {cuando}"
            else:
                detalle = "sin clips"
            salida.append(
                {
                    "n": n,
                    "label": f"A{n}",
                    "clips": len(items),
                    "titulo": titulo or "Sin clips",
                    "detalle": detalle,
                    "derecha": (
                        "VACÍA"
                        if not items
                        else f"{len(items)} CLIP{'S' if len(items) != 1 else ''}"
                    ),
                }
            )
        return salida

    @_sin_ruido
    def plantillas(self):
        if motor is None:
            return ["(SRT como pista de subtítulos)"]
        nombres = sorted(motor.plantillas().keys(), key=lambda s: s.lower())
        return [motor.SOLO] + nombres

    @_sin_ruido
    def _cfg_generacion(self):
        # Parte del estado editable del spike; DESPUÉS se imponen los
        # inmutables de seguridad. Así las opciones seguras sí llegan al motor.
        with _cfg_lock:
            cfg = dict(_cfg_spike)
        # Normaliza también el estado inicial (viene de `cargar_config()` o del
        # ejemplo, que pueden traer `full`, `es`, `/`, etc.).
        for clave, validar in OPCIONES_PERMITIDAS.items():
            if clave in cfg:
                try:
                    cfg[clave] = validar(cfg[clave])
                except (TypeError, ValueError):
                    pass
        cfg.update(
            {
                # Frontera dura: nada de esto puede venir de la UI.
                "guion": "",
                "srt": str(SRT_PRUEBA),
                "subs": True,
                "txt": False,
                "comparar": False,
                # Con solo_srt=True, `generar()` regresa antes de importar el
                # SRT en Resolve: ni AddTrack ni AppendToTimeline.
                "solo_srt": True,
                "traducir": False,
                "plantilla": None,
                # `pistas` y `rango` SÍ se gobiernan desde la UI: se validan
                # contra la timeline, pero no tocamos la timeline.
                # El modo 4 construye un diccionario leyendo SRT del usuario;
                # en el spike lo desactivamos para no salir de runtime/.
                "diccionario_dinamico": False,
                "diccionario_srt_dirs": [],
                "usar_forced_alignment": False,
                "modelo_forced_alignment": "",
                "terminos": "",
                "reemplazos": [],
                # Superficie no gobernada por la UI: se fija también.
                "idioma_destino": "es",
                "estilo_trad": "palabras",
            }
        )
        return cfg

    def _verificar_proyecto_prueba(self):
        if motor is None:
            raise RuntimeError(f"Resolve no disponible: {_motor_error}")
        info = motor.leer_timeline_actual()
        if not info:
            raise RuntimeError("No hay timeline abierta en Resolve.")
        proyecto, nombre = info
        if proyecto != PROYECTO_PRUEBA or nombre != TIMELINE_PRUEBA:
            raise RuntimeError(
                f"Generación bloqueada: proyecto '{proyecto}', timeline '{nombre}'. "
                f"Se permite sólo '{PROYECTO_PRUEBA}' / '{TIMELINE_PRUEBA}'."
            )
        return proyecto


_trabajo = {"id": 0, "estado": "sin_iniciar"}
_trabajo_lock = threading.Lock()


def _snapshot_durante_generacion():
    """Mientras corre el job, sirve el snapshot cacheado para no tocar los
    globals de Resolve en otro hilo."""
    if _trabajo.get("estado") != "corriendo":
        return None
    return _trabajo.get("snapshot")


def _ejecutar_generacion(ident, cfg):
    def progreso(pct, mensaje=""):
        with _trabajo_lock:
            if _trabajo.get("id") == ident:
                _trabajo["progreso"] = int(pct or 0)
                _trabajo["mensaje"] = str(mensaje)[:400]

    try:
        # Re-check justo antes de escribir: el usuario pudo cambiar de proyecto
        # en Resolve mientras el hilo esperaba. Con solo_srt=True no se toca la
        # timeline de todos modos, pero el guardián evita generar SRT "a ciegas".
        with (
            contextlib.redirect_stdout(sys.stderr),
            contextlib.redirect_stderr(sys.stderr),
        ):
            backend._verificar_proyecto_prueba()
            motor.generar(cfg, progreso)
    except Exception as exc:
        with _trabajo_lock:
            ultimo = _trabajo.get("mensaje", "")
            _trabajo.update(
                estado="error",
                error=f"{type(exc).__name__}: {exc}"[:400],
                detalle=traceback.format_exc()[-400:],
                mensaje=ultimo or f"Error: {exc}"[:400],
            )
    else:
        with _trabajo_lock:
            _trabajo.update(
                estado="listo",
                progreso=100,
                resultado={
                    "srt": str(SRT_PRUEBA),
                    "mensaje": _trabajo.get("mensaje", ""),
                },
                error=None,
            )


class _Generador(ReadOnlyBackend):
    @_sin_ruido
    def generar_iniciar(self):
        with _trabajo_lock:
            if _trabajo.get("estado") == "corriendo":
                return {"job": _trabajo["id"], "ya_corriendo": True}
        # Verificar y capturar el snapshot FUERA del lock: Resolve puede tardar
        # segundos y un `generar_estado` concurrente no debe bloquearse.
        self._verificar_proyecto_prueba()
        snapshot = {
            "timeline": self.info_timeline(),
            "pistas": self.pistas(),
        }
        cfg = self._cfg_generacion()
        with _trabajo_lock:
            if _trabajo.get("estado") == "corriendo":
                return {"job": _trabajo["id"], "ya_corriendo": True}
            ident = int(_trabajo.get("id") or 0) + 1
            _trabajo.clear()
            _trabajo.update(
                id=ident,
                estado="corriendo",
                progreso=0,
                mensaje="Iniciando…",
                resultado=None,
                error=None,
                snapshot=snapshot,
            )
        threading.Thread(
            target=_ejecutar_generacion, args=(ident, cfg), daemon=True
        ).start()
        return {"job": ident, "ya_corriendo": False}

    def generar_estado(self):
        with _trabajo_lock:
            # Superficie mínima: nunca tracebacks, rutas ni el objeto resultado.
            error = _texto(_trabajo.get("error"), 400)
            return {
                "id": int(_trabajo.get("id") or 0),
                "estado": _texto(_trabajo.get("estado"), 40) or "sin_iniciar",
                "progreso": int(_trabajo.get("progreso") or 0),
                "mensaje": _sin_rutas(_texto(_trabajo.get("mensaje"), 300)),
                "error": _sin_rutas(error)[:300] if error else "",
            }


backend = _Generador()

METODOS = {
    "config": "config",
    "opciones": "opciones",
    "opciones_actualizar": "opciones_actualizar",
    "info_timeline": "info_timeline",
    "pistas": "pistas",
    "plantillas": "plantillas",
    "generar_iniciar": "generar_iniciar",
    "generar_estado": "generar_estado",
}


def responder(obj):
    os.write(
        PROTO_OUT,
        # ASCII-safe: el bridge lee JSON lines y puede correr con locale C.
        (json.dumps(obj) + "\n").encode("utf-8"),
    )


def main():
    # El bridge necesita saber cuándo terminó el import de `subtitulos` antes
    # de medir el timeout por request. Este handshake no expone datos de config.
    # El handshake también dice si el motor pudo conectar con Resolve: así el
    # bridge no reporta "up" cuando el worker está vivo pero sin motor.
    handshake = {"id": 0, "ready": True, "resolve": motor is not None}
    os.write(PROTO_OUT, (json.dumps(handshake) + "\n").encode("utf-8"))
    for linea in sys.stdin:
        try:
            req = json.loads(linea)
        except Exception:
            continue
        ident = req.get("id")
        nombre = req.get("method")
        if nombre not in METODOS:
            responder(
                {
                    "id": ident,
                    "error": {"code": "metodo_no_permitido", "message": str(nombre)},
                }
            )
            continue
        params = req.get("params")
        args = () if params is None else (params,)
        try:
            resultado = getattr(backend, METODOS[nombre])(*args)
        except Exception as exc:  # el bridge convierte esto en 503
            responder(
                {
                    "id": ident,
                    "error": {
                        "code": type(exc).__name__,
                        "message": str(exc)[:400],
                    },
                }
            )
        else:
            responder({"id": ident, "result": resultado})


if __name__ == "__main__":
    main()
