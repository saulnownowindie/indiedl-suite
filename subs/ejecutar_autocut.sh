#!/usr/bin/env bash
# Lanza la ventana de Auto-corte (misma interfaz que el resto de Indie Now).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Venv instalado por cachyos/subs/instalar.sh; si no existe, system python.
PY="${XDG_DATA_HOME:-$HOME/.local/share}/Subs-Now/venv/bin/python"
if [ ! -x "$PY" ]; then
  if [ -x "$HERE/venv/bin/python" ]; then PY="$HERE/venv/bin/python"; else PY="python3"; fi
fi

exec "$PY" "$HERE/app/autocut_ui.py" "$@"
