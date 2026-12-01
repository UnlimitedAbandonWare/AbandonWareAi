@echo off
rem scripts\run_admin.cmd - One-line launcher for executing admin commands via GrokBotAdminRelay
setlocal
if "%~1"=="" (
    echo Usage: run_admin ^<powershell-command^>
    echo Example: run_admin net session
    exit /b 1
)
set "CMD_ARGS=%*"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& '%~dp0run_admin.ps1' -Command $env:CMD_ARGS"
exit /b %ERRORLEVEL%
