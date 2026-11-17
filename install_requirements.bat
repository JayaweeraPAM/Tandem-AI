@echo off
title Tandem AI - install libraries
cd /d "%~dp0"
echo Installing Python libraries for Tandem AI...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (echo. & echo Install FAILED. Is Python 3.10+ installed and on PATH? & pause & exit /b 1)
echo.
echo Installing the Chromium browser used for page checks...
python -m playwright install chromium
echo.
where npm >nul 2>nul
if errorlevel 1 (
  echo NOTE: Node.js is not installed. React/Vite builds need it.
  echo       Install with:  winget install OpenJS.NodeJS.LTS
) else (
  echo Node.js found.
)
echo.
echo Done. Start the app with:  python agent.py   (classic window: python agent.py --classic)
pause
