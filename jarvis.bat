@echo off
setlocal
set ROOT=%~dp0
if exist "%ROOT%.venv\Scripts\python.exe" (
  "%ROOT%.venv\Scripts\python.exe" "%ROOT%jarvis_cli.py" %*
  exit /b %errorlevel%
)
if exist "%ROOT%venv\Scripts\python.exe" (
  "%ROOT%venv\Scripts\python.exe" "%ROOT%jarvis_cli.py" %*
  exit /b %errorlevel%
)
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%ROOT%jarvis_cli.py" %*
  exit /b %errorlevel%
)
python "%ROOT%jarvis_cli.py" %*
