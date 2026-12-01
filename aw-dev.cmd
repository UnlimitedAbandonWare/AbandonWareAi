@echo off
rem aw-dev: repo-local dev tool dispatcher. ASCII only (codepage-safe).
rem All logic lives in tools\local_dev\aw_dev.py; this wrapper only finds
rem an interpreter and forwards argv + the exit code unchanged.
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT=%~dp0"
set "AW_DEV_PY=%ROOT%tools\local_dev\aw_dev.py"
if not exist "%AW_DEV_PY%" (
  echo aw-dev: missing required target tools\local_dev\aw_dev.py 1>&2
  echo aw-dev: restore the tracked deleted implementation, or use python -B scripts\script_doctor.py --fast --summary for script-health checks. 1>&2
  exit /b 12
)
set "PY="

rem Resolution order: AWX_PYTHON > bindings.local.json > uv cpython > PATH.
if defined AWX_PYTHON set "PY=%AWX_PYTHON%"

if not defined PY (
  rem bindings.local.json is JSON; let any probe interpreter resolve it.
  set "PROBE="
  if exist "%USERPROFILE%\.local\bin\python3.11.exe" set "PROBE=%USERPROFILE%\.local\bin\python3.11.exe"
  if not defined PROBE (
    for /f "delims=" %%i in ('where python 2^>nul') do (if not defined PROBE set "PROBE=%%i")
  )
  if defined PROBE (
    for /f "usebackq delims=" %%i in (`"!PROBE!" -B "%AW_DEV_PY%" resolve-python 2^>nul`) do (
      if not defined PY set "PY=%%i"
    )
  )
)

if not defined PY if exist "%USERPROFILE%\.local\bin\python3.11.exe" set "PY=%USERPROFILE%\.local\bin\python3.11.exe"
if not defined PY (
  for /f "delims=" %%i in ('where python 2^>nul') do (if not defined PY set "PY=%%i")
)
if not defined PY (
  echo aw-dev: no Python interpreter found; set AWX_PYTHON or run bootstrap 1>&2
  exit /b 10
)

"%PY%" -B "%AW_DEV_PY%" %*
exit /b %ERRORLEVEL%
