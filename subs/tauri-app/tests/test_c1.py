#!/usr/bin/env python3
"""Compuerta C1: allowlist cerrada por defecto, exacta y aislada."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SPIKE))

import backend_worker as bw  # noqa: E402
import bridge  # noqa: E402

REAL = ("alertas octubre 2026", "mac copy")
JSON_REAL = json.dumps(
    {
        "version": 1,
        "allowed": [
            {
                "id": "c1-alertas-octubre-2026",
                "proyecto": REAL[0],
                "timeline": REAL[1],
                "salida": "generado_c1.srt",
                "nota": "gate C1",
            }
        ],
    }
)


class MotorFalso:
    def __init__(self, info):
        self.info = info
        self.llamadas = 0

    def leer_timeline_actual(self):
        return self.info

    def generar(self, cfg, progreso):
        self.llamadas += 1
        progreso(100, "listo")
        Path(cfg["srt"]).write_text("SRT de prueba", encoding="utf-8")


class C1Tests(unittest.TestCase):
    def setUp(self):
        self._entradas = list(bw._C1_ENTRADAS)
        self._motor = bw.motor
        self._trabajo = dict(bw._trabajo)

    def tearDown(self):
        bw._C1_ENTRADAS = self._entradas
        bw.motor = self._motor
        bw._trabajo.clear()
        bw._trabajo.update(self._trabajo)

    def test_default_cerrado_rechaza_proyecto_real_sin_ecoar_nombres(self):
        bw._C1_ENTRADAS = [bw.FIXTURE]
        bw.motor = MotorFalso(REAL)
        with self.assertRaises(RuntimeError) as ctx:
            bw.backend._verificar_proyecto_permitido()
        mensaje = str(ctx.exception)
        self.assertNotIn(REAL[0], mensaje)
        self.assertNotIn(REAL[1], mensaje)
        self.assertNotIn(str(bw.SALIDA_DIR), mensaje)

    def test_parseo_valido_acepta_entrada_real(self):
        entradas = bw._parsear_c1(JSON_REAL)
        self.assertEqual(len(entradas), 1)
        self.assertEqual(entradas[0].proyecto, REAL[0])
        self.assertEqual(entradas[0].timeline, REAL[1])
        self.assertEqual(entradas[0].salida, "generado_c1.srt")

    def test_fuentes_malformadas_no_abren_nada(self):
        malformadas = [
            "",
            "no es json",
            json.dumps({"version": "1", "allowed": []}),
            json.dumps({"version": 2, "allowed": []}),
            json.dumps({"version": 1, "allowed": {}}),
            json.dumps({"version": 1, "allowed": [], "extra": 1}),
            json.dumps(
                {
                    "version": 1,
                    "allowed": [
                        {
                            "id": "x",
                            "proyecto": REAL[0],
                            "timeline": REAL[1],
                            "salida": "../fuera.srt",
                        }
                    ],
                }
            ),
            json.dumps(
                {
                    "version": 1,
                    "allowed": [
                        {
                            "id": "fixture",
                            "proyecto": REAL[0],
                            "timeline": REAL[1],
                            "salida": "generado_c1.srt",
                        }
                    ],
                }
            ),
        ]
        for texto in malformadas:
            with self.subTest(texto=texto[:40]):
                self.assertEqual(bw._parsear_c1(texto), [])

    def test_archivo_valido_y_env_invalida_no_se_mezclan(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "c1-allowlist.json"
            ruta.write_text(JSON_REAL, encoding="utf-8")
            anterior = bw.C1_ALLOWLIST_FILE
            anterior_env = os.environ.get(bw.C1_ENV)
            try:
                bw.C1_ALLOWLIST_FILE = ruta
                os.environ[bw.C1_ENV] = " basura "
                entradas = bw._c1_cargar()
            finally:
                bw.C1_ALLOWLIST_FILE = anterior
                if anterior_env is None:
                    os.environ.pop(bw.C1_ENV, None)
                else:
                    os.environ[bw.C1_ENV] = anterior_env
        self.assertEqual(
            [e.id for e in entradas], ["fixture", "c1-alertas-octubre-2026"]
        )

    def test_archivo_symlink_o_world_writable_se_ignora(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text(JSON_REAL, encoding="utf-8")
            enlace = Path(tmp) / "c1-allowlist.json"
            enlace.symlink_to(real)
            anterior = bw.C1_ALLOWLIST_FILE
            try:
                bw.C1_ALLOWLIST_FILE = enlace
                self.assertEqual([e.id for e in bw._c1_cargar()], ["fixture"])
                enlace.unlink()
                real.chmod(0o666)
                bw.C1_ALLOWLIST_FILE = real
                self.assertEqual([e.id for e in bw._c1_cargar()], ["fixture"])
            finally:
                bw.C1_ALLOWLIST_FILE = anterior

    def test_guardian_exacto_y_cfg_aislado(self):
        entrada = bw._parsear_c1(JSON_REAL)[0]
        bw._C1_ENTRADAS = [bw.FIXTURE, entrada]
        bw.motor = MotorFalso(REAL)
        self.assertEqual(
            bw.backend._verificar_proyecto_permitido().id, "c1-alertas-octubre-2026"
        )
        cfg = bw.backend._cfg_generacion(entrada)
        self.assertEqual(cfg["srt"], str(bw.SALIDA_DIR / "generado_c1.srt"))
        self.assertTrue(cfg["solo_srt"])
        self.assertIsNone(cfg["plantilla"])
        self.assertFalse(cfg["traducir"])
        self.assertEqual(cfg["diccionario_srt_dirs"], [])

    def test_cambio_de_proyecto_en_vuelo_no_genera(self):
        entrada = bw._parsear_c1(JSON_REAL)[0]
        bw._C1_ENTRADAS = [bw.FIXTURE, entrada]
        bw.motor = MotorFalso(REAL)
        cfg = bw.backend._cfg_generacion(entrada)
        bw._trabajo.update(id=7, estado="corriendo", mensaje="")
        bw._ejecutar_generacion(7, cfg, bw.FIXTURE.id)
        self.assertEqual(bw._trabajo["estado"], "error")
        self.assertEqual(bw.motor.llamadas, 0)

    def test_generacion_c1_termina_y_sale_dentro_de_salida(self):
        entrada = bw._parsear_c1(JSON_REAL)[0]
        bw._C1_ENTRADAS = [bw.FIXTURE, entrada]
        bw.motor = MotorFalso(REAL)
        cfg = bw.backend._cfg_generacion(entrada)
        bw._trabajo.update(id=7, estado="corriendo", mensaje="")
        bw._ejecutar_generacion(7, cfg, entrada.id)
        self.assertEqual(bw._trabajo["estado"], "listo")
        self.assertEqual(bw._trabajo["resultado"]["srt"], "generado_c1.srt")
        self.assertEqual(bw.motor.llamadas, 1)

    def test_superficie_no_expone_c1(self):
        self.assertNotIn("c1", bw.METODOS)
        self.assertNotIn("c1", bridge.POST_METODOS)
        main_rs = (SPIKE / "src-tauri/src/main.rs").read_text(encoding="utf-8")
        self.assertIn("SUBS_SPIKE_C1_ALLOW", main_rs)
        self.assertNotIn("indiesub.desktop", main_rs)


if __name__ == "__main__":
    unittest.main()
