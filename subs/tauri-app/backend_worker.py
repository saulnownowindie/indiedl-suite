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
asíncrono que escribe el SRT (y, si se pide, su TXT) en el directorio
aislado, sin tocar la timeline (solo_srt).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import traceback
from collections import namedtuple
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
# Guion del usuario: NUNCA se guarda la ruta original. El bridge copia el
# archivo a IMPORTADOS_DIR y aquí sólo vive el handle opaco en memoria.
IMPORTADOS_DIR = STATE_DIR / "importados"
for _directorio in (RUNTIME, CONFIG_DIR, STATE_DIR, CACHE_DIR, LOCK_DIR, SALIDA_DIR):
    _directorio.mkdir(parents=True, exist_ok=True)
IMPORTADOS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
try:
    os.chmod(IMPORTADOS_DIR, 0o700)
except OSError:
    pass

_cfg_lock = threading.Lock()


GUION_HANDLE_RE = re.compile(r"^g-[0-9a-f]{32}$")
GUION_TTL_S = 1800
MAX_GUION_BYTES = 5 * 1024 * 1024
EXTENSIONES_GUION = {".txt", ".docx", ".odt"}
_guion_lock = threading.Lock()
_GUIONES = {}  # handle -> {ruta, size, ext, creado}
_guion_handle = ""  # único handle activo; "" = sin guion
CLAVES_HANDLE = {"guion", "destino", "destino_confirmar"}

# N5: carpeta de salida elegida por el usuario. Sólo un handle opaco vive en
# memoria: nunca la ruta, nunca persistida, se libera al terminar el job.
DESTINO_HANDLE_RE = re.compile(r"^d-[0-9a-f]{32}$")
DESTINO_TTL_S = 1800
_destino_lock = threading.Lock()
_DESTINOS = {}  # handle -> {ruta, id, creado}
_destino_handle = ""
_destino_confirmado = False

# Generación: el fixture siempre; el proyecto real SOLO por allowlist explícita.
PROYECTO_PRUEBA = "Subs Now Spike Prueba"
TIMELINE_PRUEBA = "Spike Test"
SRT_PRUEBA = SALIDA_DIR / "generado_prueba.srt"
OPCIONES_FILE = CONFIG_DIR / "opciones.json"
C1_ALLOWLIST_FILE = CONFIG_DIR / "c1-allowlist.json"
C1_ENV = "SUBS_SPIKE_C1_ALLOW"

EntradaC1 = namedtuple("EntradaC1", "id proyecto timeline salida")
FIXTURE = EntradaC1("fixture", PROYECTO_PRUEBA, TIMELINE_PRUEBA, "generado_prueba.srt")
_C1_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
_C1_SALIDA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,78}\.srt$")


def _parsear_c1(texto):
    """Parsea una fuente de allowlist C1. Cualquier error => fuente ignorada."""
    try:
        datos = json.loads(texto)
    except (TypeError, ValueError):
        return []
    if not isinstance(datos, dict) or type(datos.get("version")) is not int:
        return []
    if datos.get("version") != 1:
        return []
    permitidos = datos.get("allowed")
    if not isinstance(permitidos, list) or not 1 <= len(permitidos) <= 4:
        return []
    resultado = []
    vistos = set()
    claves_requeridas = {"id", "proyecto", "timeline", "salida"}
    claves_permitidas = claves_requeridas | {"nota"}
    for item in permitidos:
        if not isinstance(item, dict):
            return []
        claves = set(item)
        if not claves_requeridas <= claves or not claves <= claves_permitidas:
            return []
        ident, proyecto, timeline, salida = (
            item["id"],
            item["proyecto"],
            item["timeline"],
            item["salida"],
        )
        if (
            not isinstance(ident, str)
            or not _C1_ID_RE.match(ident)
            or ident == FIXTURE.id
        ):
            return []
        if ident in vistos:
            return []
        for valor in (proyecto, timeline):
            if not isinstance(valor, str) or not valor.strip() or len(valor) > 120:
                return []
        if not isinstance(salida, str) or not _C1_SALIDA_RE.match(salida):
            return []
        if ".." in salida or "/" in salida or "\\" in salida:
            return []
        if Path(SALIDA_DIR, salida).resolve().parent != SALIDA_DIR.resolve():
            return []
        vistos.add(ident)
        resultado.append(EntradaC1(ident, proyecto.strip(), timeline.strip(), salida))
    return resultado


def _c1_cargar():
    """Congela la allowlist al importar: archivo versionado + env efímera."""
    entradas = [FIXTURE]
    vistos = {FIXTURE.id}
    fuentes = []
    if (
        C1_ALLOWLIST_FILE.is_file()
        and not C1_ALLOWLIST_FILE.is_symlink()
        and C1_ALLOWLIST_FILE.stat().st_size <= 16 * 1024
        and not (C1_ALLOWLIST_FILE.stat().st_mode & 0o022)
    ):
        try:
            fuentes.append(C1_ALLOWLIST_FILE.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            pass
    if os.environ.get(C1_ENV):
        fuentes.append(os.environ[C1_ENV])
    for texto in fuentes:
        for entrada in _parsear_c1(texto):
            if entrada.id not in vistos:
                vistos.add(entrada.id)
                entradas.append(entrada)
    return entradas


_C1_ENTRADAS = _c1_cargar()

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


def _borrar_copia(entrada):
    if not isinstance(entrada, dict):
        return
    try:
        Path(entrada.get("ruta") or "").unlink(missing_ok=True)
    except OSError:
        pass


def _revocar_guion():
    """Libera el único handle activo y borra su copia aislada. Idempotente."""
    global _guion_handle
    with _guion_lock:
        handle = _guion_handle
        _guion_handle = ""
        entrada = _GUIONES.pop(handle, None) if handle else None
    _borrar_copia(entrada)


def _ruta_handle(handle):
    """Devuelve la ruta sandbox de un handle, o None si ya no es válido."""
    with _guion_lock:
        entrada = dict(_GUIONES.get(handle) or {})
    if not entrada:
        return None
    if time.monotonic() - float(entrada.get("creado", 0)) > GUION_TTL_S:
        _revocar_guion()
        return None
    try:
        ruta = Path(entrada["ruta"])
        ext = str(entrada.get("ext") or "")
        if (
            ruta.is_symlink()
            or ruta.name != f"{handle}{ext}"
            or ruta.resolve().parent != IMPORTADOS_DIR.resolve()
            or not ruta.is_file()
            or ruta.stat().st_size != int(entrada["size"])
        ):
            return None
    except (KeyError, OSError, TypeError, ValueError):
        return None
    return str(ruta)


def _resolver_guion(estricto=False):
    """Ruta que recibe el motor. Si hay handle y falla, NO callar silenciosamente."""
    with _guion_lock:
        handle = _guion_handle
    if not handle:
        return ""
    ruta = _ruta_handle(handle)
    if ruta:
        return ruta
    if estricto:
        raise ErrorJob("guion_handle_desconocido", "guion_handle_desconocido")
    return ""


def _handle_guion(valor):
    """Validador de la clave gobernada `guion`: sólo handle registrado."""
    global _guion_handle
    texto = _texto(valor, 64)
    if not texto:
        _revocar_guion()
        return ""
    if not GUION_HANDLE_RE.match(texto):
        # Nunca devolvemos el valor: podría ser una ruta del usuario.
        raise ErrorJob("handle de guion inválido", "handle_invalido")
    if _ruta_handle(texto) is None:
        raise ErrorJob("guion_handle_desconocido", "guion_handle_desconocido")
    with _guion_lock:
        if _guion_handle and _guion_handle != texto:
            anterior = _GUIONES.pop(_guion_handle, None)
            _borrar_copia(anterior)
        _guion_handle = texto
    return ""


def _id_directorio(ruta):
    est = os.stat(ruta)
    return (int(est.st_dev), int(est.st_ino))


def _revocar_destino():
    """Libera el handle de carpeta. No borra NUNCA archivos del usuario."""
    global _destino_handle, _destino_confirmado
    with _destino_lock:
        handle = _destino_handle
        _destino_handle = ""
        _destino_confirmado = False
        if handle:
            _DESTINOS.pop(handle, None)


def _ruta_destino(handle):
    """Ruta de la carpeta autorizada, o None si el handle ya no es válido."""
    with _destino_lock:
        entrada = dict(_DESTINOS.get(handle) or {})
    if not entrada:
        return None
    if time.monotonic() - float(entrada.get("creado", 0)) > DESTINO_TTL_S:
        _revocar_destino()
        return None
    try:
        ruta = Path(entrada["ruta"])
        if (
            not ruta.is_absolute()
            or ruta.is_symlink()
            or not ruta.is_dir()
            or _id_directorio(ruta) != tuple(entrada["id"])
        ):
            return None
    except (KeyError, OSError, TypeError, ValueError):
        return None
    return str(ruta)


def _resolver_destino(estricto=False):
    global _destino_handle
    with _destino_lock:
        handle = _destino_handle
    if not handle:
        return ""
    ruta = _ruta_destino(handle)
    if ruta:
        return ruta
    if estricto:
        raise ErrorJob("destino_handle_desconocido", "destino_handle_desconocido")
    return ""


def _handle_destino(valor):
    """Validador de la clave gobernada `destino`: sólo handle registrado."""
    global _destino_handle, _destino_confirmado
    texto = _texto(valor, 64)
    if not texto:
        _revocar_destino()
        return ""
    if not DESTINO_HANDLE_RE.match(texto):
        raise ErrorJob("handle de destino inválido", "handle_invalido")
    if _ruta_destino(texto) is None:
        raise ErrorJob("destino_handle_desconocido", "destino_handle_desconocido")
    with _destino_lock:
        if _destino_handle and _destino_handle != texto:
            _DESTINOS.pop(_destino_handle, None)
        _destino_handle = texto
        _destino_confirmado = False
    return ""


def _confirmar_destino(valor):
    global _destino_confirmado
    with _destino_lock:
        handle = _destino_handle
    if not handle or _ruta_destino(handle) is None:
        raise ErrorJob("no hay destino cargado", "destino_no_cargado")
    with _destino_lock:
        if _destino_handle == handle:
            _destino_confirmado = bool(valor)


def _destino_confirmado_activo():
    with _destino_lock:
        return bool(_destino_confirmado)


def _validar_sobrescritura_destino(destino, con_txt=False):
    """Sin confirmación revalidada, no se sobrescribe un archivo existente."""
    if not _resolver_destino(estricto=True):
        return
    txt = destino.parent / f"{destino.stem}_transcripcion.txt"
    if (
        destino.exists() or (con_txt and txt.exists())
    ) and not _destino_confirmado_activo():
        raise ErrorJob(
            "destino_sobrescritura_no_confirmada",
            "destino_sobrescritura_no_confirmada",
        )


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
    # Escritura adicional, pero dentro del directorio aislado: se acepta desde
    # la UI y se olvida al cerrar (nunca se persiste ni se hereda).
    "txt": _booleano,
}
OPCIONES_EFIMERAS = {"txt"}
# Proyección pública: NUNCA se devuelve el dict completo (contiene paths del
# usuario en `diccionario_srt_dirs`, `srt`, `guion`, etc.).
CLAVES_PUBLICAS = set(OPCIONES_PERMITIDAS) | {
    "plantilla",
    "plantilla_maquina_escribir",
    "pistas",
    "guion_cargado",  # booleano calculado, NUNCA la ruta ni el handle
    "destino_cargado",  # ídem: NUNCA la carpeta elegida
}


def _publicas():
    with _cfg_lock:
        publicas = {k: v for k, v in _cfg_spike.items() if k in CLAVES_PUBLICAS}
    with _guion_lock:
        publicas["guion_cargado"] = bool(_guion_handle)
    with _destino_lock:
        publicas["destino_cargado"] = bool(_destino_handle)
    return publicas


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
                {
                    "version": 1,
                    # Las opciones efímeras (txt) y el estado del guion se
                    # olvidan al cerrar; nunca se persiste una ruta ni un handle.
                    "opciones": {
                        k: v
                        for k, v in _publicas().items()
                        if k not in OPCIONES_EFIMERAS
                        and k not in {"guion_cargado", "destino_cargado"}
                    },
                },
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
    if _clave in OPCIONES_PERMITIDAS and _clave not in OPCIONES_EFIMERAS:
        try:
            _cfg_spike[_clave] = OPCIONES_PERMITIDAS[_clave](_valor)
        except (ValueError, TypeError):
            pass
    elif _clave in {"plantilla", "plantilla_maquina_escribir", "pistas"}:
        _cfg_spike[_clave] = _valor

# La config real del usuario tiene `txt: true`. El spike arranca SIEMPRE con
# el TXT apagado, incluso si una versión anterior dejó la clave persistida.
for _clave in OPCIONES_EFIMERAS:
    _cfg_spike[_clave] = False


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
        extras = {"plantilla_maquina_escribir", "pistas"} | CLAVES_HANDLE
        desconocidas = sorted(set(params) - set(OPCIONES_PERMITIDAS) - extras)
        if desconocidas:
            raise ValueError(f"opciones no permitidas: {', '.join(desconocidas)}")
        with _trabajo_lock:
            if _trabajo.get("estado") in {"corriendo", "cancelando"}:
                raise RuntimeError(
                    "job_en_curso: no se pueden cambiar opciones mientras genera"
                )
            # `guion` es una clave gobernada: su valor es un handle opaco, nunca
            # una ruta. Se valida ANTES de aplicar cualquier otro cambio.
            if "guion" in params:
                _handle_guion(params["guion"])
            # El destino se procesa ANTES de la confirmación: aceptar ambos en
            # una sola llamada debe confirmar la carpeta recién elegida.
            if "destino" in params:
                _handle_destino(params["destino"])
            if "destino_confirmar" in params:
                _confirmar_destino(params["destino_confirmar"])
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
    def registrar_archivo(self, params):
        """Registra la copia aislada que el bridge ya validó. Sin rutas al exterior."""
        global _guion_handle
        if not isinstance(params, dict) or set(params) != {"kind", "handle", "ruta"}:
            raise ErrorJob("campos de archivo inválidos", "archivo_invalido")
        if params["kind"] != "guion":
            raise ErrorJob("tipo de archivo no permitido", "kind_no_permitido")
        handle = _texto(params["handle"], 64)
        if not GUION_HANDLE_RE.match(handle):
            raise ErrorJob("handle de archivo inválido", "handle_invalido")
        ruta = Path(params["ruta"] or "")
        ext = ruta.suffix.lower()
        try:
            if (
                ext not in EXTENSIONES_GUION
                or ruta.name != f"{handle}{ext}"
                or ruta.is_symlink()
                or ruta.resolve().parent != IMPORTADOS_DIR.resolve()
                or not ruta.is_file()
            ):
                raise ErrorJob("archivo fuera del sandbox", "archivo_invalido")
            size = ruta.stat().st_size
            if size <= 0 or size > MAX_GUION_BYTES:
                raise ErrorJob("tamaño de archivo inválido", "archivo_demasiado_grande")
        except OSError:
            raise ErrorJob("archivo no disponible", "archivo_invalido")
        with _guion_lock:
            if handle in _GUIONES:
                raise ErrorJob("handle ya registrado", "handle_duplicado")
            anterior = _guion_handle
            _guion_handle = ""
            _borrar_copia(_GUIONES.pop(anterior, None) if anterior else None)
            _GUIONES[handle] = {
                "ruta": str(ruta),
                "size": size,
                "ext": ext,
                "creado": time.monotonic(),
            }
            _guion_handle = handle
        return {"kind": "guion", "handle": handle, "bytes": size}

    @_sin_ruido
    def registrar_destino(self, params):
        """Registra la carpeta ya validada por el bridge. Nada se copia ni se borra."""
        global _destino_handle, _destino_confirmado
        if not isinstance(params, dict) or set(params) != {"kind", "handle", "dir"}:
            raise ErrorJob("campos de destino inválidos", "archivo_invalido")
        if params["kind"] != "destino":
            raise ErrorJob("tipo de archivo no permitido", "kind_no_permitido")
        handle = _texto(params["handle"], 64)
        if not DESTINO_HANDLE_RE.match(handle):
            raise ErrorJob("handle de destino inválido", "handle_invalido")
        ruta = Path(params["dir"] or "")
        try:
            if (
                not ruta.is_absolute()
                or ruta.is_symlink()
                or not ruta.is_dir()
                or ruta.stat().st_mode & 0o022
            ):
                raise ErrorJob("carpeta no aceptada", "archivo_invalido")
            ident = _id_directorio(ruta)
        except OSError:
            raise ErrorJob("carpeta no disponible", "archivo_invalido")
        with _destino_lock:
            if handle in _DESTINOS:
                raise ErrorJob("handle ya registrado", "handle_duplicado")
            anterior = _destino_handle
            _destino_handle = ""
            _destino_confirmado = False
            _DESTINOS.pop(anterior, None)
            _DESTINOS[handle] = {
                "ruta": str(ruta),
                "id": ident,
                "creado": time.monotonic(),
            }
            _destino_handle = handle
        # Sólo el handle; la ruta elegida nunca se devuelve al WebView.
        return {"kind": "destino", "handle": handle}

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
    def _cfg_generacion(self, entrada=None):
        # Parte del estado editable del spike; DESPUÉS se imponen los
        # inmutables de seguridad. Así las opciones seguras sí llegan al motor.
        entrada = entrada or FIXTURE
        destino_dir = _resolver_destino(estricto=True)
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
                # Frontera dura: nada de esto puede venir de la UI como ruta
                # libre. El guion, si hay, es la COPIA aislada de un handle.
                "guion": _resolver_guion(estricto=True),
                # N5: la carpeta elegida por el usuario (handle validado) o el
                # directorio aislado. El nombre del archivo sigue fijo por C1.
                "srt": str(
                    (Path(destino_dir) if destino_dir else SALIDA_DIR) / entrada.salida
                ),
                "subs": True,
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
        # `txt` NO es inmutable: llega validado desde la UI, nunca desde la
        # config real ni desde opciones.json. La ruta se deriva de cfg["srt"].
        cfg["txt"] = bool(cfg.get("txt", False))
        return cfg

    def _verificar_proyecto_permitido(self):
        if motor is None:
            raise RuntimeError("Resolve no disponible.")
        info = motor.leer_timeline_actual()
        if not info:
            raise RuntimeError("No hay timeline abierta en Resolve.")
        for entrada in _C1_ENTRADAS:
            if info == (entrada.proyecto, entrada.timeline):
                return entrada
        # Sin nombres, paths ni valores permitidos: el mensaje viaja al WebView.
        raise RuntimeError("Generación bloqueada: proyecto/timeline no autorizados.")


_trabajo = {"id": 0, "estado": "sin_iniciar"}
_trabajo_lock = threading.Lock()
# Cancelación cooperativa: nunca matamos el worker ni a Resolve. El hilo del
# motor se desenrolla por su propio Event y por `_cancelar_job`.
_cancelar_job = threading.Event()
_hilo_generacion = None
JOIN_CANCEL_S = 2.0


class ErrorJob(RuntimeError):
    """Error de protocolo con código estable para el bridge (409, etc.)."""

    def __init__(self, mensaje, codigo):
        super().__init__(mensaje)
        self.codigo = codigo


def _limpiar_temporales_job(carpeta_extra=None):
    """Sólo temporales `.indie-*.tmp`; nunca un SRT generado ni archivo ajeno."""
    carpetas = [SALIDA_DIR, RUNTIME]
    if carpeta_extra and Path(carpeta_extra).resolve() not in {
        c.resolve() for c in carpetas
    }:
        carpetas.append(Path(carpeta_extra))
    for carpeta in carpetas:
        for temporal in carpeta.glob(".indie-*.tmp"):
            try:
                temporal.unlink(missing_ok=True)
            except OSError:
                pass


def _snapshot_durante_generacion():
    """Mientras corre el job, sirve el snapshot cacheado para no tocar los
    globals de Resolve en otro hilo."""
    if _trabajo.get("estado") != "corriendo":
        return None
    return _trabajo.get("snapshot")


def _ejecutar_generacion(
    ident, cfg, entrada_id, con_txt=False, destino_dir="", destino_id=None
):
    def progreso(pct, mensaje=""):
        # Acelerador: si el usuario ya pidió cancelar, no seguimos avanzando.
        if _cancelar_job.is_set():
            raise ErrorJob("Generación cancelada.", "job_cancelado")
        with _trabajo_lock:
            if _trabajo.get("id") == ident and not _cancelar_job.is_set():
                _trabajo["progreso"] = int(pct or 0)
                _trabajo["mensaje"] = str(mensaje)[:400]

    destino = Path(cfg["srt"])
    directorio = Path(destino_dir or SALIDA_DIR).resolve()
    # El motor deriva el TXT del SRT: <base>_transcripcion.txt, junto al SRT.
    destino_txt = destino.parent / f"{destino.stem}_transcripcion.txt"
    estado_salida = {"srt": destino.exists(), "txt": destino_txt.exists()}
    # El motor tiene un fallback a ~/Documents: si el directorio elegido falla,
    # detectamos el archivo nuevo allí SIN borrarlo (puede ser del usuario).
    documentos = Path.home() / "Documents" / destino.name
    estado_documentos = (
        documentos.exists(),
        documentos.stat().st_mtime_ns if documentos.exists() else 0,
    )
    try:
        # Preflight: si el directorio elegido no permite escribir, el motor
        # caería a ~/Documents. No llamamos a generar en ese caso.
        if con_txt and destino_txt.is_dir():
            raise RuntimeError("La salida TXT quedó fuera del directorio elegido.")
        if directorio != (Path.home() / "Documents").resolve():
            fd, temporal = tempfile.mkstemp(dir=directorio, prefix=".indie-c1-")
            os.close(fd)
            os.unlink(temporal)
        with (
            contextlib.redirect_stdout(sys.stderr),
            contextlib.redirect_stderr(sys.stderr),
        ):
            entrada = backend._verificar_proyecto_permitido()
            if entrada.id != entrada_id:
                raise RuntimeError(
                    "Generación bloqueada: el proyecto cambió durante el job."
                )
            if destino_dir:
                # Re-check del mismo directorio (por device+inode) y de la
                # confirmación de sobrescritura, justo antes de escribir.
                if _ruta_destino(destino_id or "") != str(directorio):
                    raise RuntimeError("La carpeta de salida cambió durante el job.")
                if (
                    destino.exists() or destino_txt.exists()
                ) and not _destino_confirmado_activo():
                    raise ErrorJob(
                        "destino_sobrescritura_no_confirmada",
                        "destino_sobrescritura_no_confirmada",
                    )
            estado_salida["srt"] = destino.exists()
            estado_salida["txt"] = destino_txt.exists()
            motor.generar(cfg, progreso)
        # Postcondición: ambas salidas existen y siguen en el directorio elegido.
        if not destino.is_file() or destino.resolve().parent != directorio:
            raise RuntimeError("La salida quedó fuera del directorio elegido.")
        if con_txt and (
            not destino_txt.is_file() or destino_txt.resolve().parent != directorio
        ):
            raise RuntimeError("La salida TXT quedó fuera del directorio elegido.")
        if directorio != (Path.home() / "Documents").resolve():
            ahora = (
                documentos.exists(),
                documentos.stat().st_mtime_ns if documentos.exists() else 0,
            )
            if ahora != estado_documentos:
                raise RuntimeError(
                    "El motor escribió en Documents en vez del destino elegido."
                )
    except Exception as exc:
        with _trabajo_lock:
            if _trabajo.get("id") != ident:
                return
            ultimo = _trabajo.get("mensaje", "")
            cancelado = _cancelar_job.is_set() or "Proceso cancelado" in str(exc)
            if cancelado:
                _trabajo.update(
                    estado="cancelado",
                    progreso=int(_trabajo.get("progreso") or 0),
                    mensaje="Cancelado por el usuario.",
                    error=None,
                    resultado=None,
                    snapshot=None,
                )
            else:
                _trabajo.update(
                    estado="error",
                    error=f"{type(exc).__name__}: {exc}"[:400],
                    detalle=traceback.format_exc()[-400:],
                    mensaje=ultimo or f"Error: {exc}"[:400],
                )
    else:
        with _trabajo_lock:
            if _trabajo.get("id") != ident:
                return
            if _cancelar_job.is_set():
                _trabajo.update(
                    estado="cancelado",
                    progreso=int(_trabajo.get("progreso") or 0),
                    mensaje="Cancelado por el usuario.",
                    error=None,
                    resultado=None,
                    snapshot=None,
                )
            else:
                _trabajo.update(
                    estado="listo",
                    progreso=100,
                    resultado={
                        "srt": destino.name,
                        "txt": destino_txt.name if con_txt else None,
                        "mensaje": _trabajo.get("mensaje", ""),
                    },
                    error=None,
                )
    finally:
        # Si se canceló, lo generado por ESTE job no se guarda. Nunca tocamos
        # un archivo que ya existiera antes (puede ser del usuario).
        if _cancelar_job.is_set() and not estado_salida["srt"]:
            try:
                destino.unlink(missing_ok=True)
            except OSError:
                pass
        if _cancelar_job.is_set() and con_txt and not estado_salida["txt"]:
            try:
                destino_txt.unlink(missing_ok=True)
            except OSError:
                pass
        _limpiar_temporales_job()
        _limpiar_temporales_job(directorio)
        # Handles de un solo uso: se liberan al terminar, incluso al cancelar.
        _revocar_guion()
        _revocar_destino()
        with _trabajo_lock:
            if (
                _trabajo.get("id") == ident
                and _cancelar_job.is_set()
                and _trabajo.get("estado")
                in {"corriendo", "cancelando", "listo", "error"}
            ):
                _trabajo.update(
                    estado="cancelado",
                    progreso=int(_trabajo.get("progreso") or 0),
                    mensaje="Cancelado por el usuario.",
                    error=None,
                    resultado=None,
                    snapshot=None,
                )


def _reap_cancelacion(ident, hilo):
    hilo.join(timeout=JOIN_CANCEL_S)
    if hilo.is_alive():
        print(
            "cancelación: el hilo del motor sigue activo tras el join",
            file=sys.stderr,
            flush=True,
        )
        return
    with _trabajo_lock:
        if _trabajo.get("id") == ident:
            _trabajo.update(
                estado="cancelado",
                mensaje="Cancelado por el usuario.",
                error=None,
                resultado=None,
                snapshot=None,
            )


class _Generador(ReadOnlyBackend):
    @_sin_ruido
    def generar_iniciar(self):
        global _hilo_generacion
        with _trabajo_lock:
            if _trabajo.get("estado") in {"corriendo", "cancelando"}:
                return {"job": _trabajo["id"], "ya_corriendo": True}
        # Verificar y capturar el snapshot FUERA del lock: Resolve puede tardar
        # segundos y un `generar_estado` concurrente no debe bloquearse.
        entrada = self._verificar_proyecto_permitido()
        snapshot = {
            "timeline": self.info_timeline(),
            "pistas": self.pistas(),
        }
        cfg = self._cfg_generacion(entrada)
        _validar_sobrescritura_destino(Path(cfg["srt"]), bool(cfg.get("txt", False)))
        destino_dir = _resolver_destino(estricto=True)
        with _destino_lock:
            destino_id = _destino_handle
        with _trabajo_lock:
            if _trabajo.get("estado") in {"corriendo", "cancelando"}:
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
            # Clear ANTES de start(): si se hiciera dentro del hilo, un cancel
            # inmediato podría ser borrado por el clear.
            _cancelar_job.clear()
            if motor is not None:
                try:
                    motor._cancelar_procesos.clear()
                except Exception:
                    pass
            _hilo_generacion = threading.Thread(
                target=_ejecutar_generacion,
                args=(
                    ident,
                    cfg,
                    entrada.id,
                    bool(cfg.get("txt", False)),
                    destino_dir,
                    destino_id,
                ),
                daemon=True,
            )
            _hilo_generacion.start()
        # El WebView necesita saber si este job escribe TXT, sin leer el cfg
        # en el momento del resultado (donde el checkbox ya pudo cambiar).
        return {
            "job": ident,
            "ya_corriendo": False,
            "txt": bool(cfg.get("txt", False)),
            "destino": bool(destino_dir),
        }

    @_sin_ruido
    def generar_cancelar(self):
        global _hilo_generacion
        with _trabajo_lock:
            ident = int(_trabajo.get("id") or 0)
            hilo = _hilo_generacion
            if (
                _trabajo.get("estado") != "corriendo"
                or hilo is None
                or not hilo.is_alive()
            ):
                raise ErrorJob("no hay generación en curso", "job_no_activo")
            _cancelar_job.set()
            if motor is not None:
                try:
                    motor.cerrar_procesos()
                except Exception:
                    pass
            _trabajo.update(estado="cancelando", mensaje="Cancelando…")
        # join acotado fuera del loop de protocolo: el worker sigue respondiendo
        # `generar_estado` mientras el hilo del motor se desenrolla.
        threading.Thread(
            target=_reap_cancelacion, args=(ident, hilo), daemon=True
        ).start()
        return {"job": ident, "estado": "cancelando", "cancelado": True}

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
    "registrar_archivo": "registrar_archivo",
    "registrar_destino": "registrar_destino",
    "info_timeline": "info_timeline",
    "pistas": "pistas",
    "plantillas": "plantillas",
    "generar_iniciar": "generar_iniciar",
    "generar_estado": "generar_estado",
    "generar_cancelar": "generar_cancelar",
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
                        "code": getattr(exc, "codigo", type(exc).__name__),
                        "message": str(exc)[:400],
                    },
                }
            )
        else:
            responder({"id": ident, "result": resultado})


if __name__ == "__main__":
    main()
