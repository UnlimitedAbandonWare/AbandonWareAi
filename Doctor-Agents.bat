@echo off
REM ============================================================
REM  Doctor-Agents.bat
REM  Read-only workspace agent skill diagnostics.
REM  Preserves local deletions under tools\agents\.
REM ============================================================
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
set "DOCTOR=%PROJECT_ROOT%\scripts\antigravity_skill_doctor.py"
if not exist "%DOCTOR%" (
  echo Doctor-Agents: workspace skill doctor unavailable. 1>&2
  endlocal & exit /b 12
)
set "DOCTOR_PY=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if exist "%DOCTOR_PY%" goto run_doctor
set "DOCTOR_PY=%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\python.exe"
if defined LOCALAPPDATA if exist "%DOCTOR_PY%" goto run_doctor
set "DOCTOR_PY=python"
where %DOCTOR_PY% >nul 2>&1
if not errorlevel 1 goto run_doctor
for %%I in (python.exe) do set "DOCTOR_PY=%%~$PATH:I"
if defined DOCTOR_PY goto run_doctor
python -B -c "import sys" >nul 2>&1
if not errorlevel 1 (
  set "DOCTOR_PY=python"
  goto run_doctor
)
echo Doctor-Agents: python unavailable on PATH. 1>&2
endlocal & exit /b 10

:run_doctor
"%DOCTOR_PY%" -B "%DOCTOR%" --scope workspace %*
set "EXITCODE=%ERRORLEVEL%"
endlocal & exit /b %EXITCODE%
