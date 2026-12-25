@echo off
setlocal
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
if exist "venv\Scripts\python.exe" if "%PY%"=="python" set PY=venv\Scripts\python.exe
"%PY%" personal_server\server.py %*
