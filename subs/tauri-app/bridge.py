#!/usr/bin/env python3
"""Bridge HTTP local de SOLO LECTURA para el spike Tauri de Subs-Now.

- Escucha únicamente en 127.0.0.1.
- Whitelist: GET /health|/config|/opciones|/timeline|/pistas|/plantillas|/generar_estado
  y POST /opciones (sólo memoria del worker), /archivos (copia un guion al
  sandbox y devuelve un handle opaco), /destino (valida una carpeta de salida
  y devuelve un handle opaco), /reconectar (reinicia el worker para
  volver a enlazar Resolve), /generar (escribe el SRT de prueba) y /cancelar
  (cancelación cooperativa; NUNCA reinicia el worker).
  Cualquier otro método o path devuelve 405/404.
- Token: se lee por stdin (lo genera Rust). Nunca por argv, disco ni WebView.
  Sin stdin se genera uno efímero en memoria (sólo para pruebas locales).
- NO importa `subtitulos`: delega en `backend_worker.py` por JSON lines.
- /health no toca el worker, así que responde aunque Resolve esté caído.
- Sin CORS y con validación estricta de Host contra DNS-rebinding.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import select
import signal
import stat as statmod
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent
RUNTIME = Path(os.environ.get("SUBS_SPIKE_RUNTIME_DIR") or APP / "runtime")
STATE_DIR = Path(os.environ.get("SUBS_SPIKE_STATE_DIR") or RUNTIME / "state")
SALIDA_DIR = Path(os.environ.get("SUBS_SPIKE_SALIDA_DIR") or STATE_DIR / "salida")
TMP_DIR = RUNTIME / "tmp"
IMPORTADOS_DIR = STATE_DIR / "importados"
MAX_GUION_BYTES = 5 * 1024 * 1024
MAX_DESCOMPRIMIDO_GUION = 20 * 1024 * 1024
EXTENSIONES_GUION = {".txt", ".docx", ".odt"}
RUNTIME.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)
SALIDA_DIR.mkdir(parents=True, exist_ok=True)
TMP_DIR.mkdir(parents=True, exist_ok=True)
IMPORTADOS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
try:
    os.chmod(IMPORTADOS_DIR, 0o700)
except OSError:
    pass
LOG_FILE = STATE_DIR / "bridge-worker.log"
_log_worker = None

PORT = int(os.environ.get("BRIDGE_PORT") or "8787")
HOST = "127.0.0.1"
ESPERA_WORKER_S = 10.0  # import de `subtitulos` / lectura fría de plantillas
ESPERA_ARRANQUE_S = 10.0

METODOS = {
    "/config": "config",
    "/opciones": "opciones",
    "/timeline": "info_timeline",
    "/pistas": "pistas",
    "/plantillas": "plantillas",
    "/generar_estado": "generar_estado",
}
POST_METODOS = {
    "/opciones": "opciones_actualizar",
    "/generar": "generar_iniciar",
    "/cancelar": "generar_cancelar",
}
LIMITE_BODY = 64 * 1024


def _leer_token() -> str:
    try:
        if not sys.stdin.isatty():
            linea = sys.stdin.readline().strip()
            if linea:
                return linea
    except Exception:
        pass
    # Sin stdin (sólo pruebas locales) se genera un token efímero NUEVO;
    # NUNCA se reutiliza ni se escribe `runtime/bridge.token`.
    return secrets.token_urlsafe(32)


TOKEN = _leer_token()

_entorno = os.environ.copy()
_entorno["DISPLAY"] = ""
_entorno["WAYLAND_DISPLAY"] = ""
# El motor usa tempfile sin dir; lo confinamos al runtime aislado.
_entorno["TMPDIR"] = str(TMP_DIR)
_worker = None
# RLock: `/archivos` mantiene el lock durante copia + registro y `_llamworker`
# lo re-adquiere; `/reconectar` usa el mismo lock para no carrera con la copia.
_worker_lock = threading.RLock()
_contador = 0
_listo = threading.Event()
_resolve_ok = False  # el worker puede estar vivo pero sin motor de Resolve


def _esperar_listo(proc):
    """Consume el handshake `ready` del worker sin bloquear el servidor."""
    global _resolve_ok
    try:
        listos, _, _ = select.select([proc.stdout], [], [], ESPERA_ARRANQUE_S)
        if listos:
            linea = proc.stdout.readline()
            if linea:
                msg = json.loads(linea)
                if msg.get("ready") is True:
                    _resolve_ok = bool(msg.get("resolve"))
                    _listo.set()
    except Exception:
        pass


def _limpiar_temporales():
    """Limpia `.indie-*.tmp` en salida/, tmp/ y runtime/ al arrancar."""
    for carpeta in (SALIDA_DIR, TMP_DIR, RUNTIME):
        for tmp in carpeta.glob(".indie-*.tmp"):
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


class GuionError(Exception):
    """Error con código fijo: NUNCA incluye la ruta del archivo del usuario."""

    def __init__(self, codigo):
        super().__init__(codigo)
        self.codigo = codigo


def _limpiar_importados():
    """Copias de guion son efímeras: mueren con el bridge / al reconectar."""
    try:
        est = IMPORTADOS_DIR.lstat()
        if not statmod.S_ISDIR(est.st_mode) or statmod.S_ISLNK(est.st_mode):
            raise GuionError("archivo_invalido")
    except OSError:
        IMPORTADOS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    for entrada in IMPORTADOS_DIR.iterdir():
        try:
            if entrada.is_file() or entrada.is_symlink():
                entrada.unlink()
        except OSError:
            pass


def _validar_y_copiar_guion(ruta_texto):
    """Valida con fd y copia a importados/. Devuelve (handle, extensión, bytes).

    Todos los errores son códigos fijos: la ruta nunca se devuelve ni se loguea.
    """
    if (
        not isinstance(ruta_texto, str)
        or not ruta_texto
        or not ruta_texto.startswith("/")
    ):
        raise GuionError("archivo_invalido")
    origen = Path(ruta_texto)
    actual = Path("/")
    try:
        for parte in origen.parts[1:]:
            actual = actual / parte
            if statmod.S_ISLNK(actual.lstat().st_mode):
                raise GuionError("archivo_simlink")
        fd = os.open(str(origen), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except GuionError:
        raise
    except OSError:
        raise GuionError("archivo_inexistente")
    try:
        info = os.fstat(fd)
        if not statmod.S_ISREG(info.st_mode):
            raise GuionError("archivo_no_regular")
        if info.st_mode & 0o022:
            raise GuionError("archivo_no_regular")
        size = info.st_size
        if size <= 0 or size > MAX_GUION_BYTES:
            raise GuionError("archivo_demasiado_grande")
        ext = origen.suffix.lower()
        if ext not in EXTENSIONES_GUION:
            raise GuionError("archivo_extension")
        bloques = []
        restante = size
        while restante > 0:
            bloque = os.read(fd, min(restante, 64 * 1024))
            if not bloque:
                raise GuionError("archivo_inexistente")
            bloques.append(bloque)
            restante -= len(bloque)
        datos = b"".join(bloques)
    finally:
        os.close(fd)
    if ext == ".txt":
        try:
            texto = datos.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise GuionError("archivo_contenido_invalido")
        if "\x00" in texto:
            raise GuionError("archivo_contenido_invalido")
    else:
        if datos[:4] != b"PK\x03\x04":
            raise GuionError("archivo_contenido_invalido")
        try:
            with zipfile.ZipFile(io.BytesIO(datos)) as archivo:
                miembro = "word/document.xml" if ext == ".docx" else "content.xml"
                if miembro not in archivo.namelist():
                    raise GuionError("archivo_contenido_invalido")
                if (
                    sum(i.file_size for i in archivo.infolist())
                    > MAX_DESCOMPRIMIDO_GUION
                ):
                    raise GuionError("archivo_demasiado_grande")
        except (zipfile.BadZipFile, OSError, ValueError):
            raise GuionError("archivo_contenido_invalido")
    handle = "g-" + secrets.token_hex(16)
    destino = IMPORTADOS_DIR / f"{handle}{ext}"
    temporal = IMPORTADOS_DIR / f".{handle}.tmp"
    try:
        fd_salida = os.open(
            str(temporal), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600
        )
        with os.fdopen(fd_salida, "wb") as salida:
            salida.write(datos)
        os.replace(temporal, destino)
        os.chmod(destino, 0o600)
    except GuionError:
        raise
    except OSError:
        try:
            temporal.unlink(missing_ok=True)
        except OSError:
            pass
        raise GuionError("archivo_invalido")
    return handle, ext, size


def _validar_destino(ruta_texto):
    """Valida una carpeta de salida sin copiar nada y sin devolver su ruta."""
    texto = str(ruta_texto or "")
    if not texto or not os.path.isabs(texto):
        raise GuionError("archivo_invalido")
    ruta = Path(texto)
    actual = Path("/")
    for parte in ruta.parts[1:]:
        actual = actual / parte
        try:
            est = actual.lstat()
        except OSError:
            raise GuionError("archivo_inexistente")
        if statmod.S_ISLNK(est.st_mode):
            raise GuionError("archivo_simlink")
    try:
        est = ruta.stat()
    except OSError:
        raise GuionError("archivo_inexistente")
    if not statmod.S_ISDIR(est.st_mode):
        raise GuionError("archivo_no_regular")
    if est.st_mode & 0o022:
        raise GuionError("archivo_invalido")
    handle = "d-" + secrets.token_hex(16)
    sonda = ruta / f".indie-destino-{handle}"
    try:
        fd = os.open(
            str(sonda),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC,
            0o600,
        )
        os.close(fd)
        os.unlink(sonda)
    except (OSError, ValueError):
        raise GuionError("archivo_invalido")

    def info(nombre):
        archivo = ruta / nombre
        try:
            return archivo.is_file(), int(archivo.stat().st_size)
        except OSError:
            return False, 0

    srt_existe, srt_bytes = info("generado_prueba.srt")
    txt_existe, txt_bytes = info("generado_prueba_transcripcion.txt")
    return (
        handle,
        ruta.name or "carpeta",
        srt_existe,
        srt_bytes,
        txt_existe,
        txt_bytes,
    )


def _abrir_log():
    """Log rotado del worker; NUNCA se expone al WebView ni contiene el token."""
    global _log_worker
    if _log_worker is not None and not _log_worker.closed:
        _log_worker.close()
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.replace(LOG_FILE.with_name(LOG_FILE.name + ".1"))
    except OSError:
        pass
    _log_worker = LOG_FILE.open("ab", buffering=0)
    return _log_worker


def _iniciar_worker():
    global _worker, _resolve_ok
    _limpiar_temporales()
    _listo.clear()
    _resolve_ok = False
    _worker = subprocess.Popen(
        [sys.executable, str(APP / "backend_worker.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=_abrir_log(),
        env=_entorno,
        text=True,
        bufsize=1,
        start_new_session=True,  # grupo propio: al matar el worker mueren sus ffmpeg
    )
    threading.Thread(target=_esperar_listo, args=(_worker,), daemon=True).start()


_iniciar_worker()


def _matar_grupo(proc, senal):
    """Mata al worker y a sus hijos (ffmpeg/ffprobe) sin tocar a Resolve."""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), senal)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(senal)
        except Exception:
            pass


def _reiniciar_worker():
    global _worker
    if _worker is not None and _worker.poll() is None:
        _matar_grupo(_worker, signal.SIGTERM)
        try:
            _worker.wait(timeout=2)
        except subprocess.TimeoutExpired:
            _matar_grupo(_worker, signal.SIGKILL)
        except Exception:
            pass
    _iniciar_worker()


def _reconectar():
    """Reinicia el worker para que vuelva a importar Resolve si se abrió tarde."""
    with _worker_lock:
        # Los handles mueren con el worker: limpiar copias antes de reiniciar.
        _limpiar_importados()
        _reiniciar_worker()
        if not _listo.wait(ESPERA_ARRANQUE_S):
            return False, {
                "code": "worker_no_listo",
                "message": "el motor no terminó de cargar",
            }
        return True, {
            "worker": "up",
            "resolve": "up" if _resolve_ok else "down",
        }


def _llamworker(metodo: str, params=None, reiniciar=True):
    """Devuelve (ok, payload). Serializa requests y valida el id de respuesta.
    `/cancelar` pasa `reiniciar=False`: matar el worker perdería el job."""
    global _contador
    with _worker_lock:
        if _worker is None or _worker.poll() is not None:
            _iniciar_worker()
        if not _listo.wait(ESPERA_ARRANQUE_S):
            if reiniciar:
                _reiniciar_worker()
            return False, {
                "code": "worker_no_listo",
                "message": "el motor no terminó de cargar",
            }
        _contador += 1
        ident = _contador
        vencimiento = time.monotonic() + ESPERA_WORKER_S
        try:
            req = {"id": ident, "method": metodo, "params": params}
            _worker.stdin.write(json.dumps(req) + "\n")
            _worker.stdin.flush()
            while True:
                restante = vencimiento - time.monotonic()
                if restante <= 0:
                    if reiniciar:
                        _reiniciar_worker()
                    return False, {
                        "code": "worker_timeout",
                        "message": f"{metodo} tardó más de {ESPERA_WORKER_S}s",
                    }
                listos, _, _ = select.select([_worker.stdout], [], [], restante)
                if not listos:
                    continue
                linea = _worker.stdout.readline()
                if not linea:
                    if reiniciar:
                        _reiniciar_worker()
                    return False, {
                        "code": "worker_caido",
                        "message": "worker cerró stdout",
                    }
                try:
                    resp = json.loads(linea)
                except json.JSONDecodeError:
                    continue  # ruido inesperado: nunca rompe el protocolo
                if resp.get("id") != ident:
                    continue  # respuesta tardía de otro request
                break
        except Exception as exc:
            if reiniciar:
                _reiniciar_worker()
            return False, {
                "code": type(exc).__name__,
                "message": str(exc)[:300],
                "detalle": traceback.format_exc()[-300:],
            }
        if "error" in resp:
            return False, resp["error"]
        return True, resp.get("result")


def _sanitizar(mensaje) -> str:
    """Ningún path, traceback ni detalle interno llega al WebView."""
    limpio = str(mensaje or "").strip().splitlines()
    texto = limpio[0] if limpio else "error del worker"
    texto = re.sub(r"(?:/[\w.\-]+){2,}", "[ruta]", texto)
    return texto[:300]


def _sanitizar_objeto(valor):
    """Aplica `_sanitizar` a todos los strings del payload, incluso en `result`."""
    if isinstance(valor, str):
        # Los strings vacíos son valores legítimos de configuración, no errores.
        return _sanitizar(valor) if valor.strip() else valor
    if isinstance(valor, list):
        return [_sanitizar_objeto(v) for v in valor]
    if isinstance(valor, dict):
        return {clave: _sanitizar_objeto(v) for clave, v in valor.items()}
    return valor


def _estado_error(payload: dict) -> int:
    codigo = str(payload.get("code") or "")
    if codigo in {
        "job_en_curso",
        "destino_sobrescritura_no_confirmada",
        "job_no_activo",
        "job_ya_terminado",
        "handle_duplicado",
        "demasiados_archivos",
    } or "job_en_curso" in str(payload.get("message") or ""):
        return 409
    if codigo in {"guion_handle_desconocido", "destino_handle_desconocido"}:
        return 404
    if codigo in {
        "ValueError",
        "KeyError",
        "TypeError",
        "cuerpo_invalido",
        "archivo_invalido",
        "archivo_inexistente",
        "archivo_no_regular",
        "archivo_simlink",
        "archivo_extension",
        "archivo_demasiado_grande",
        "archivo_contenido_invalido",
        "handle_invalido",
        "kind_no_permitido",
        "destino_no_cargado",
    }:
        return 400
    return 503


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _salir(self, status: int, payload: dict):
        cuerpo = json.dumps(_sanitizar_objeto(payload), ensure_ascii=False).encode(
            "utf-8"
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _autorizado(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        if host != f"{HOST}:{PORT}":
            return False
        token = self.headers.get("X-Subs-Token") or ""
        try:
            return secrets.compare_digest(token.encode("ascii"), TOKEN.encode("ascii"))
        except UnicodeEncodeError:
            return False

    def do_GET(self):
        if not self._autorizado():
            self._salir(
                401, {"code": "no_autorizado", "message": "token/host inválido"}
            )
            return
        ruta = self.path.split("?", 1)[0]
        if ruta == "/health":
            self._salir(
                200,
                {
                    "ok": True,
                    "pid": os.getpid(),
                    "worker": (
                        "up"
                        if _listo.is_set()
                        and _worker is not None
                        and _worker.poll() is None
                        else "cargando"
                        if _worker is not None and _worker.poll() is None
                        else "down"
                    ),
                    "resolve": "up" if _resolve_ok else "down",
                    "ts": time.time(),
                },
            )
            return
        if ruta in {"/cancelar", "/archivos", "/destino"}:
            self._no_permitido()
            return
        metodo = METODOS.get(ruta)
        if metodo is None:
            self._salir(404, {"code": "no_encontrado", "message": ruta})
            return
        ok, payload = _llamworker(metodo)
        if ok:
            self._salir(200, {"ok": True, "result": payload})
        else:
            self._salir(
                _estado_error(payload),
                {
                    "code": payload.get("code", "error"),
                    "message": _sanitizar(payload.get("message")),
                },
            )

    def _cuerpo(self):
        try:
            largo = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            largo = -1
        if largo < 0 or largo > LIMITE_BODY:
            return None, "cuerpo demasiado grande o longitud inválida"
        crudo = self.rfile.read(largo) if largo else b""
        if not crudo:
            return None, None
        try:
            datos = json.loads(crudo.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, "el cuerpo debe ser JSON"
        if not isinstance(datos, dict):
            return None, "el cuerpo debe ser un objeto JSON"
        return datos, None

    def do_POST(self):
        if not self._autorizado():
            self._descartar_cuerpo()
            self._salir(
                401, {"code": "no_autorizado", "message": "token/host inválido"}
            )
            return
        ruta = self.path.split("?", 1)[0]
        if ruta == "/archivos":
            datos, error = self._cuerpo()
            if error:
                self.close_connection = True
                self._salir(
                    400, {"code": "cuerpo_invalido", "message": "cuerpo inválido"}
                )
                return
            if (
                datos is None
                or set(datos) != {"kind", "ruta"}
                or datos.get("kind") != "guion"
                or not isinstance(datos.get("ruta"), str)
            ):
                self._salir(
                    400,
                    {
                        "code": "archivo_invalido",
                        "message": "sólo se acepta un guion con ruta",
                    },
                )
                return
            # Copia + registro bajo el MISMO lock que /reconectar: no puede
            # morir el worker entre medias y dejar un handle apuntando a nada.
            with _worker_lock:
                try:
                    handle, ext, size = _validar_y_copiar_guion(datos["ruta"])
                except GuionError as exc:
                    self._salir(
                        400, {"code": exc.codigo, "message": "archivo no aceptado"}
                    )
                    return
                ok, payload = _llamworker(
                    "registrar_archivo",
                    {
                        "kind": "guion",
                        "handle": handle,
                        "ruta": str(IMPORTADOS_DIR / f"{handle}{ext}"),
                    },
                )
            if ok:
                # Ni la ruta original ni la copia: sólo el handle opaco.
                self._salir(
                    200, {"ok": True, "result": {"handle": handle, "bytes": size}}
                )
            else:
                self._salir(
                    _estado_error(payload),
                    {
                        "code": payload.get("code", "error"),
                        "message": _sanitizar(payload.get("message")),
                    },
                )
            return
        if ruta == "/destino":
            datos, error = self._cuerpo()
            if error:
                self.close_connection = True
                self._salir(400, {"code": "cuerpo_invalido", "message": error})
                return
            if (
                datos is None
                or set(datos) != {"dir"}
                or not isinstance(datos["dir"], str)
            ):
                self._salir(
                    400,
                    {
                        "code": "archivo_invalido",
                        "message": "sólo se acepta una carpeta",
                    },
                )
                return
            with _worker_lock:
                try:
                    (
                        handle,
                        nombre,
                        srt_existe,
                        srt_bytes,
                        txt_existe,
                        txt_bytes,
                    ) = _validar_destino(datos["dir"])
                except GuionError as exc:
                    self._salir(
                        400, {"code": exc.codigo, "message": "carpeta no aceptada"}
                    )
                    return
                ok, payload = _llamworker(
                    "registrar_destino",
                    {"kind": "destino", "handle": handle, "dir": datos["dir"]},
                )
            if ok:
                # Ni la ruta elegida ni su contenido: sólo el handle y si ya
                # hay archivos que podrían sobrescribirse.
                self._salir(
                    200,
                    {
                        "ok": True,
                        "result": {
                            "handle": handle,
                            "nombre": nombre,
                            "srt_existe": srt_existe,
                            "srt_bytes": srt_bytes,
                            "txt_existe": txt_existe,
                            "txt_bytes": txt_bytes,
                        },
                    },
                )
            else:
                self._salir(
                    _estado_error(payload),
                    {
                        "code": payload.get("code", "error"),
                        "message": _sanitizar(payload.get("message")),
                    },
                )
            return
        if ruta == "/reconectar":
            self._descartar_cuerpo()
            ok, payload = _reconectar()
            if ok:
                self._salir(200, {"ok": True, "result": payload})
            else:
                self._salir(
                    503,
                    {
                        "code": payload.get("code", "error"),
                        "message": _sanitizar(payload.get("message")),
                    },
                )
            return
        if ruta == "/cancelar":
            self._descartar_cuerpo()
            ok, payload = _llamworker("generar_cancelar", None, reiniciar=False)
            if ok:
                self._salir(200, {"ok": True, "result": payload})
            else:
                self._salir(
                    _estado_error(payload),
                    {
                        "code": payload.get("code", "error"),
                        "message": _sanitizar(payload.get("message")),
                    },
                )
            return
        metodo = POST_METODOS.get(ruta)
        if metodo is None:
            self._descartar_cuerpo()
            self._salir(
                405, {"code": "metodo_no_permitido", "message": "POST no permitido"}
            )
            return
        datos, error = self._cuerpo()
        if error:
            # Con Content-Length inválido no podemos drenar seguro: cortamos
            # el keep-alive para que los bytes sobrantes no sean otra request.
            self.close_connection = True
            self._salir(400, {"code": "cuerpo_invalido", "message": error})
            return
        if ruta == "/opciones" and datos is None:
            self._salir(
                400,
                {"code": "cuerpo_invalido", "message": "falta el objeto de opciones"},
            )
            return
        ok, payload = _llamworker(metodo, datos or None)
        if ok:
            self._salir(200, {"ok": True, "result": payload})
        else:
            self._salir(
                _estado_error(payload),
                {
                    "code": payload.get("code", "error"),
                    "message": _sanitizar(payload.get("message")),
                },
            )

    def _descartar_cuerpo(self):
        try:
            largo = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < largo <= LIMITE_BODY:
            self.rfile.read(largo)

    def _no_permitido(self):
        self._salir(
            405,
            {
                "code": "metodo_no_permitido",
                "message": "sólo GET y POST /opciones|/archivos|/destino|/generar|/cancelar",
            },
        )

    do_PUT = _no_permitido
    do_DELETE = _no_permitido
    do_PATCH = _no_permitido
    do_HEAD = _no_permitido
    do_OPTIONS = _no_permitido
    do_TRACE = _no_permitido

    def log_message(self, formato, *args):
        # Sin datos de config ni tokens en logs.
        sys.stderr.write("[bridge] %s\n" % (formato % args))


def main():
    global PORT
    _limpiar_importados()
    servidor = ThreadingHTTPServer((HOST, PORT), Manejador)
    servidor.daemon_threads = True
    # Con BRIDGE_PORT=0 el SO elige el puerto; la validación de Host debe usar
    # el real, no el 0 que teníamos al importar el módulo.
    PORT = servidor.server_port
    print(f"PORT {PORT}", flush=True)
    try:
        servidor.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()
        if _worker is not None and _worker.poll() is None:
            _matar_grupo(_worker, signal.SIGTERM)
            try:
                _worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                _matar_grupo(_worker, signal.SIGKILL)


if __name__ == "__main__":
    main()
