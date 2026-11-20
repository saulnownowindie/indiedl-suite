#!/usr/bin/env bash
# Sincroniza el código canónico de indiedl-suite hacia los repos por app.
#
# Uso:
#   REPOS_DIR=~/mis-repos ./scripts/sync_repos.sh
#
# El suite SIEMPRE es la fuente de verdad. Este script NUNCA borra nada en los
# destinos: así se preservan los experimentos locales (Cortes-Auto/,
# Cortes-Automaticos/, app/cortes.py, app/verificar.py) que viven sólo en los
# repos hermanos y están excluidos en el .gitignore del suite.
#
# Requiere rsync. No toca .git ni hace commits: después de correrlo, revisá
# `git -C <repo> status` y commiteá vos (o el agente) con `git commit`.
set -euo pipefail

SUITE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPOS_DIR="${REPOS_DIR:-/tmp/opencode/repos}"
COMMON=(--exclude='__pycache__/' --exclude='*.pyc' --exclude='*.log'
        --exclude='.venv/' --exclude='venv/' --exclude='config.json'
        --exclude='*_config.json' --exclude='*.bin' --exclude='*.srt')

sync() { # <repo> <origen relativo al suite> <destino relativo al repo>
  local repo="$1" src="$2" dst="$3"
  local target="$REPOS_DIR/$repo/$dst"
  [ -d "$REPOS_DIR/$repo/.git" ] || { echo "Falta el repo: $repo" >&2; exit 1; }
  mkdir -p "$target"
  rsync -a "${COMMON[@]}" "$SUITE/$src/" "$target/"
  echo "  $repo: $src -> $dst"
}

copyfile() { # <repo> <origen> <destino>
  local repo="$1" src="$2" dst="$3"
  local target="$REPOS_DIR/$repo/$dst"
  mkdir -p "$(dirname "$target")"
  cp -a "$SUITE/$src" "$target"
  echo "  $repo: $src -> $dst"
}

echo "Sincronizando desde $SUITE hacia $REPOS_DIR"

# ── indiedl: descargador + extensión + Windows ────────────────
sync indiedl descargador/app app
sync indiedl descargador/browser-extension browser-extension
sync indiedl descargador/installer installer
copyfile indiedl descargador/requirements.txt requirements.txt
copyfile indiedl descargador/INSTALAR.bat INSTALAR.bat
copyfile indiedl descargador/Iniciar\ IndieDL.bat "Iniciar IndieDL.bat"
copyfile indiedl descargador/instalar_tarea.bat instalar_tarea.bat
copyfile indiedl descargador/refresh_yt_cookies.task.xml refresh_yt_cookies.task.xml
copyfile indiedl descargador/config.example.json config.example.json
# El repo mantiene además copias viejas en la raíz; las alineamos para que
# nadie use una versión desactualizada por error.
for f in indiedl.py indiedl_core.py indiedl_ui.py analizar_media.py launcher.pyw; do
  copyfile indiedl "descargador/app/$f" "$f"
done

# ── subs-now: transcripción (no se tocan cortes propios) ──────
sync subs-now subs/app app
copyfile subs-now subs/requirements.txt requirements.txt
copyfile subs-now subs/requirements-dev.txt requirements-dev.txt
copyfile subs-now subs/installer/instalar.ps1 installer/instalar.ps1
copyfile subs-now subs/INSTALAR.bat INSTALAR.bat
copyfile subs-now subs/Iniciar\ Subtitulos.bat "Iniciar Subtitulos.bat"
copyfile subs-now subs/Iniciar\ Auto-Corte.bat "Iniciar Auto-Corte.bat"
copyfile subs-now subs/ejecutar_autocut.sh ejecutar_autocut.sh
copyfile subs-now subs/compilar.bat compilar.bat

# ── laburo-musosoup-guiones: consolidateur ────────────────────
# El README del repo está escrito para "Windows recién formateado" y es más
# detallado que el del suite: se conserva. fix_musosoup_linux.py es un parche
# obsoleto (ya no se usa; verificar.py es el mecanismo válido).
rsync -a "${COMMON[@]}" --exclude='README.md' --exclude='fix_musosoup_linux.py' \
  "$SUITE/musosoup/" "$REPOS_DIR/laburo-musosoup-guiones/"
echo "  laburo-musosoup-guiones: musosoup -> . (README del repo conservado)"
copyfile laburo-musosoup-guiones musosoup/requirements.txt requirements.txt
copyfile laburo-musosoup-guiones musosoup/INSTALAR_DESDE_CERO.bat INSTALAR_DESDE_CERO.bat
copyfile laburo-musosoup-guiones musosoup/EJECUTAR_MUSOSOUP_DIARIO.bat EJECUTAR_MUSOSOUP_DIARIO.bat
copyfile laburo-musosoup-guiones musosoup/instalar_arch.sh instalar_arch.sh
copyfile laburo-musosoup-guiones musosoup/ejecutar.sh ejecutar.sh
copyfile laburo-musosoup-guiones musosoup/musosoup_config.example.json musosoup_config.example.json

echo
echo "Listo. Revisá los cambios:"
for repo in indiedl subs-now laburo-musosoup-guiones; do
  echo "  git -C $REPOS_DIR/$repo status"
done
