#!/usr/bin/env python3
"""Cancelación cooperativa del job: flag del motor, SRT parcial y worker vivo."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SPIKE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SPIKE))

import backend_worker as bw  # noqa: E402
import bridge  # noqa: E402


class MotorLento:
    """Escribe un SRT parcial y espera a que lo cancelen."""

    def __init__(self):
        self._cancelar_procesos = threading.Event()
        self.inicio = threading.Event()
        self.salir = threading.Event()
        self.cerradas = 0

    def leer_timeline_actual(self):
        return (bw.PROYECTO_PRUEBA, bw.TIMELINE_PRUEBA)

    def generar(self, cfg, progreso):
        destino = Path(cfg["srt"])
        destino.write_text("SRT parcial", encoding="utf-8")
        if cfg.get("txt"):
            destino.parent.joinpath(f"{destino.stem}_transcripcion.txt").write_text(
                "TXT parcial", encoding="utf-8"
            )
        self.inicio.set()
        while not self.salir.wait(0.01):
            if self._cancelar_procesos.is_set():
                raise RuntimeError("Proceso cancelado.")

    def cerrar_procesos(self):
        self.cerradas += 1
        self._cancelar_procesos.set()
        self.salir.set()


class MotorRapido:
    def __init__(self):
        self._cancelar_procesos = threading.Event()
        self.vio_cancel_apagado = False

    def leer_timeline_actual(self):
        return (bw.PROYECTO_PRUEBA, bw.TIMELINE_PRUEBA)

    def generar(self, cfg, progreso):
        self.vio_cancel_apagado = not self._cancelar_procesos.is_set()
        progreso(100, "listo")
        Path(cfg["srt"]).write_text("SRT final", encoding="utf-8")

    def cerrar_procesos(self):
        pass


class CancelacionTests(unittest.TestCase):
    def setUp(self):
        self._motor = bw.motor
        self._trabajo = dict(bw._trabajo)
        self._entradas = list(bw._C1_ENTRADAS)
        self._hilo = bw._hilo_generacion
        bw._cancelar_job.clear()
        bw._trabajo.clear()
        bw._trabajo.update({"id": 0, "estado": "sin_iniciar"})
        bw._hilo_generacion = None
        bw._C1_ENTRADAS = [bw.FIXTURE]
        self.destino = bw.SALIDA_DIR / "generado_prueba.srt"
        self.destino_txt = bw.SALIDA_DIR / "generado_prueba_transcripcion.txt"
        self.destino.unlink(missing_ok=True)
        self.destino_txt.unlink(missing_ok=True)

    def tearDown(self):
        bw._cancelar_job.clear()
        bw._trabajo.clear()
        bw._trabajo.update(self._trabajo)
        bw.motor = self._motor
        bw._C1_ENTRADAS = self._entradas
        bw._hilo_generacion = self._hilo
        self.destino.unlink(missing_ok=True)
        self.destino_txt.unlink(missing_ok=True)

    def _iniciar(self, motor):
        bw.motor = motor
        with (
            patch.object(
                bw.backend, "info_timeline", return_value={"nombre": "Spike Test"}
            ),
            patch.object(bw.backend, "pistas", return_value=[]),
        ):
            return bw.backend.generar_iniciar()

    def _esperar_estado(self, deseado, segundos=5):
        vencimiento = time.monotonic() + segundos
        while time.monotonic() < vencimiento:
            estado = bw.backend.generar_estado()["estado"]
            if estado == deseado:
                return estado
            time.sleep(0.02)
        return bw.backend.generar_estado()["estado"]

    def test_sin_job_devuelve_codigo_job_no_activo_y_bridge_409(self):
        with self.assertRaises(bw.ErrorJob) as ctx:
            bw.backend.generar_cancelar()
        self.assertEqual(ctx.exception.codigo, "job_no_activo")
        self.assertEqual(bridge._estado_error({"code": "job_no_activo"}), 409)

    def test_cancelar_senala_motor_borra_srt_parcial_y_termina_cancelado(self):
        motor = MotorLento()
        self._iniciar(motor)
        self.assertTrue(motor.inicio.wait(3))
        self.assertTrue(self.destino.exists())

        inicio = time.monotonic()
        respuesta = bw.backend.generar_cancelar()
        self.assertLess(time.monotonic() - inicio, 1.0)
        self.assertEqual(respuesta["estado"], "cancelando")
        self.assertTrue(bw._cancelar_job.is_set())
        self.assertEqual(motor.cerradas, 1)
        self.assertEqual(self._esperar_estado("cancelado"), "cancelado")
        self.assertFalse(self.destino.exists(), "el SRT parcial no debe guardarse")
        estado = bw.backend.generar_estado()
        self.assertEqual(estado["error"], "")
        self.assertNotIn("/home", estado["mensaje"])

    def test_cancelar_tambien_borra_el_txt_parcial(self):
        anterior = bw._cfg_spike.get("txt")
        self.addCleanup(bw._cfg_spike.__setitem__, "txt", anterior)
        bw._cfg_spike["txt"] = True
        self.destino_txt.write_text("TXT previo", encoding="utf-8")
        motor = MotorLento()
        self._iniciar(motor)
        self.assertTrue(motor.inicio.wait(3))
        self.assertTrue(self.destino_txt.exists())
        bw.backend.generar_cancelar()
        self.assertEqual(self._esperar_estado("cancelado"), "cancelado")
        self.assertFalse(self.destino.exists())
        # N5: un archivo que ya existía antes del job NO se borra al cancelar.
        self.assertTrue(self.destino_txt.exists(), "un TXT preexistente se conserva")

    def test_cancelar_borra_txt_generado_si_no_existia(self):
        anterior = bw._cfg_spike.get("txt")
        self.addCleanup(bw._cfg_spike.__setitem__, "txt", anterior)
        bw._cfg_spike["txt"] = True
        motor = MotorLento()
        self._iniciar(motor)
        self.assertTrue(motor.inicio.wait(3))
        bw.backend.generar_cancelar()
        self.assertEqual(self._esperar_estado("cancelado"), "cancelado")
        self.assertFalse(self.destino.exists())
        self.assertFalse(self.destino_txt.exists(), "el TXT nuevo sí se descarta")

    def test_job_nuevo_tras_cancel_no_queda_envenenado(self):
        lento = MotorLento()
        self._iniciar(lento)
        self.assertTrue(lento.inicio.wait(3))
        bw.backend.generar_cancelar()
        self.assertEqual(self._esperar_estado("cancelado"), "cancelado")

        rapido = MotorRapido()
        self._iniciar(rapido)
        self.assertEqual(self._esperar_estado("listo"), "listo")
        self.assertTrue(rapido.vio_cancel_apagado)
        self.assertEqual(self.destino.read_text(encoding="utf-8"), "SRT final")

    def test_cancel_no_sobrescribe_job_ya_listo(self):
        rapido = MotorRapido()
        self._iniciar(rapido)
        self.assertEqual(self._esperar_estado("listo"), "listo")
        with self.assertRaises(bw.ErrorJob) as ctx:
            bw.backend.generar_cancelar()
        self.assertEqual(ctx.exception.codigo, "job_no_activo")
        self.assertEqual(bw.backend.generar_estado()["estado"], "listo")

    def test_limpieza_solo_temporales_en_xdg(self):
        temporal = bw.SALIDA_DIR / ".indie-fake.tmp"
        temporal.write_text("parcial", encoding="utf-8")
        self.destino.write_text("SRT bueno", encoding="utf-8")
        bridge._limpiar_temporales()
        self.assertFalse(temporal.exists())
        self.assertEqual(self.destino.read_text(encoding="utf-8"), "SRT bueno")

    def test_superficie_expuesta_incluye_cancelar_sin_fetch_ni_innerhtml(self):
        codigo = (SPIKE / "src-tauri/src/commands.rs").read_text(encoding="utf-8")
        principal = (SPIKE / "src-tauri/src/main.rs").read_text(encoding="utf-8")
        js = (SPIKE / "ui/app.js").read_text(encoding="utf-8")
        html = (SPIKE / "ui/index.html").read_text(encoding="utf-8")
        self.assertIn("pub async fn cancelar", codigo)
        self.assertIn("cancelar", principal)
        self.assertIn('id="btn-cancelar"', html)
        self.assertIn('invocar("cancelar")', js)
        self.assertNotIn("fetch(", js)
        self.assertNotIn("innerHTML", js)
        self.assertIn("/cancelar", bridge.POST_METODOS)


if __name__ == "__main__":
    unittest.main()
