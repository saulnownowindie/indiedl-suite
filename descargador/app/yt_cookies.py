"""Cookies de YouTube para IndieDL: archivo propio, estable y autorefrescable.

PROBLEMA QUE RESUELVE
---------------------
Hasta hoy el motor le pedía a yt-dlp las cookies *en vivo* del navegador
(``cookiesfrombrowser``) en cada descarga. En Windows eso tiene dos fallas:

1. Si Helium/Chrome está abierto, la base ``Network/Cookies`` está bloqueada y
   yt-dlp responde "Could not copy Chrome cookie database". El motor reintentaba
   SIN cookies y YouTube terminaba pidiendo "Sign in to confirm you're not a bot".
2. ``indiedl_core._dpapi_ba`` fijaba ``argtypes`` de ``CryptUnprotectData`` sobre
   el objeto global ``ctypes.windll.crypt32`` con su propia clase ``_BLOB``.
   Cuando yt-dlp intentaba descifrar las cookies del navegador, chocaba con esa
   firma: "expected LP__BLOB instance instead of pointer to DATA_BLOB".

SOLUCIÓN
--------
Exportar UNA vez las cookies de YouTube/Google a un ``cookies.txt`` Netscape
propio de IndieDL. Las descargas usan ese archivo (``cookiefile``) y ya no
dependen del navegador abierto, ni del descifrado de cookies de yt-dlp en tiempo
de ejecución. Este módulo usa una instancia PRIVADA de crypt32 para DPAPI, así
que no contamina ni se contamina con el estado global de ctypes.

MULTIPLATAFORMA (Windows / Linux)
---------------------------------
- Windows: Chromium cifra con AES-GCM y la clave va en ``Local State``
  protegida por DPAPI (instancia privada de crypt32). Firefox/Zen: sqlite plano.
- Linux (CachyOS): Zen/Firefox siguen siendo sqlite plano y leen igual.
  Chromium (Chrome/Chromium/Brave/Edge/Helium/Vivaldi) cifra con AES-128-CBC
  (v10) y la clave vive en el llavero del escritorio (Secret Service de
  GNOME/KWallet) o, si no hay llavero, la clave fija "peanuts" de Chromium.
  Se prueban las tres opciones por navegador, en ese orden.

Uso:
    python yt_cookies.py            # muestra el estado y exporta si hace falta
    python yt_cookies.py --forzar   # reexporta aunque el archivo esté bien
"""

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ES_WINDOWS = os.name == "nt"

if ES_WINDOWS:
    APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "IndieDL"
else:
    APP_DIR = Path(os.environ.get("XDG_DATA_HOME",
                                  str(Path.home() / ".local" / "share"))) / "IndieDL"
ARCHIVO = APP_DIR / "youtube_cookies.txt"

# Dominios que YouTube necesita para reconocer la sesión. No se exporta el
# resto de las cookies del navegador (privacidad).
DOMINIOS = ("youtube.com", "youtu.be", "youtube-nocookie.com", "ytimg.com",
            "google.com", "googlevideo.com", "gvt1.com", "googleapis.com")

# Sólo estos dos dominios van al archivo final. Las cookies de subdominios
# (accounts.google.com, drive.google.com, mail.google.com...) no sirven para
# YouTube y ensucian la petición.
DOMINIOS_FINALES = {"youtube.com", ".youtube.com", "google.com", ".google.com"}

# Antes se excluían ``PSIDTS``/``PSIDCC`` porque, SIN proveedor de PO token,
# YouTube activaba SABR y yt-dlp recibía sólo storyboards. Hoy el descargador
# instala el proveedor ``bgutil-ytdlp-pot-provider`` y esos tokens son justamente
# los que acreditan la sesión: quitarlos produce "Sign in to confirm you're not
# a bot". Se mantienen TODAS las cookies de sesión; el PO token resuelve SABR.
TOKENS_PROHIBIDOS = ()

# Juego mínimo que sí funciona siempre: sesión clásica + identificadores.
COOKIES_MINIMAS = ("SID", "HSID", "SSID", "APISID", "SAPISID", "LOGIN_INFO",
                   "PREF", "VISITOR_INFO1_LIVE", "__Secure-1PSID")

# Su presencia indica que el navegador está logueado en una cuenta de Google.
MARCADORES_SESION = ("SAPISID", "APISID", "SSID", "HSID", "SID", "LOGIN_INFO",
                     "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID")

EPOCO_CHROMIUM = 11644473600  # segundos entre 1601-01-01 y 1970-01-01

_ULTIMO_INTENTO = {"hecho": False, "ruta": None, "info": None}


def _log(log, msg):
    if callable(log):
        try:
            log(msg)
        except Exception:
            pass


def _perfiles_chromium():
    """(nombre, carpeta User Data, perfil, ruta de la base de cookies)."""
    if ES_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        raices = [
            ("Helium", local / "imput" / "Helium" / "User Data"),
            ("Chrome", local / "Google" / "Chrome" / "User Data"),
            ("Edge", local / "Microsoft" / "Edge" / "User Data"),
            ("Brave", local / "BraveSoftware" / "Brave-Browser" / "User Data"),
        ]
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
        raices = [
            ("Chrome", config / "google-chrome"),
            ("Chromium", config / "chromium"),
            ("Helium", config / "net.imput.helium"),
            ("Brave", config / "BraveSoftware" / "Brave-Browser"),
            ("Edge", config / "microsoft-edge"),
            ("Vivaldi", config / "vivaldi"),
        ]
    for nombre, raiz in raices:
        if not raiz.is_dir():
            continue
        for perfil in sorted(raiz.iterdir()):
            if not perfil.is_dir():
                continue
            # Windows: <perfil>/Network/Cookies o <perfil>/Cookies.
            # Linux: <perfil>/Cookies (Default, Profile 1, System Profile...).
            for db in (perfil / "Network" / "Cookies", perfil / "Cookies"):
                if db.is_file() and db.stat().st_size > 0:
                    yield nombre, raiz, perfil, db
                    break


def _perfiles_firefox():
    if ES_WINDOWS:
        roaming = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        raices = (roaming / "zen" / "Profiles", roaming / "Zen" / "Profiles",
                  roaming / "Mozilla" / "Firefox" / "Profiles")
    else:
        home = Path.home()
        config = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config")))
        raices = (home / ".zen", config / "zen", home / ".mozilla" / "firefox")
    for raiz in raices:
        if not raiz.is_dir():
            continue
        for perfil in sorted(raiz.iterdir()):
            db = perfil / "cookies.sqlite"
            if db.is_file() and db.stat().st_size > 0:
                yield "Firefox/Zen", raiz, perfil, db


def _copiar_db(db, tmpdir):
    """Copia la base a un temporal, incluso si el navegador la tiene abierta.

    1. shutil.copy2 (funciona si el navegador comparte lectura del archivo).
    2. Si falla, copia la base y sus archivos WAL/-shm a un temporal y abre eso
       con SQLite en modo immutable (lee sin pedir locks; con el -wal presente
       la lectura es coherente aunque el navegador esté escribiendo).
    """
    db = Path(db)
    destino = Path(tmpdir) / "cookies.sqlite"
    ultimo = None
    try:
        shutil.copy2(db, destino)
        return destino, None
    except Exception as e1:
        ultimo = e1
    try:
        # Copiar también los archivos WAL/-shm para no leer una base inconsistente.
        for extra in ("-wal", "-shm"):
            orig = db.with_name(db.name + extra)
            if orig.is_file():
                try:
                    shutil.copy2(orig, destino.with_name(destino.name + extra))
                except Exception:
                    pass
        uri = "file:" + destino.as_posix() + "?mode=ro&immutable=1"
        src = sqlite3.connect(uri, uri=True)
        dst = sqlite3.connect(str(destino))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return destino, None
    except Exception as e2:
        ultimo = e2
    return None, "la base de cookies está bloqueada (¿navegador abierto?): %s" % (
        str(ultimo)[:160])


# ── Windows: DPAPI + AES-GCM ────────────────────────────────
def _dpapi_privado(cifrado):
    """Descifra con DPAPI usando una instancia privada de crypt32.

    OJO: NO usar ``ctypes.windll.crypt32``. Ese objeto es compartido por todo el
    proceso y asignarle ``argtypes`` rompe a yt-dlp / gallery-dl (cada uno define
    su propia clase DATA_BLOB). Con CDLL propio la firma queda aislada.
    """
    import ctypes
    import ctypes.wintypes as wt

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    crypt32 = ctypes.CDLL("crypt32", use_last_error=True)
    fn = crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(BLOB), ctypes.POINTER(wt.LPCWSTR),
                   ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.c_void_p,
                   wt.DWORD, ctypes.POINTER(BLOB)]
    fn.restype = wt.BOOL

    buf = (ctypes.c_byte * max(1, len(cifrado))).from_buffer_copy(cifrado)
    entrada = BLOB(len(cifrado), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    salida = BLOB()
    desc = wt.LPCWSTR()
    ok = fn(ctypes.byref(entrada), ctypes.byref(desc), None, None, None, 0,
            ctypes.byref(salida))
    if not ok:
        raise OSError("DPAPI falló (WinError %s)" % ctypes.get_last_error())
    datos = bytes(ctypes.string_at(salida.pbData, salida.cbData))
    kernel32 = ctypes.CDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.LocalFree(salida.pbData)
    return datos


def _clave_aes(user_data):
    """Clave de cifrado de Chromium en Windows (DPAPI sobre Local State)."""
    estado = user_data / "Local State"
    if not estado.is_file():
        return None, "no encontré Local State del navegador"
    try:
        data = json.loads(estado.read_text(encoding="utf-8"))
        cifrado = base64.b64decode(data["os_crypt"]["encrypted_key"])
    except Exception as exc:
        return None, "no pude leer la clave de cifrado: %s" % exc
    if not cifrado.startswith(b"DPAPI"):
        return None, ("el navegador usa cifrado 'app-bound' (v20); exportá las cookies "
                      "con una extensión tipo 'Get cookies.txt LOCALLY'")
    try:
        return _dpapi_privado(cifrado[5:]), None
    except Exception as exc:
        return None, "no pude descifrar la clave con DPAPI: %s" % exc


def _aes_gcm(datos, clave, tag, nonce):
    """AES-GCM: usa el motor de yt-dlp (tiene implementación Python pura), con
    fallbacks por si algún día no está disponible."""
    try:
        from yt_dlp.aes import aes_gcm_decrypt_and_verify_bytes
        return aes_gcm_decrypt_and_verify_bytes(datos, clave, tag, nonce)
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(clave).decrypt(nonce, datos + tag, None)
    except ImportError:
        pass
    from Crypto.Cipher import AES
    c = AES.new(clave, AES.MODE_GCM, nonce=nonce)
    return c.decrypt_and_verify(datos, tag)
    raise RuntimeError("no hay implementación AES-GCM disponible")


# ── Linux: llavero + AES-128-CBC ────────────────────────────
# Etiqueta del ítem del llavero por navegador (Secret Service y KWallet).
NOMBRES_LLAVERO = {
    "Chrome": "Chrome Safe Storage",
    "Chromium": "Chromium Safe Storage",
    "Helium": "Helium Safe Storage",
    "Brave": "Brave Safe Storage",
    "Edge": "Microsoft Edge Safe Storage",
    "Vivaldi": "Vivaldi Safe Storage",
}


def _clave_llavero(nombre):
    etiqueta = NOMBRES_LLAVERO.get(nombre)
    if not etiqueta:
        return None
    sufijos = (etiqueta, "Chrome Safe Storage", "Chromium Safe Storage")
    try:
        import secretstorage
        con = secretstorage.dbus_init()
        for col in secretstorage.get_all_collections(con):
            if col.is_locked():
                continue
            for item in col.get_all_items():
                if item.is_locked():
                    continue
                lbl = item.get_label() or ""
                if lbl in sufijos or any(lbl.endswith("/" + s) for s in sufijos):
                    secreto = item.get_secret()
                    if secreto:
                        return bytes(secreto)
    except Exception:
        return None
    return None

def _clave_kwallet(nombre):
    """Clave desde KWallet (KDE) con kwallet-query, si está instalado.

    Chromium guarda la clave en la carpeta "<Navegador> Keys" con el nombre
    "<Navegador> Safe Storage". Best-effort: si no hay billetera con ese
    nombre, devuelve None y sigue el fallback.
    """
    etiqueta = NOMBRES_LLAVERO.get(nombre)
    if not etiqueta:
        return None
    exe = shutil.which("kwallet-query")
    if not exe:
        return None
    navegador = etiqueta.split()[0]  # "Chrome", "Microsoft"→"Microsoft Edge"...
    if navegador == "Microsoft":
        navegador = "Microsoft Edge"
    carpeta = navegador + " Keys"
    for billetera in ("kdewallet", "Default"):
        try:
            r = subprocess.run([exe, "-f", carpeta, "-r", etiqueta, billetera],
                               capture_output=True, timeout=10)
            clave = r.stdout.decode("utf-8", "replace").rstrip("\n")
            if r.returncode == 0 and clave:
                return clave.encode("utf-8")
        except Exception:
            pass
    return None


def _clave_peanuts():
    """Clave fija de Chromium: PBKDF2-HMAC-SHA1("peanuts", "saltysalt", 1, 16)."""
    return hashlib.pbkdf2_hmac("sha1", b"peanuts", b"saltysalt", 1, 16)


def _clave_navegador(nombre, user_data):
    if ES_WINDOWS:
        return _clave_aes(user_data)
    candidatos = [nombre, "Chrome", "Chromium"] if nombre == "Vivaldi" else [nombre]
    for cand in candidatos:
        for fn in (_clave_llavero, _clave_kwallet):
            try:
                secreto = fn(cand)
            except Exception:
                secreto = None
            if secreto:
                return hashlib.pbkdf2_hmac("sha1", secreto, b"saltysalt", 1, 16), None
    return _clave_peanuts(), None

def _aes_cbc_chromium(crudo, clave):
    if len(crudo) % 16:
        raise ValueError("bloque CBC de tamaño incorrecto")
    iv = b" " * 16
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(clave), modes.CBC(iv)).decryptor()
        data = dec.update(crudo) + dec.finalize()
    except ImportError:
        from yt_dlp.aes import aes_cbc_decrypt
        try:
            data = aes_cbc_decrypt(crudo, clave, iv)
        except TypeError:
            data = aes_cbc_decrypt(list(crudo), list(clave), list(iv))
            if isinstance(data, list):
                data = bytes(data)
    if not data or not (1 <= data[-1] <= 16) or not data.endswith(bytes([data[-1]]) * data[-1]):
        raise ValueError("padding PKCS7 inválido")
    return data[:-data[-1]]

def _descifrar_valor(encrypted_value, valor_plano, clave, recortar_hash):
    if encrypted_value:
        ev = bytes(encrypted_value)
        if ev[:3] in (b"v10", b"v11"):
            if not clave:
                return None
            crudo = ev[3:]
            try:
                if ES_WINDOWS:
                    plano = _aes_gcm(crudo[12:-16], clave, crudo[-16:], crudo[:12])
                else:
                    plano = _aes_cbc_chromium(crudo, clave)
            except Exception:
                return None
            if recortar_hash:
                plano = plano[32:]
            try:
                texto = plano.decode("utf-8")
            except UnicodeDecodeError:
                return None
            if "�" in texto or any(ord(c) < 32 or ord(c) > 126 for c in texto):
                return None
            return texto
        if ev[:3] == b"v20":
            return None
    texto = valor_plano.decode("utf-8", "replace") if isinstance(valor_plano, bytes) else valor_plano
    if not texto or "�" in texto or any(ord(c) < 32 or ord(c) > 126 for c in texto):
        return None
    return texto or None

def _dominio_valido(host):
    h = (host or "").lower().lstrip(".")
    return any(h == d or h.endswith("." + d) for d in DOMINIOS)


def _limpio(valor):
    return str(valor or "").replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _fila_permitida(host, nombre):
    """Regla definitiva del archivo: dominio justo y sin tokens prohibidos."""
    if host.lower() not in DOMINIOS_FINALES:
        return False
    return not any(token in nombre for token in TOKENS_PROHIBIDOS)


def sanitizar(log=None):
    """Limpia el archivo maestro por si yt-dlp lo reescribió al cerrar.

    yt-dlp guarda el cookiejar de vuelta en el ``cookiefile``. Esto descarta
    sólo líneas corruptas (tokens rotos o valores no imprimibles) y dominios
    ajenos; las cookies de sesión válidas, incluidos ``PSIDTS``/``PSIDCC``,
    se conservan porque el proveedor de PO token ya maneja SABR.
    """
    if not ARCHIVO.is_file():
        return 0
    try:
        lineas = ARCHIVO.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    cabecera, datos, quitadas = [], [], 0
    for linea in lineas:
        if not datos and (not linea.strip() or linea.startswith("#")):
            cabecera.append(linea)
            continue
        partes = linea.split("\t")
        if len(partes) < 7:
            continue
        if _fila_permitida(partes[0], partes[5]) and chr(0xFFFD) not in linea and all(32 <= ord(c) <= 126 for c in partes[6]):
            datos.append(linea)
        else:
            quitadas += 1
    if quitadas:
        try:
            temporal = str(ARCHIVO) + ".tmp"
            with open(temporal, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join((cabecera or ["# Netscape HTTP Cookie File"]) + datos) + "\n")
            os.replace(temporal, ARCHIVO)
            _log(log, "YouTube cookies: quité %d cookies conflictivas del archivo" % quitadas)
        except OSError:
            pass
    return quitadas


def _escribir_filas(filas, cabecera_extra=()):
    cabecera = ["# Netscape HTTP Cookie File",
                "# IndieDL · cookies de YouTube/Google · %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
                "# No compartir este archivo: contiene tu sesión de Google."]
    texto = "\n".join(list(cabecera) + list(cabecera_extra) +
                      ["\t".join([str(x) for x in f]) for f in filas]) + "\n"
    temporal = str(ARCHIVO) + ".tmp"
    with open(temporal, "w", encoding="utf-8", newline="\n") as f:
        f.write(texto)
    os.replace(temporal, ARCHIVO)
    if not ES_WINDOWS:
        # El archivo contiene la sesión de Google: permisos sólo del usuario.
        try:
            os.chmod(ARCHIVO, 0o600)
        except OSError:
            pass


def variante_minima():
    """Archivo temporal con SÓLO las cookies de sesión: último recurso cuando
    YouTube activa SABR incluso con el juego filtrado."""
    if not ARCHIVO.is_file():
        return None
    try:
        lineas = ARCHIVO.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    datos = [l for l in lineas
             if l.strip() and not l.startswith("#") and len(l.split("\t")) >= 7
             and l.split("\t")[5] in COOKIES_MINIMAS]
    if len(datos) < 5:
        return None
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        # No acumular temporales: borrar los de más de 6 horas.
        for viejo in APP_DIR.glob("yt_cookies_min_*.txt"):
            try:
                if time.time() - viejo.stat().st_mtime > 6 * 3600:
                    viejo.unlink()
            except OSError:
                pass
        fd, ruta = tempfile.mkstemp(prefix="yt_cookies_min_", suffix=".txt", dir=str(APP_DIR))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(["# Netscape HTTP Cookie File"] + datos) + "\n")
        return ruta
    except OSError:
        return None


def opciones_reintento():
    """Orden de estrategias para una descarga de YouTube.

    1. sólo cookies de sesión (esquiva el 403/SABR del juego completo)
    2. archivo filtrado completo (para contenido que necesita más cookies)
    3. sin cookies (vídeo público)
    """
    sanitizar()
    out = []
    minima = variante_minima()
    if minima:
        out.append(("sólo sesión", minima))
    if ARCHIVO.is_file():
        out.append(("sesión filtrada", str(ARCHIVO)))
    out.append(("sin cookies", None))
    return out


class _LoggerSilencioso:
    def debug(self, *a, **k): pass
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass


def _leer_con_ytdlp(nombre, perfil, tmpdir):
    mapa = {
        "Chrome": "chrome",
        "Chromium": "chromium",
        "Helium": "chromium",
        "Brave": "brave",
        "Edge": "edge",
        "Vivaldi": "vivaldi",
        "Firefox/Zen": "firefox",
    }
    b = mapa.get(nombre)
    if not b:
        return [], None
    from yt_dlp.cookies import extract_cookies_from_browser
    jar = None
    ultimo_err = None
    for kr in (None, "kwallet", "gnomekeyring"):
        try:
            jar = extract_cookies_from_browser(b, str(perfil), _LoggerSilencioso(), keyring=kr)
            if jar:
                break
        except Exception as exc:
            ultimo_err = "%s(%s): %s" % (b, kr, str(exc)[:120])
    if not jar:
        return [], ultimo_err
    ahora = time.time()
    out = []
    for c in jar:
        host = c.domain or ""
        if not _dominio_valido(host):
            continue
        exp = int(c.expires or 0)
        if exp and exp < ahora + 60:
            continue
        val = str(c.value or "")
        if not val or "�" in val or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
            continue
        out.append((
            host,
            "TRUE" if host.startswith(".") else "FALSE",
            _limpio(c.path) or "/",
            "TRUE" if c.secure else "FALSE",
            exp,
            _limpio(c.name),
            _limpio(val),
        ))
    return out, None

def _leer_chromium(db, clave, user_data, tmpdir):
    copia, error = _copiar_db(db, tmpdir)
    if not copia:
        return [], error
    con = sqlite3.connect(str(copia))
    con.text_factory = bytes
    try:
        columnas = [r[1].decode() for r in con.execute("PRAGMA table_info(cookies)")]
        seguro = "is_secure" if "is_secure" in columnas else "secure"
        version = 0
        try:
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
            version = int(meta.get(b"version", b"0"))
        except Exception:
            pass
        recortar_hash = version >= 24
        filas = con.execute(
            "SELECT host_key, name, value, encrypted_value, path, expires_utc, %s "
            "FROM cookies" % seguro).fetchall()
    finally:
        con.close()

    ahora = time.time()
    filas_out = []
    for host_b, name_b, value_b, ev_b, path_b, exp_b, sec_b in filas:
        host = host_b.decode("utf-8", "replace") if isinstance(host_b, bytes) else str(host_b)
        nombre = name_b.decode("utf-8", "replace") if isinstance(name_b, bytes) else str(name_b)
        if not _dominio_valido(host):
            continue
        try:
            exp_utc = int(exp_b or 0)
        except (TypeError, ValueError):
            exp_utc = 0
        exp_unix = int(exp_utc / 1000000 - EPOCO_CHROMIUM) if exp_utc else 0
        if exp_unix and exp_unix < ahora + 60:
            continue
        valor = _descifrar_valor(ev_b, value_b, clave, recortar_hash)
        if valor is None:
            continue
        filas_out.append((host, "TRUE" if host.startswith(".") else "FALSE",
                          _limpio(path_b.decode() if isinstance(path_b, bytes) else path_b) or "/",
                          "TRUE" if int(sec_b or 0) else "FALSE",
                          exp_unix, _limpio(nombre), _limpio(valor)))
    return filas_out, None


def _leer_firefox(db, tmpdir):
    copia, error = _copiar_db(db, tmpdir)
    if not copia:
        return [], error
    con = sqlite3.connect(str(copia))
    try:
        filas = con.execute(
            "SELECT host, name, value, path, expiry, isSecure FROM moz_cookies").fetchall()
    finally:
        con.close()
    ahora = time.time()
    out = []
    for host, nombre, valor, path, exp, sec in filas:
        if not _dominio_valido(host):
            continue
        try:
            exp_unix = int(exp or 0)
        except (TypeError, ValueError):
            exp_unix = 0
        if exp_unix and exp_unix < ahora + 60:
            continue
        out.append((host, "TRUE" if str(host).startswith(".") else "FALSE",
                    _limpio(path) or "/", "TRUE" if int(sec or 0) else "FALSE",
                    exp_unix, _limpio(nombre), _limpio(valor)))
    return out, None


def estado():
    """Estado del archivo propio, sin tocar el navegador."""
    info = {"ok": False, "n": 0, "logueado": False, "vence": None,
            "mensaje": "no hay archivo de cookies de YouTube", "archivo": str(ARCHIVO)}
    if not ARCHIVO.is_file():
        return info
    try:
        lineas = ARCHIVO.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        info["mensaje"] = "no pude leer youtube_cookies.txt: %s" % exc
        return info
    if not lineas or not (lineas[0].startswith("# Netscape HTTP Cookie File")
                          or lineas[0].startswith("# HTTP Cookie File")):
        info["mensaje"] = "youtube_cookies.txt no tiene formato Netscape válido"
        return info
    ahora = time.time()
    nombres, vence = set(), []
    n = 0
    for linea in lineas[1:]:
        if not linea.strip() or linea.startswith("#"):
            continue
        partes = linea.split("\t")
        if len(partes) < 7:
            continue
        try:
            exp = int(partes[4])
        except ValueError:
            exp = 0
        if exp and exp < ahora + 60:
            continue
        n += 1
        nombres.add(partes[5])
        # El vencimiento que importa es el de las cookies de SESIÓN, no el de
        # las cookies de preferencias (que suelen expirar el mismo día).
        if exp and partes[5] in MARCADORES_SESION:
            vence.append(exp)
    info.update(n=n, logueado=bool(nombres & set(MARCADORES_SESION)),
                vence=min(vence) if vence else None)
    if n < 3:
        info["mensaje"] = "el archivo tiene muy pocas cookies válidas (%d)" % n
    elif not info["logueado"]:
        info["mensaje"] = ("hay %d cookies pero NO hay sesión logueada; iniciá sesión "
                           "en youtube.com en tu navegador" % n)
        info["ok"] = True  # sirve para metadata, puede no alcanzar para descargar
    else:
        info["ok"] = True
        info["mensaje"] = ("%d cookies de YouTube/Google · sesión detectada%s" %
                           (n, " · vence " + time.strftime("%d/%m/%Y", time.localtime(info["vence"]))
                            if info["vence"] else ""))
    return info


def exportar(log=None, silencioso=False):
    """Exporta las cookies del navegador al archivo propio.

    Devuelve ``(ruta_o_None, info_dict)``. Nunca lanza: si el navegador está
    abierto o no hay sesión, lo informa y deja intacto el archivo anterior.
    """
    info = {"ok": False, "origen": "", "n": 0, "logueado": False, "mensaje": ""}
    with tempfile.TemporaryDirectory(prefix="yt_cookies_") as tmp:
        mejores, errores = [], []
        for nombre, raiz, perfil, db in list(_perfiles_chromium()) + list(_perfiles_firefox()):
            filas, error = ([], None) if ES_WINDOWS else _leer_con_ytdlp(nombre, perfil, tmp)
            if not filas:
                es_firefox = db.name == "cookies.sqlite"
                clave, err_clave = (None, None) if es_firefox else _clave_navegador(nombre, raiz)
                if err_clave:
                    errores.append("%s: %s" % (nombre, error or err_clave))
                    continue
                filas, error2 = (_leer_firefox(db, tmp) if es_firefox
                                 else _leer_chromium(db, clave, raiz, tmp))
                error = error or error2
            if error:
                errores.append("%s: %s" % (nombre, error))
                continue
            if not filas:
                continue
            logueado = any(f[5] in MARCADORES_SESION for f in filas)
            mejores.append((logueado, len(filas), "%s (%s)" % (nombre, perfil.name), filas))
        if not mejores:
            detalle = ("; ".join(errores)[:220] if errores else
                       "no encontré cookies de YouTube en ningún perfil")
            info["mensaje"] = ("No pude exportar cookies nuevas: %s. "
                               "Si el navegador está abierto, cerralo o usá el archivo ya guardado."
                               % detalle)
            if not silencioso:
                _log(log, "YouTube cookies: " + info["mensaje"])
            return None, info
        # Preferir el perfil con sesión iniciada; si hay varios, el que más cookies tenga.
        mejores.sort(key=lambda x: (x[0], x[1]), reverse=True)
        logueado, n, nombre, filas = mejores[0]
        filas = [f for f in filas if _fila_permitida(f[0], f[5])]
        if len(filas) < 5:
            extra = (" (" + "; ".join(errores)[:180] + ")") if errores else ""
            info["mensaje"] = "El perfil %s no tiene cookies de sesión utilizables.%s" % (nombre, extra)
            _log(log, "YouTube cookies: " + info["mensaje"])
            return None, info
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            _escribir_filas(filas, ["# Origen: %s" % nombre])
        except OSError as exc:
            info["mensaje"] = "No pude guardar youtube_cookies.txt: %s" % exc
            _log(log, "YouTube cookies: " + info["mensaje"])
            return None, info

    post = estado()
    info.update(ok=True, origen=nombre, n=post["n"], logueado=post["logueado"],
                mensaje="cookies de YouTube exportadas de %s · %d · %s" %
                        (nombre, post["n"], "sesión OK" if post["logueado"] else "SIN sesión"))
    _log(log, "YouTube cookies: " + info["mensaje"])
    return str(ARCHIVO), info


def asegurar(log=None, forzar=False, max_edad_dias=7):
    """Devuelve la ruta usable. Sólo toca el navegador si hace falta.

    - Archivo válido con sesión y reciente -> se usa tal cual.
    - Archivo ausente / vencido / sin sesión / muy viejo -> intenta reexportar.
    - Si reexportar falla (navegador abierto) pero queda un archivo válido,
      se usa igual: el archivo NO depende de que el navegador esté cerrado.
    """
    sanitizar(log=log)
    if forzar:
        ruta, info = exportar(log=log)
        if ruta:
            _ULTIMO_INTENTO.update(hecho=True, ruta=ruta, info=info)
            return ruta, info
        post = estado()
        if post["ok"]:
            info["mensaje"] += " | se mantiene el archivo anterior"
            return str(ARCHIVO), info
        return None, info

    post = estado()
    viejo = False
    try:
        viejo = (time.time() - ARCHIVO.stat().st_mtime) > max_edad_dias * 86400
    except OSError:
        pass
    if post["ok"] and post["logueado"] and not viejo:
        return str(ARCHIVO), {**post, "mensaje": "usando archivo propio: " + post["mensaje"],
                              "origen": "archivo"}

    if _ULTIMO_INTENTO["hecho"] and _ULTIMO_INTENTO["ruta"]:
        return _ULTIMO_INTENTO["ruta"], {**post, "origen": "archivo (refrescado en esta corrida)"}
    if _ULTIMO_INTENTO["hecho"]:
        if post["ok"]:
            return str(ARCHIVO), {**post, "origen": "archivo"}
        return None, {**post, "mensaje": _ULTIMO_INTENTO["info"]["mensaje"] if _ULTIMO_INTENTO["info"] else post["mensaje"]}

    ruta, info = exportar(log=log, silencioso=post["ok"])
    _ULTIMO_INTENTO.update(hecho=True, ruta=ruta, info=info)
    if ruta:
        return ruta, info
    if post["ok"]:
        return str(ARCHIVO), {**post, "mensaje": post["mensaje"] + " (no se pudo refrescar ahora)",
                              "origen": "archivo"}
    return None, info


def refrescar_en_silencio(log=None):
    """Refresco oportunista al abrir la app: si el navegador está cerrado,
    deja el archivo al día; si está abierto, no molesta y conserva el anterior."""
    try:
        sanitizar()
        ruta, info = exportar(log=log, silencioso=True)
        if ruta:
            _ULTIMO_INTENTO.update(hecho=True, ruta=ruta, info=info)
    except Exception:
        pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    forzar = "--forzar" in argv
    print("Archivo:", ARCHIVO)
    print("Antes :", estado()["mensaje"])
    if forzar:
        ruta, info = exportar(log=print)
    else:
        ruta, info = asegurar(log=print)
    print("Ahora :", info["mensaje"])
    print("Ruta  :", ruta or "(ninguna)")
    return 0 if ruta else 1


if __name__ == "__main__":
    raise SystemExit(main())
