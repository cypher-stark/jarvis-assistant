#!/bin/bash
# Double-click to run the standalone JARVIS personal server (no pairing).
cd "$(dirname "$0")" || exit 1
PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"
# Tailscale IP when available, else 0.0.0.0 WITH a generated shared key —
# never an open unauthenticated API on shared Wi-Fi.
source personal_server/key_setup.sh
exec "$PY" personal_server/server.py
