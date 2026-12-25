#!/usr/bin/env bash
# Launch standalone JARVIS personal server (no pairing) on Linux and macOS.
set -euo pipefail
cd "$(dirname "$0")"
if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
elif [[ -x "venv/bin/python" ]]; then
  PY="venv/bin/python"
else
  PY="python3"
fi
# Same shared-key + Tailscale/LAN bind as macOS and Windows launchers.
source personal_server/key_setup.sh
exec "$PY" personal_server/server.py "$@"
