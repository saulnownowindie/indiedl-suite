#!/usr/bin/env python3
"""N5: la carpeta de salida entra como handle opaco, nunca como ruta."""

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


class DestinoTests(unittest.TestCase):
    def setUp(self):
        self.temporal = tempfile.TemporaryDirectory(prefix="subs-destino-")
        self.base = Path(self.temporal.name)
        self.carpeta = self.base / "salida-elegida"
        self.carpeta.mkdir(mode=0o700)
        self.parches = [
            mock.patch.object(bw, "_DESTINOS", {}),
            mock.patch.object(bw, "_destino_handle", ""),
            mock.patch.object(bw, "_destino_confirmado", False),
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

    def _registrar(self, handle=None):
        handle = handle or "d-" + "a" * 32
        bw.backend.registrar_destino(
            {"kind": "destino", "handle": handle, "dir": str(self.carpeta)}
        )
        return handle

    def test_ruta_directa_bloqueada_y_no_ecoada(self):
        ruta = "/home/saulgoodman/Música/util.srt"
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw.backend.opciones_actualizar({"destino": ruta})
        self.assertEqual(contexto.exception.codigo, "handle_invalido")
        self.assertNotIn(ruta, str(contexto.exception))
        self.assertNotIn(ruta, bw.backend._cfg_generacion()["srt"])

    def test_handle_registrado_resuelve_sin_exponer_ruta(self):
        handle = self._registrar()
        publicas = bw.backend.opciones_actualizar({"destino": handle})
        self.assertTrue(publicas["destino_cargado"])
        self.assertNotIn("destino", publicas)
        cfg = bw.backend._cfg_generacion()
        self.assertEqual(cfg["srt"], str(self.carpeta / "generado_prueba.srt"))
        self.assertNotIn(str(self.carpeta), json.dumps(publicas))

    def test_handle_desconocido_y_duplicado(self):
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw.backend.opciones_actualizar({"destino": "d-" + "b" * 32})
        self.assertEqual(contexto.exception.codigo, "destino_handle_desconocido")
        handle = self._registrar()
        with self.assertRaises(bw.ErrorJob) as contexto:
            self._registrar(handle=handle)
        self.assertEqual(contexto.exception.codigo, "handle_duplicado")

    def test_kind_distinto_no_registra(self):
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw.backend.registrar_destino(
                {
                    "kind": "guion",
                    "handle": "d-" + "c" * 32,
                    "dir": str(self.carpeta),
                }
            )
        self.assertEqual(contexto.exception.codigo, "kind_no_permitido")

    def test_sobrescritura_requiere_confirmacion_revalidada(self):
        handle = self._registrar()
        bw.backend.opciones_actualizar({"destino": handle})
        destino = self.carpeta / "generado_prueba.srt"
        destino.write_text("archivo previo", encoding="utf-8")
        with self.assertRaises(bw.ErrorJob) as contexto:
            bw._validar_sobrescritura_destino(destino)
        self.assertEqual(
            contexto.exception.codigo, "destino_sobrescritura_no_confirmada"
        )
        # Los dos valores en una sola llamada: destino primero, confirmación
        # después. La ruta previa sigue intacta.
        publicas = bw.backend.opciones_actualizar(
            {"destino": handle, "destino_confirmar": True}
        )
        self.assertTrue(publicas["destino_cargado"])
        bw._validar_sobrescritura_destino(destino)
        self.assertEqual(destino.read_text(encoding="utf-8"), "archivo previo")

    def test_destino_es_efimero_y_se_libera(self):
        handle = self._registrar()
        bw.backend.opciones_actualizar({"destino": handle})
        bw._guardar_opciones()
        if bw.OPCIONES_FILE.exists():
            guardado = json.loads(bw.OPCIONES_FILE.read_text(encoding="utf-8"))
            self.assertNotIn("destino", guardado["opciones"])
            self.assertNotIn("destino_cargado", guardado["opciones"])
        # La revocación NO toca los archivos de la carpeta del usuario.
        (self.carpeta / "generado_prueba.srt").write_text("previo", encoding="utf-8")
        bw._revocar_destino()
        self.assertFalse(bw._publicas()["destino_cargado"])
        self.assertTrue((self.carpeta / "generado_prueba.srt").is_file())
        self.assertNotIn(str(self.carpeta), bw.backend._cfg_generacion()["srt"])

    def test_cambiar_destino_durante_job_bloqueado(self):
        handle = self._registrar()
        bw._trabajo.update(id=7, estado="corriendo")
        with self.assertRaises(RuntimeError) as contexto:
            bw.backend.opciones_actualizar({"destino": handle})
        self.assertIn("job_en_curso", str(contexto.exception))


if __name__ == "__main__":
    unittest.main()
