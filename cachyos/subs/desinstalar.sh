#!/usr/bin/env bash
# Desinstala Indie Now Subtítulos (CachyOS/Arch).
set -euo pipefail

PREFIX="${PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/Subs-Now}"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"

echo "Se va a borrar:"
echo "  $PREFIX"
echo "  $APPS/indiesub.desktop"
echo "  $BIN/subs-now  $BIN/exportar-textplus"
RESOLVE_SCRIPTS="${XDG_DATA_HOME:-$HOME/.local/share}/DaVinciResolve/Fusion/Scripts"
echo "  lanzadores de Subtítulos en el menú de Resolve (solo los de esta suite)"
echo
read -r -p "¿Confirmás? [s/N] " resp
if [ "${resp:-N}" != "s" ] && [ "${resp:-N}" != "S" ]; then
  echo "Cancelado."
  exit 0
fi

rm -rf "$PREFIX"
rm -f "$APPS/indiesub.desktop" "$BIN/subs-now" "$BIN/exportar-textplus"
if [ -d "$RESOLVE_SCRIPTS" ]; then
  while IFS= read -r -d '' lanzador; do
    if grep -q "indiedl-resolve-launcher-v1" "$lanzador" 2>/dev/null; then
      rm -f "$lanzador"
      rm -f "$(dirname "$lanzador")"/__pycache__/"$(basename "${lanzador%.py}")".*.pyc
    fi
  done < <(find "$RESOLVE_SCRIPTS" -maxdepth 3 -type f -name '*.py' -print0 2>/dev/null)
fi
update-desktop-database "$APPS" 2>/dev/null || true
echo "Listo."
