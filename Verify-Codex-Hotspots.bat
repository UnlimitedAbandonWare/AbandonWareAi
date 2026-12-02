@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
title AbandonWare Codex Hotspots Verify

rem Headless / agent mode detection
set "HOTSPOT_ARGS="
if defined AWX_AGENT set "HOTSPOT_ARGS=--json"
if defined CI set "HOTSPOT_ARGS=--json"
if defined DEVIN set "HOTSPOT_ARGS=--json"
if defined AGENT_SESSION set "HOTSPOT_ARGS=--json"
if defined AWX_AGENT_WORKER set "HOTSPOT_ARGS=--json"
if defined CONTINUOUS_INTEGRATION set "HOTSPOT_ARGS=--json"
if defined CODEX set "HOTSPOT_ARGS=--json"
if defined CODEX_SESSION set "HOTSPOT_ARGS=--json"
if defined CODEX_THREAD_ID set "HOTSPOT_ARGS=--json"
if defined NONINTERACTIVE set "HOTSPOT_ARGS=--json"
if defined AWX_NONINTERACTIVE set "HOTSPOT_ARGS=--json"

rem Pause setting for interactive runs
set "VRF_PAUSE=1"
if defined HOTSPOT_ARGS set "VRF_PAUSE="
if defined AWX_NO_PAUSE set "VRF_PAUSE="
if defined AWX_RAG_NO_PAUSE set "VRF_PAUSE="
if defined VRF_PAUSE echo %cmdcmdline% | findstr /i /c:"/c " >nul && set "VRF_PAUSE="

set "HOTSPOT_PY=python"
where %HOTSPOT_PY% >nul 2>nul
if errorlevel 1 (
  echo Verify-Codex-Hotspots: python not found on PATH; set PATH or install Python 3. 1>&2
  endlocal & exit /b 10
)
%HOTSPOT_PY% -B "%~dp0scripts\verify_codex_recent_hotspots.py" %HOTSPOT_ARGS% %*
set "VRF_EXIT=%ERRORLEVEL%"

if defined VRF_PAUSE (
  echo.
  pause
)

endlocal & exit /b %VRF_EXIT%
