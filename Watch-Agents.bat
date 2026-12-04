@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
title AbandonWare Agent Session Watch
set "ERRORLEVEL="
set "AWX_WATCH_PY=%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\python.exe"
if defined LOCALAPPDATA if exist "%AWX_WATCH_PY%" goto check_pause
set "AWX_WATCH_PY=python"
where %AWX_WATCH_PY% >nul 2>&1
if not errorlevel 1 goto check_pause
for %%I in (python.exe) do set "AWX_WATCH_PY=%%~$PATH:I"
if not defined AWX_WATCH_PY (
  echo [RESULT] python not found on PATH; run scripts\agent_session_watch.py with a Python 3 interpreter.
  endlocal & exit /b 1
)

:check_pause
set "AWX_WATCH_PAUSE="
for %%M in (
  AWX_RAG_NO_PAUSE AWX_NO_PAUSE AWX_AGENT AWX_NONINTERACTIVE NONINTERACTIVE
  CI CONTINUOUS_INTEGRATION CODEX CODEX_SESSION CODEX_THREAD_ID
  ANTIGRAVITY AGY_SESSION DEVIN AGENT_SESSION AWX_AGENT_WORKER
) do if defined %%M goto run_watch
rem Check the decoded arguments so e.g. --file=-Headless does not change pause behavior.
"%AWX_WATCH_PY%" -B -c "import os, sys; sys.exit(os.getenv('AWX_HEADLESS', '0') != '0' or any(arg.lower() == '-headless' for arg in sys.argv[1:]))" %*
if not errorlevel 1 set "AWX_WATCH_PAUSE=1"
if defined AWX_WATCH_PAUSE set "AWX_WATCH_CMDLINE=%cmdcmdline%"
if defined AWX_WATCH_PAUSE set AWX_WATCH_CMDLINE | findstr /i /c:" /c " >nul && set "AWX_WATCH_PAUSE="

:run_watch
rem Let Python decode the original command line before removing the wrapper flag.
set "CLI_SETUP=import os, runpy, sys; script, *args = sys.argv[1:]; sys.argv = [script] + [arg for arg in args if arg.lower() != '-headless'];"
set "CLI_RUN=sys.path = [os.path.dirname(script) if path == '' else path for path in sys.path]; runpy.run_path(script, run_name='__main__')"
"%AWX_WATCH_PY%" -B -c "%CLI_SETUP% %CLI_RUN%" "%~dp0scripts\agent_session_watch.py" %*
set "AWX_WATCH_EXIT=%ERRORLEVEL%"
echo.
if not "%AWX_WATCH_EXIT%"=="0" echo [RESULT] agent-session-watch exit code: %AWX_WATCH_EXIT% ^(0=clean, 3=warnings-only, 4=auto-findings+diagnostics, 2=usage, 1=failed^). All scans are read-only; session files are never modified.
if defined AWX_WATCH_PAUSE pause
endlocal & exit /b %AWX_WATCH_EXIT%
