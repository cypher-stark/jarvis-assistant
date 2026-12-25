#!/bin/bash
# Double-click to run the standalone JARVIS personal server (no pairing).
cd "$(dirname "$0")" || exit 1
PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"
exec "$PY" personal_server/server.py
