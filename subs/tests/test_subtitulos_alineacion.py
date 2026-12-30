import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP = ROOT.parent / "app"
SOURCE = (APP / "subtitulos.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def load_function(name):
    for node in TREE.body:
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            ns = {"math": __import__("math")}
            exec(
                compile(
                    ast.Module(body=[node], type_ignores=[]),
                    str(APP / "subtitulos.py"),
                    "exec",
                ),
                ns,
            )
            return ns[name]
    raise AssertionError(f"No se encontró {name}")


class AlineacionTests(unittest.TestCase):
    def test_factor_tempo_seguro_para_factor_normal_y_extremo(self):
        factor = load_function("_factor_tempo_seguro")
        self.assertEqual(factor(1.2), "atempo=0.833333333")
        self.assertIn("atempo=0.5", factor(3.0))

    def test_armar_bloques_sanea_timestamps_invertidos(self):
        # Extrae también las dependencias puras necesarias de forma controlada.
        ns = {
            "_PUNT_FINAL": ",.;:!?…",
            "_COMILLAS_PARES": {
                "“": "”",
                "‘": "’",
                '"': '"',
                "'": "'",
                "«": "»",
                "‹": "›",
            },
        }
        for name in (
            "limpiar_puntuacion_final",
            "_envolver_comillas",
            "_clip_de_intervalo",
        ):
            for node in TREE.body:
                if isinstance(node, ast.FunctionDef) and node.name == name:
                    exec(
                        compile(
                            ast.Module(body=[node], type_ignores=[]),
                            str(APP / "subtitulos.py"),
                            "exec",
                        ),
                        ns,
                    )
        fn_node = next(
            n
            for n in TREE.body
            if isinstance(n, ast.FunctionDef) and n.name == "armar_bloques"
        )
        exec(
            compile(
                ast.Module(body=[fn_node], type_ignores=[]),
                str(APP / "subtitulos.py"),
                "exec",
            ),
            ns,
        )
        result = ns["armar_bloques"]([["uno", 2.0, 2.4, None], ["dos", 2.2, 2.8, None]])
        self.assertEqual(len(result), 2)
        self.assertGreaterEqual(result[1][1], result[0][2])

    def _retime_functions(self):
        ns = {"math": __import__("math")}
        required = (
            "_factor_velocidad_item",
            "_mapear_intervalo_audio",
            "_filtro_tempo_retime",
        )
        for name in required:
            node = next(
                n
                for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            exec(
                compile(
                    ast.Module(body=[node], type_ignores=[]),
                    str(APP / "subtitulos.py"),
                    "exec",
                ),
                ns,
            )
        return ns

    def test_retime_110_mapea_audio_fuente_a_tiempo_de_timeline(self):
        class Item:
            def GetStart(self):
                return 100

            def GetEnd(self):
                return 400

            def GetSpeed(self):
                return {"Percentage": 110.0, "PitchCorrection": True}

            def GetSourceStartTime(self):
                return 20.0

            def GetSourceEndTime(self):
                return 31.0

        ns = self._retime_functions()
        seek, source_dur, timeline_dur, speed, reverse = ns["_mapear_intervalo_audio"](
            Item(), 160, 220, 30.0
        )
        self.assertAlmostEqual(speed, 1.1)
        self.assertAlmostEqual(seek, 22.2)
        self.assertAlmostEqual(source_dur, 2.2)
        self.assertAlmostEqual(timeline_dur, 2.0)
        self.assertFalse(reverse)
        self.assertEqual(ns["_filtro_tempo_retime"](speed), "atempo=1.100000000")

    def test_retime_1x_no_cambia_el_mapa(self):
        class Item:
            def GetStart(self):
                return 30

            def GetEnd(self):
                return 150

            def GetSpeed(self):
                return {"Percentage": 100.0}

            def GetSourceStartTime(self):
                return 7.0

            def GetSourceEndTime(self):
                return 11.0

        ns = self._retime_functions()
        seek, source_dur, timeline_dur, speed, reverse = ns["_mapear_intervalo_audio"](
            Item(), 60, 90, 30.0
        )
        self.assertEqual(speed, 1.0)
        self.assertEqual((seek, source_dur, timeline_dur), (8.0, 1.0, 1.0))
        self.assertFalse(reverse)
        self.assertEqual(ns["_filtro_tempo_retime"](speed), "")

    def test_retime_inverso_usa_intervalo_fuente_y_reversa(self):
        class Item:
            def GetStart(self):
                return 100

            def GetEnd(self):
                return 400

            def GetSpeed(self):
                return {"Percentage": 110.0}

            def GetSourceStartTime(self):
                return 31.0

            def GetSourceEndTime(self):
                return 20.0

        ns = self._retime_functions()
        seek, source_dur, timeline_dur, speed, reverse = ns["_mapear_intervalo_audio"](
            Item(), 160, 220, 30.0
        )
        self.assertTrue(reverse)
        self.assertAlmostEqual(seek, 26.6)
        self.assertAlmostEqual(source_dur, 2.2)
        self.assertEqual(
            ns["_filtro_tempo_retime"](speed, reverse), "areverse,atempo=1.100000000"
        )


class TextoDelAudioTests(unittest.TestCase):
    """El guion no debe inventar palabras mudas ni borrar audio real."""

    @classmethod
    def setUpClass(cls):
        import difflib
        import gzip
        import os
        import re
        import unicodedata

        ns = {
            "__file__": str(APP / "subtitulos.py"),
            "difflib": difflib,
            "gzip": gzip,
            "os": os,
            "re": re,
            "unicodedata": unicodedata,
            "_VOCAB_ES": None,
            "_VOCAB_ES_AVISO": False,
            "_log": lambda *a, **k: None,
        }
        funciones = {
            "norm",
            "_vocab_es",
            "_palabra_es",
            "_texto_final",
            "_quitar_duplicados",
            "_piezas_texto",
            "_expandir_palabras",
            "_repartir_tiempos",
            "_es_ruido",
            "_repeticion_de_toma",
            "_parecido",
            "_corregir_conservador",
            "_bloques_confiables",
            "_opcodes_de_bloques",
            "corregir",
        }
        for node in TREE.body:
            ejecutable = None
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in ("_CLAQUETAS", "_ENLACES")
                for t in node.targets
            ):
                ejecutable = node
            elif isinstance(node, ast.FunctionDef) and node.name in funciones:
                ejecutable = node
            if ejecutable is not None:
                exec(
                    compile(
                        ast.Module(body=[ejecutable], type_ignores=[]),
                        str(APP / "subtitulos.py"),
                        "exec",
                    ),
                    ns,
                )
        cls.ns = ns

    def _texto(self, guion_tokens, hablado):
        palabras = [
            [w, round(i * 0.4, 2), round(i * 0.4 + 0.3, 2)]
            for i, w in enumerate(hablado.split())
        ]
        salida = self.ns["corregir"](palabras, guion_tokens)
        return " ".join(r[0] for r in salida)

    @staticmethod
    def _toks(texto):
        return [(w, None) for w in texto.split()]

    def test_no_agrega_palabras_del_guion_que_no_se_dijeron(self):
        texto = self._texto(
            self._toks("Voy a compartir esta canción contigo ahora"),
            "Voy a mostrar esta canción",
        )
        self.assertEqual(texto, "Voy a mostrar esta canción")
        self.assertNotIn("compartir", texto)
        self.assertNotIn("contigo", texto)

    def test_no_borra_palabras_improvisadas_en_el_audio(self):
        texto = self._texto(
            self._toks("Voy a compartir esta canción"),
            "Voy a mostrar esta canción de verdad",
        )
        self.assertEqual(texto, "Voy a mostrar esta canción de verdad")

    def test_sustitucion_uno_a_uno_respeta_la_palabra_real(self):
        texto = self._texto(
            self._toks("Voy a compartir esta canción"),
            "Voy a mostrar esta canción",
        )
        self.assertEqual(texto, "Voy a mostrar esta canción")

    def test_numero_pegado_en_el_audio_se_separa_desde_el_guion(self):
        texto = self._texto(self._toks("cumplió 55"), "cumplió55")
        self.assertEqual(texto, "cumplió 55")

    def test_numero_distinto_dicho_en_el_audio_gana_al_guion(self):
        self.assertEqual(self.ns["_texto_final"](["33"], ["55"]), "33")

    def test_claqueta_oida_no_se_reescribe_con_el_guion(self):
        self.assertEqual(self.ns["_texto_final"](["corte"], ["seguimos"]), "corte")

    def test_nombre_del_guion_corrige_el_garble_del_asr(self):
        texto = self._texto([("Milne", 1), ("era", None)], "maunt era")
        self.assertEqual(texto, "Milne era")
        texto = self._texto([("Farm", 1)], "form")
        self.assertEqual(texto, "Farm")

    def test_palabra_real_del_audio_gana_aunque_el_guion_diga_otra(self):
        texto = self._texto(self._toks("pileta"), "piscina")
        self.assertEqual(texto, "piscina")

    def test_enlace_improvisado_tambien_gana_al_guion(self):
        texto = self._texto(self._toks("Muy bien"), "bien bien")
        self.assertNotIn("Muy", texto)
        self.assertIn("bien", texto)


if __name__ == "__main__":
    unittest.main()
