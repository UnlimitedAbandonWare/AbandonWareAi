@echo off
REM ============================================================
REM  Doctor-Scripts.bat
REM  Thin facade for scripts\script_doctor.py.
REM  Root comes from %~dp0. No pause, so callers can read ERRORLEVEL.
REM  Read-only. No paid calls. python -B avoids pycache writes.
REM ============================================================
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
set "DOCTOR_PY=python"
where %DOCTOR_PY% >nul 2>nul
if errorlevel 1 (
  echo Doctor-Scripts: python not found on PATH; set PATH or install Python 3. 1>&2
  endlocal & exit /b 10
)
if "%~1"=="" (
  %DOCTOR_PY% -B "%PROJECT_ROOT%\scripts\script_doctor.py" --summary --json "%PROJECT_ROOT%\var\diagnostics\script_doctor_report.json"
) else (
  %DOCTOR_PY% -B "%PROJECT_ROOT%\scripts\script_doctor.py" %*
)
set "EXITCODE=%ERRORLEVEL%"
endlocal & exit /b %EXITCODE%
