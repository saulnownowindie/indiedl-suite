#!/usr/bin/env python3
"""Tests de la fase 1 del spike: opciones en memoria y sandbox."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SPIKE))

import backend_worker as bw  # noqa: E402


class OpcionesTests(unittest.TestCase):
    def test_proyeccion_no_filtra_paths_del_usuario(self):
        publicas = bw._publicas()
        for clave in ("srt", "guion", "diccionario_srt_dirs", "terminos"):
            self.assertNotIn(clave, publicas)

    def test_opcion_segura_se_guarda_en_memoria(self):
        resultado = bw.backend.opciones_actualizar(
            {
                "palabras_por_cue": 4,
                "duracion_min_cue_s": 1.2,
                "cuantizar_frames": False,
            }
        )
        self.assertEqual(resultado["palabras_por_cue"], 4)
        self.assertEqual(resultado["duracion_min_cue_s"], 1.2)
        self.assertFalse(resultado["cuantizar_frames"])

    def test_plantilla_vacia_no_rompe(self):
        # Regresión del KeyError: `plantilla_maquina_escribir` no está en
        # OPCIONES_PERMITIDAS pero sí es una clave permitida.
        resultado = bw.backend.opciones_actualizar({"plantilla_maquina_escribir": ""})
        self.assertEqual(resultado["plantilla_maquina_escribir"], "")

    def test_palabras_invalidas_vuelven_a_1(self):
        resultado = bw.backend.opciones_actualizar({"palabras_por_cue": 99})
        self.assertEqual(resultado["palabras_por_cue"], 1)

    def test_idioma_invalido_vuelve_a_auto(self):
        resultado = bw.backend.opciones_actualizar({"idioma": "klingon"})
        self.assertEqual(resultado["idioma"], "auto")

    def test_delimitador_y_tamano_espejan_a_python(self):
        resultado = bw.backend.opciones_actualizar(
            {"intercalado_delim": "abcd", "intercalado_size_b": 8}
        )
        self.assertEqual(resultado["intercalado_delim"], "*")
        self.assertAlmostEqual(resultado["intercalado_size_b"], 0.08)

    def test_clave_no_permitida(self):
        with self.assertRaises(ValueError):
            bw.backend.opciones_actualizar({"srt": "/etc/passwd"})

    def test_txt_es_opcion_efimera_y_se_valida(self):
        anterior = bw._cfg_spike.get("txt")
        self.addCleanup(bw._cfg_spike.__setitem__, "txt", anterior)
        resultado = bw.backend.opciones_actualizar({"txt": "si"})
        self.assertTrue(resultado["txt"])
        self.assertTrue(bw.backend._cfg_generacion()["txt"])
        # Nunca se persiste: la config real tiene txt=true y no debe heredarse.
        if bw.OPCIONES_FILE.is_file():
            guardado = json.loads(bw.OPCIONES_FILE.read_text(encoding="utf-8"))
            self.assertNotIn("txt", guardado["opciones"])
        falso = bw.backend.opciones_actualizar({"txt": "/etc/passwd"})
        self.assertFalse(falso["txt"])

    def test_inmutables_de_generacion(self):
        bw.backend.opciones_actualizar(
            {
                "rango": "inout",
                "cuantizar_frames": True,
                "idioma": "en",
                "palabras_por_cue": 4,
            }
        )
        cfg = bw.backend._cfg_generacion()
        self.assertEqual(cfg["srt"], str(bw.SRT_PRUEBA))
        self.assertTrue(cfg["solo_srt"])
        self.assertIsNone(cfg["plantilla"])
        self.assertEqual(cfg["pistas"], [1])
        # `rango` ya NO se fuerza: la UI y Python usan el mismo vocabulario.
        self.assertEqual(cfg["rango"], "inout")
        self.assertFalse(cfg["traducir"])
        self.assertFalse(cfg["usar_forced_alignment"])
        self.assertEqual(cfg["diccionario_srt_dirs"], [])
        self.assertEqual(cfg["palabras_por_cue"], 4)


if __name__ == "__main__":
    unittest.main()
