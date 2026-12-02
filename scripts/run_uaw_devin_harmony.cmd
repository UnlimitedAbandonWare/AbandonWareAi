@echo off
setlocal
chcp 65001 >nul
cd /d "C:\AbandonWare\demo-1\demo-1\src"

if "%~1"=="" (
    python -B scripts/uaw_devin_harmony_orchestrator.py status
    exit /b %errorlevel%
)

python -B scripts/uaw_devin_harmony_orchestrator.py %*
exit /b %errorlevel%
