@echo off
setlocal
cd /d "%~dp0"
rem W17 headless/agent hardening: scan every non-interactive marker so agent/CI
rem runs never pause and never pop windows; AWX_HEADLESS=0 keeps windows visible.
set "AWX_HEADLESS_MODE="
if defined AWX_HEADLESS if not "%AWX_HEADLESS%"=="0" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless:$true" set "AWX_HEADLESS_MODE=1"
if defined AWX_HEADLESS_MODE set "AWX_HEADLESS=1"
if defined DEVIN set "AWX_RAG_NO_PAUSE=1"
if defined AGENT_SESSION set "AWX_RAG_NO_PAUSE=1"
if defined AWX_AGENT_WORKER set "AWX_RAG_NO_PAUSE=1"
if defined CI set "AWX_RAG_NO_PAUSE=1"
if defined CONTINUOUS_INTEGRATION set "AWX_RAG_NO_PAUSE=1"
if defined CODEX set "AWX_RAG_NO_PAUSE=1"
if defined CODEX_SESSION set "AWX_RAG_NO_PAUSE=1"
if defined CODEX_THREAD_ID set "AWX_RAG_NO_PAUSE=1"
if defined ANTIGRAVITY set "AWX_RAG_NO_PAUSE=1"
if defined AGY_SESSION set "AWX_RAG_NO_PAUSE=1"
if defined NONINTERACTIVE set "AWX_RAG_NO_PAUSE=1"
if defined AWX_NONINTERACTIVE set "AWX_RAG_NO_PAUSE=1"
if defined AWX_HEADLESS if not "%AWX_HEADLESS%"=="0" set "AWX_RAG_NO_PAUSE=1"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
set "AWX_PS_WINDOW="
if defined AWX_HEADLESS_MODE set "AWX_PS_WINDOW=-WindowStyle Hidden"
rem Headless: strip launcher-only switches debug_rag_stack.ps1 does not declare.
set "AWX_FWD_ARGS=%*"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$true=%"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$false=%"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$true=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$false=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser=%"
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
title AbandonWare Meta Display Debug (wear)
rem Headless/agent mode: AWX_RAG_JSON=1, AWX_AGENT or CI appends -JsonStdout so
rem the PowerShell stage emits exactly one JSON document on stdout, and pause is
rem skipped. AWX_RAG_NO_PAUSE skips pause alone; plain "cmd /c"
rem retains pause unless an explicit agent/headless flag is present.
set "RAG_JSON_ARG="
if defined AWX_RAG_JSON set "RAG_JSON_ARG=-JsonStdout"
if defined AWX_AGENT set "RAG_JSON_ARG=-JsonStdout"
if defined CI set "RAG_JSON_ARG=-JsonStdout"
set "RAG_PAUSE=1"
if defined AWX_RAG_NO_PAUSE set "RAG_PAUSE="
if defined RAG_JSON_ARG set "RAG_PAUSE="
if defined DEVIN set "RAG_PAUSE="
if defined AGENT_SESSION set "RAG_PAUSE="
if defined AWX_AGENT_WORKER set "RAG_PAUSE="
if defined CODEX set "RAG_PAUSE="
if defined CODEX_SESSION set "RAG_PAUSE="
if defined CODEX_THREAD_ID set "RAG_PAUSE="
if defined ANTIGRAVITY set "RAG_PAUSE="
if defined AGY_SESSION set "RAG_PAUSE="
if defined NONINTERACTIVE set "RAG_PAUSE="
set "DISPLAY_DBG_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%DISPLAY_DBG_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\debug_rag_stack.ps1" -Role wear %RAG_JSON_ARG% %AWX_FWD_ARGS%
set "DISPLAY_DBG_EXIT=%ERRORLEVEL%"
if defined RAG_JSON_ARG (
  if not "%DISPLAY_DBG_EXIT%"=="0" echo [RESULT] Meta Display debug exit code: %DISPLAY_DBG_EXIT% ^(0=ready/verified, 2=blocked, 3=not-running, 4=degraded, 5=verbose-not-applied, 6=verify-checks-failed, 1=failed^). See var\debug\ logs. 1>&2
) else (
  echo.
  if not "%DISPLAY_DBG_EXIT%"=="0" echo [RESULT] Meta Display debug exit code: %DISPLAY_DBG_EXIT% ^(0=ready/verified, 2=blocked, 3=not-running, 4=degraded, 5=verbose-not-applied, 6=verify-checks-failed, 1=failed^). See [DBG ...] output above and var\debug\ logs.
)
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %DISPLAY_DBG_EXIT%
if defined RAG_PAUSE pause
exit /b %DISPLAY_DBG_EXIT%
