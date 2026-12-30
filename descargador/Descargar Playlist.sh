#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
PY=venv/bin/python
[ -x "$PY" ] || PY=python
exec "$PY" "$(dirname "$0")/app/playlist_downloader.py" "$@"