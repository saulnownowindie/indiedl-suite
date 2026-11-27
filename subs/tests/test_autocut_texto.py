"""El SRT de autocut debe contener solo palabras oídas en la toma elegida."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.autocut import pipeline  # noqa: E402


GUION = """1
00:00:00,000 --> 00:00:06,000
Voy a compartir esta canción contigo ahora.

2
00:00:06,000 --> 00:00:08,000
Sí.
"""

HABLADO = "Voy a mostrar esta canción"


def _words(texto):
    salida = []
    for i, w in enumerate(texto.split()):
        ini = round(i * 0.5, 3)
        salida.append({"w": w, "s": ini, "e": round(ini + 0.4, 3)})
    return salida


class AutocutTextoTests(unittest.TestCase):
    def test_srt_no_inventa_palabras_del_guion(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "guion.srt").write_text(GUION, encoding="utf-8")
            (d / "words.json").write_text(json.dumps(_words(HABLADO)), encoding="utf-8")
            pipeline.run(
                None,
                d / "words.json",
                d / "guion.srt",
                d / "salida",
            )
            srt = (d / "salida" / "cortes.srt").read_text(encoding="utf-8")
            srt = srt.lower()
            for proyectada in ("compartir", "contigo", "ahora", "sí"):
                self.assertNotIn(proyectada, srt, "El SRT inventó '%s'" % proyectada)
            self.assertIn("mostrar", srt)
            self.assertIn("canci\xf3n", srt)

    def test_texto_oido_respeta_palabras_reales_y_corrige_garble(self):
        texto_oido = pipeline._texto_oido
        # Palabra real del audio: gana aunque el guion diga otra cosa.
        self.assertEqual(texto_oido("piscina", "pileta"), "piscina")
        # Nombre propio y número: el guion corrige la forma.
        self.assertEqual(texto_oido("maunt", "Milne"), "Milne")
        self.assertEqual(texto_oido("55", "55"), "55")
        # Misma palabra normalizada: se toma la ortografía del guion.
        self.assertEqual(texto_oido("cancion", "canción"), "canción")


if __name__ == "__main__":
    unittest.main()
