#!/usr/bin/env bash
# Instala la suite completa de Indie Now en CachyOS / Arch Linux.
# Uso:  ./instalar_todo.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "============================================================"
echo "  INDIE NOW SUITE - instalación para CachyOS / Arch"
echo "============================================================"
echo
echo "  1. Descargador  (Indie Now DL)"
echo "  2. Subtítulos   (DaVinci Resolve)"
echo "  3. MusoSoup     (guiones)"
echo

"$HERE/descargador/instalar.sh" || {
  echo "ERROR: falló el Descargador. Instalalo solo con: $HERE/descargador/instalar.sh" >&2
  exit 1
}
"$HERE/subs/instalar.sh" || {
  echo "ERROR: falló Subtítulos. El Descargador y MusoSoup no dependen de él:" >&2
  echo "  $HERE/musosoup/instalar.sh" >&2
  echo "Para reintentar Subtítulos: $HERE/subs/instalar.sh" >&2
  exit 1
}
"$HERE/musosoup/instalar.sh" || {
  echo "ERROR: falló MusoSoup. Reintentá solo con: $HERE/musosoup/instalar.sh" >&2
  exit 1
}

echo
echo "============================================================"
echo "  Listo: las tres herramientas están instaladas."
echo "============================================================"
