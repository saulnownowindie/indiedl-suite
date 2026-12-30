"""Tests del afine de timing: silencios, clips solapados y frames sin solape."""

import ast
import os
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
APP = Path(os.environ.get("SUBS_APP", ROOT.parent / "app"))
SOURCE = (APP / "subtitulos.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)

NS = {
    "np": np,
    "math": __import__("math"),
    "wave": __import__("wave"),
    "TL_START": 0,
    "FPS": 30,
    "_log": lambda mensaje: None,
}


def load_function(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            ns = dict(NS)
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


def load_group(*nombres):
    nodos = [
        n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name in nombres
    ]
    assert len(nodos) == len(nombres), nombres
    ns = dict(NS)
    exec(
        compile(
            ast.Module(body=nodos, type_ignores=[]), str(APP / "subtitulos.py"), "exec"
        ),
        ns,
    )
    return ns


class SilenciosTests(unittest.TestCase):
    def test_recorta_bordes_y_conserva_palabra_dentro_del_silencio(self):
        ajustar = load_function("ajustar_a_silencios")
        db = np.array([0.0] * 100 + [-30.0] * 100 + [0.0] * 100)
        palabras = [
            ["antes", 0.90, 1.05, None],
            ["dentro", 1.20, 1.50, None],
            ["despues", 1.95, 2.10, None],
            ["lejos", 1.00, 2.50, None],
        ]
        out = ajustar(palabras, (db, -10.0))
        self.assertEqual(
            [p[0] for p in out], ["antes", "dentro", "despues", "lejos"]
        )
        self.assertAlmostEqual(out[0][2], 0.97)
        self.assertEqual((out[1][1], out[1][2]), (1.20, 1.50))
        self.assertAlmostEqual(out[2][1], 2.03)
        self.assertEqual((out[3][1], out[3][2]), (1.00, 2.50))

    def test_sin_envolvente_no_toca_nada(self):
        ajustar = load_function("ajustar_a_silencios")
        palabras = [["hola", 1.0, 1.2, None]]
        self.assertEqual(ajustar(palabras, None), palabras)
        self.assertEqual(ajustar(palabras, ([], -10.0)), palabras)


class ClipsTests(unittest.TestCase):
    def test_union_de_clips_solapados(self):
        union = load_function("_union_intervalos")
        self.assertEqual(
            union([(0, 1.2), (1.0, 2.0), (3.0, 4.0), (2.0, 2.5)]),
            [[0.0, 2.0], [2.0, 2.5], [3.0, 4.0]],
        )
        # Clips pegados siguen siendo dos clips: no se pierde el corte.
        self.assertEqual(
            union([(0.0, 1.0), (1.0, 2.0)]),
            [[0.0, 1.0], [1.0, 2.0]],
        )

    def test_primer_frame_con_voz(self):
        voz = load_function("_primer_frame_con_voz")
        db = np.array([-30.0] * 120 + [0.0] * 130)
        self.assertAlmostEqual(voz((db, -10.0), 0.0, 2.5), 1.20)
        self.assertIsNone(voz((np.array([-30.0] * 250), -10.0), 0.0, 2.5))

    def test_primera_palabra_se_ancla_a_la_voz_no_al_inicio_del_clip(self):
        ns = load_group(
            "_intervalos_clips",
            "_union_intervalos",
            "_primer_frame_con_voz",
            "ajustar_a_clips",
        )

        class Item:
            def GetStart(self):
                return 0

            def GetEnd(self):
                return 36  # 1.2 s

        class Timeline:
            def GetTrackCount(self, tipo):
                return 1 if tipo == "audio" else 0

            def GetItemListInTrack(self, _tipo, _pista):
                return [Item()]

        db = np.array([-30.0] * 10 + [0.0] * 240)
        out = ns["ajustar_a_clips"](
            [["hola", 0.0, 0.4, None], ["mundo", 0.5, 0.8, None]],
            [],
            Timeline(),
            env=(db, -10.0),
        )
        self.assertAlmostEqual(out[0][1], 0.10)
        self.assertAlmostEqual(out[1][1], 0.50)


class ClipsLimitesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = load_group(
            "_intervalos_clips",
            "_union_intervalos",
            "_primer_frame_con_voz",
            "ajustar_a_clips",
            "_clip_de_intervalo",
        )

    def test_intervalos_filtran_pista_y_origen_f_ini(self):
        class Item:
            def __init__(self, a, b):
                self.a, self.b = a, b

            def GetStart(self):
                return self.a

            def GetEnd(self):
                return self.b

        class Timeline:
            def GetTrackCount(self, tipo):
                return 2 if tipo == "audio" else 0

            def GetItemListInTrack(self, _tipo, pista):
                if pista == 1:
                    return [Item(300, 330), Item(330, 360)]
                return [Item(200, 900)]

        ns = dict(self.ns)
        ns["TL_START"] = 0
        ns["FPS"] = 30
        intervalos = ns["_intervalos_clips"](
            [], Timeline(), pistas=[1], f_ini=300, f_fin=390
        )
        self.assertEqual(intervalos, [(0.0, 1.0), (1.0, 2.0)])

    def test_primera_palabra_en_hueco_va_al_clip_siguiente(self):
        ns = dict(self.ns)
        ns["TL_START"] = 0
        ns["FPS"] = 30
        limites = [[0.0, 1.0], [1.5, 2.5]]
        db = np.array([-30.0] * 150 + [0.0] * 100)
        out = ns["ajustar_a_clips"](
            [["hola", 1.10, 1.35, None]],
            [],
            None,
            env=(db, -10.0),
            limites=limites,
        )
        self.assertGreaterEqual(out[0][1], 1.5)
        self.assertLessEqual(out[0][2], 2.5)

    def test_ancla_sin_inicio_mayor_que_fin(self):
        ns = dict(self.ns)
        ns["TL_START"] = 0
        ns["FPS"] = 30
        db = np.array([-30.0] * 159 + [0.0] * 10)
        out = ns["ajustar_a_clips"](
            [["hola", 1.50, 1.51, None]],
            [],
            None,
            env=(db, -10.0),
            limites=[[1.5, 1.7]],
        )
        self.assertLessEqual(out[0][1], out[0][2])
        self.assertLessEqual(out[0][2], 1.7)

    def test_armar_bloques_no_cruza_clips_pegados(self):
        ns = load_group(
            "limpiar_puntuacion_final",
            "_clip_de_intervalo",
            "_es_palabra_corta",
            "_agrupar_por_n",
            "_duracion_objetivo",
            "_ajustar_duracion_minima",
            "armar_bloques",
        )
        ns.update(
            {
                "_PUNT_FINAL": ",.;:!?…",
                "_COMILLAS_PARES": {"“": "”"},
                "MAX_PAUSA_GRUPO_S": 0.8,
                "MAX_DUR_GRUPO_S": 3.0,
            }
        )
        pal = [
            ["uno", 0.20, 0.50, None],
            ["dos", 0.50, 0.80, None],
            ["tres", 1.00, 1.30, None],
        ]
        # Clips pegados: 0-0.95 y 0.95-1.5
        bloques = ns["armar_bloques"](
            pal, 2, 0.5, limites=[[0.0, 0.95], [0.95, 1.5]]
        )
        for texto, ini, fin in bloques:
            clip = ns["_clip_de_intervalo"](ini, fin, [[0.0, 0.95], [0.95, 1.5]])
            self.assertIsNotNone(clip, (texto, ini, fin))
            self.assertGreaterEqual(ini, clip[0] - 1e-6)
            self.assertLessEqual(fin, clip[1] + 1e-6)
        self.assertNotIn("uno tres", bloques[0][0])


class FrameTests(unittest.TestCase):
    def test_bloques_frame_exactos_sin_solapes(self):
        sanear = load_function("sanear_bloques_frames")
        bloques = [
            ["a", 0.001, 0.5],
            ["b", 0.49, 0.9],
            ["c", 0.9, 0.901],
        ]
        out = sanear(bloques, 30.0)
        inicios = [round(b[1] * 30) for b in out]
        self.assertEqual(inicios, [0, 15, 27])
        for anterior, actual in zip(out, out[1:]):
            self.assertLessEqual(anterior[2], actual[1])

    def test_respeta_duracion_minima_de_un_frame(self):
        sanear = load_function("sanear_bloques_frames")
        out = sanear([["solo", 1.0, 1.0]], 30.0)
        self.assertEqual(out[0][1], 1.0)
        self.assertAlmostEqual(out[0][2], 1.0 + 1 / 30)


class PlantillaTests(unittest.TestCase):
    def test_reposiciona_clips_desviados_y_bloquea_la_pista(self):
        nodos = {}
        for n in TREE.body:
            if isinstance(n, ast.FunctionDef) and n.name in (
                "sanear_bloques_frames",
                "aplicar_plantilla",
            ):
                nodos[n.name] = n
        ns = dict(NS)
        ns.update(
            {
                "FPS": 30,
                "_LOTE_INSERCION": 10,
                "_cancelar_procesos": type("E", (), {"is_set": lambda self: False})(),
                "_limpiar_pista_insercion": lambda pista: True,
                "_es_plantilla_maquina_escribir": lambda *a: False,
                "_textplus_de_item": lambda item: item.tool,
                "aplicar_write_on": lambda *a: None,
                "aplicar_intercalado": lambda *a: 0,
                "_num_palabras_cue": lambda texto: 1,
                "time": __import__("time"),
            }
        )
        exec(
            compile(
                ast.Module(body=list(nodos.values()), type_ignores=[]),
                str(APP / "subtitulos.py"),
                "exec",
            ),
            ns,
        )

        class Tool:
            StyledText = ""

        class Item:
            def __init__(self, real):
                self.real, self.reposicionado = real, None
                self.tool = Tool()

            def GetStart(self):
                return self.real

            def SetPosition(self, datos):
                self.reposicionado = datos["startFrame"]
                self.real = self.reposicionado

        class Timeline:
            def __init__(self):
                self.pistas = 1
                self.bloqueada = None

            def AddTrack(self, tipo):
                self.pistas += 1

            def GetTrackCount(self, tipo):
                return self.pistas

            def SetTrackLock(self, tipo, pista, locked):
                self.bloqueada = (tipo, pista, locked)

        timeline = Timeline()
        items = [Item(103), Item(119)]  # Resolve los puso 3 frames tarde

        class MediaPool:
            def __init__(self):
                self.vistos = []

            def AppendToTimeline(self, infos):
                inicio = len(self.vistos)
                self.vistos.extend(i["recordFrame"] for i in infos)
                return items[inicio : inicio + len(infos)]

        class CancelEvent:
            def is_set(self):
                return False

        ns["timeline"] = timeline
        ns["mp"] = MediaPool()
        ns["_cancelar_procesos"] = CancelEvent()
        ok = ns["aplicar_plantilla"](
            object(),
            [["hola", 0.0, 0.5], ["mundo", 0.5, 1.0]],
            100,
            lambda *_a: None,
        )
        self.assertTrue(ok)
        self.assertEqual(ns["mp"].vistos, [100, 115])
        self.assertEqual([i.reposicionado for i in items], [100, 115])
        self.assertEqual(timeline.bloqueada, ("video", 2, True))


if __name__ == "__main__":
    unittest.main()
