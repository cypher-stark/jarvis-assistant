#!/bin/bash
# Double-click to run the standalone JARVIS personal server (no pairing).
cd "$(dirname "$0")" || exit 1
PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"
# Bind 0.0.0.0 so your Android phone can reach it over Tailscale or the same Wi-Fi.
# Set PERSONAL_SERVER_KEY if exposing it beyond your private network.
export PERSONAL_SERVER_HOST="${PERSONAL_SERVER_HOST:-0.0.0.0}"
exec "$PY" personal_server/server.py
