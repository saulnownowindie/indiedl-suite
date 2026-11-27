#!/usr/bin/env python3
"""Compuertas de aislamiento de la app Tauri: XDG propio, nunca config real."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PY = Path.home() / ".local/share/Subs-Now/venv/bin/python"
CONFIG_REAL = Path.home() / ".local/share/Subs-Now/subtitulos_config.json"


class GatesTests(unittest.TestCase):
    def test_aislamiento_xdg_y_opciones_persistentes(self):
        hash_antes = hashlib.sha256(CONFIG_REAL.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="subs-tauri-xdg-") as temporal:
            base = Path(temporal)
            dirs = {
                "CONFIG": base / "config",
                "STATE": base / "state",
                "CACHE": base / "cache",
                "RUNTIME": base / "runtime",
                "LOCK": base / "lock",
                "SALIDA": base / "state/salida",
            }
            entorno = os.environ.copy()
            entorno["BRIDGE_PORT"] = "0"
            for nombre, ruta in dirs.items():
                entorno[f"SUBS_SPIKE_{nombre}_DIR"] = str(ruta)
            token = secrets.token_hex(16)
            proc = subprocess.Popen(
                [str(PY), str(APP / "bridge.py")],
                cwd=APP,
                env=entorno,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            try:
                proc.stdin.write(token + "\n")
                proc.stdin.flush()
                puerto = int(proc.stdout.readline().split()[1])
                base_url = f"http://127.0.0.1:{puerto}"

                def pedir(metodo, ruta, datos=None):
                    cuerpo = json.dumps(datos).encode() if datos is not None else None
                    cabeceras = {
                        "Host": f"127.0.0.1:{puerto}",
                        "X-Subs-Token": token,
                    }
                    req = urllib.request.Request(
                        base_url + ruta, data=cuerpo, headers=cabeceras, method=metodo
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            return resp.status, json.loads(resp.read().decode())
                    except urllib.error.HTTPError as e:
                        return e.code, json.loads(e.read().decode())

                for _ in range(60):
                    estado, cuerpo = pedir("GET", "/health")
                    if estado == 200 and cuerpo.get("worker") == "up":
                        break
                    time.sleep(0.25)
                else:
                    self.fail("el worker nunca levantó")

                estado, cuerpo = pedir("POST", "/opciones", {"palabras_por_cue": 4})
                self.assertEqual(estado, 200, cuerpo)
                self.assertEqual(cuerpo["result"]["palabras_por_cue"], 4)

                guardado = dirs["CONFIG"] / "opciones.json"
                self.assertTrue(guardado.is_file())
                datos = json.loads(guardado.read_text(encoding="utf-8"))
                self.assertEqual(datos["version"], 1)
                self.assertEqual(datos["opciones"]["palabras_por_cue"], 4)

                prohibidas = {
                    "srt",
                    "guion",
                    "subs",
                    "comparar",
                    "solo_srt",
                    "traducir",
                    "idioma_destino",
                    "estilo_trad",
                    "reemplazos",
                    "diccionario_dinamico",
                    "diccionario_srt_dirs",
                    "usar_forced_alignment",
                    "modelo_forced_alignment",
                    "terminos",
                }
                for clave in prohibidas:
                    self.assertNotIn(clave, datos["opciones"], clave)

                estado, publicas = pedir("GET", "/opciones")
                self.assertEqual(estado, 200, publicas)
                for clave in prohibidas:
                    self.assertNotIn(clave, publicas["result"], clave)

                # `txt` es efímero: se puede pedir, pero no se persiste y se
                # apaga al reiniciar el worker (la config real tiene txt=true).
                estado, cuerpo = pedir("POST", "/opciones", {"txt": True})
                self.assertEqual(estado, 200, cuerpo)
                self.assertTrue(cuerpo["result"]["txt"])
                # Releer DESPUÉS del POST: `datos` es el snapshot de antes.
                guardado_despues = json.loads(guardado.read_text(encoding="utf-8"))
                self.assertNotIn("txt", guardado_despues["opciones"])
                estado, publicas = pedir("GET", "/opciones")
                self.assertTrue(publicas["result"]["txt"])
                estado, cuerpo = pedir("POST", "/reconectar", {})
                self.assertEqual(estado, 200, cuerpo)
                for _ in range(60):
                    estado, salud = pedir("GET", "/health")
                    if estado == 200 and salud.get("worker") == "up":
                        break
                    time.sleep(0.25)
                else:
                    self.fail("el worker no volvió tras /reconectar")
                estado, publicas = pedir("GET", "/opciones")
                self.assertFalse(publicas["result"]["txt"])
                guardado_tras_reinicio = json.loads(
                    guardado.read_text(encoding="utf-8")
                )
                self.assertNotIn("txt", guardado_tras_reinicio["opciones"])

                # N4: el guion entra por handle opaco; la ruta real nunca se
                # expone, nunca se persiste y muere al reconectar.
                original = base / "guion-original.txt"
                original.write_text("esto es un guion de prueba\n", encoding="utf-8")
                estado, cuerpo = pedir(
                    "POST", "/archivos", {"kind": "guion", "ruta": str(original)}
                )
                self.assertEqual(estado, 200, cuerpo)
                handle = cuerpo["result"]["handle"]
                self.assertRegex(handle, r"^g-[0-9a-f]{32}$")
                self.assertNotIn(str(original), json.dumps(cuerpo))
                copia = dirs["STATE"] / "importados" / f"{handle}.txt"
                self.assertTrue(copia.is_file())

                estado, cuerpo = pedir("POST", "/opciones", {"guion": handle})
                self.assertEqual(estado, 200, cuerpo)
                self.assertTrue(cuerpo["result"]["guion_cargado"])
                self.assertNotIn(str(original), json.dumps(cuerpo))
                estado, publicas = pedir("GET", "/opciones")
                self.assertTrue(publicas["result"]["guion_cargado"])
                self.assertNotIn("guion", publicas["result"])
                guardado_guion = json.loads(guardado.read_text(encoding="utf-8"))
                self.assertNotIn("guion", guardado_guion["opciones"])

                estado, cuerpo = pedir("POST", "/opciones", {"guion": str(original)})
                self.assertEqual(estado, 400, cuerpo)
                self.assertEqual(cuerpo["code"], "handle_invalido")
                self.assertNotIn(str(original), json.dumps(cuerpo))
                estado, cuerpo = pedir("GET", "/archivos")
                self.assertEqual(estado, 405, cuerpo)

                # N5: la carpeta de salida también entra por handle opaco y
                # nunca se devuelve ni se persiste su ruta.
                destino_real = base / "salida-elegida"
                destino_real.mkdir(mode=0o700)
                estado, cuerpo = pedir("POST", "/destino", {"dir": str(destino_real)})
                self.assertEqual(estado, 200, cuerpo)
                destino_handle = cuerpo["result"]["handle"]
                self.assertRegex(destino_handle, r"^d-[0-9a-f]{32}$")
                self.assertNotIn(str(destino_real), json.dumps(cuerpo))
                estado, cuerpo = pedir("POST", "/opciones", {"destino": destino_handle})
                self.assertEqual(estado, 200, cuerpo)
                self.assertTrue(cuerpo["result"]["destino_cargado"])
                self.assertNotIn(str(destino_real), json.dumps(cuerpo))
                guardado_destino = json.loads(guardado.read_text(encoding="utf-8"))
                self.assertNotIn("destino", guardado_destino["opciones"])
                estado, cuerpo = pedir("GET", "/destino")
                self.assertEqual(estado, 405, cuerpo)

                estado, cuerpo = pedir("POST", "/reconectar", {})
                self.assertEqual(estado, 200, cuerpo)
                for _ in range(60):
                    estado, salud = pedir("GET", "/health")
                    if estado == 200 and salud.get("worker") == "up":
                        break
                    time.sleep(0.25)
                else:
                    self.fail("el worker no volvió tras el segundo /reconectar")
                estado, publicas = pedir("GET", "/opciones")
                self.assertFalse(publicas["result"]["guion_cargado"])
                self.assertFalse(publicas["result"]["destino_cargado"])
                self.assertFalse(copia.exists())

                # Cancelar sin job es conflicto de negocio, no fallo del worker.
                pid_antes = pedir("GET", "/health")[1]["pid"]
                estado, cuerpo = pedir("POST", "/cancelar", {})
                self.assertEqual(estado, 409, cuerpo)
                self.assertEqual(cuerpo["code"], "job_no_activo")
                estado, cuerpo = pedir("GET", "/cancelar")
                self.assertEqual(estado, 405, cuerpo)
                estado, cuerpo = pedir("PUT", "/cancelar", {})
                self.assertEqual(estado, 405, cuerpo)
                self.assertEqual(pedir("GET", "/health")[1]["pid"], pid_antes)

                req = urllib.request.Request(
                    base_url + "/cancelar",
                    data=b"{}",
                    headers={"Host": f"127.0.0.1:{puerto}", "X-Subs-Token": "malo"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=15)
                self.assertEqual(ctx.exception.code, 401)

                self.assertTrue(dirs["RUNTIME"].is_dir())
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                for canal in (proc.stdin, proc.stdout):
                    if canal is not None and not canal.closed:
                        canal.close()

        self.assertEqual(
            hashlib.sha256(CONFIG_REAL.read_bytes()).hexdigest(), hash_antes
        )

    def test_fuentes_no_hardcodean_rutas_reales(self):
        main = (APP / "src-tauri/src/main.rs").read_text(encoding="utf-8")
        for marcador in (
            "app_config_dir",
            "app_local_data_dir",
            "app_cache_dir",
            "runtime_dir",
            "resource_dir",
            "SUBS_SPIKE_PYTHON",
            "WAYLAND_DISPLAY",
            'env_remove("PYTHONHOME")',
            'env_remove("PYTHONPATH")',
            'env_remove("LD_LIBRARY_PATH")',
            "bridge-startup.log",
            "BaseDirectory::Resource",
        ):
            self.assertIn(marcador, main)
        self.assertIn("seleccionar_guion", main)
        self.assertIn("seleccionar_destino", main)
        comandos = (APP / "src-tauri/src/commands.rs").read_text(encoding="utf-8")
        for marcador in (
            "/usr/bin/zenity",
            "--file-selection",
            "/archivos",
            "dialogo_abierto",
            "dialogo_destino_abierto",
            "--directory",
            "/destino",
            "Stdio::null()",
        ):
            self.assertIn(marcador, comandos)
        puente = (APP / "bridge.py").read_text(encoding="utf-8")
        for marcador in (
            "IMPORTADOS_DIR",
            "_validar_y_copiar_guion",
            "threading.RLock()",
            '"/archivos"',
            "_validar_destino",
            '"/destino"',
        ):
            self.assertIn(marcador, puente)

        conf = json.loads(
            (APP / "src-tauri/tauri.conf.json").read_text(encoding="utf-8")
        )
        recursos = conf["bundle"].get("resources", [])
        self.assertIn("../bridge.py", recursos)
        self.assertIn("../backend_worker.py", recursos)


if __name__ == "__main__":
    unittest.main()
