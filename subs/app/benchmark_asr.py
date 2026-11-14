"""
Benchmark de motores de transcripción: Parakeet Ultra vs. Whisper.

Mide, con el MISMO audio y el MISMO pipeline real de `subtitulos.py`:
  · consumo  → RAM pico del proceso y VRAM pico de la GPU
  · rapidez  → tiempo total, tiempo de carga, RTF y xRT (audio Procesado / s)
  · precisión→ WER / CER y desvíos de tiempo contra un SRT corregido a mano
  · tirones  → latencia de un hilo de latido (GIL/UI starvation) y el mayor
               silencio entre callbacks de progreso
  · eficiencia → media geométrica ponderada de las cinco dimensiones

Uso
---
  python benchmark_asr.py --wav audio.wav --referencia corregido.srt \
      --salida ./benchmark --motores parakeet,whisper

  # recortar a 30 s para una prueba rápida
  python benchmark_asr.py --wav audio.wav --referencia corregido.srt --segundos 30

Cada motor corre en un SUBPROCESO nuevo: así no arrastra modelos ya cargados
ni memoria de la corrida anterior. El módulo `subtitulos.py` conecta con
Resolve al importarse, por lo que el worker inyecta un `scriptapp` falso;
la transcripción que se mide es exactamente `subtitulos.transcribir()`,
incluidos VAD, timestamps, recuperar_huecos, quitar_loops y armar_bloques.

Sin dependencias nuevas: stdlib + los paquetes ya instalados de la app.
Multiplataforma (Windows y Linux/CachyOS).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
MOTORES = ("parakeet", "whisper")

# Pesos del score compuesto de eficiencia (suman 1.0).
PESOS = {"rapidez": 0.30, "precision": 0.30, "ram": 0.15,
         "vram": 0.10, "tirones": 0.15}


# ══════════════════════════════════ WORKER ══════════════════════════════

def _stub_resolve():
    """`subtitulos.py` conecta con Resolve al importar; acá no hace falta."""
    import types

    class TL:
        def GetSetting(self, k): return "24"
        def GetStartFrame(self): return 0
        def GetEndFrame(self): return 1000
        def GetName(self): return "benchmark"
        def GetTrackCount(self, t): return 0
        def GetItemListInTrack(self, t, n): return []

    class Proj:
        def GetCurrentTimeline(self): return TL()
        def GetMediaPool(self): return None
        def GetName(self): return "benchmark"

    class PM:
        def GetCurrentProject(self): return Proj()

    class R:
        def GetProjectManager(self): return PM()

    dvr = types.ModuleType("DaVinciResolveScript")
    dvr.scriptapp = lambda _name: R()
    sys.modules["DaVinciResolveScript"] = dvr


def _pct(valores, q):
    if not valores:
        return 0.0
    v = sorted(valores)
    return v[min(len(v) - 1, max(0, int(math.ceil(q * len(v))) - 1))]


def worker(engine, wav, salida, ruta_json, app_dir):
    """Corre UN motor y escribe su resultado. Se ejecuta en subproceso."""
    import traceback
    sys.path.insert(0, str(app_dir))
    _stub_resolve()

    latidos = []
    rss_muestras = []
    parar = threading.Event()

    def latido():
        ultimo = time.perf_counter()
        n = 0
        while not parar.is_set():
            time.sleep(0.02)
            ahora = time.perf_counter()
            latidos.append((ahora - ultimo) * 1000.0)
            ultimo = ahora
            n += 1
            # El PID que ve el padre puede ser el de un launcher, no el del
            # intérprete real. Medir la RAM desde ADENTRO evita ese error.
            if n % 10 == 0:
                r = rss_mb(os.getpid())
                if r is not None:
                    rss_muestras.append(r)

    hilo = threading.Thread(target=latido, daemon=True)
    hilo.start()

    eventos = []
    t_inicio = time.perf_counter()
    cpu_inicio = time.process_time()

    def progreso(p, msg):
        eventos.append((time.perf_counter(), float(p), str(msg)))

    resultado = {"motor": engine, "ok": False}
    try:
        import subtitulos as S
        import comparar_srt as C

        pal = S.transcribir(
            [(str(wav), 0.0)], "", progreso, p_ini=0, p_fin=100,
            idioma="es", con_guion=False, hotwords="",
            usar_parakeet=(engine == "parakeet"))
        t_fin = time.perf_counter()

        # SRT "por bloques": lo que realmente entrega la app.
        bloques = S.armar_bloques([[w[0], w[1], w[2], None] for w in pal])
        ruta_bloques = salida / f"{engine}_bloques.srt"
        S.escribir_srt(bloques, str(ruta_bloques))

        # SRT "por palabra": permite comparar tiempos contra un SRT corregido
        # palabra por palabra, sin que la segmentación ensucie la métrica.
        ruta_palabras = salida / f"{engine}_palabras.srt"
        C.escribir_srt(
            [{"texto": str(w[0]), "start": float(w[1]), "end": float(w[2])}
             for w in pal], str(ruta_palabras))

        mensajes = [e[2] for e in eventos]
        if engine == "parakeet":
            # onnx-asr usa ONNX Runtime: sin onnxruntime-gpu no hay proveedor
            # CUDA y el motor corre íntegramente en CPU. Detectar los
            # proveedores evita comparar peras con manzanas en el informe.
            try:
                import onnxruntime as ort
                provs = ort.get_available_providers()
                gpu_onnx = any(("CUDA" in p or "ROCM" in p or "Dml" in p)
                               for p in provs)
                dispositivo = ("GPU (ONNX)" if gpu_onnx else "CPU (ONNX)")
            except Exception:
                dispositivo = "CPU (ONNX)"
        else:
            dispositivo = "CPU (faster-whisper)"
        for msg in mensajes:
            low = msg.lower()
            if "transcribiendo en gpu" in low or "gpu nvidia" in low and "transcribiendo" in low:
                dispositivo = "GPU (CUDA)"
                break
            if "cpu" in low and ("transcribiendo" in low or "falló cuda" in low):
                dispositivo = "CPU (fallback)"

        t_listo = t_inicio
        for t, _p, msg in eventos:
            low = msg.lower()
            if (engine == "parakeet" and "cargado" in low) or \
               (engine == "whisper" and "transcribiendo" in low):
                t_listo = t
                break

        gaps = [b[0] - a[0] for a, b in zip(eventos, eventos[1:])]
        if eventos:
            gaps.append(t_fin - eventos[-1][0])

        try:
            audio_s = float(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(wav)], capture_output=True, text=True,
                timeout=30).stdout.strip())
        except Exception:
            audio_s = 0.0

        total = max(1e-6, t_fin - t_inicio)
        resultado.update({
            "ok": True,
            "motor_usado": getattr(S, "_motor_usado", "") or "",
            "dispositivo": dispositivo,
            "audio_s": round(audio_s, 3),
            "carga_s": round(max(0.0, t_listo - t_inicio), 3),
            "transcripcion_s": round(max(0.0, t_fin - t_listo), 3),
            "total_s": round(total, 3),
            "rtf": round(total / audio_s, 5) if audio_s else None,
            "xrt": round(audio_s / total, 3) if audio_s else None,
            "cpu_s": round(time.process_time() - cpu_inicio, 3),
            "cpu_pct": round(100 * (time.process_time() - cpu_inicio) / total, 1),
            "palabras": len(pal),
            "cues_bloques": len(bloques),
            "texto": " ".join(str(w[0]) for w in pal)[:4000],
            "srt_bloques": str(ruta_bloques),
            "srt_palabras": str(ruta_palabras),
            "progresos": len(eventos),
            "gap_progreso_max_ms": round(1000 * max(gaps), 1) if gaps else 0.0,
            "latido_p95_ms": round(_pct(latidos, 0.95), 1),
            "latido_max_ms": round(max(latidos), 1) if latidos else 0.0,
            "latido_stalls_100ms": sum(1 for x in latidos if x > 100),
            "latido_stalls_250ms": sum(1 for x in latidos if x > 250),
            "latido_muestras": len(latidos),
            "ram_pico_mb_self": round(max(rss_muestras), 1) if rss_muestras else None,
            "ram_mediana_mb_self": round(statistics.median(rss_muestras), 1)
                                   if rss_muestras else None,
            "ram_muestras": len(rss_muestras),
        })
    except Exception as exc:
        resultado["error"] = f"{type(exc).__name__}: {exc}"
        resultado["traceback"] = traceback.format_exc()
    finally:
        parar.set()
        hilo.join(timeout=1.0)

    Path(ruta_json).write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in resultado.items()
                      if k not in ("texto", "traceback")}, ensure_ascii=False))
    return 0 if resultado.get("ok") else 1


# ══════════════════════════════ MONITOR ════════════════════════════════

if sys.platform == "win32":
    class _PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]


def rss_mb(pid):
    """RAM del proceso en MB (Windows: psapi; Linux: /proc)."""
    if sys.platform == "win32":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            # Sin restype, ctypes devuelve un int de 32 bits y el HANDLE de
            # 64 bits se trunca: OpenProcess parecía fallar siempre.
            k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                        ctypes.c_ulong]
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            h = k32.OpenProcess(0x0410, False, int(pid))
            if not h:
                return None
            try:
                pmc = _PMC()
                pmc.cb = ctypes.sizeof(_PMC)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    return pmc.WorkingSetSize / (1024 * 1024)
            finally:
                k32.CloseHandle(h)
        except Exception:
            return None
        return None
    try:
        for linea in Path(f"/proc/{pid}/status").read_text().splitlines():
            if linea.startswith("VmRSS:"):
                return int(linea.split()[1]) / 1024.0
    except Exception:
        return None
    return None


def vram_mb(pid=None):
    """VRAM usada. Intenta por proceso; si la GPU no lo expone, total."""
    exe = None
    for cand in ("nvidia-smi",):
        from shutil import which
        exe = which(cand)
        if exe:
            break
    if not exe and sys.platform == "win32":
        p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(p) if p.is_file() else None
    if not exe:
        return None, "sin nvidia-smi"
    kw = dict(capture_output=True, text=True, timeout=8)
    if sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(
            [exe, "--query-compute-apps=pid,used_gpu_memory",
             "--format=csv,noheader,nounits"], **kw)
        if r.returncode == 0:
            for linea in r.stdout.splitlines():
                partes = [x.strip() for x in linea.split(",")]
                if len(partes) >= 2 and partes[0].isdigit() and partes[1].isdigit():
                    if pid is None or int(partes[0]) == int(pid):
                        return float(partes[1]), "por-proceso"
        r2 = subprocess.run(
            [exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"], **kw)
        if r2.returncode == 0:
            vals = [float(x.strip()) for x in r2.stdout.splitlines()
                    if x.strip().replace(".", "").isdigit()]
            if vals:
                return max(vals), "total-gpu"
    except Exception:
        pass
    return None, "no-disponible"


class Monitor:
    def __init__(self, pid, base_vram=None):
        self.pid = pid
        self.rss = []
        self.vram = []
        self.modo_vram = "no-disponible"
        # La línea base se mide ANTES de lanzar el worker; si se toma después,
        # el modelo ya cargado queda fuera del delta.
        if base_vram is None:
            base_vram, _ = vram_mb()
        self.base_vram = float(base_vram or 0.0)
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, daemon=True)

    def _bucle(self):
        n = 0
        while not self._parar.is_set():
            r = rss_mb(self.pid)
            if r is not None:
                self.rss.append(r)
            if n % 4 == 0:  # nvidia-smi es caro: cada ~2 s
                v, modo = vram_mb(self.pid)
                self.modo_vram = modo
                if v is not None:
                    self.vram.append(v)
            n += 1
            self._parar.wait(0.5)

    def start(self):
        self._hilo.start()

    def stop(self):
        self._parar.set()
        self._hilo.join(timeout=3.0)
        return {
            "ram_pico_mb": round(max(self.rss), 1) if self.rss else None,
            "ram_mediana_mb": round(statistics.median(self.rss), 1) if self.rss else None,
            "vram_pico_mb": round(max(self.vram), 1) if self.vram else 0.0,
            "vram_delta_mb": round(max(0.0, max(self.vram) - self.base_vram), 1)
                             if self.vram else 0.0,
            "vram_base_mb": round(self.base_vram, 1),
            "vram_modo": self.modo_vram,
        }


# ═════════════════════════════ ORQUESTADOR ═════════════════════════════

def _ffmpeg_16k(origen, destino, segundos=0):
    cmd = ["ffmpeg", "-y", "-i", str(origen), "-vn", "-ac", "1",
           "-ar", "16000", "-c:a", "pcm_s16le"]
    if segundos and segundos > 0:
        cmd += ["-t", str(segundos)]
    cmd += [str(destino)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg no pudo convertir el audio:\n" + r.stderr[-1200:])


def _duracion(ruta):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(ruta)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def _mediana(valores):
    vals = [v for v in valores if isinstance(v, (int, float))]
    return statistics.median(vals) if vals else 0.0


def _agregar(corridas):
    claves = ("total_s", "carga_s", "transcripcion_s", "rtf", "xrt", "cpu_pct",
              "ram_pico_mb", "ram_mediana_mb", "vram_delta_mb", "vram_pico_mb",
              "latido_p95_ms", "latido_max_ms", "latido_stalls_100ms",
              "latido_stalls_250ms", "gap_progreso_max_ms", "palabras",
              "cues_bloques")
    return {k: round(_mediana([c.get(k) for c in corridas]), 3) for k in claves}


def _ganadores(res):
    def mejor(clave, mayor=False):
        vals = [(n, d["agg"][clave]) for n, d in res.items()
                if isinstance(d["agg"].get(clave), (int, float))]
        if not vals:
            return "-", 0
        return (max(vals, key=lambda x: x[1]) if mayor
                else min(vals, key=lambda x: x[1]))

    cats = {
        "menor consumo (RAM)": ("ram_pico_mb", False),
        "menor consumo (VRAM)": ("vram_delta_mb", False),
        "más rápido (tiempo total)": ("total_s", False),
        "más rápido (xRT)": ("xrt", True),
        "más preciso (WER)": ("wer", False),
        "más preciso (CER)": ("cer", False),
        "menos tirones (p95 latido)": ("latido_p95_ms", False),
        "menos tirones (stalls >100 ms)": ("latido_stalls_100ms", False),
        "más eficiente (score)": ("score", True),
    }
    return {nombre: {"motor": mejor(c, m)[0], "valor": mejor(c, m)[1]}
            for nombre, (c, m) in cats.items()}


def _score(res, usar_vram=True):
    """Media geométrica ponderada, normalizada al mejor de cada dimensión.

    Si el driver no expone VRAM por proceso, el delta del total de GPU incluye
    a otros programas (navegador, Resolve…). En ese caso NO se usa para el
    score: un pico ajeno podía invertir el ganador entre dos corridas.
    """
    def val(n, k, eps):
        return max(float(res[n]["agg"].get(k) or 0.0), eps)

    min_total = min(val(n, "total_s", 1e-3) for n in res)
    min_ram = min(val(n, "ram_pico_mb", 1.0) for n in res)
    min_vram = min(val(n, "vram_delta_mb", 1.0) for n in res)
    min_lag = min(val(n, "latido_p95_ms", 1.0) for n in res)
    min_wer = min(val(n, "wer", 0.001) for n in res)
    for n, d in res.items():
        a = d["agg"]
        rapidez = min_total / val(n, "total_s", 1e-3)
        precision = (1.0 - min(0.99, val(n, "wer", 0.001))) / \
                    (1.0 - min(0.99, min_wer))
        ram = min_ram / val(n, "ram_pico_mb", 1.0)
        vram = ((min_vram + 50) / (val(n, "vram_delta_mb", 1.0) + 50)
                if usar_vram else 1.0)
        tirones = (min_lag + 5) / (val(n, "latido_p95_ms", 1.0) + 5)
        a["score"] = round(100 * (
            rapidez ** PESOS["rapidez"] * precision ** PESOS["precision"] *
            ram ** PESOS["ram"] * vram ** PESOS["vram"] *
            tirones ** PESOS["tirones"]), 2)


_CSS = """
:root{color-scheme:light dark}
body{font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
 margin:0;padding:28px;background:#f6f7f9;color:#1b1f24}
@media(prefers-color-scheme:dark){body{background:#14171c;color:#e8eaed}
 .card{background:#1d2128;border-color:#313742} td,th{border-color:#313742}}
h1{font-size:22px;margin:0 0 4px} h2{font-size:16px;margin:28px 0 10px}
.muted{color:#6b7280;font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:18px 0}
.card{background:#fff;border:1px solid #e4e7ec;border-radius:12px;padding:13px}
.card b{display:block;font-size:16px}.card span{font-size:11px;color:#6b7280;text-transform:uppercase}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid #e4e7ec;padding:8px 10px;text-align:right}
th:first-child,td:first-child{text-align:left}
th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:#6b7280}
.bar{height:7px;border-radius:4px;background:#3b82f6;display:inline-block;vertical-align:middle}
.win{color:#0a7d3c;font-weight:700}@media(prefers-color-scheme:dark){.win{color:#4ade80}}
.lane{position:relative;height:28px;margin:4px 0 10px;background:#eceff3;border-radius:5px;overflow:hidden}
@media(prefers-color-scheme:dark){.lane{background:#242a33}}
.lane i{position:absolute;top:2px;height:24px;background:#ef4444;opacity:.8;border-radius:2px}
.lane.ref i{background:#3b82f6}
code{background:#eef1f5;padding:1px 4px;border-radius:3px;font-size:12px}
@media(prefers-color-scheme:dark){code{background:#2a303a}}
"""


def informe_html(res, ganadores, meta, ruta):
    sys.path.insert(0, str(APP_DIR))
    try:
        import comparar_srt as C
    except Exception:
        C = None
    filas = []
    metricas = [
        ("Tiempo total (s)", "total_s", False),
        ("Carga del modelo (s)", "carga_s", False),
        ("RTF (menor mejor)", "rtf", False),
        ("xRT (mayor mejor)", "xrt", True),
        ("RAM pico (MB)", "ram_pico_mb", False),
        ("VRAM Δ pico (MB)", "vram_delta_mb", False),
        ("CPU (%)", "cpu_pct", False),
        ("WER (%)", "wer", False, 100),
        ("CER (%)", "cer", False, 100),
        ("Sesgo inicio (s)", "sesgo_inicio_s", None),
        ("p90 |Δinicio| (s)", "p90_inicio_s", False),
        ("p95 latido (ms)", "latido_p95_ms", False),
        ("Máx latido (ms)", "latido_max_ms", False),
        ("Stalls >100 ms", "latido_stalls_100ms", False),
        ("Gap progreso (ms)", "gap_progreso_max_ms", False),
        ("Score eficiencia", "score", True),
    ]
    for etiqueta, clave, mayor, *esc in metricas:
        factor = esc[0] if esc else 1
        vals = {n: (d["agg"].get(clave) or 0) * factor for n, d in res.items()}
        ganador = (max(vals, key=vals.get) if mayor
                   else min(vals, key=vals.get)) if mayor is not None else None
        tope = max(abs(v) for v in vals.values()) or 1
        celdas = []
        for n, v in vals.items():
            ancho = 60 * abs(v) / tope
            marca = ' class="win"' if n == ganador else ""
            celdas.append(
                f'<td{marca}>{v:.3f} <span class="bar" style="width:{ancho:.0f}px"></span></td>')
        filas.append(f"<tr><th>{etiqueta}</th>{''.join(celdas)}</tr>")

    cards = "".join(
        f'<div class="card"><b>{g["motor"]}</b><span>{_html_escape(k)} · '
        f'{g["valor"]:.3f}</span></div>'
        for k, g in ganadores.items())

    lanes = ""
    if C:
        fin = 1.0
        for n, d in res.items():
            if d.get("comparacion"):
                fin = max(fin, d["comparacion"]["corregido"]["forma"]["fin"])
        for n, d in res.items():
            cmp_ = d.get("comparacion")
            if not cmp_:
                continue
            bloques = []
            for c in cmp_["generado"]["cues"]:
                l = 100 * c["start"] / fin
                w = max(0.3, 100 * (c["end"] - c["start"]) / fin)
                bloques.append(f'<i style="left:{l:.3f}%;width:{w:.3f}%" '
                               f'title="{_html_escape(tc(c["start"])+" "+c["texto"])}"></i>')
            ref = []
            for c in cmp_["corregido"]["cues"]:
                l = 100 * c["start"] / fin
                w = max(0.3, 100 * (c["end"] - c["start"]) / fin)
                ref.append(f'<i style="left:{l:.3f}%;width:{w:.3f}%"></i>')
            lanes += (f"<h3>{_html_escape(n)} · WER {d['agg']['wer']*100:.1f}%</h3>"
                      f'<div class="muted">Generado</div><div class="lane">{"".join(bloques)}</div>'
                      f'<div class="muted">Referencia</div><div class="lane ref">{"".join(ref)}</div>')

    def g(nombre):
        return ganadores.get(nombre, {}).get("motor", "-")

    veredicto = [
        f"<b>{g('más eficiente (score)')}</b> gana el score compuesto: combina "
        f"rapidez, precisión, memoria y ausencia de tirones.",
        f"Más rápido: <b>{g('más rápido (xRT)')}</b> · más preciso (WER): "
        f"<b>{g('más preciso (WER)')}</b> · menos RAM: "
        f"<b>{g('menor consumo (RAM)')}</b> · menos VRAM: "
        f"<b>{g('menor consumo (VRAM)')}</b> · menos tirones: "
        f"<b>{g('menos tirones (p95 latido)')}</b>.",
    ]
    sesgos = {n: d["agg"].get("sesgo_inicio_s") for n, d in res.items()}
    peor = max(sesgos, key=lambda n: abs(sesgos[n] or 0))
    if abs(sesgos[peor] or 0) >= 0.10:
        veredicto.append(
            f"<b>{peor}</b> tiene un desfase sistemático de "
            f"{sesgos[peor]:+.3f} s en los inicios. No lo corrijas a ojo: "
            f"compará un SRT generado contra tu SRT corregido con "
            f"<code>comparar_srt.py generado.srt corregido.srt --aplicar-offset "
            f"--motor {peor}</code> y la app aplicará la corrección por motor "
            f"en las próximas generaciones. En este corpus la corrección "
            f"medida es {res[peor]['agg'].get('correccion_s', 0.0):+.3f} s; "
            f"no la copies a ciegas a tu proyecto: calibrá con tu propio "
            f"SRT generado y el corregido a mano.")
    veredicto.append(
        "VRAM medida como delta del total de GPU cuando el driver no expone "
        "memoria por proceso; otros programas pueden sumar ruido. "
        "La precisión se mide sobre un corpus de voz real reconstruido y "
        "alineado palabra por palabra al SRT corregido. El SRT corregido es "
        "una edición manual que omite muletillas: el WER tiene un piso editorial.")
    if meta.get("dispositivos_distintos"):
        veredicto.append(
            "<b>Comparación heterogénea:</b> " + ", ".join(
                f"{_html_escape(k)} corre en {_html_escape(v)}"
                for k, v in meta.get("dispositivos", {}).items()) +
            ". La ventaja de rapidez y de VRAM viene en gran parte del "
            "dispositivo, no solo del modelo: quien no usa GPU tiene VRAM 0 "
            "por definición. Para igualar condiciones instalá "
            "<code>onnxruntime-gpu</code> (Parakeet) o forzá CPU en Whisper.")
    vhtml = "".join(f"<li>{v}</li>" for v in veredicto)
    disp_txt = " · ".join(
        f"{_html_escape(k)}: {_html_escape(v)}"
        for k, v in meta.get("dispositivos", {}).items())

    doc = f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Benchmark Parakeet vs Whisper</title><style>{_CSS}</style></head><body>
<h1>Benchmark de transcripción</h1>
<div class="muted">Audio: {_html_escape(meta['wav'])} · {meta['audio_s']:.2f} s ·
referencia: {_html_escape(meta['referencia'] or 'sin referencia')} ·
{meta['repeticiones']} corrida(s) por motor · {_html_escape(meta['gpu'])}<br>
Dispositivo por motor: {disp_txt}</div>
<h2>Veredicto</h2><ul>{vhtml}</ul>
<h2>Ganadores por categoría</h2><div class="grid">{cards}</div>
<h2>Todas las métricas</h2>
<table><tr><th>Métrica</th>{''.join(f'<th>{_html_escape(n)}</th>' for n in res)}</tr>
{''.join(filas)}</table>
<div class="muted">Score = media geométrica ponderada (rapidez {PESOS['rapidez']:.0%},
precisión {PESOS['precision']:.0%}, RAM {PESOS['ram']:.0%},
VRAM {PESOS['vram']:.0%}, tirones {PESOS['tirones']:.0%}), normalizada al mejor
de cada dimensión. «Tirones» = retardo del hilo de latido de 20 ms: mide si el
motor acapara el GIL y congela la interfaz. VRAM: {_html_escape(meta['vram_modo'])}
{'(medición fiable, entra en el score)' if meta.get('vram_en_score') else '(el driver no da VRAM por proceso: el delta del total de GPU incluye otros programas, por eso NO entra en el score)'}.
RAM medida dentro del propio worker.</div>
<h2>Línea de tiempo por motor</h2>{lanes or '<div class="muted">Sin comparación disponible.</div>'}
<div class="muted">Cada corrida es un subproceso limpio. Se mide el pipeline real
<code>subtitulos.transcribir()</code> (VAD, timestamps y postproceso incluidos),
no una llamada aislada al modelo.</div></body></html>"""
    Path(ruta).write_text(doc, encoding="utf-8")
    return doc


def _html_escape(s):
    import html
    return html.escape(str(s))


def tc(t):
    ms = int(round(max(0.0, float(t)) * 1000))
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def resumen_txt(res, ganadores, meta):
    L = ["BENCHMARK DE TRANSCRIPCIÓN · Parakeet Ultra vs Whisper",
         f"Audio      : {meta['wav']} ({meta['audio_s']:.2f} s)",
         f"Referencia : {meta['referencia'] or '(sin referencia)'}",
         f"Corridas   : {meta['repeticiones']} por motor · GPU {meta['gpu']}",
         "Dispositivo: " + " · ".join(
             f"{k}={v}" for k, v in meta.get("dispositivos", {}).items()),
         "", "GANADORES"]
    for k, g in ganadores.items():
        L.append(f"  {k:<34} {g['motor']:<10} {g['valor']:.3f}")
    L += ["", "DETALLE"]
    claves = [("total_s", "Tiempo total s"), ("carga_s", "Carga s"),
              ("rtf", "RTF"), ("xrt", "xRT"),
              ("ram_pico_mb", "RAM pico MB"), ("vram_delta_mb", "VRAM Δ MB"),
              ("cpu_pct", "CPU %"), ("wer", "WER"), ("cer", "CER"),
              ("sesgo_inicio_s", "Sesgo inicio s"), ("p90_inicio_s", "p90 Δinicio s"),
              ("latido_p95_ms", "p95 latido ms"), ("latido_max_ms", "Máx latido ms"),
              ("latido_stalls_100ms", "Stalls >100ms"),
              ("gap_progreso_max_ms", "Gap progreso ms"), ("score", "Score")]
    L.append(f"  {'Métrica':<24}" + "".join(f"{n:>14}" for n in res))
    for k, etiqueta in claves:
        L.append(f"  {etiqueta:<24}" +
                 "".join(f"{res[n]['agg'].get(k, 0):>14.3f}" for n in res))
    L += ["", "Notas:",
          "  · «Tirones» = retardo del hilo de latido de 20 ms (acaparamiento del GIL).",
          "  · RAM medida dentro del propio worker (el PID del padre puede ser un launcher).",
          ("  · VRAM: medición por proceso; SÍ entra en el score."
           if meta.get("vram_en_score") else
           "  · VRAM: el driver no expone memoria por proceso; el delta del total de GPU"
           " incluye otros programas, así que NO entra en el score (se informa solo"
           " como orientación)."),
          "  · Score = media geométrica ponderada: rapidez 30 %, precisión 30 %,",
          "    RAM 15 %, VRAM 10 % (solo si es fiable), tirones 15 %."]
    if meta.get("dispositivos_distintos"):
        L += ["  · ATENCIÓN: los motores corren en dispositivos DISTINTOS. La",
              "    ventaja de rapidez/VRAM es consecuencia del hardware usado, no",
              "    solo del modelo. Un motor que no usa GPU tiene VRAM 0 por",
              "    definición. Para comparar modelos en igualdad, instalá",
              "    onnxruntime-gpu (Parakeet) o forzá CPU en Whisper."]
    L += ["  · El SRT corregido es una edición manual (omite muletillas): el WER",
          "    tiene un piso editorial y no mide solo errores acústicos."]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Benchmark Parakeet vs Whisper.")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--engine", default="", choices=list(MOTORES) + [""])
    ap.add_argument("--wav", default="")
    ap.add_argument("--salida", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--app-dir", default=str(APP_DIR))
    ap.add_argument("--referencia", default="", help="SRT corregido a mano (ground truth)")
    ap.add_argument("--motores", default=",".join(MOTORES))
    ap.add_argument("--segundos", type=float, default=0,
                    help="Recortar el audio a N segundos (0 = completo)")
    ap.add_argument("--repeticiones", type=int, default=1)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args(argv)

    if a.worker:
        return worker(a.engine, Path(a.wav), Path(a.salida), a.json,
                      Path(a.app_dir))

    salida = Path(a.salida or (APP_DIR.parent / "benchmark_resultados")).resolve()
    salida.mkdir(parents=True, exist_ok=True)
    if not a.wav or not Path(a.wav).is_file():
        ap.error("Pasá --wav con un archivo de audio existente.")
    wav16 = salida / "_audio_16k.wav"
    print(f"→ Convirtiendo audio a 16 kHz mono: {wav16}")
    _ffmpeg_16k(a.wav, wav16, a.segundos)
    audio_s = _duracion(wav16)
    print(f"  duración: {audio_s:.2f} s")

    sys.path.insert(0, str(APP_DIR))
    try:
        import comparar_srt as C
    except Exception as exc:
        raise RuntimeError("Falta comparar_srt.py: " + str(exc))

    # Si el audio se recortó, la referencia tiene que cubrir el mismo tramo:
    # si no, todo lo que sobra del SRT corregido cuenta como palabras borradas
    # y el WER sale artificialmente altísimo.
    ref_path = a.referencia
    if a.referencia and Path(a.referencia).is_file() and a.segundos > 0:
        rec = [dict(c) for c in C.parsear_srt(a.referencia)
               if c["start"] < a.segundos]
        for c in rec:
            c["end"] = min(c["end"], a.segundos)
        ref_path = str(salida / "_referencia_recortada.srt")
        C.escribir_srt(rec, ref_path)
        print(f"→ Referencia recortada a {a.segundos:.1f} s: "
              f"{len(rec)} cues → {ref_path}")

    gpu = "sin GPU NVIDIA"
    try:
        import gpu_runtime
        gpu = gpu_runtime.nvidia_info() or gpu
    except Exception:
        pass

    res = {}
    vram_modo = "no-disponible"
    base_vram, _ = vram_mb()
    for motor in [x.strip() for x in a.motores.split(",") if x.strip()]:
        if motor not in MOTORES:
            print(f"  ! motor desconocido: {motor}")
            continue
        corridas = []
        for n in range(1, a.repeticiones + 1):
            ruta_json = salida / f"{motor}_corrida{n}.json"
            cmd = [a.python, "-u", str(Path(__file__).resolve()), "--worker",
                   "--engine", motor, "--wav", str(wav16),
                   "--salida", str(salida), "--json", str(ruta_json),
                   "--app-dir", str(APP_DIR)]
            print(f"→ [{motor}] corrida {n}/{a.repeticiones} …", flush=True)
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace")
            mon = Monitor(proc.pid, base_vram)
            mon.start()
            try:
                out, _ = proc.communicate(timeout=a.timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _ = proc.communicate()
            m = mon.stop()
            vram_modo = m["vram_modo"]
            (salida / f"{motor}_corrida{n}.log").write_text(out or "", encoding="utf-8")
            if ruta_json.is_file():
                dato = json.loads(ruta_json.read_text(encoding="utf-8"))
            else:
                dato = {"ok": False, "error": "el worker no escribió resultado"}
            # Preferir la RAM medida por el propio worker: en Windows el PID
            # devuelto por Popen puede ser el de un launcher, no el intérprete.
            if dato.get("ram_pico_mb_self") is not None:
                m["ram_pico_mb"] = dato["ram_pico_mb_self"]
                m["ram_mediana_mb"] = dato["ram_mediana_mb_self"]
            dato.update(m)
            if not dato.get("ok"):
                print("  ! ERROR:", dato.get("error"))
                print((out or "")[-800:])
            else:
                print(f"  {dato['total_s']:.1f} s · RAM {m['ram_pico_mb']} MB · "
                      f"WER pendiente · {dato['palabras']} palabras")
            corridas.append(dato)
            ruta_json.write_text(json.dumps(dato, ensure_ascii=False, indent=2),
                                 encoding="utf-8")

        buenas = [c for c in corridas if c.get("ok")]
        if not buenas:
            res[motor] = {"agg": {}, "corridas": corridas, "comparacion": None,
                          "error": "todas las corridas fallaron"}
            continue
        agg = _agregar(buenas)
        cmp_ = None
        if ref_path and Path(ref_path).is_file():
            try:
                cmp_ = C.comparar(buenas[-1]["srt_palabras"], ref_path,
                                  nombres={"generado": motor,
                                           "corregido": ref_path})
                C.informe_html(cmp_, salida / f"{motor}_comparacion.html")
                agg["wer"] = cmp_["texto"]["wer"]
                agg["cer"] = cmp_["texto"]["cer"] or 0.0
                agg["sesgo_inicio_s"] = cmp_["tiempos"]["sesgo_inicio_s"]
                agg["p90_inicio_s"] = cmp_["tiempos"]["p90_inicio_s"]
                agg["correccion_s"] = cmp_["tiempos"]["correccion_generado_s"]
            except Exception as exc:
                print("  ! no se pudo comparar:", exc)
        if "wer" not in agg:
            agg["wer"] = 1.0
            agg["cer"] = 1.0
            agg["sesgo_inicio_s"] = 0.0
            agg["p90_inicio_s"] = 0.0
            agg["correccion_s"] = 0.0
        res[motor] = {"agg": agg, "corridas": corridas, "comparacion": cmp_}

    validos = {k: v for k, v in res.items() if v.get("agg")}
    if not validos:
        raise RuntimeError("Ningún motor completó el benchmark. Revisá los .log en " + str(salida))
    usar_vram = (vram_modo == "por-proceso")
    _score(validos, usar_vram=usar_vram)
    ganadores = _ganadores(validos)
    dispositivos = {}
    for k, v in res.items():
        ds = [c.get("dispositivo") for c in v["corridas"] if c.get("dispositivo")]
        dispositivos[k] = (max(set(ds), key=ds.count) if ds else "desconocido")
    heterogeneo = len(set(dispositivos.values())) > 1
    meta = {"wav": str(a.wav), "audio_s": audio_s, "referencia": a.referencia,
            "repeticiones": a.repeticiones, "gpu": gpu, "vram_modo": vram_modo,
            "vram_en_score": usar_vram, "dispositivos": dispositivos,
            "dispositivos_distintos": heterogeneo,
            "pesos": PESOS, "segundos_recorte": a.segundos}

    (salida / "benchmark_resultados.json").write_text(
        json.dumps({"meta": meta, "ganadores": ganadores,
                    "motores": {k: {"agg": v["agg"], "corridas": v["corridas"]}
                                for k, v in res.items()}},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    txt = resumen_txt(validos, ganadores, meta)
    (salida / "benchmark_resumen.txt").write_text(txt, encoding="utf-8")
    informe_html(validos, ganadores, meta, salida / "benchmark_informe.html")
    print()
    print(txt)
    print("Informe HTML:", salida / "benchmark_informe.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
