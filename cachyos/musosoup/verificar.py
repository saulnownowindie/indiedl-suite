#!/usr/bin/env python3
"""Comprueba que MusoSoup quedó apto para Linux/CachyOS tras la copia.

MusoSoup no necesita parches: musosoup_diario.py y musosoup_ui.py ya
bifurcan por sistema operativo. Este verificador existe para que un cambio
futuro en la versión de Windows no reintroduzca silenciosamente una llamada
exclusiva de Windows. Devuelve 1 si encuentra algún problema.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REQUERIDO = {
    "musosoup_ui.py": ["def _abrir(", "xdg-open", "Liberation Sans"],
    "musosoup_diario.py": ["soffice", "libreoffice", "from docx import Document"],
    "organizador_inteligente.py": ["def _determinar_artista"],
}


def _es_os_name_nt(nodo: ast.AST) -> bool:
    """Devuelve True si el nodo es la expresión `os.name == "nt"`."""
    return (
        isinstance(nodo, ast.Compare)
        and len(nodo.ops) == 1
        and isinstance(nodo.ops[0], ast.Eq)
        and isinstance(nodo.left, ast.Attribute)
        and isinstance(nodo.left.value, ast.Name)
        and nodo.left.value.id == "os"
        and nodo.left.attr == "name"
        and len(nodo.comparators) == 1
        and isinstance(nodo.comparators[0], ast.Constant)
        and nodo.comparators[0].value == "nt"
    )


def _startfile_protegido(nodo: ast.Call, padres: dict) -> bool:
    """Sube por los padres del nodo y verifica si está dentro de
    `if os.name == "nt": ...` (o su `elif`/`else`)."""
    actual = padres.get(nodo)
    while actual is not None:
        if isinstance(actual, ast.If) and _es_os_name_nt(actual.test):
            return True
        # Si estamos en el cuerpo del `else`/`elif` de un if cuya test es os.name == "nt",
        # también es un contexto válido (aunque técnicamente no lo necesitamos porque
        # `os.startfile` solo tiene sentido en la rama positiva).
        if isinstance(actual, ast.If):
            # Si estamos en el orelse de un if con test os.name == "nt", también OK
            if _es_os_name_nt(actual.test) and nodo in ast.walk(ast.Module(body=actual.orelse, type_ignores=[])):
                return True
        actual = padres.get(actual)
    return False


def main() -> int:
    here = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
            else Path(__file__).resolve().parent)
    print(f"Verificando MusoSoup para Linux en {here}…")
    problemas: list[str] = []

    for nombre, marcas in REQUERIDO.items():
        p = here / nombre
        if not p.is_file():
            problemas.append(f"{nombre}: archivo no encontrado")
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        for marca in marcas:
            if marca not in texto:
                problemas.append(f"{nombre}: falta {marca!r}")
        try:
            compile(texto, str(p), "exec")
            arbol = ast.parse(texto, filename=str(p))
        except SyntaxError as exc:
            problemas.append(f"{nombre}: error de sintaxis ({exc})")
            continue

        # Construir mapa de padres
        padres: dict[ast.AST, ast.AST] = {}
        for padre in ast.walk(arbol):
            for hijo in ast.iter_child_nodes(padre):
                padres[hijo] = padre

        # Buscar os.startfile() y verificar que esté dentro de `if os.name == "nt"`
        for nodo in ast.walk(arbol):
            if not (
                isinstance(nodo, ast.Call)
                and isinstance(nodo.func, ast.Attribute)
                and nodo.func.attr == "startfile"
                and isinstance(nodo.func.value, ast.Name)
                and nodo.func.value.id == "os"
            ):
                continue
            if not _startfile_protegido(nodo, padres):
                problemas.append(
                    f"{nombre}:{nodo.lineno}: os.startfile() sin protección "
                    f"`if os.name == \"nt\":`"
                )

        # Verificar que los imports sospechosos de Windows estén protegidos
        if nombre == "organizador_inteligente.py":
            if "import PyPDF2" in texto and "import pypdf as PyPDF2" not in texto:
                problemas.append(
                    f"{nombre}: 'import PyPDF2' sin fallback a pypdf "
                    f"(rompe en Linux)"
                )

    if problemas:
        print("ERROR: MusoSoup no está listo para Linux:", file=sys.stderr)
        for x in problemas:
            print(f"  - {x}", file=sys.stderr)
        return 1
    print("Verificación: MusoSoup compatible con Linux y sintaxis OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
