@echo off
setlocal
cd /d "%~dp0"
if not defined MEM0_ENABLED set MEM0_ENABLED=1

set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
if exist "venv\Scripts\python.exe" if "%PY%"=="python" set PY=venv\Scripts\python.exe

if "%JARVIS_PERSONAL_SERVER%"=="1" (
  call personal_server\key_setup.bat
  if not defined PERSONAL_SERVER_PORT set PERSONAL_SERVER_PORT=8765
  if not defined CONTINUUM_URL set CONTINUUM_URL=http://127.0.0.1:%PERSONAL_SERVER_PORT%
  start "JARVIS Personal Server" /b "%PY%" personal_server\server.py >> "%USERPROFILE%\.jarvis\personal_server.log" 2>&1
  echo Personal server on %CONTINUUM_URL% (host: %PERSONAL_SERVER_HOST%)
)

echo Starting JARVIS from %CD% with %PY% (MEM0_ENABLED=%MEM0_ENABLED%) ...
"%PY%" main.py %*
