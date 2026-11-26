#!/usr/bin/env python3
"""N4: el guion del usuario entra como handle opaco, nunca como ruta."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SPIKE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SPIKE))

import backend_worker as bw  # noqa: E402


class GuionTests(unittest.TestCase):
    def setUp(self):
        self.temporal = tempfile.TemporaryDirectory(prefix="subs-guion-")
        self.base = Path(self.temporal.name)
        self.importados = self.base / "importados"
        self.importados.mkdir(mode=0o700)
        self.parches = [
            mock.patch.object(bw, "IMPORTADOS_DIR", self.importados),
            mock.patch.object(bw, "_GUIONES", {}),
            mock.patch.object(bw, "_guion_handle", ""),
            mock.patch.object(
                bw, "_cfg_spike", {"idioma": "es", "txt": False, "palabras_por_cue": 1}
            ),
            mock.patch.object(bw, "OPCIONES_FILE", self.base / "opciones.json"),
            mock.patch.object(bw, "_trabajo", {"id": 0, "estado": "sin_iniciar"}),
        ]
        for parche in self.parches:
            parche.start()
        self.addCleanup(self._limpiar)

    def _limpiar(self):
        for parche in reversed(self.parches):
            parche.stop()
        self.temporal.cleanup()

    def _registrar(self, handle=None, contenido=b"esto es un guion\n"):
        handle = handle or "g-" + "a" * 32
        archivo = self.importados / f"{handle}.txt"
        archivo.write_bytes(contenido)
        bw.backend.registrar_archivo(
            {"kind": "guion", "handle": handle, "ruta": str(archivo)}
        )
        return handle, archivo

    def test_ruta_directa_bloqueada_y_no_ecoada(self):
        ruta = "/home/saulgoodman/guion-secreto.txt"
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw.backend.opciones_actualizar({"guion": ruta})
        self.assertEqual(contexto.exception.codigo, "handle_invalido")
        self.assertNotIn(ruta, str(contexto.exception))
        self.assertEqual(bw.backend._cfg_generacion()["guion"], "")

    def test_handle_registrado_se_resuelve_sin_exponer_ruta(self):
        handle, archivo = self._registrar()
        publicas = bw.backend.opciones_actualizar({"guion": handle})
        self.assertTrue(publicas["guion_cargado"])
        self.assertNotIn("guion", publicas)
        cfg = bw.backend._cfg_generacion()
        self.assertEqual(cfg["guion"], str(archivo))
        self.assertNotIn(str(archivo), json.dumps(publicas))

    def test_handle_desconocido_y_duplicado(self):
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw.backend.opciones_actualizar({"guion": "g-" + "b" * 32})
        self.assertEqual(contexto.exception.codigo, "guion_handle_desconocido")
        handle, _ = self._registrar()
        with self.assertRaises(bw.ErrorJob) as contexto:
            self._registrar(handle=handle)
        self.assertEqual(contexto.exception.codigo, "handle_duplicado")

    def test_guion_es_efimero_y_se_libera(self):
        handle, archivo = self._registrar()
        bw.backend.opciones_actualizar({"guion": handle})
        if bw.OPCIONES_FILE.exists():
            guardado = json.loads(bw.OPCIONES_FILE.read_text(encoding="utf-8"))
            self.assertNotIn("guion", guardado["opciones"])
        bw._revocar_guion()
        self.assertFalse(archivo.exists())
        self.assertEqual(bw.backend._cfg_generacion()["guion"], "")
        self.assertFalse(bw._publicas()["guion_cargado"])

    def test_cfg_spike_con_path_no_se_usa_sin_handle(self):
        _, archivo = self._registrar()
        bw._cfg_spike["guion"] = str(archivo)
        bw._revocar_guion()
        # La copia ya no existe y no hay handle: el motor no recibe ruta vieja.
        self.assertEqual(bw.backend._cfg_generacion()["guion"], "")

    def test_cambiar_guion_durante_job_bloqueado(self):
        handle, _ = self._registrar()
        bw._trabajo.update(id=7, estado="corriendo")
        with self.assertRaises(RuntimeError) as contexto:
            bw.backend.opciones_actualizar({"guion": handle})
        self.assertIn("job_en_curso", str(contexto.exception))


if __name__ == "__main__":
    unittest.main()
