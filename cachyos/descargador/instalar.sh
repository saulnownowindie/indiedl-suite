#!/usr/bin/env bash
# Instalador de Indie Now DL para CachyOS / Arch Linux (y otras distros).
# Uso:  ./instalar.sh
#       PREFIX=/otra/ruta ./instalar.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUITE="$(cd "$HERE/../.." && pwd)"
PREFIX="${PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/IndieDL}"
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
    xdg-user-dirs desktop-file-utils git nodejs npm \
    fontconfig ttf-liberation ttf-dejavu noto-fonts || true
  # Diálogos nativos en KDE (opcional)
  sudo pacman -S --needed --noconfirm kdialog || true
elif command -v dnf >/dev/null 2>&1; then
  log "Dependencias del sistema (dnf)"
  sudo dnf install -y python3 python3-pip python3-tkinter xdg-utils \
    desktop-file-utils xdg-user-dirs git nodejs npm \
    fontconfig liberation-sans-fonts dejavu-sans-fonts \
    google-noto-sans-mono-fonts ffmpeg-free || true
elif command -v apt >/dev/null 2>&1; then
  log "Dependencias del sistema (apt)"
  sudo apt-get update -qq
  sudo apt-get install -y -qq python3 python3-pip python3-tk python3-venv \
    ffmpeg xdg-utils desktop-file-utils xdg-user-dirs git nodejs npm \
    fonts-liberation fonts-dejavu fonts-noto-mono zenity || true
else
  log "No detecté pacman/dnf/apt. Asegurate de tener Python, Tk, ffmpeg y xdg-utils."
fi

# ── 2. Copiar la app ────────────────────────────────────────
log "Copiando la aplicación"
cp -a "$SUITE/descargador/app/." "$PREFIX/"
cp -a "$SUITE/cachyos/common/plat_compat.py" "$PREFIX/plat_compat.py"
cp -a "$HERE/parche.py" "$PREFIX/parche.py"
rm -rf "$PREFIX/browser-extension"
cp -a "$SUITE/descargador/browser-extension" "$PREFIX/browser-extension"
cp -a "$SUITE/descargador/requirements.txt" "$PREFIX/requirements.txt"

# ── 3. Entorno virtual + dependencias ───────────────────────
log "Entorno virtual"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PYTHON" -m venv "$PREFIX/venv"
fi
"$PREFIX/venv/bin/python" -m pip install --quiet --upgrade pip
if ! "$PREFIX/venv/bin/python" -m pip install --quiet -r "$PREFIX/requirements.txt"; then
  echo "ERROR: pip no pudo instalar las dependencias del descargador." >&2
  echo "Si tu Python es muy nuevo y falta algún wheel, probá con una versión" >&2
  echo "anterior del intérprete:  PYTHON=python3.13 ./instalar.sh" >&2
  exit 1
fi

# ── 3b. Proveedor de PO token (YouTube) ────────────────────
# El plugin de Python necesita el script generador de tokens. Se instala en la
# ruta por defecto que busca yt-dlp: ~/bgutil-ytdlp-pot-provider.
log "Proveedor de PO token para YouTube"
POT_DIR="${POT_DIR:-$HOME/bgutil-ytdlp-pot-provider}"
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 && command -v git >/dev/null 2>&1; then
  POT_VERSION="${POT_VERSION:-2.0.2}"
  if [ ! -d "$POT_DIR/.git" ]; then
    git clone --depth 1 --single-branch --branch "$POT_VERSION" \
      https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git "$POT_DIR" || true
  fi
  if [ -d "$POT_DIR/server" ]; then
    (cd "$POT_DIR/server" && npm ci --silent && npx tsc) || \
      log "No se pudo compilar el proveedor POT; YouTube podría pedir verificación."
  fi
else
  log "Sin Node/npm/git: el proveedor POT no se instaló (YouTube podría pedir verificación)."
fi

# ── 4. Parches Linux ────────────────────────────────────────
log "Aplicando parches de Linux"
"$PREFIX/venv/bin/python" "$PREFIX/parche.py" "$PREFIX"

# ── 5. Registrar ytdl:// ────────────────────────────────────
log "Registrando el protocolo ytdl://"
"$PREFIX/venv/bin/python" "$PREFIX/indiedl.py" --register-only || true

# ── 6. Acceso en el menú ────────────────────────────────────
log "Acceso en el menú"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
cat > "$APPS/indiedl.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=Indie Now DL
Comment=Descargador de videos, audios e imágenes
Exec="$PREFIX/venv/bin/python" "$PREFIX/indiedl.py" %u
Icon=video-x-generic
Terminal=false
Categories=AudioVideo;
MimeType=x-scheme-handler/ytdl;
EOD
update-desktop-database "$APPS" 2>/dev/null || true
xdg-mime default indiedl.desktop x-scheme-handler/ytdl 2>/dev/null || true

# ── 7. Lanzador en ~/.local/bin ─────────────────────────────
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
mkdir -p "$BIN"
cat > "$BIN/indiedl" <<EOD
#!/usr/bin/env bash
exec "$PREFIX/venv/bin/python" "$PREFIX/indiedl.py" "\$@"
EOD
chmod +x "$BIN/indiedl"

# ── 8. Refresco automático de cookies de YouTube (systemd) ──
# Equivalente Linux de la tarea programada de Windows: al iniciar sesión
# (OnStartupSec) y todos los días a las 04:00 (OnCalendar, con Persistent
# para recuperar corridas perdidas si la PC estaba apagada). El módulo
# lee la base de cookies con una copia inmutable, así que no importa si
# el navegador está abierto.
log "Refresco automático de cookies de YouTube (systemd --user)"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNITS"
cat > "$UNITS/indiedl-cookies.service" <<EOD
[Unit]
Description=IndieDL: refresca las cookies de YouTube (archivo propio)

[Service]
Type=oneshot
ExecStart="$PREFIX/venv/bin/python" "$PREFIX/refresh_yt_cookies.py"
WorkingDirectory=$PREFIX
EOD
cat > "$UNITS/indiedl-cookies.timer" <<EOD
[Unit]
Description=IndieDL: agenda de refresco de cookies de YouTube

[Timer]
OnCalendar=*-*-* 04:00:00
Persistent=true
OnStartupSec=90s
Unit=indiedl-cookies.service

[Install]
WantedBy=timers.target
EOD
cat > "$BIN/indiedl-cookies" <<EOD
#!/usr/bin/env bash
# Refresco manual de las cookies de YouTube de IndieDL.
exec "$PREFIX/venv/bin/python" "$PREFIX/yt_cookies.py" --forzar "\$@"
EOD
chmod +x "$BIN/indiedl-cookies"
systemctl --user daemon-reload 2>/dev/null || true
systemctl --user enable --now indiedl-cookies.timer 2>/dev/null || true
if systemctl --user is-enabled indiedl-cookies.timer >/dev/null 2>&1; then
  echo "  temporizador activo: $(systemctl --user is-enabled indiedl-cookies.timer)"
else
  echo "  (aviso) no pude activar el temporizador; activalo con:"
  echo "    systemctl --user enable --now indiedl-cookies.timer"
fi

cat <<EOF

Listo. Indie Now DL quedó en:
  $PREFIX

Abrilo desde el menú ("Indie Now DL") o con:
  $BIN/indiedl

Cookies de YouTube: se refrescan solas (04:00 y al iniciar sesión).
  Manual: $BIN/indiedl-cookies   ·   Estado: systemctl --user status indiedl-cookies.timer
  Registro: journalctl --user -u indiedl-cookies.service

Extensión de Chromium/Helium:
  $PREFIX/browser-extension
  chrome://extensions → Modo de desarrollador → Cargar descomprimida

Desinstalar:
  $HERE/desinstalar.sh
EOF
