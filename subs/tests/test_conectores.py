"""Tests del motor de unión inteligente de conectores (modo 4)."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT.parent / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

spec = importlib.util.spec_from_file_location("conectores", APP / "conectores.py")
co = importlib.util.module_from_spec(spec)
spec.loader.exec_module(co)


def pal(texto, ini, fin, grupo=None):
    return [texto, ini, fin, grupo]


class NormalizacionTests(unittest.TestCase):
    def test_limpia_etiquetas_tildes_y_puntuacion(self):
        self.assertEqual(co.normalizar_token("<b>¿Dónde?</b>"), "donde")
        self.assertEqual(co.normalizar_token("*en*"), "en")

    def test_tokens_de_cue(self):
        self.assertEqual(co.tokens_de("<b>de la</b>"), ["de", "la"])

    def test_conector_base_y_dinamico(self):
        self.assertTrue(co.es_conector("LA"))
        self.assertTrue(co.es_conector("porque"))
        self.assertFalse(co.es_conector("guitarra"))
        self.assertTrue(co.es_conector("guitarra", {"guitarra"}))


class UnionTests(unittest.TestCase):
    def test_unde_par_de_conectores(self):
        grupos = co.unir_conectores([pal("de", 0.0, 0.12), pal("la", 0.12, 0.32)])
        self.assertEqual(len(grupos), 1)
        self.assertEqual([g[0] for g in grupos[0]], ["de", "la"])

    def test_unde_trio_frecuente(self):
        palabras = [
            pal("en", 0.0, 0.1),
            pal("la", 0.1, 0.2),
            pal("que", 0.2, 0.4),
        ]
        self.assertEqual(len(co.unir_conectores(palabras)), 1)

    def test_no_unen_cuatro_palabras(self):
        palabras = [
            pal(x, i * 0.1, i * 0.1 + 0.08) for i, x in enumerate("de la y en".split())
        ]
        grupos = co.unir_conectores(palabras)
        self.assertEqual([len(g) for g in grupos], [3, 1])

    def test_no_unen_tras_punto(self):
        grupos = co.unir_conectores(
            [pal("bien.", 0.0, 0.2), pal("de", 0.2, 0.3), pal("la", 0.3, 0.45)]
        )
        self.assertEqual([g[0][0] for g in grupos], ["bien.", "de"])

    def test_no_unen_con_silencio_real(self):
        grupos = co.unir_conectores([pal("de", 0.0, 0.1), pal("la", 1.0, 1.2)])
        self.assertEqual(len(grupos), 2)

    def test_no_unen_cambio_de_hablante(self):
        grupos = co.unir_conectores(
            [pal("de", 0.0, 0.1, "A"), pal("la", 0.1, 0.2, "B")]
        )
        self.assertEqual(len(grupos), 2)

    def test_no_unen_demasiado_largo(self):
        grupos = co.unir_conectores([pal("de", 0.0, 0.65), pal("la", 0.65, 0.9)])
        self.assertEqual(len(grupos), 2)

    def test_sin_conector_no_se_unen(self):
        grupos = co.unir_conectores(
            [pal("guitarra", 0.0, 0.12), pal("batería", 0.12, 0.3)]
        )
        self.assertEqual(len(grupos), 2)


class DiccionarioTests(unittest.TestCase):
    def test_aprende_conectores_de_srts(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "corregido.srt"
            ruta.write_text(
                "1\n00:00:00,000 --> 00:00:00,150\n<b>de</b>\n\n"
                "2\n00:00:00,150 --> 00:00:00,300\n<b>de</b>\n\n"
                "3\n00:00:00,300 --> 00:00:00,450\n<b>de</b>\n\n"
                "4\n00:00:00,450 --> 00:00:00,600\n<b>la</b>\n\n",
                encoding="utf-8",
            )
            dic = co.diccionario_dinamico([ruta], min_apariciones=3)
            self.assertIn("de", dic)
            self.assertNotIn("la", dic)

    def test_construir_sin_disco_devuelve_la_base(self):
        dic = co.construir_diccionario(dinamico=False, usar_cache=False)
        self.assertIn("que", dic)
        self.assertNotIn("guitarra", dic)


if __name__ == "__main__":
    unittest.main()
