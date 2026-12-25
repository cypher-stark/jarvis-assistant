#!/bin/bash
# Shared personal-server host/key setup, sourced by start-jarvis.command and
# start-personal-server.command.
#
# No QR, no pairing login. Two private-by-default modes:
#   1. Tailscale is up -> bind ONLY the tailnet IP. Tailscale IS the auth
#      boundary, so the Android app needs no key at all (install & talk).
#   2. No Tailscale     -> bind 0.0.0.0 WITH a generated shared X-App-Key
#      so nobody on shared Wi-Fi can use your Gemini quota.
# Desktop JARVIS's plugins/continuum_ask.py reads the same key automatically.

_jarvis_key_dir="$HOME/.jarvis"
mkdir -p "$_jarvis_key_dir"

_jarvis_ts_ip=""
if command -v tailscale >/dev/null 2>&1; then
  _jarvis_ts_ip="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
fi
_jarvis_tailnet_mode=0
if [[ -z "${PERSONAL_SERVER_HOST:-}" ]]; then
  if [[ -n "$_jarvis_ts_ip" && -z "${PERSONAL_SERVER_KEY:-}" ]]; then
    PERSONAL_SERVER_HOST="0.0.0.0"   # guard in server.py allows loopback + tailnet only
    _jarvis_tailnet_mode=1
  else
    PERSONAL_SERVER_HOST="0.0.0.0"
  fi
fi
export PERSONAL_SERVER_HOST
if [[ "$_jarvis_tailnet_mode" == "1" ]]; then
  export PERSONAL_SERVER_TAILNET_ONLY=1
fi

_jarvis_new_key=0
if [[ "$_jarvis_tailnet_mode" == "0" && -z "${PERSONAL_SERVER_KEY:-}" ]]; then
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
elif [[ "$_jarvis_tailnet_mode" == "1" ]]; then
  # Tailnet-only: no App key in the APK, no key typing on the phone.
  PERSONAL_SERVER_KEY=""
fi
export PERSONAL_SERVER_KEY
export CONTINUUM_KEY="$PERSONAL_SERVER_KEY"

if [[ "$_jarvis_new_key" == "1" ]]; then
  echo "Generated personal server key: $PERSONAL_SERVER_KEY"
fi
if [[ "$_jarvis_tailnet_mode" == "1" ]]; then
  echo "Tailscale tailnet mode: loopback + $_jarvis_ts_ip only (no App key needed on Android)"
else
  echo "Personal server key file: $_jarvis_key_dir/personal_server.key (paste into Android ⚙ App key)"
fi
