@echo off
rem vibe_away_orchestrator.cmd - 4-Devin Autonomous Away Mode Launcher and Sentinel
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"

set "DEVIN_PERMISSION_MODE=dangerous/bypass"
set "VIBE_MODE=1"
set "AWAY_MODE=1"
set "PYTHONIOENCODING=utf-8"

if "%~1"=="" (
    python -B "%~dp0scripts\vibe_autonomous_away_orchestrator.py" status
) else (
    python -B "%~dp0scripts\vibe_autonomous_away_orchestrator.py" %*
)
set "EC=%ERRORLEVEL%"
endlocal & exit /b %EC%
