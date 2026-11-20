#!/usr/bin/env bash
# Desinstala la suite completa de Indie Now (CachyOS/Arch).
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
RESOLVE_SCRIPTS="$DATA/DaVinciResolve/Fusion/Scripts"
COPYPASTA="$RESOLVE_SCRIPTS/Utility/Copy Pasta V2"

echo "Se van a borrar:"
echo "  $DATA/IndieDL"
echo "  $DATA/Subs-Now"
echo "  $DATA/MusoSoup"
echo "  $APPS/indiedl.desktop  $APPS/indiesub.desktop  $APPS/musosoup.desktop"
echo "  $BIN/indiedl  $BIN/indiedl-cookies  $BIN/subs-now  $BIN/exportar-textplus  $BIN/musosoup"
echo "  temporizador systemd: indiedl-cookies.timer"
echo "  lanzador de Subtítulos en el menú de Resolve (si es el de Linux)"
echo "  port Linux de Copy Pasta V2 (se conservan config.lua y Presets/)"
echo
echo "Ojo: también se borran las configuraciones y cachés de las tres apps."
read -r -p "¿Confirmás? [s/N] " resp
if [ "${resp:-N}" != "s" ] && [ "${resp:-N}" != "S" ]; then
  echo "Cancelado."
  exit 0
fi

systemctl --user disable --now indiedl-cookies.timer 2>/dev/null || true
rm -f "$UNITS/indiedl-cookies.service" "$UNITS/indiedl-cookies.timer"
systemctl --user daemon-reload 2>/dev/null || true
rm -rf "$DATA/IndieDL" "$DATA/Subs-Now" "$DATA/MusoSoup"
rm -f "$APPS/indiedl.desktop" "$APPS/indiesub.desktop" "$APPS/musosoup.desktop"
rm -f "$BIN/indiedl" "$BIN/indiedl-cookies" "$BIN/subs-now" "$BIN/exportar-textplus" "$BIN/musosoup"

# Menú de Resolve: solo borramos lo que instaló esta suite (por su marcador).
if [ -d "$RESOLVE_SCRIPTS" ]; then
  while IFS= read -r -d '' lanzador; do
    if grep -q "indiedl-resolve-launcher-v1" "$lanzador" 2>/dev/null; then
      rm -f "$lanzador"
      rm -f "$(dirname "$lanzador")"/__pycache__/"$(basename "${lanzador%.py}")".*.pyc
    fi
  done < <(find "$RESOLVE_SCRIPTS" -maxdepth 3 -type f -name '*.py' -print0 2>/dev/null)
fi
if [ -f "$COPYPASTA/Copy Paste UI.lua" ] && grep -q "copypasta-linux-port-v1" "$COPYPASTA/Copy Paste UI.lua" 2>/dev/null; then
  rm -f "$COPYPASTA/Copy Paste UI.lua"
fi
rm -f "$COPYPASTA/CopyPastaHelper.py"
rm -rf "$COPYPASTA/venv"

update-desktop-database "$APPS" 2>/dev/null || true
echo "Listo. La extensión del navegador se quita desde chrome://extensions."
