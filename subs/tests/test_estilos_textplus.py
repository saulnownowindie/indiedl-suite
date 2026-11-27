"""Tests de los efectos opcionales de Text+ (sin Resolve, con mocks)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.estilos_textplus import (  # noqa: E402
    aplicar_intercalado,
    aplicar_write_on,
    leer_opciones,
    limpiar_marcas,
    parsear_intercalado,
    posiciones_por_palabra,
)


class FakeSpline(dict):
    pass


class FakeTool:
    def __init__(self, nombre="TextPlus", inputs=None):
        object.__setattr__(self, "nombre", nombre)
        object.__setattr__(self, "inputs", dict(inputs or {}))
        object.__setattr__(self, "Output", f"salida-{nombre}")

    def __getattr__(self, nombre):
        return self.inputs.get(nombre)

    def __setattr__(self, nombre, valor):
        if nombre in ("nombre", "inputs", "Output"):
            object.__setattr__(self, nombre, valor)
        else:
            self.inputs[nombre] = valor

    def GetInput(self, nombre):
        return self.inputs.get(nombre)

    def SetInput(self, nombre, valor):
        self.inputs[nombre] = valor

    def GetKeyFrames(self, nombre):
        valor = self.inputs.get(nombre)
        return valor if isinstance(valor, dict) else {}

    def Nuke(self):
        self.inputs.clear()


class FakeComp:
    def __init__(self):
        self.Output = None
        self.creados = []

    def BezierSpline(self):
        return FakeSpline()

    def AddTool(self, tipo):
        herramienta = FakeTool(
            tipo,
            {
                "Font": "Open Sans",
                "Style": "Bold",
                "Size": 0.08,
            },
        )
        self.creados.append(herramienta)
        return herramienta

    def GetToolList(self, *_args):
        return {i: t for i, t in enumerate(self.creados) if t.nombre == "TextPlus"}


class ParserTests(unittest.TestCase):
    def test_alterna_fuentes(self):
        partes = parsear_intercalado("esta *canción* es *increíble*")
        self.assertEqual(
            [(p["texto"], p["estilo"]) for p in partes],
            [("esta ", "A"), ("canción", "B"), (" es ", "A"), ("increíble", "B")],
        )

    def test_marca_sin_cerrar_es_literal(self):
        self.assertEqual(
            parsear_intercalado("esto *queda mal"),
            [{"texto": "esto *queda mal", "estilo": "A"}],
        )

    def test_escape_y_delimitador_personalizado(self):
        self.assertEqual(
            [
                (p["texto"], p["estilo"])
                for p in parsear_intercalado(r"un \| y |otro|", "|")
            ],
            [("un | y ", "A"), ("otro", "B")],
        )

    def test_limpiar_marcas_para_srt(self):
        self.assertEqual(
            limpiar_marcas("esta *canción* es *increíble*"),
            "esta canción es increíble",
        )
        self.assertEqual(limpiar_marcas(r"un \* literal"), "un * literal")


class OpcionesTests(unittest.TestCase):
    def test_defaults_no_rompen_config_vieja(self):
        op = leer_opciones({})
        self.assertEqual(op["write_on_pct"], 0.0)
        self.assertFalse(op["intercalado"]["activo"])
        self.assertEqual(op["intercalado"]["delimitador"], "*")

    def test_clamp_y_delimitador_invalido(self):
        op = leer_opciones(
            {
                "write_on_pct": "70",
                "intercalado_delim": "a",
                "intercalado_font_b": "Inter",
            }
        )
        self.assertEqual(op["write_on_pct"], 0.7)
        self.assertEqual(op["intercalado"]["delimitador"], "*")
        self.assertEqual(op["intercalado"]["estilos"]["B"]["font"], "Inter")

    def test_tamanios_por_estilo(self):
        op = leer_opciones(
            {
                "intercalado_size_a": "0.08",
                "intercalado_size_b": "10",
            }
        )
        self.assertEqual(op["intercalado"]["estilos"]["A"]["size"], 0.08)
        self.assertEqual(op["intercalado"]["estilos"]["B"]["size"], 0.1)


class PosicionesTests(unittest.TestCase):
    def test_centros_ordenados_y_estilos(self):
        estilos = leer_opciones({})["intercalado"]["estilos"]
        pos = posiciones_por_palabra("esta *canción* es *increíble*", estilos)
        self.assertEqual(len(pos), 4)
        self.assertEqual([p["estilo"] for p in pos], ["A", "B", "A", "B"])
        centros = [p["centro"][0] for p in pos]
        self.assertEqual(centros, sorted(centros))
        self.assertTrue(all(0.0 <= c <= 1.0 for c in centros))


class FusionTests(unittest.TestCase):
    def test_write_on_keyframes(self):
        comp, tool = FakeComp(), FakeTool()
        self.assertTrue(aplicar_write_on(comp, tool, 100, 0.7))
        spline = tool.inputs["End"]
        self.assertIn(0.0, spline)
        self.assertIn(70.0, spline)
        self.assertEqual(spline[70.0], 1.0)
        self.assertEqual(tool.inputs["Start"], 0.0)

    def test_write_on_pct_cero_no_hace_nada(self):
        comp, tool = FakeComp(), FakeTool()
        self.assertFalse(aplicar_write_on(comp, tool, 100, 0.0))
        self.assertNotIn("End", tool.inputs)

    def test_intercalado_crea_un_textplus_por_palabra(self):
        comp, tool = (
            FakeComp(),
            FakeTool(
                inputs={
                    "Font": "Oswald",
                    "Style": "Bold",
                    "Size": 0.08,
                }
            ),
        )
        op = {
            "intercalado": {
                "activo": True,
                "delimitador": "*",
                "estilos": {
                    "A": {"font": "", "style": "", "size": 0.0},
                    "B": {"font": "Inter", "style": "Regular", "size": 0.0},
                },
            }
        }
        n = aplicar_intercalado(comp, tool, "esta *canción* es *increíble*", op)
        self.assertEqual(n, 4)
        textos = [t.GetInput("StyledText") for t in comp.GetToolList().values()]
        self.assertEqual(textos, ["esta", "canción", "es", "increíble"])
        fuentes = [t.GetInput("Font") for t in comp.GetToolList().values()]
        self.assertEqual(fuentes, ["Oswald", "Inter", "Oswald", "Inter"])
        self.assertEqual(tool.GetInput("StyledText"), "")
        self.assertEqual(comp.Output.nombre, "Merge")

    def test_intercalado_sin_marcas_no_toca_nada(self):
        comp, tool = FakeComp(), FakeTool()
        op = {"intercalado": {"activo": True, "delimitador": "*"}}
        self.assertEqual(aplicar_intercalado(comp, tool, "texto sin marcas", op), 0)
        self.assertEqual(comp.creados, [])


if __name__ == "__main__":
    unittest.main()
