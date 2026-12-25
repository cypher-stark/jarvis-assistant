@echo off
REM Shared personal-server host/key setup for Windows launchers.
REM No QR, no pairing login: one shared secret generated on this PC and pasted
REM once into the Android app's App key. Desktop JARVIS's
REM plugins/continuum_ask.py reads CONTINUUM_KEY automatically.
setlocal

set "JARVIS_KEY_DIR=%USERPROFILE%\.jarvis"
if not exist "%JARVIS_KEY_DIR%" mkdir "%JARVIS_KEY_DIR%"

if not defined PERSONAL_SERVER_HOST (
  set "JARVIS_TS_IP="
  where tailscale >nul 2>nul
  if not errorlevel 1 (
    for /f "tokens=*" %%I in ('tailscale ip -4 2^>nul') do if not defined JARVIS_TS_IP set "JARVIS_TS_IP=%%I"
  )
  if defined JARVIS_TS_IP (
    set "PERSONAL_SERVER_HOST=%JARVIS_TS_IP%"
  ) else (
    set "PERSONAL_SERVER_HOST=0.0.0.0"
  )
)

if not defined PERSONAL_SERVER_KEY (
  set "JARVIS_KEY_FILE=%JARVIS_KEY_DIR%\personal_server.key"
  if not exist "%JARVIS_KEY_FILE%" (
    where openssl >nul 2>nul
    if not errorlevel 1 (
      for /f "tokens=*" %%K in ('openssl rand -hex 24') do set "PERSONAL_SERVER_KEY=%%K"
    ) else (
      for /f "tokens=*" %%K in ('powershell -NoProfile -Command "[Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()"') do set "PERSONAL_SERVER_KEY=%%K"
    )
    >"%JARVIS_KEY_FILE%" echo %PERSONAL_SERVER_KEY%
    icacls "%JARVIS_KEY_FILE%" /inheritance:r /grant "%USERNAME%:F" >nul 2>nul
    echo Generated personal server key: %PERSONAL_SERVER_KEY%
  )
  if not defined PERSONAL_SERVER_KEY (
    set /p PERSONAL_SERVER_KEY=<"%JARVIS_KEY_FILE%"
  )
)

endlocal & set "PERSONAL_SERVER_HOST=%PERSONAL_SERVER_HOST%" & set "PERSONAL_SERVER_KEY=%PERSONAL_SERVER_KEY%" & set "CONTINUUM_KEY=%PERSONAL_SERVER_KEY%"
echo Personal server key file: %JARVIS_KEY_DIR%\personal_server.key (paste into Android App key)
