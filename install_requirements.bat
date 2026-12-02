@echo off
setlocal EnableExtensions
title Tandem AI - full installer
cd /d "%~dp0"

echo ============================================================
echo  Tandem AI - one-click setup for a new PC
echo   1. Python libraries        (requirements.txt)
echo   2. Chromium for Playwright (page checks / visual QA)
echo   3. Node.js LTS             (React/Vite builds + Claude Code CLI)
echo   4. Claude Code CLI         (@anthropic-ai/claude-code)
echo   5. Local proxy check       (Claude Code -^> local model, no cloud)
echo ============================================================
echo.

rem ---------- 1. Python ----------
set "PY=python"
where python >nul 2>nul
if errorlevel 1 (
  where py >nul 2>nul
  if errorlevel 1 goto :nopython
  set "PY=py -3"
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto :nopython
for /f "delims=" %%v in ('%PY% --version') do echo Found %%v
echo.

echo [1/5] Installing Python libraries...
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
if errorlevel 1 (echo. & echo Python library install FAILED. & goto :fail)
if exist proxy\requirements.txt %PY% -m pip install -r proxy\requirements.txt

echo.
echo [2/5] Installing Chromium for Playwright...
%PY% -m playwright install chromium
if errorlevel 1 echo WARNING: Chromium install failed. Page checks will not work until: %PY% -m playwright install chromium

rem ---------- 3. Node.js ----------
echo.
echo [3/5] Checking Node.js...
where npm >nul 2>nul
if errorlevel 1 (
  where winget >nul 2>nul
  if errorlevel 1 (
    echo Node.js is missing and winget is not available.
    echo Install Node.js LTS from https://nodejs.org then run this file again.
    goto :fail
  )
  echo Installing Node.js LTS with winget...
  winget install -e --id OpenJS.NodeJS.LTS --accept-package-agreements --accept-source-agreements
  rem winget does not update PATH of this window; add the default location
  set "PATH=%ProgramFiles%\nodejs;%APPDATA%\npm;%PATH%"
  where npm >nul 2>nul
  if errorlevel 1 (
    echo Node.js was installed but this window cannot see it yet.
    echo Close this window, open a new one and run install_requirements.bat again.
    goto :fail
  )
) else (
  for /f "delims=" %%v in ('node --version') do echo Found Node.js %%v
)

rem ---------- 4. Claude Code CLI ----------
echo.
echo [4/5] Installing Claude Code CLI...
where claude >nul 2>nul
if errorlevel 1 (
  call npm install -g @anthropic-ai/claude-code
  if errorlevel 1 (echo Claude Code CLI install FAILED. & goto :fail)
) else (
  echo Claude Code is already installed; updating...
  call npm install -g @anthropic-ai/claude-code@latest
)
set "PATH=%APPDATA%\npm;%PATH%"
call claude --version

rem ---------- 5. Proxy check ----------
echo.
echo [5/5] Checking the local proxy imports...
%PY% -c "import fastapi, uvicorn, httpx, keyring, psutil; import proxy.server; print('Proxy modules OK')"
if errorlevel 1 (echo Proxy check FAILED. Make sure this file stays inside the Tandem AI folder. & goto :fail)

echo.
echo ============================================================
echo  DONE.
echo   Start the app :  %PY% agent.py      (classic UI: %PY% agent.py --classic)
echo   Then in the app: Settings ^> Coding Engine ^> Claude Code CLI
echo   Set the upstream to your LOCAL model server (e.g. llama.cpp
echo   host + port 9931). Tandem starts the proxy itself on
echo   http://127.0.0.1:8082 - no Anthropic account or cloud needed.
echo   See README_SETUP.md for details.
echo ============================================================
pause
exit /b 0

:nopython
echo Python 3.10 or newer was not found on PATH.
echo Install it with:  winget install -e --id Python.Python.3.12
echo (tick "Add python.exe to PATH" if you use the python.org installer), then run this file again.
:fail
echo.
pause
exit /b 1
