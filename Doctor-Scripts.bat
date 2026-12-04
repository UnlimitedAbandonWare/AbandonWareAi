@echo off
REM ============================================================
REM  Doctor-Scripts.bat
REM  Thin facade for scripts\script_doctor.py.
REM  Root comes from %~dp0. Never pauses.
REM  Read-only. No paid calls. python -B avoids pycache writes.
REM ============================================================
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
set "ERRORLEVEL="
set "DOCTOR_PY=%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\python.exe"
if defined LOCALAPPDATA if exist "%DOCTOR_PY%" goto run_doctor
set "DOCTOR_PY=python"
where %DOCTOR_PY% >nul 2>&1
if not errorlevel 1 goto run_doctor
for %%I in (python.exe) do set "DOCTOR_PY=%%~$PATH:I"
if not defined DOCTOR_PY (
  echo Doctor-Scripts: python not found on PATH; set PATH or install Python 3. 1>&2
  endlocal & exit /b 10
)

:run_doctor
rem Let Python decode the original command line before removing the wrapper flag.
set "CLI_SETUP=import os, runpy, sys; script, report, *args = sys.argv[1:]; args = [arg for arg in args if arg.lower() != '-headless']; sys.argv = [script] + (args or ['--summary', '--json', report]);"
set "CLI_RUN=sys.path = [os.path.dirname(script) if path == '' else path for path in sys.path]; runpy.run_path(script, run_name='__main__')"
"%DOCTOR_PY%" -B -c "%CLI_SETUP% %CLI_RUN%" "%PROJECT_ROOT%\scripts\script_doctor.py" "%PROJECT_ROOT%\var\diagnostics\script_doctor_report.json" %*
set "EXITCODE=%ERRORLEVEL%"
endlocal & exit /b %EXITCODE%
