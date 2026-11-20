#!/usr/bin/env bash
# Instalador de Indie Now Subtítulos para CachyOS / Arch Linux.
# Uso:  ./instalar.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUITE="$(cd "$HERE/../.." && pwd)"
PREFIX="${PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/Subs-Now}"
PYTHON="${PYTHON:-python3}"

log() { printf '\n== %s\n' "$*"; }

command -v "$PYTHON" >/dev/null 2>&1 || {
  echo "No encontré $PYTHON. Instalá Python primero." >&2
  exit 1
}

log "Destino: $PREFIX"
mkdir -p "$PREFIX"

# ── 1. Dependencias del sistema ─────────────────────────────
if command -v pacman >/dev/null 2>&1; then
  log "Dependencias del sistema (pacman / CachyOS)"
  sudo pacman -S --needed --noconfirm python tk ffmpeg xdg-utils \
    xdg-user-dirs desktop-file-utils \
    fontconfig ttf-liberation ttf-dejavu noto-fonts || true
  sudo pacman -S --needed --noconfirm kdialog || true
elif command -v dnf >/dev/null 2>&1; then
  log "Dependencias del sistema (dnf)"
  sudo dnf install -y python3 python3-pip python3-tkinter xdg-utils \
    desktop-file-utils xdg-user-dirs \
    fontconfig liberation-sans-fonts dejavu-sans-fonts \
    google-noto-sans-mono-fonts ffmpeg-free || true
elif command -v apt >/dev/null 2>&1; then
  log "Dependencias del sistema (apt)"
  sudo apt-get update -qq
  sudo apt-get install -y -qq python3 python3-pip python3-tk python3-venv \
    ffmpeg xdg-utils desktop-file-utils xdg-user-dirs \
    fonts-liberation fonts-dejavu fonts-noto-mono zenity || true
else
  log "No detecté pacman/dnf/apt. Asegurate de tener Python, Tk, ffmpeg y xdg-utils."
fi

# ── 2. Copiar la app ────────────────────────────────────────
log "Copiando la aplicación"
cp -a "$SUITE/subs/app/." "$PREFIX/"
cp -a "$SUITE/cachyos/common/plat_compat.py" "$PREFIX/plat_compat.py"
cp -a "$HERE/parche.py" "$PREFIX/parche.py"
# parche.py busca este archivo a su lado para reemplazar el launcher de Resolve.
cp -a "$HERE/SubsSaul.linux.py" "$PREFIX/SubsSaul.linux.py"
cp -a "$SUITE/subs/requirements.txt" "$PREFIX/requirements.txt"

# ── 3. Entorno virtual + dependencias ───────────────────────
log "Entorno virtual"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PYTHON" -m venv "$PREFIX/venv"
fi
"$PREFIX/venv/bin/python" -m pip install --quiet --upgrade pip
# torch/onnxruntime/ctranslate2 son los que pueden tardar (y los únicos que
# pueden no tener wheel para un Python muy nuevo).
if ! "$PREFIX/venv/bin/python" -m pip install --quiet -r "$PREFIX/requirements.txt"; then
  echo "ERROR: pip no pudo instalar las dependencias de Subtítulos." >&2
  echo "torch/onnxruntime/ctranslate2 no siempre tienen wheel para el Python" >&2
  echo "más nuevo. Probá con una versión anterior:" >&2
  echo "  PYTHON=python3.13 ./instalar.sh" >&2
  echo "(crea el venv de nuevo:  rm -rf $PREFIX/venv  antes de reintentar)" >&2
  exit 1
fi

# ── 4. Parches Linux ────────────────────────────────────────
log "Aplicando parches de Linux"
"$PREFIX/venv/bin/python" "$PREFIX/parche.py" "$PREFIX"

# ── 5. Acceso en el menú ────────────────────────────────────
log "Acceso en el menú"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
cat > "$APPS/indiesub.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=Indie Now Subtítulos
Comment=Subtítulos para DaVinci Resolve
Exec="$PREFIX/venv/bin/python" "$PREFIX/subtitulos.py"
Icon=accessories-text-editor
Terminal=false
Categories=AudioVideo;Video;
EOD
update-desktop-database "$APPS" 2>/dev/null || true

# ── 5b. Menú Scripts de DaVinci Resolve (Linux) ─────────────
# El lanzador que venía de Windows busca %LOCALAPPDATA%\IndieDL\subs y
# pythonw.exe: en Linux siempre decía "Indie Now no está instalado". Acá se
# reemplaza por uno que usa el venv de este PREFIX.
log "Menú Scripts de DaVinci Resolve"
RESOLVE_UTIL="${XDG_DATA_HOME:-$HOME/.local/share}/DaVinciResolve/Fusion/Scripts/Utility"
RESOLVE_LAUNCHER="$RESOLVE_UTIL/Indie Now - Subtitulos.py"
mkdir -p "$RESOLVE_UTIL"
if [ -f "$RESOLVE_LAUNCHER" ] && ! grep -q "indiedl-resolve-launcher-v1" "$RESOLVE_LAUNCHER" 2>/dev/null; then
  cp -a "$RESOLVE_LAUNCHER" "$RESOLVE_LAUNCHER.bak-$(date +%Y%m%d-%H%M%S)"
  echo "  (lanzador anterior de Windows respaldado)"
fi
cp -a "$HERE/IndieNowSubsResolve.py" "$RESOLVE_LAUNCHER"
chmod 0644 "$RESOLVE_LAUNCHER"
echo "  $RESOLVE_LAUNCHER"

# ── 5c. Lanzadores viejos de Windows en otras carpetas ──────
# Una instalación anterior desde Windows pudo dejar copias del launcher en
# Scripts/Edit (normalmente SubsSaul.py) o en otras páginas de Resolve. Si
# quedan, el menú las sigue mostrando y al abrirlas buscan %LOCALAPPDATA% y
# pythonw.exe: reaparece "Indie Now no está instalado" aunque Utility esté
# bien. Se respaldan y se reemplazan por el lanzador de Linux.
reemplazar_lanzadores_windows() {
  local scripts_dir="$1" legado
  [ -d "$scripts_dir" ] || return 0
  while IFS= read -r -d '' legado; do
    [ "$legado" = "$RESOLVE_LAUNCHER" ] && continue
    case "$legado" in
      *.bak|*.bak-*|*.disabled*) continue ;;
    esac
    grep -q "indiedl-resolve-launcher-v1" "$legado" 2>/dev/null && continue
    grep -q "Indie Now" "$legado" 2>/dev/null || continue
    grep -Eq "pythonw\.exe|IndieNow-Subtitulos\.exe|LOCALAPPDATA" \
      "$legado" 2>/dev/null || continue
    cp -a "$legado" "$legado.bak-$(date +%Y%m%d-%H%M%S)"
    cp -a "$HERE/IndieNowSubsResolve.py" "$legado"
    chmod 0644 "$legado"
    rm -f "$(dirname "$legado")"/__pycache__/"$(basename "${legado%.py}")".*.pyc
    echo "  (reemplazado lanzador de Windows: $legado)"
  done < <(find "$scripts_dir" -maxdepth 3 -type f -name '*.py' -print0 2>/dev/null)
}
reemplazar_lanzadores_windows "$(dirname "$RESOLVE_UTIL")"

# ── 6. Lanzador en ~/.local/bin ─────────────────────────────
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
mkdir -p "$BIN"
cat > "$BIN/subs-now" <<EOD
#!/usr/bin/env bash
exec "$PREFIX/venv/bin/python" "$PREFIX/subtitulos.py" "\$@"
EOD
chmod +x "$BIN/subs-now"

# Exportador independiente de Text+ (lee la timeline con las correcciones
# hechas a mano y escribe el SRT "verdad" para comparar/calibrar).
cat > "$BIN/exportar-textplus" <<EOD
#!/usr/bin/env bash
exec "$PREFIX/venv/bin/python" "$PREFIX/ExportarTextPlus.py" "\$@"
EOD
chmod +x "$BIN/exportar-textplus"

# Auto-corte: ventana con la misma interfaz, sin pasar comandos.
cat > "$BIN/auto-corte" <<EOD
#!/usr/bin/env bash
exec "$PREFIX/venv/bin/python" "$PREFIX/autocut_ui.py" "\$@"
EOD
chmod +x "$BIN/auto-corte"

cat <<EOF

Listo. Indie Now Subtítulos quedó en:
  $PREFIX

Abrilo desde el menú ("Indie Now Subtítulos") o con:
  $BIN/subs-now

Para exportar los Text+ ya corregidos a SRT (sin abrir la interfaz):
  $BIN/exportar-textplus

Requiere DaVinci Resolve abierto con un proyecto y una timeline.
Resolve en Linux se busca en /opt/resolve (rutas de scripting estándar).

Desinstalar:
  $HERE/desinstalar.sh
EOF
