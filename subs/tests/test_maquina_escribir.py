"""Tests del selector de plantilla con máquina de escribir."""

import ast
import math
import re
import threading
import time
import unicodedata
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
TREE = ast.parse((APP / "subtitulos.py").read_text(encoding="utf-8"))


class ItemFalso:
    def __init__(self):
        self.tool = type("Tool", (), {"StyledText": ""})()

    def GetFusionCompByIndex(self, _):
        return object()


class TimeLineFalsa:
    def AddTrack(self, _):
        pass

    def GetTrackCount(self, _):
        return 1


class MediaPoolFalso:
    def __init__(self, items):
        self.items = items

    def AppendToTimeline(self, _infos):
        return list(self.items)


def cargar(cantidad=1):
    items = [ItemFalso() for _ in range(cantidad)]
    llamadas = []

    def write_on(comp, tool, duracion, pct):
        llamadas.append((duracion, pct))

    ns = {
        "re": re,
        "unicodedata": unicodedata,
        "math": math,
        "time": time,
        "FPS": 30.0,
        "_LOTE_INSERCION": 4,
        "_log": lambda *_: None,
        "_cancelar_procesos": threading.Event(),
        "_limpiar_pista_insercion": lambda _: False,
        "timeline": TimeLineFalsa(),
        "mp": MediaPoolFalso(items),
        "_textplus_de_item": lambda item: item.tool,
        "aplicar_write_on": write_on,
        "aplicar_intercalado": lambda *_: 0,
    }
    for nombre in (
        "_nombre_corto_plantilla",
        "_es_plantilla_maquina_escribir",
        "_num_palabras_cue",
        "sanear_bloques_frames",
        "aplicar_plantilla",
    ):
        nodo = next(
            n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == nombre
        )
        exec(
            compile(
                ast.Module(body=[nodo], type_ignores=[]),
                str(APP / "subtitulos.py"),
                "exec",
            ),
            ns,
        )
    return ns, llamadas


class MaquinaEscribirTests(unittest.TestCase):
    def test_nombre_corto_quita_ruta_tildes_y_mayusculas(self):
        ns, _ = cargar()
        self.assertEqual(
            ns["_nombre_corto_plantilla"]("PLANTILLA / inindie now v2"),
            "inindie now v2",
        )
        self.assertEqual(
            ns["_nombre_corto_plantilla"]("Efecto máq escribir"),
            "efecto maq escribir",
        )

    def test_coincidencia_ignora_ruta_y_tildes(self):
        ns, _ = cargar()
        self.assertTrue(
            ns["_es_plantilla_maquina_escribir"](
                "PLANTILLA / efecto maq escribir", "Efecto máq escribir"
            )
        )
        self.assertFalse(
            ns["_es_plantilla_maquina_escribir"](
                "PLANTILLA / indie now v2", "efecto maq escribir"
            )
        )
        self.assertFalse(ns["_es_plantilla_maquina_escribir"]("PLANTILLA / x", ""))

    def test_numero_de_palabras_ignora_estilo_y_delimitador(self):
        ns, _ = cargar()
        self.assertEqual(ns["_num_palabras_cue"]("<b>hola</b> mundo"), 2)
        self.assertEqual(ns["_num_palabras_cue"]("*hola*mundo*"), 2)
        self.assertEqual(ns["_num_palabras_cue"]("hola"), 1)
        self.assertEqual(ns["_num_palabras_cue"](""), 0)

    def _aplicar(self, nombre_tpl, nombre_maq, texto, pct):
        ns, llamadas = cargar()
        opciones = {
            "plantilla_nombre": nombre_tpl,
            "plantilla_maquina_escribir": nombre_maq,
            "write_on_pct": pct,
        }
        ns["aplicar_plantilla"](
            object(), [[texto, 1.0, 2.5]], 0, lambda *_: None, opciones=opciones
        )
        return llamadas

    def test_solo_la_plantilla_elegida_y_cues_de_varias_palabras(self):
        llamadas = self._aplicar(
            "PLANTILLA / efecto maq escribir",
            "efecto maq escribir",
            "hola mundo",
            0.8,
        )
        self.assertEqual(llamadas, [(45, 0.8)])

        self.assertEqual(
            self._aplicar(
                "PLANTILLA / indie now v2",
                "efecto maq escribir",
                "hola mundo",
                0.8,
            ),
            [],
        )

        self.assertEqual(
            self._aplicar(
                "PLANTILLA / efecto maq escribir",
                "efecto maq escribir",
                "hola",
                0.8,
            ),
            [],
        )

        self.assertEqual(
            self._aplicar(
                "PLANTILLA / efecto maq escribir",
                "efecto maq escribir",
                "hola mundo",
                0.0,
            ),
            [],
        )

    def test_pista_traducida_nunca_se_animan(self):
        self.assertEqual(
            self._aplicar(
                "PLANTILLA / efecto maq escribir",
                "",
                "hola mundo",
                0.8,
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
