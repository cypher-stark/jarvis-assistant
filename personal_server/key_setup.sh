#!/bin/bash
# Shared personal-server host/key setup, sourced by start-jarvis.command and
# start-personal-server.command.
#
# No QR, no pairing login: just one shared secret generated on the Mac and
# pasted once into the Android app's ⚙ App key. Desktop JARVIS's
# plugins/continuum_ask.py reads the same key automatically.

_jarvis_key_dir="$HOME/.jarvis"
mkdir -p "$_jarvis_key_dir"

if [[ -z "${PERSONAL_SERVER_HOST:-}" ]]; then
  _jarvis_ts_ip=""
  if command -v tailscale >/dev/null 2>&1; then
    _jarvis_ts_ip="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
  fi
  # Tailscale IP restricts traffic to your tailnet; otherwise bind 0.0.0.0 WITH a key.
  PERSONAL_SERVER_HOST="${_jarvis_ts_ip:-0.0.0.0}"
fi
export PERSONAL_SERVER_HOST

_jarvis_new_key=0
if [[ -z "${PERSONAL_SERVER_KEY:-}" ]]; then
  _jarvis_key_file="$_jarvis_key_dir/personal_server.key"
  if [[ ! -s "$_jarvis_key_file" ]]; then
    if command -v openssl >/dev/null 2>&1; then
      openssl rand -hex 24 > "$_jarvis_key_file"
    else
      python3 -c 'import secrets; print(secrets.token_hex(24))' > "$_jarvis_key_file"
    fi
    chmod 600 "$_jarvis_key_file"
    _jarvis_new_key=1
  fi
  PERSONAL_SERVER_KEY="$(tr -d '\r\n' < "$_jarvis_key_file")"
fi
export PERSONAL_SERVER_KEY
export CONTINUUM_KEY="$PERSONAL_SERVER_KEY"

if [[ "$_jarvis_new_key" == "1" ]]; then
  echo "Generated personal server key: $PERSONAL_SERVER_KEY"
fi
echo "Personal server key file: $_jarvis_key_dir/personal_server.key (paste into Android ⚙ App key)"
