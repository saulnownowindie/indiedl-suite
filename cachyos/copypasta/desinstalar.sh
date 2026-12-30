#!/usr/bin/env bash
# Desinstala el port Linux de Copy Pasta V2 (deja los presets del usuario).
set -euo pipefail

UTIL="${XDG_DATA_HOME:-$HOME/.local/share}/DaVinciResolve/Fusion/Scripts/Utility"
PREFIX="${COPYPASTA_DIR:-$UTIL/Copy Pasta V2}"

echo "Se va a borrar el port Linux de:"
echo "  $PREFIX/Copy Paste UI.lua"
echo "  $PREFIX/Copy Pasta V2 - Pegar Directo.lua"
echo "  $PREFIX/CopyPastaHelper.py"
echo "  $PREFIX/venv"
echo
echo "Se conservan (si existen): config.lua, Presets/, Windows/ y Mac/."
echo
read -r -p "¿Confirmás? [s/N] " resp
if [ "${resp:-N}" != "s" ] && [ "${resp:-N}" != "S" ]; then
  echo "Cancelado."
  exit 0
fi

if [ -f "$PREFIX/Copy Paste UI.lua" ] && grep -q "copypasta-linux-port-v1" "$PREFIX/Copy Paste UI.lua"; then
  rm -f "$PREFIX/Copy Paste UI.lua"
else
  echo "  (no borro Copy Paste UI.lua: no parece el port Linux)"
fi
rm -f "$PREFIX/CopyPastaHelper.py"
rm -f "$PREFIX/Copy Pasta V2 - Pegar Directo.lua"
rm -rf "$PREFIX/venv"
echo "Listo. Reiniciá Resolve o usá Workspace > Scripts > Update Scripts."
