@echo off
setlocal
cd /d "%~dp0"
rem W17 headless/agent hardening: scan every non-interactive marker so agent/CI
rem runs never pause and never pop windows; AWX_HEADLESS=0 keeps windows visible.
set "AWX_HEADLESS_MODE="
if defined AWX_HEADLESS if not "%AWX_HEADLESS%"=="0" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless:$true" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless:true" set "AWX_HEADLESS_MODE=1"
for %%A in (%*) do if /i "%%~A"=="-Headless:$false" set "AWX_HEADLESS_MODE="
for %%A in (%*) do if /i "%%~A"=="-Headless:false" set "AWX_HEADLESS_MODE="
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
rem Headless: strip launcher-only switches stop_rag_stack.ps1 does not declare.
set "AWX_FWD_ARGS=%*"
if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$true=%"
if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:true=%"
if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:$false=%"
if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless:false=%"
if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-Headless=%"
if defined AWX_HEADLESS_MODE if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$true=%"
if defined AWX_HEADLESS_MODE if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser:$false=%"
if defined AWX_HEADLESS_MODE if defined AWX_FWD_ARGS set "AWX_FWD_ARGS=%AWX_FWD_ARGS:-OpenBrowser=%"
title AbandonWare Meta Display RAG Stopper
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\stop_rag_stack.ps1" -MetaDisplay %AWX_FWD_ARGS%
set "RAG_EXIT=%ERRORLEVEL%"
echo.
if not "%RAG_EXIT%"=="0" echo [FAILED] Stop exit code: %RAG_EXIT%. See the stage and log path above.
if not defined AWX_RAG_NO_PAUSE if not defined AWX_NONINTERACTIVE pause
exit /b %RAG_EXIT%
