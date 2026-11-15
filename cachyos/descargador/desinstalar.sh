#!/usr/bin/env bash
# Desinstala Indie Now DL (CachyOS/Arch).
set -euo pipefail

PREFIX="${PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/IndieDL}"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"

echo "Se va a borrar:"
echo "  $PREFIX"
echo "  $APPS/indiedl.desktop"
echo "  $BIN/indiedl"
echo "  temporizador systemd: indiedl-cookies.timer"
echo
read -r -p "¿Confirmás? [s/N] " resp
if [ "${resp:-N}" != "s" ] && [ "${resp:-N}" != "S" ]; then
  echo "Cancelado."
  exit 0
fi

systemctl --user disable --now indiedl-cookies.timer 2>/dev/null || true
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/indiedl-cookies.service" \
      "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/indiedl-cookies.timer"
systemctl --user daemon-reload 2>/dev/null || true
rm -rf "$PREFIX"
rm -f "$APPS/indiedl.desktop" "$BIN/indiedl" "$BIN/indiedl-cookies"
update-desktop-database "$APPS" 2>/dev/null || true
echo "Listo. También podés quitar la extensión desde chrome://extensions."
