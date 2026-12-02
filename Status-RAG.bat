@echo off
setlocal DisableDelayedExpansion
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
title AbandonWare RAG Status (dev, alive-only)
rem Headless/agent mode: AWX_RAG_JSON=1, AWX_AGENT or CI appends -JsonStdout so
rem the PowerShell stage emits exactly one JSON document on stdout, and pause is
rem skipped. AWX_RAG_NO_PAUSE skips pause alone; a "cmd /c" launcher
rem (non-interactive agent shell) is also treated as headless.
set "RAG_JSON_ARG="
if defined AWX_RAG_JSON set "RAG_JSON_ARG=-JsonStdout"
if defined AWX_AGENT set "RAG_JSON_ARG=-JsonStdout"
if defined CI set "RAG_JSON_ARG=-JsonStdout"
set "RAG_PAUSE=1"
if defined AWX_RAG_NO_PAUSE set "RAG_PAUSE="
if defined AWX_NONINTERACTIVE set "RAG_PAUSE="
if defined RAG_JSON_ARG set "RAG_PAUSE="
if defined RAG_PAUSE echo %cmdcmdline% | findstr /i /c:"/c " >nul && set "RAG_PAUSE="
set "RAG_STS_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%RAG_STS_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\debug_rag_stack.ps1" -Role dev -Action status %RAG_JSON_ARG% %AWX_FWD_ARGS%
set "RAG_STS_EXIT=%ERRORLEVEL%"
rem TLS status is read-only. Preserve the single stdout JSON contract in headless mode.
if defined RAG_JSON_ARG (
  "%RAG_STS_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\domain_optional_https.ps1" -Mode status 1>&2
) else (
  "%RAG_STS_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\domain_optional_https.ps1" -Mode status
)
set "RAG_TLS_EXIT=%ERRORLEVEL%"
if not "%RAG_TLS_EXIT%"=="0" echo [RESULT] optional TLS status exit code: %RAG_TLS_EXIT% 1>&2
if defined RAG_JSON_ARG (
  echo [NOTE] Status is an alive-only observation, NOT freshness proof of recent edits. Post-edit proof: Verify-RAG.bat. 1>&2
  if not "%RAG_STS_EXIT%"=="0" echo [RESULT] RAG status exit code: %RAG_STS_EXIT% ^(0=ready, 3=not-running, 4=degraded/unproven, 1=tool error^). See var\debug\ logs. 1>&2
) else (
  echo.
  echo [NOTE] Status is an alive-only observation, NOT freshness proof of recent edits. Post-edit proof: Verify-RAG.bat.
  if not "%RAG_STS_EXIT%"=="0" echo [RESULT] RAG status exit code: %RAG_STS_EXIT% ^(0=ready, 3=not-running, 4=degraded/unproven, 1=tool error^). See [DBG ...] output above and var\debug\ logs.
)
if defined RAG_PAUSE pause
endlocal & exit /b %RAG_STS_EXIT%
