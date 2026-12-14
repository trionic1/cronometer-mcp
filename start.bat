@echo off
setlocal
cd /d "%~dp0"
title Cronometer MCP Server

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

set "MCP_HOST=127.0.0.1"
set "MCP_PORT=8787"
for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="MCP_HOST" if not "%%B"=="" set "MCP_HOST=%%B"
    if /i "%%A"=="MCP_PORT" if not "%%B"=="" set "MCP_PORT=%%B"
)

echo ========================================
echo   Cronometer MCP Server (Streamable HTTP)
echo   Health: http://%MCP_HOST%:%MCP_PORT%/health
echo   MCP:    http://%MCP_HOST%:%MCP_PORT%/mcp
echo   Press Ctrl+C to stop.
echo ========================================
echo.

"%PY%" server.py --transport http --host %MCP_HOST% --port %MCP_PORT%
echo.
echo Server exited with code %errorlevel%.
pause
