@echo off
setlocal
cd /d "%~dp0"
title Cronometer MCP - Test Login

if exist ".venv\Scripts\python.exe" (
    set "PY=%~dp0.venv\Scripts\python.exe"
) else (
    set "PY=python"
)

if not exist ".env" (
    echo [ERROR] .env not found. Run setup.bat first.
    pause
    exit /b 1
)

echo Testing Cronometer API login + food search + daily summary...
echo.
"%PY%" test_login.py
echo.
pause
