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
  export CONTINUUM_URL="${CONTINUUM_URL:-http://127.0.0.1:${PERSONAL_SERVER_PORT:-8765}}"
  mkdir -p "$HOME/.jarvis"
  "$PY" personal_server/server.py >> "$HOME/.jarvis/personal_server.log" 2>&1 &
  SERVER_PID=$!
  trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT
  echo "Personal server on $CONTINUUM_URL (log: $HOME/.jarvis/personal_server.log)"
fi

echo "Starting JARVIS from $(pwd) with $PY (MEM0_ENABLED=$MEM0_ENABLED) ..."
exec "$PY" main.py
