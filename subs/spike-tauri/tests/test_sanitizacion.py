#!/usr/bin/env python3
"""Tests del incidente de filtrado: ni paths ni tracebacks al WebView."""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SPIKE))

import backend_worker as bw  # noqa: E402


def _funciones_bridge():
    """Carga sólo las funciones puras, sin importar el bridge (lee stdin)."""
    arbol = ast.parse((SPIKE / "bridge.py").read_text(encoding="utf-8"))
    nodos = [
        n
        for n in arbol.body
        if isinstance(n, ast.FunctionDef)
        and n.name in {"_sanitizar", "_sanitizar_objeto"}
    ]
    modulo = ast.Module(body=nodos, type_ignores=[])
    espacio = {"re": re}
    exec(compile(modulo, "bridge.py", "exec"), espacio)
    return espacio


class SanitizacionTests(unittest.TestCase):
    def test_worker_oculta_rutas_en_error_y_mensaje(self):
        anterior = dict(bw._trabajo)
        try:
            bw._trabajo.clear()
            bw._trabajo.update(
                id=7,
                estado="error",
                progreso=10,
                mensaje="fallo al leer /home/saulgoodman/proyecto/archivo.srt",
                error="RuntimeError: /home/saulgoodman/proyecto/archivo.srt: fallo",
            )
            estado = bw.backend.generar_estado()
            self.assertNotIn("/home", estado["error"])
            self.assertIn("[ruta]", estado["error"])
            self.assertNotIn("/home", estado["mensaje"])
            self.assertIn("[ruta]", estado["mensaje"])
        finally:
            bw._trabajo.clear()
            bw._trabajo.update(anterior)

    def test_helper_sin_rutas_conserva_texto_normal(self):
        self.assertEqual(bw._sin_rutas("Iniciando…"), "Iniciando…")
        self.assertEqual(
            bw._sin_rutas("Traceback\n/home/saulgoodman/x/y.py"), "Traceback"
        )

    def test_bridge_sanitiza_result_recursivamente(self):
        espacio = _funciones_bridge()
        payload = {
            "ok": True,
            "result": {
                "ruta": "/home/saulgoodman/proyecto/archivo.srt",
                "mensaje": "error\ntraceback interno",
                "lista": ["/tmp/opencode/x.py", "PLANTILLA / inindie now v2"],
                "numero": 5,
                "activo": True,
                "nulo": None,
                "vacio": "",
            },
        }
        limpio = espacio["_sanitizar_objeto"](payload)
        self.assertEqual(limpio["result"]["ruta"], "[ruta]")
        self.assertEqual(limpio["result"]["mensaje"], "error")
        self.assertEqual(limpio["result"]["lista"][0], "[ruta]")
        self.assertEqual(limpio["result"]["lista"][1], "PLANTILLA / inindie now v2")
        self.assertEqual(limpio["result"]["numero"], 5)
        self.assertIs(limpio["result"]["activo"], True)
        self.assertIsNone(limpio["result"]["nulo"])
        self.assertEqual(limpio["result"]["vacio"], "")

    def test_no_quedo_default_str_en_la_serializacion(self):
        for nombre in ("bridge.py", "backend_worker.py"):
            texto = (SPIKE / nombre).read_text(encoding="utf-8")
            self.assertNotIn("default=str", texto, nombre)


if __name__ == "__main__":
    unittest.main()
