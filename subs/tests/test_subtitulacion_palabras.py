"""Tests de las opciones nuevas de subtitulación original.

- 1 / 2 / 3 palabras por cue en la pista original.
- Calibración con offset + deriva lineal.
- Cálculo de la deriva al comparar SRTs.
"""

import ast
import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP = ROOT.parent / "app"
SOURCE = (APP / "subtitulos.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def load_funcs(nombres, extra=None):
    """Carga funciones puras de subtitulos.py con un namespace controlado."""
    ns = dict(extra or {})
    for nombre in nombres:
        nodo = next(
            n
            for n in TREE.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == nombre
        )
        exec(
            compile(
                ast.Module(body=[nodo], type_ignores=[]),
                str(APP / "subtitulos.py"),
                "exec",
            ),
            ns,
        )
    return ns


BLOQUES_NS = load_funcs(
    (
        "limpiar_puntuacion_final",
        "_envolver_comillas",
        "_clip_de_intervalo",
        "_es_palabra_corta",
        "_agrupar_por_n",
        "_estirar_cues_minimo",
        "_duracion_objetivo",
        "_ajustar_duracion_minima",
        "armar_bloques",
    ),
    {
        "_PUNT_FINAL": ",.;:!?…",
        "_COMILLAS_PARES": {"“": "”", "‘": "’", '"': '"', "'": "'", "«": "»", "‹": "›"},
        "MAX_PAUSA_GRUPO_S": 0.8,
        "MAX_DUR_GRUPO_S": 3.0,
        "PALABRAS_POR_CUE_VALIDOS": (1, 2, 3, 4),
    },
)


def palabras(n, inicio=0.0, paso=0.3, dur=0.22):
    """N palabras consecutivas con tiempos crecientes."""
    out = []
    for i in range(n):
        s = inicio + i * paso
        out.append([f"p{i + 1}", s, s + dur, None])
    return out


class PalabrasPorCueTests(unittest.TestCase):
    def test_modo_1_mantiene_una_palabra_por_cue(self):
        bloques = BLOQUES_NS["armar_bloques"](palabras(5), 1)
        self.assertEqual(len(bloques), 5)
        self.assertEqual([b[0] for b in bloques], [f"p{i}" for i in range(1, 6)])

    def test_modo_2_agrupa_de_dos_y_no_deja_huerfano(self):
        bloques = BLOQUES_NS["armar_bloques"](palabras(5), 2)
        self.assertEqual(len(bloques), 2)
        self.assertEqual(bloques[0][0], "p1 p2")
        self.assertEqual(bloques[1][0], "p3 p4 p5")

    def test_modo_3_agrupa_de_tres_y_no_deja_huerfano(self):
        bloques = BLOQUES_NS["armar_bloques"](palabras(7), 3)
        self.assertEqual(len(bloques), 2)
        self.assertEqual(bloques[0][0], "p1 p2 p3")
        self.assertEqual(bloques[1][0], "p4 p5 p6 p7")

    def test_pausa_larga_corta_el_grupo_y_no_se_repega(self):
        pal = palabras(3)
        pal[2][1] = 5.0
        pal[2][2] = 5.2
        bloques = BLOQUES_NS["armar_bloques"](pal, 3)
        self.assertEqual(len(bloques), 2)
        self.assertEqual(bloques[0][0], "p1 p2")
        self.assertEqual(bloques[1][0], "p3")

    def test_grupos_no_se_solapan(self):
        bloques = BLOQUES_NS["armar_bloques"](palabras(9), 2)
        for anterior, siguiente in zip(bloques, bloques[1:]):
            self.assertGreaterEqual(siguiente[1], anterior[2] - 1e-6)

    def test_modo_4_une_conectores_sin_comillas(self):
        if str(APP) not in sys.path:
            sys.path.insert(0, str(APP))
        import conectores

        pal = [
            ["de", 0.0, 0.1, None],
            ["la", 0.1, 0.25, None],
            ["guitarra", 0.25, 0.5, None],
        ]
        dic = conectores.construir_diccionario(dinamico=False, usar_cache=False)
        bloques = BLOQUES_NS["armar_bloques"](pal, 4, 0.0, dic)
        self.assertEqual([b[0] for b in bloques], ["de la guitarra"])
        self.assertFalse(any("“" in b[0] for b in bloques))


class CalibracionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.aplicar = staticmethod(
            load_funcs(("aplicar_calibracion",))["aplicar_calibracion"]
        )

    def test_offset_constante(self):
        pal = [["a", 1.0, 1.2, None], ["b", 2.0, 2.2, None]]
        out = self.aplicar(pal, 0.35, 0.0)
        self.assertAlmostEqual(out[0][1], 1.35)
        self.assertAlmostEqual(out[1][1], 2.35)

    def test_deriva_crece_hasta_el_final(self):
        pal = [["a", 0.0, 0.2, None], ["b", 10.0, 10.2, None], ["c", 20.0, 20.2, None]]
        out = self.aplicar(pal, 0.35, 0.55)
        # t_ref es el FIN de la última palabra (20.2), no su inicio.
        self.assertAlmostEqual(out[0][1], 0.35, places=3)
        self.assertAlmostEqual(out[1][1], 10 + 0.35 + 0.55 * 10 / 20.2, places=3)
        self.assertAlmostEqual(out[2][1], 20 + 0.35 + 0.55 * 20 / 20.2, places=3)
        # No altera la duración de cada palabra.
        for original, corregido in zip(pal, out):
            self.assertAlmostEqual(
                corregido[2] - corregido[1], original[2] - original[1]
            )

    def test_sin_calibracion_no_toca_la_lista(self):
        pal = [["a", 1.0, 1.2, None]]
        self.assertIs(self.aplicar(pal, 0.0, 0.0), pal)


class DerivaComparacionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ruta = APP / "comparar_srt.py"
        spec = importlib.util.spec_from_file_location("comparar_srt_test", ruta)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
        cls.modulo = modulo

    def test_deriva_por_regresion_lineal(self):
        # El generado empieza 0.35 s atrasado y termina 0.90 s atrasado.
        muestras = (
            (0.0, -0.35),
            (5.0, -0.4875),
            (10.0, -0.625),
            (15.0, -0.7625),
            (20.0, -0.90),
        )
        ref, hip, ops = [], [], []
        for i, (t, d) in enumerate(muestras):
            ref.append({"w": "x", "start": t, "end": t + 0.2, "dur": 0.2, "cue": 1})
            hip.append(
                {"w": "x", "start": t + d, "end": t + d + 0.2, "dur": 0.2, "cue": 1}
            )
            ops.append(("igual", i, i))
        stats = self.modulo._estadisticas_tiempo(ref, hip, ops)
        self.assertAlmostEqual(stats["offset_lineal_s"], 0.35, places=3)
        self.assertAlmostEqual(stats["deriva_s"], 0.55, places=3)

    def test_sin_pares_no_hay_deriva(self):
        stats = self.modulo._estadisticas_tiempo([], [], [])
        self.assertEqual(stats["deriva_s"], 0.0)


class ConfigYOpcionesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        import math
        import os
        import tempfile

        ns = {
            "os": os,
            "json": json,
            "math": math,
            "CONFIG_FILE": os.path.join(
                tempfile.gettempdir(),
                "subs_now_config_inexistente_para_tests.json",
            ),
            "SOLO": "(SRT como pista de subtítulos)",
            "IDIOMAS_VALIDOS": ("auto", "es", "en"),
            "NOMBRES_IDIOMA": ("es", "en"),
            "ESTILOS_TRAD": ("palabras", "frases"),
            "PALABRAS_POR_CUE_VALIDOS": (1, 2, 3, 4),
            "_motor_usado": "Whisper (faster-whisper)",
        }
        for nombre in ("cargar_config", "_calibracion_motor", "_offset_motor"):
            nodo = next(
                n
                for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == nombre
            )
            exec(
                compile(
                    ast.Module(body=[nodo], type_ignores=[]),
                    str(APP / "subtitulos.py"),
                    "exec",
                ),
                ns,
            )
        cls.ns = ns

    def _config(self, **datos):
        import json

        ruta = self.ns["CONFIG_FILE"]
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f)
        try:
            return self.ns["cargar_config"]()
        finally:
            import os

            os.unlink(ruta)

    def test_palabras_por_cue_valida_y_hace_default(self):
        self.assertEqual(self._config(palabras_por_cue=3)["palabras_por_cue"], 3)
        self.assertEqual(self._config(palabras_por_cue=9)["palabras_por_cue"], 1)
        self.assertEqual(self._config(palabras_por_cue="x")["palabras_por_cue"], 1)
        self.assertEqual(self._config()["palabras_por_cue"], 1)

    def test_clamps_de_offset_y_deriva(self):
        cfg = self._config(
            offset_whisper_s=9.0,
            deriva_whisper_s=-99.0,
            offset_parakeet_s=float("nan"),
            deriva_parakeet_s="mal",
        )
        self.assertEqual(cfg["offset_whisper_s"], 2.0)
        self.assertEqual(cfg["deriva_whisper_s"], -5.0)
        self.assertEqual(cfg["offset_parakeet_s"], 0.0)
        self.assertEqual(cfg["deriva_parakeet_s"], 0.0)

    def test_calibracion_usa_el_motor_real_no_la_preferencia(self):
        cfg = {
            "usar_parakeet": True,
            "offset_whisper_s": 0.365,
            "deriva_whisper_s": 0.504,
            "offset_parakeet_s": 0.9,
            "deriva_parakeet_s": 0.7,
        }
        self.ns["_motor_usado"] = "Whisper (faster-whisper)"
        off, der, coe, cod = self.ns["_calibracion_motor"](cfg)
        self.assertEqual(
            (off, der, coe, cod), (0.365, 0.504, "offset_whisper_s", "deriva_whisper_s")
        )
        self.assertEqual(self.ns["_offset_motor"](cfg), (0.365, "offset_whisper_s"))
        self.ns["_motor_usado"] = "Parakeet (falló; whisper)"
        off, der, _, _ = self.ns["_calibracion_motor"](cfg)
        self.assertEqual((off, der), (0.9, 0.7))

    def test_modo_1_no_agrupa_ni_pone_comillas(self):
        pal = [
            ["uno", 0.0, 0.3, "juan"],
            ["dos", 0.3, 0.6, "juan"],
            ["tres", 0.7, 1.0, None],
        ]
        bloques = BLOQUES_NS["armar_bloques"](pal, 1)
        self.assertEqual([b[0] for b in bloques], ["uno", "dos", "tres"])
        self.assertFalse(any("“" in b[0] or "”" in b[0] for b in bloques))

    def test_corte_por_duracion_maxima(self):
        # Tres palabras muy largas: aunque quepan en un grupo de 3, se corta.
        pal = [
            ["uno", 0.0, 1.5, None],
            ["dos", 1.6, 3.1, None],
            ["tres", 3.2, 4.5, None],
        ]
        bloques = BLOQUES_NS["armar_bloques"](pal, 3)
        self.assertGreaterEqual(len(bloques), 2)

    def test_offset_negativo_no_cambia_duraciones(self):
        aplicar = load_funcs(("aplicar_calibracion",))["aplicar_calibracion"]
        pal = [["a", 0.1, 0.5, None]]
        out = aplicar(pal, -2.0, 0.0)
        self.assertEqual(out[0][1], 0.0)
        self.assertAlmostEqual(out[0][2] - out[0][1], 0.4)

    def test_cambiar_de_motor_no_pierde_la_calibracion_del_otro(self):
        import importlib.util

        ruta = APP / "subtitulos_ui.py"
        spec = importlib.util.spec_from_file_location("ui_test", ruta)
        ui = importlib.util.module_from_spec(spec)
        if str(APP) not in sys.path:
            sys.path.insert(0, str(APP))
        spec.loader.exec_module(ui)
        App = ui.SubtitulosApp

        class Var:
            def __init__(self, valor):
                self.valor = valor

            def get(self):
                return self.valor

        class Falso:
            v_parakeet = Var(True)  # motor activo: Parakeet
            v_offset = Var("0.2")
            v_deriva = Var("0.1")
            cfg = {
                "offset_parakeet_s": 0.2,
                "deriva_parakeet_s": 0.1,
                "offset_whisper_s": 0.9,
                "deriva_whisper_s": 0.55,
            }
            _claves_calibracion = App._claves_calibracion
            _vals_calibracion = App._vals_calibracion

        vals = Falso()._vals_calibracion()
        self.assertEqual(vals["offset_whisper_s"], 0.9)
        self.assertEqual(vals["deriva_whisper_s"], 0.55)
        self.assertEqual(vals["offset_parakeet_s"], 0.2)


class DuracionMinimaTests(unittest.TestCase):
    def test_estira_hacia_el_hueco_posterior(self):
        estirar = BLOQUES_NS["_estirar_cues_minimo"]
        bl = [["uno", 1.0, 1.2, None], ["dos", 2.0, 2.3, None]]
        out = estirar(bl, 0.6)
        self.assertAlmostEqual(out[0][1], 1.0)
        self.assertAlmostEqual(out[0][2], 1.6)
        self.assertLess(out[0][2], out[1][1])  # sin solape

    def test_no_estira_hacia_atras(self):
        estirar = BLOQUES_NS["_estirar_cues_minimo"]
        bl = [["uno", 0.0, 0.2, None], ["dos", 0.25, 0.45, None]]
        out = estirar(bl, 0.6)
        self.assertAlmostEqual(out[0][1], 0.0)
        self.assertAlmostEqual(out[1][1], 0.25)  # nunca empieza antes del audio
        self.assertAlmostEqual(out[0][2], 0.23)
        self.assertAlmostEqual(out[1][2], 0.45)  # sin hueco siguiente, no inventa

    def test_sin_hueco_no_fuerza_solape(self):
        estirar = BLOQUES_NS["_estirar_cues_minimo"]
        bl = [["uno", 0.0, 0.2, None], ["dos", 0.2, 0.4, None]]
        out = estirar(bl, 2.0)
        self.assertLessEqual(out[0][2], out[1][1])
        self.assertLessEqual(out[1][1], out[1][2])

    def test_cero_desactiva_y_ultimo_cue_no_inventa_tiempo(self):
        estirar = BLOQUES_NS["_estirar_cues_minimo"]
        bl = [["uno", 0.0, 0.1, None]]
        self.assertEqual(estirar(bl, 0.0), bl)
        self.assertAlmostEqual(estirar(bl, 0.5)[0][2], 0.1)
        self.assertAlmostEqual(
            estirar(bl, 0.5, limites=[[0.0, 0.4]])[0][2], 0.4
        )

    def test_armar_bloques_pasa_la_duracion_minima(self):
        armar = BLOQUES_NS["armar_bloques"]
        pal = [
            ["uno", 0.0, 0.15, None],
            ["dos", 2.0, 2.15, None],
        ]
        sin = armar(pal, 1, 0.0)
        con = armar(pal, 1, 1.0)
        self.assertLess(sin[0][2] - sin[0][1], 0.2)
        self.assertGreaterEqual(con[0][2] - con[0][1], 1.0)
        self.assertEqual(len(con), 2)
        self.assertLess(con[0][2], con[1][1])

    def test_minimo_une_como_mucho_dos_palabras_y_solo_parejas_coherentes(self):
        armar = BLOQUES_NS["armar_bloques"]
        # Habla continua (0.2 s por palabra, huecos de 0.02 s): no hay dónde
        # estirar. "cuál de los dos sos vos" debe quedar en parejas naturales,
        # nunca en un cue de 3-4 palabras ni en "dos sos" / "cuál de los".
        textos = ["cuál", "de", "los", "dos", "sos", "vos"]
        pal = [
            [t, i * 0.22, i * 0.22 + 0.20, None] for i, t in enumerate(textos)
        ]
        con = armar(pal, 1, 1.0)
        for b in con:
            self.assertLessEqual(len(b[0].split()), 2, b)
        unidos = [b[0] for b in con if " " in b[0]]
        self.assertIn("de los", unidos)
        self.assertIn("sos vos", unidos)
        self.assertNotIn("cuál de los", unidos)
        self.assertNotIn("dos sos", unidos)
        self.assertEqual(
            " ".join(b[0] for b in con).split(), textos
        )
        for anterior, siguiente in zip(con, con[1:]):
            self.assertGreaterEqual(siguiente[1], anterior[2] - 1e-6)

    def test_modo_1_no_pega_un_conector_al_final_del_cue_anterior(self):
        armar = BLOQUES_NS["armar_bloques"]
        textos = ["obsesión", "Y", "eso", "se", "siente"]
        pal = [
            [t, i * 0.22, i * 0.22 + 0.20, None] for i, t in enumerate(textos)
        ]
        con = armar(pal, 1, 1.0)
        for b in con:
            self.assertLessEqual(len(b[0].split()), 2, b)
            self.assertFalse(b[0].endswith(" Y"), b)
        self.assertIn("Y eso", [b[0] for b in con])
        self.assertNotIn("obsesión Y", [b[0] for b in con])
        self.assertEqual(" ".join(b[0] for b in con).split(), textos)

    def test_modo_1_palabras_de_contenido_quedan_solas(self):
        armar = BLOQUES_NS["armar_bloques"]
        textos = ["historia", "vampiro", "rock", "oscuro"]
        pal = [
            [t, i * 0.22, i * 0.22 + 0.20, None] for i, t in enumerate(textos)
        ]
        con = armar(pal, 1, 1.0)
        self.assertEqual([b[0] for b in con], textos)

    def test_pausa_larga_no_une_frases(self):
        armar = BLOQUES_NS["armar_bloques"]
        pal = [["uno", 0.0, 0.2, None], ["dos", 3.0, 3.2, None]]
        con = armar(pal, 1, 1.0, limites=[[0.0, 4.0]])
        self.assertEqual(len(con), 2)
        self.assertGreaterEqual(con[0][2] - con[0][1], 1.0)
        self.assertGreaterEqual(con[1][2] - con[1][1], 1.0)
        self.assertLess(con[0][2], con[1][1])
        self.assertGreaterEqual(con[0][1], 0.0)
        self.assertGreaterEqual(con[1][1], 3.0)

    def test_modo_1_palabra_solo_puntuacion_no_rompe(self):
        armar = BLOQUES_NS["armar_bloques"]
        pal = [
            ["hola", 0.0, 0.2, None],
            ["...", 0.2, 0.4, None],
            ["vampiro", 0.4, 0.6, None],
        ]
        con = armar(pal, 1, 0.5)
        self.assertEqual([b[0] for b in con], ["hola", "vampiro"])

    def test_modo_1_no_une_a_traves_de_fin_de_frase(self):
        armar = BLOQUES_NS["armar_bloques"]
        textos = ["No.", "El", "vampiro"]
        pal = [
            [t, i * 0.22, i * 0.22 + 0.20, None] for i, t in enumerate(textos)
        ]
        con = armar(pal, 1, 1.0)
        unidos = [b[0] for b in con]
        self.assertEqual(unidos, ["No", "El vampiro"])

    def test_modo_1_no_confunde_pronombres_acentuados_con_articulos(self):
        armar = BLOQUES_NS["armar_bloques"]
        for a, b in (
            ("Él", "vampiro"),
            ("Tú", "rock"),
            ("Mí", "vampiro"),
            ("Sé", "vampiro"),
        ):
            pal = [[a, 0.0, 0.2, None], [b, 0.22, 0.42, None]]
            con = armar(pal, 1, 1.0)
            self.assertEqual([c[0] for c in con], [a, b])

    def test_modo_1_conector_i_con_guion_no_queda_colgado(self):
        armar = BLOQUES_NS["armar_bloques"]
        for conector in ("I", "—Y"):
            textos = ["obsesión", conector, "eso"]
            pal = [
                [t, i * 0.22, i * 0.22 + 0.20, None]
                for i, t in enumerate(textos)
            ]
            con = armar(pal, 1, 1.0)
            unidos = [b[0] for b in con]
            for b in con:
                self.assertFalse(b[0].endswith(" " + conector), b)
            self.assertIn(conector + " eso", unidos)
            self.assertNotIn("obsesión " + conector, unidos)
        # "de i": la preposición no arrastra al conector i.
        pal = [
            ["de", 0.0, 0.2, None],
            ["i", 0.22, 0.42, None],
            ["vampiro", 0.44, 0.64, None],
        ]
        con = armar(pal, 1, 1.0)
        self.assertNotIn("de i", [b[0] for b in con])

    def test_modo_1_pausa_real_larga_no_se_une_aunque_el_cue_se_estire(self):
        armar = BLOQUES_NS["armar_bloques"]
        for a, b in (("de", "los"), ("la", "voz")):
            pal = [[a, 0.0, 0.2, None], [b, 1.25, 1.45, None]]
            con = armar(pal, 1, 2.0)
            self.assertEqual([c[0] for c in con], [a, b])
            for anterior, siguiente in zip(con, con[1:]):
                self.assertGreaterEqual(siguiente[1], anterior[2] - 1e-6)

    def test_modo_1_no_une_fuera_de_clip(self):
        armar = BLOQUES_NS["armar_bloques"]
        pal = [["de", 0.0, 0.2, None], ["los", 0.22, 0.42, None]]
        con = armar(pal, 1, 1.0, limites=[[10.0, 11.0]])
        self.assertEqual([c[0] for c in con], ["de", "los"])

    def test_modos_2_3_4_con_minimo_respetan_su_agrupado(self):
        armar = BLOQUES_NS["armar_bloques"]
        if str(APP) not in sys.path:
            sys.path.insert(0, str(APP))
        import conectores

        dic = conectores.construir_diccionario(dinamico=False, usar_cache=False)
        for modo in (2, 3, 4):
            base = armar(palabras(6, paso=0.25, dur=0.20), modo, 0.0, dic)
            con = armar(palabras(6, paso=0.25, dur=0.20), modo, 0.5, dic)
            self.assertEqual(
                [b[0] for b in con], [b[0] for b in base], modo
            )

    def test_config_clampa_y_valor_por_defecto(self):
        ConfigYOpcionesTests.setUpClass()
        caso = ConfigYOpcionesTests()
        cfg = caso._config(duracion_min_cue_s=9)
        self.assertEqual(cfg["duracion_min_cue_s"], 3.0)
        self.assertEqual(
            caso._config(duracion_min_cue_s="mal")["duracion_min_cue_s"], 0.5
        )
        self.assertEqual(
            caso._config()["duracion_min_cue_s"], 0.5
        )


if __name__ == "__main__":
    unittest.main()
