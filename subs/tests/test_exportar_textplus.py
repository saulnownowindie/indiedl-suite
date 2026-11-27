"""Tests del exportador Text+ → SRT: word-level, <b> y muletillas opt-in."""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = Path(os.environ.get("SUBS_APP", ROOT.parent / "app"))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))


def _cargar(nombre, alias):
    spec = importlib.util.spec_from_file_location(alias, APP / f"{nombre}.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


ex = _cargar("exportar_textplus", "exportar_textplus_test")
ap = _cargar("aprendizaje", "aprendizaje_test")


def cue(texto, fi, fo, track=1):
    fps = 30.0
    tl_start = 1
    ini, fin = (fi - tl_start) / fps, (fo - tl_start) / fps
    return {
        "n": 1,
        "track": track,
        "tipo": "Text+",
        "frame_in": fi,
        "frame_out": fo,
        "start": round(ini, 4),
        "end": round(fin, 4),
        "duracion": round(fin - ini, 4),
        "start_tc": ex.tc(ini),
        "end_tc": ex.tc(fin),
        "texto": texto,
        "nombre": texto,
        "editable": True,
    }


META = {
    "fps": 30.0,
    "tl_start_frame": 1,
    "end_frame": 361,
    "duracion_s": 12.0,
    "pistas_video": 1,
    "pistas_subtitulo": 0,
    "clips_descartados": 0,
    "cues": 2,
}


class WordLevelTests(unittest.TestCase):
    def test_parte_cada_palabra_en_un_cue(self):
        salida = ex.preparar_cues(
            [cue("puede ser", 301, 313), cue("amor", 313, 325)], 30.0, 1
        )
        self.assertEqual([c["texto"] for c in salida], ["puede", "ser", "amor"])
        self.assertEqual([c["n"] for c in salida], [1, 2, 3])
        self.assertEqual(salida[0]["frame_in"], 301)
        self.assertEqual(salida[-1]["frame_out"], 325)

    def test_reparto_en_frames_exactos_sin_solapes(self):
        salida = ex.preparar_cues([cue("los Espíritus son una", 31, 79)], 30.0, 1)
        self.assertEqual(
            [c["texto"] for c in salida], ["los", "Espíritus", "son", "una"]
        )
        self.assertTrue(all(c["frame_out"] > c["frame_in"] for c in salida))
        self.assertTrue(
            all(a["frame_out"] == b["frame_in"] for a, b in zip(salida, salida[1:]))
        )
        for c in salida:
            self.assertAlmostEqual((c["frame_in"] - 1) / 30.0, c["start"], places=4)
            self.assertAlmostEqual((c["frame_out"] - 1) / 30.0, c["end"], places=4)

    def test_sin_separar_respeta_el_texto_original(self):
        salida = ex.preparar_cues([cue("puede ser", 301, 313)], 30.0, 1, separar=False)
        self.assertEqual([c["texto"] for c in salida], ["puede ser"])

    def test_no_pierde_palabras_si_faltan_frames(self):
        salida = ex.preparar_cues([cue("uno dos tres cuatro cinco", 101, 104)], 30.0, 1)
        self.assertEqual(
            [c["texto"] for c in salida], ["uno", "dos", "tres", "cuatro", "cinco"]
        )
        self.assertTrue(all(c["frame_out"] > c["frame_in"] for c in salida))

    def test_no_pierde_palabras_con_pesos_muy_sesgados(self):
        salida = ex.preparar_cues([cue("extraordinariamente a b c", 11, 21)], 30.0, 1)
        self.assertEqual(
            [c["texto"] for c in salida], ["extraordinariamente", "a", "b", "c"]
        )
        self.assertEqual(salida[-1]["frame_out"], 21)


class MuletillasTests(unittest.TestCase):
    def test_opt_in_no_borra_nada_por_defecto(self):
        salida = ex.preparar_cues([cue("amor pues", 301, 313)], 30.0, 1)
        self.assertEqual([c["texto"] for c in salida], ["amor", "pues"])

    def test_filtro_quita_muletillas_dentro_de_un_cue(self):
        salida = ex.preparar_cues(
            [cue("amor pues", 301, 313), cue("pues", 313, 325)],
            30.0,
            1,
            muletillas="pues, como",
        )
        self.assertEqual([c["texto"] for c in salida], ["amor"])

    def test_filtro_ignora_acentos_y_puntuacion(self):
        salida = ex.preparar_cues(
            [cue("Pues, amor.", 301, 313)], 30.0, 1, muletillas="PUES"
        )
        self.assertEqual([c["texto"] for c in salida], ["amor."])

    def test_generacion_no_toca_tiempos_y_es_noop_sin_config(self):
        palabras = [["pues", 1.0, 1.2, None], ["amor", 1.2, 1.5, None]]
        self.assertEqual(ap.quitar_muletillas(palabras, ""), palabras)
        out = ap.quitar_muletillas(palabras, "pues")
        self.assertEqual([p[0] for p in out], ["amor"])
        self.assertEqual((out[0][1], out[0][2]), (1.2, 1.5))

    def test_generacion_tambien_ignora_puntuacion(self):
        palabras = [["pues,", 1.0, 1.2, None], ["amor", 1.2, 1.5, None]]
        self.assertEqual(
            [p[0] for p in ap.quitar_muletillas(palabras, "pues")], ["amor"]
        )

    def test_sin_separar_tambien_aplica_el_filtro(self):
        salida = ex.preparar_cues(
            [cue("pues amor", 301, 313)], 30.0, 1, separar=False, muletillas="pues"
        )
        self.assertEqual([c["texto"] for c in salida], ["amor"])


class FakeTool:
    def __init__(self, texto):
        self.texto = texto

    def GetInput(self, nombre):
        return self.texto if nombre == "StyledText" else None


class FakeComp:
    def __init__(self, texto):
        self.tool = FakeTool(texto)

    def GetToolList(self, *_args):
        return {1: self.tool}


class FakeItem:
    def __init__(self, texto, fi, fo):
        self.texto, self.fi, self.fo = texto, fi, fo

    def GetFusionCompCount(self):
        return 1

    def GetFusionCompByIndex(self, _indice):
        return FakeComp(self.texto)

    def GetStart(self):
        return self.fi

    def GetEnd(self):
        return self.fo

    def GetName(self):
        return self.texto


class FakeTimeline:
    def __init__(self, items):
        self.items = items

    def GetTrackCount(self, tipo):
        return 1 if tipo == "video" else 0

    def GetItemListInTrack(self, _tipo, _pista):
        return self.items

    def GetEndFrame(self):
        return 361

    def GetName(self):
        return "timeline de prueba"


class ExportarTests(unittest.TestCase):
    def test_exportar_cuenta_solo_las_muletillas_filtradas(self):
        timeline = FakeTimeline(
            [FakeItem("pues amor", 31, 49), FakeItem("pues", 49, 67)]
        )
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
            res = ex.exportar(
                timeline,
                30.0,
                1,
                "t",
                "p",
                str(Path(tmp) / "salida.srt"),
                muletillas="pues",
            )
            contenido = Path(res["srt"]).read_text(encoding="utf-8")
            meta = res["meta"]
        self.assertEqual(meta["cues"], 2)
        self.assertEqual(meta["cues_exportadas"], 1)
        self.assertEqual(meta["palabras_filtradas"], 2)
        self.assertIn("<b>amor</b>", contenido)
        self.assertIn("1 cues en el SRT (2 Text+ originales)", res["informe"])


class SrtTests(unittest.TestCase):
    def test_escribe_negrita_por_defecto_y_limpia_el_informe(self):
        cues = [cue("palabra", 31, 49)]
        with tempfile.TemporaryDirectory() as tmp:
            ruta = ex.escribir_srt(cues, str(Path(tmp) / "salida.srt"))
            contenido = Path(ruta).read_text(encoding="utf-8")
            self.assertIn("<b>palabra</b>", contenido)
            ruta2 = ex.escribir_srt(cues, str(Path(tmp) / "plano.srt"), negrita=False)
            self.assertIn("\npalabra\n", Path(ruta2).read_text(encoding="utf-8"))
        informe = ex.informe_timeline(cues, dict(META), "t", "p")
        self.assertIn("CON etiquetas <b>", informe)
        self.assertNotIn("SIN etiquetas <b> para poder compararlo", informe)

    def test_comparador_ignora_el_markup(self):
        comp = _cargar("comparar_srt", "comparar_srt_test")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "negrita.srt"
            ruta.write_text(
                "1\n00:00:00,000 --> 00:00:00,400\n<b>palabra</b>\n\n",
                encoding="utf-8",
            )
            self.assertEqual(comp.parsear_srt(str(ruta))[0]["texto"], "palabra")


if __name__ == "__main__":
    unittest.main()
