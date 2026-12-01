@echo off
setlocal
rem Port-Aware-Reload thin wrapper (prl-04, PORT-AWARE-RELOAD-CONTRACT D04).
rem Headless agent/CI use only - no pause.
rem W17: AWX_HEADLESS=1 or -Headless also hides child windows (AWX_HEADLESS=0 keeps them).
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
rem Headless: strip launcher-only switches port_aware_reload.ps1 does not declare.
set "AWX_FWD_ARGS=%*"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$true=%"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$false=%"
set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$true=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$false=%"
if defined AWX_HEADLESS_MODE set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser=%"
cd /d "%~dp0"
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
title Port-Aware Reload
rem Usage: Port-Aware-Reload.bat [-Paths <csv>] [-FromPending] [-Owner <tag>] [-Reason <txt>] [-DryRun] [-NoSmoke] [-Json]
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\port_aware_reload.ps1" %AWX_FWD_ARGS%
set "PRL_EXIT=%ERRORLEVEL%"
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %PRL_EXIT%
exit /b %PRL_EXIT%
