@echo off
setlocal
cd /d "%~dp0"
title Cronometer MCP - Setup

echo ========================================
echo   Cronometer MCP Server - First Setup
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not on PATH.
    echo Install Python 3.11+ from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH".
    pause
    exit /b 1
)

if exist ".venv\Scripts\python.exe" (
    echo [1/4] Virtual environment .venv already exists.
    goto :install_deps
)

echo [1/4] Creating virtual environment .venv...
python -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create virtual environment.
    pause
    exit /b 1
)

:install_deps
echo [2/4] Installing dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

if exist ".env" (
    echo [3/4] .env already exists - keeping your existing values.
    goto :check_token
)

echo [3/4] Creating .env from .env.example...
copy /y ".env.example" ".env" >nul

:check_token
echo [4/4] Checking MCP_BEARER_TOKEN in .env...
".venv\Scripts\python.exe" -c "import pathlib, secrets; p = pathlib.Path('.env'); lines = p.read_text(encoding='utf-8').splitlines(); updated = [('MCP_BEARER_TOKEN=' + secrets.token_urlsafe(32)) if l.strip() == 'MCP_BEARER_TOKEN=' else l for l in lines]; p.write_text('\n'.join(updated) + '\n', encoding='utf-8'); print('Generated MCP_BEARER_TOKEN' if updated != lines else 'MCP_BEARER_TOKEN already set')"
if errorlevel 1 (
    echo [WARN] Could not auto-generate MCP_BEARER_TOKEN. Set it manually in .env.
)

echo.
echo Setup complete!
echo Fill in CRONOMETER_EMAIL and CRONOMETER_PASSWORD in .env, save, and close Notepad.
echo Leave CRONOMETER_AUTH_TOKEN blank when using email and password.
echo.
start "" notepad.exe "%~dp0.env"
echo Next step: run test_login.bat, then start.bat or start_with_tailscale.bat.
pause
