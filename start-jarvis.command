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

echo "Starting JARVIS from $(pwd) with $PY (MEM0_ENABLED=$MEM0_ENABLED) ..."
exec "$PY" main.py
