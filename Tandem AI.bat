@echo off
rem Tandem AI launcher: starts the app with no console window.
rem The desktop shortcut "Tandem AI" points here and carries the Tandem icon.
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0agent.py"
) else (
  rem no pythonw on PATH: fall back to python in a minimized window
  start "Tandem AI" /min python "%~dp0agent.py"
)
exit /b
