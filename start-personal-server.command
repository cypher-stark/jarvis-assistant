#!/bin/bash
# Double-click to run the standalone JARVIS personal server (no pairing).
cd "$(dirname "$0")" || exit 1
PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"
# Tailscale tailnet-only when available (no App key needed on Android), else
# 0.0.0.0 WITH a generated shared key — never an open API on shared Wi-Fi.
source personal_server/key_setup.sh
exec "$PY" personal_server/server.py
