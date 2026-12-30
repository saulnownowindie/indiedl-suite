"""Tests del forced alignment MMS (port de tmoroney/auto-subs).

Se prueban las piezas puras sin cargar el modelo. El modelo real se validó
aparte contra el SRT corregido de 'ciudad mansa' (MAE de inicio 0,097 s).
"""

import importlib.util
import unittest
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent / "app"
import sys

sys.path.insert(0, str(APP))
import forzar_alineacion as fa  # noqa: E402

VOCAB = {chr(ord("a") + i): i for i in range(26)}
VOCAB.update({"'": 26, "<blank>": 27, "<pad>": 28, "</s>": 29, "<unk>": 30, "x": 30})
STAR = len(VOCAB)


def emisiones(secuencia, clases=3):
    e = np.full((len(secuencia), clases), -8.0, dtype=np.float32)
    for f, etiqueta in enumerate(secuencia):
        e[f, etiqueta] = 0.0
    return e - np.log(np.sum(np.exp(e), axis=1, keepdims=True))


class ForcedAlignmentTests(unittest.TestCase):
    def test_normalizar_palabra_quita_tildes_y_mapea_fuera_de_vocab(self):
        self.assertEqual(
            fa.normalizar_palabra("Estábamos", VOCAB, STAR),
            [VOCAB[c] for c in "estabamos"],
        )
        self.assertEqual(
            fa.normalizar_palabra("día's!", VOCAB, STAR),
            [VOCAB["d"], VOCAB["i"], VOCAB["a"], VOCAB["'"], VOCAB["s"]],
        )
        self.assertEqual(fa.normalizar_palabra("2", VOCAB, STAR), [STAR])

    def test_preparar_texto_pone_star_delante_de_cada_palabra(self):
        targets, rangos, _ = fa.preparar_texto(["la", "casa"], VOCAB, STAR)
        self.assertEqual(
            targets,
            [
                STAR,
                VOCAB["l"],
                VOCAB["a"],
                STAR,
                VOCAB["c"],
                VOCAB["a"],
                VOCAB["s"],
                VOCAB["a"],
            ],
        )
        # El star es separador: queda fuera del rango de cada palabra.
        self.assertEqual(rangos, [(1, 3), (4, 8)])

    def test_forced_align_ruta_simple(self):
        etiquetas, _ = fa.forced_align(emisiones([0, 0, 1, 0, 2, 2]), [1, 2], 0)
        self.assertEqual(etiquetas.tolist(), [0, 0, 1, 0, 2, 2])
        segmentos = fa.merge_repeats(etiquetas, np.ones(len(etiquetas)))
        self.assertEqual(
            [s for s in fa.get_spans([1, 2], segmentos, 0)],
            [(2, 3, 1.0), (3, 6, 1.0)],
        )

    def test_primer_y_ultima_palabra_no_se_estiran_hasta_limites(self):
        # Silencio, palabra, silencio, palabra, silencio. La primera no
        # debe arrancar en 0 ni la última terminar en el fin del audio.
        secuencia = [0] * 5 + [1] * 2 + [0] * 5 + [2] * 2 + [0] * 5
        etiquetas, _ = fa.forced_align(emisiones(secuencia), [1, 2], 0)
        segmentos = fa.merge_repeats(etiquetas, np.ones(len(etiquetas)))
        spans = fa.get_spans([1, 2], segmentos, 0)
        self.assertGreater(spans[0][0], 0)
        self.assertLess(spans[0][0], 8)
        self.assertLess(spans[1][1], len(secuencia))
        self.assertGreater(spans[1][1], len(secuencia) - 8)

    def test_forced_align_con_repeticiones_adyacentes(self):
        etiquetas, _ = fa.forced_align(emisiones([1, 0, 1, 1, 0, 0]), [1, 1], 0)
        self.assertEqual(etiquetas.tolist(), [1, 0, 1, 1, 0, 0])

    def test_forced_align_rechaza_frames_insuficientes(self):
        with self.assertRaises(ValueError):
            fa.forced_align(emisiones([1, 0]), [1, 1], 0)

    def test_generar_emisiones_cabeza_y_cola(self):
        class Sesion:
            def get_outputs(self):
                return [type("O", (), {"name": "logits"})()]

            def run(self, names, feeds):
                n = feeds["input_values"].shape[1] // fa.RATIO
                return [np.zeros((1, n, fa.CLASES), dtype=np.float32)]

        emisiones = fa.generar_emisiones(
            np.zeros(fa.WINDOW_SAMPLES * 2 + 1000), Sesion()
        )
        self.assertEqual(emisiones.shape[1], fa.CLASES + 1)
        self.assertGreater(emisiones.shape[0], 2 * fa.WINDOW_SAMPLES / fa.RATIO - 10)
        self.assertLess(emisiones.shape[0], 2 * fa.WINDOW_SAMPLES / fa.RATIO + 10)

    def test_muestras_de_segs_conserva_muestras_negativas(self):
        x = np.array([0.5, -0.5, 0.25, -0.25], dtype=np.float32)
        salida = fa.muestras_de_segs([("voz.wav", 0.0)], lambda _: x)
        np.testing.assert_allclose(salida, x)

    def test_modelo_disponible_falso_si_falta(self):
        self.assertFalse(fa.modelo_disponible(Path("/tmp/opencode/no-existe-modelo")))

    def test_falla_seguro_sin_modelo(self):
        palabras = [["hola", 0.0, 0.3, None]]
        salida, info = fa.alinear_palabras(
            palabras, np.zeros(16000), ruta_modelo="/no/existe"
        )
        self.assertIsNone(salida)
        self.assertIn("falta el modelo", info)
        self.assertEqual(palabras, [["hola", 0.0, 0.3, None]])

    def test_normalizar_muestras_centra_y_escala(self):
        x = np.array([1000, 2000, 3000, 4000, 5000], dtype=np.float32)
        y = fa.normalizar_muestras(x)
        self.assertAlmostEqual(float(np.mean(y)), 0.0, places=6)
        self.assertAlmostEqual(float(np.var(y)), 1.0, delta=1e-3)


if __name__ == "__main__":
    unittest.main()
