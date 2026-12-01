@echo off
REM ============================================================
REM  Vibe-Check.bat
REM  One-shot fast vibe check for agents (GrokBot/dot/Devin):
REM  run-smoke.ps1 (empty stubs / ports / leases / env) then
REM  script_doctor.py --fast (root+scripts source sanity).
REM  Read-only, no paid calls. exit /b 0 clean, 1 triggers.
REM ============================================================
chcp 65001 >nul
setlocal
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
set "EXITCODE=0"
powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%\run-smoke.ps1" %*
if errorlevel 1 set "EXITCODE=1"
python -B "%PROJECT_ROOT%\scripts\script_doctor.py" --fast --summary
if errorlevel 1 set "EXITCODE=1"
exit /b %EXITCODE%
