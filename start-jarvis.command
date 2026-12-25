#!/bin/zsh
# Launch hero JARVIS (aka JARVIS) with Mem0, Silero VAD, and Neural Voice Lock.
set -euo pipefail
cd "$(dirname "$0")"

export MEM0_ENABLED="${MEM0_ENABLED:-1}"

if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
elif [[ -x "venv/bin/python" ]]; then
  PY="venv/bin/python"
else
  PY="python3"
fi

if [[ "${JARVIS_PERSONAL_SERVER:-0}" == "1" ]]; then
  # Tailscale tailnet-only when available (no App key needed on Android), else
  # 0.0.0.0 WITH a generated shared key — never an open API on shared Wi-Fi.
  source personal_server/key_setup.sh
  _jarvis_url_host="${PERSONAL_SERVER_HOST:-127.0.0.1}"
  [[ "$_jarvis_url_host" == "0.0.0.0" ]] && _jarvis_url_host="127.0.0.1"
  export CONTINUUM_URL="${CONTINUUM_URL:-http://$_jarvis_url_host:${PORT:-${PERSONAL_SERVER_PORT:-8765}}}"
  mkdir -p "$HOME/.jarvis"
  "$PY" personal_server/server.py >> "$HOME/.jarvis/personal_server.log" 2>&1 &
  SERVER_PID=$!
  trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT
  echo "Personal server on $CONTINUUM_URL (host: $PERSONAL_SERVER_HOST, log: $HOME/.jarvis/personal_server.log)"
fi

echo "Starting JARVIS from $(pwd) with $PY (MEM0_ENABLED=$MEM0_ENABLED) ..."
exec "$PY" main.py
