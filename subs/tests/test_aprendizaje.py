"""Tests de correcciones automáticas aprendidas / deterministas."""

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT.parent / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

spec = importlib.util.spec_from_file_location("aprendizaje", APP / "aprendizaje.py")
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)


def pal(texto, ini, fin):
    return [texto, ini, fin, None]


class GramaticaTests(unittest.TestCase):
    def test_al_la_se_vuelve_a_la(self):
        out = ap.corregir_gramatica_basica([pal("al", 1.0, 1.1), pal("la", 1.1, 1.2)])
        self.assertEqual([p[0] for p in out], ["a", "la"])

    def test_al_disco_no_se_toca(self):
        out = ap.corregir_gramatica_basica(
            [pal("al", 1.0, 1.1), pal("disco", 1.1, 1.2)]
        )
        self.assertEqual([p[0] for p in out], ["al", "disco"])

    def test_no_cambia_tiempos(self):
        original = [pal("al", 1.0, 1.1), pal("las", 1.1, 1.25)]
        out = ap.corregir_gramatica_basica(original)
        self.assertEqual([(p[1], p[2]) for p in out], [(1.0, 1.1), (1.1, 1.25)])


class FrameTests(unittest.TestCase):
    def test_cuantiza_a_30_fps(self):
        out = ap.cuantizar_a_frames([pal("esto", 0.34, 0.48)], 30, 1, 1471)
        self.assertAlmostEqual(out[0][1], 10 / 30)
        self.assertAlmostEqual(out[0][2], 14 / 30)

    def test_recorta_al_fin_de_la_timeline(self):
        out = ap.cuantizar_a_frames([pal("fin", 48.9, 49.26)], 30, 1, 1471)
        self.assertLessEqual(out[0][2], 1470 / 30 + 1e-9)

    def test_mantiene_monotonia(self):
        out = ap.cuantizar_a_frames(
            [pal("b", 2.0, 2.1), pal("a", 1.5, 1.8)], 30, 1, 1471
        )
        self.assertLessEqual(out[0][2], out[1][1] + 1e-9)


class ReemplazosTests(unittest.TestCase):
    def test_aprende_solo_pares_repetidos_y_similares(self):
        pares = [("cuente", "cueste"), ("cuente", "cueste"), ("cuente", "cueste")]
        self.assertEqual(ap.aprender_de_pares(pares)[0][:3], ["cuente", "cueste", 3])
        self.assertEqual(ap.aprender_de_pares([("cuente", "cueste")]), [])

    def test_no_aprende_numeros_ni_claquetas(self):
        self.assertEqual(ap.aprender_de_pares([("33", "55")] * 3), [])
        self.assertEqual(ap.aprender_de_pares([("corte", "seguimos")] * 3), [])

    def test_aplica_respetando_tiempos_y_mayusculas(self):
        out = ap.aplicar_reemplazos(
            [pal("Cuente", 1.0, 1.2)], [["cuente", "cueste", 3, 0.83]]
        )
        self.assertEqual(out[0][0], "Cueste")
        self.assertEqual((out[0][1], out[0][2]), (1.0, 1.2))

    def test_fusiona_reglas_sin_duplicar(self):
        actual = [["cuente", "cueste", 2, 0.83]]
        nuevas = [["cuente", "cueste", 1, 0.83], ["agenda", "gente", 2, 0.6]]
        out = ap.fusionar_reglas(actual, nuevas)
        self.assertEqual(next(r[2] for r in out if r[0] == "cuente"), 3)


class SelectorUITests(unittest.TestCase):
    def test_modo_inteligente_no_se_degrada_a_1(self):
        spec_ui = importlib.util.spec_from_file_location(
            "subtitulos_ui", APP / "subtitulos_ui.py"
        )
        ui = importlib.util.module_from_spec(spec_ui)
        spec_ui.loader.exec_module(ui)
        self.assertEqual(ui.SubtitulosApp._palabras_cue_val("4"), 4)
        self.assertEqual(ui.SubtitulosApp._palabras_cue_val("7"), 1)


if __name__ == "__main__":
    unittest.main()
