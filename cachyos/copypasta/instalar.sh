#!/usr/bin/env bash
# Instala el port Linux de Copy Pasta V2 (DaVinci Resolve Studio) en
# CachyOS / Arch Linux. Uso:  ./instalar.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
UTIL="${XDG_DATA_HOME:-$HOME/.local/share}/DaVinciResolve/Fusion/Scripts/Utility"
PREFIX="${COPYPASTA_DIR:-$UTIL/Copy Pasta V2}"

log() { printf '\n== %s\n' "$*"; }

command -v "$PYTHON" >/dev/null 2>&1 || {
  echo "No encontré $PYTHON. Instalá Python primero." >&2
  exit 1
}

log "Destino: $PREFIX"

# ── 1. Herramientas del sistema ─────────────────────────────
# wl-clipboard para Wayland (Plasma/KDE) y xclip para X11/XWayland.
if command -v pacman >/dev/null 2>&1; then
  log "Dependencias del sistema (pacman / CachyOS)"
  sudo pacman -S --needed --noconfirm wl-clipboard xclip python || true
elif command -v dnf >/dev/null 2>&1; then
  log "Dependencias del sistema (dnf)"
  sudo dnf install -y wl-clipboard xclip python3 python3-pillow || true
elif command -v apt >/dev/null 2>&1; then
  log "Dependencias del sistema (apt)"
  sudo apt-get update -qq
  sudo apt-get install -y -qq wl-clipboard xclip python3 python3-venv python3-pil || true
else
  log "No detecté pacman/dnf/apt. Asegurate de tener wl-clipboard o xclip."
fi

# ── 2. Archivos del plugin ──────────────────────────────────
log "Copiando el asistente y generando el Lua para Linux"
mkdir -p "$PREFIX/Presets"
install -m 0755 "$HERE/CopyPastaHelper.py" "$PREFIX/CopyPastaHelper.py"

"$PYTHON" "$HERE/parche_copypasta.py" \
  --source "$HERE/vendor/Copy Paste UI.lua" \
  --output "$PREFIX/Copy Paste UI.lua"

# ── 3. config.lua con una ruta válida de Linux ──────────────
SAVE_DIR="${XDG_DOCUMENTS_DIR:-$HOME/Documents}/Davinci Resolve Copy Pasta V2"
if [ ! -f "$PREFIX/config.lua" ]; then
  log "Creando config.lua"
  cat > "$PREFIX/config.lua" <<EOD
return {
  saveDir = [[$SAVE_DIR]],
  pasteColor = "Blue",
  lastPreset = "--- Custom ---",
  keepOriginal = true,
  keepAlpha = true,
  imageFormat = "auto",
  copyAlpha = false
}
EOD
elif grep -qE 'saveDir *= *\[\[[A-Za-z]:[\\/]' "$PREFIX/config.lua"; then
  # Config copiado de Windows: la ruta C:\Users\... no existe acá.
  log "Corrigiendo saveDir de Windows en config.lua"
  "$PYTHON" - "$PREFIX/config.lua" "$SAVE_DIR" <<'PY'
import re
import sys
from pathlib import Path

ruta = Path(sys.argv[1])
destino = sys.argv[2].replace("\\", "\\\\")
texto = ruta.read_text(encoding="utf-8", errors="replace")
texto, n = re.subn(
    r"saveDir\s*=\s*\[\[[^\]]*\]\]",
    "saveDir = [[" + destino + "]]",
    texto,
    count=1,
)
ruta.write_text(texto, encoding="utf-8")
print("  saveDir →", sys.argv[2], "(reemplazos: %d)" % n)
PY
fi
mkdir -p "$SAVE_DIR"

# ── 4. Pillow en un venv propio del plugin ──────────────────
log "Entorno de Python (Pillow)"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PYTHON" -m venv "$PREFIX/venv" || true
fi
if [ -x "$PREFIX/venv/bin/python" ]; then
  "$PREFIX/venv/bin/python" -m pip install --quiet --upgrade pip || true
  if ! "$PREFIX/venv/bin/python" -m pip install --quiet pillow; then
    echo "  ! No se pudo instalar Pillow en el venv; se usará python3 del sistema." >&2
  fi
fi

# ── 5. Verificación ─────────────────────────────────────────
log "Verificando"
if [ -x "$PREFIX/venv/bin/python" ] && "$PREFIX/venv/bin/python" -c "import PIL" 2>/dev/null; then
  echo "  ok Pillow en $PREFIX/venv"
elif "$PYTHON" -c "import PIL" 2>/dev/null; then
  echo "  ok Pillow en $PYTHON (sin venv)"
else
  echo "  ! Falta Pillow. Instalalo con: sudo pacman -S python-pillow" >&2
fi

if command -v wl-copy >/dev/null 2>&1 || command -v xclip >/dev/null 2>&1; then
  echo "  ok portapapeles (wl-clipboard/xclip)"
else
  echo "  ! Falta wl-clipboard (Wayland) o xclip (X11)." >&2
fi

grep -q "copypasta-linux-port-v1" "$PREFIX/Copy Paste UI.lua" \
  && echo "  ok Lua adaptado a Linux"

cat <<EOF

Listo. Copy Pasta V2 quedó en:
  $PREFIX

En DaVinci Resolve:
  Workspace > Scripts > Update Scripts
  (o reiniciá Resolve)

Después aparece en:
  Workspace > Scripts > Copy Pasta V2 > Copy Paste UI

Asignale un atajo desde:
  DaVinci Resolve > Keyboard Customization > Workspace > Scripts

Desinstalar:
  $HERE/desinstalar.sh
EOF
