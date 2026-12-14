@echo off
setlocal
cd /d "%~dp0"
title Cronometer MCP + Tailscale Funnel

where tailscale >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Tailscale CLI not found on PATH.
    echo Install Tailscale from https://tailscale.com/download and sign in first.
    echo Falling back to start.bat - local only...
    call "%~dp0start.bat"
    exit /b %errorlevel%
)

if not exist ".env" (
    echo [ERROR] .env not found. Run setup.bat first.
    pause
    exit /b 1
)

set "MCP_PORT=8787"
for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="MCP_PORT" if not "%%B"=="" set "MCP_PORT=%%B"
)

echo Starting Cronometer MCP server in a new window...
start "Cronometer MCP Server" cmd /c ""%~dp0start.bat""

timeout /t 2 /nobreak >nul
echo Enabling Tailscale Funnel on port %MCP_PORT%...
echo Keep this window open while you want your phone to reach the server.
echo.
tailscale funnel %MCP_PORT%
echo.
pause
