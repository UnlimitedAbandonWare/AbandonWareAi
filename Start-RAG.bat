@echo off
chcp 65001 >nul
setlocal
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
rem Default to the existing noGPU path; do not duplicate an explicit switch.
set "RAG_NOGPU_ARG=-NoGpu"
set "RAG_OPEN_BROWSER_ARG=-OpenBrowser"
set "RAG_UNSUPPORTED_BROWSER_BOOLEAN="
set "RAG_MODE=-ManagedMain -MetaDisplay"
set "RAG_CHECK_ONLY="
for %%G in (%*) do (
  if /i "%%~G"=="-NoGpu" set "RAG_NOGPU_ARG="
  if /i "%%~G"=="-NoGpu:$true" set "RAG_NOGPU_ARG="
  if /i "%%~G"=="-NoGpu:$false" set "RAG_NOGPU_ARG="
  if /i "%%~G"=="-OpenBrowser" set "RAG_OPEN_BROWSER_ARG="
  if /i "%%~G"=="-OpenBrowser:$true" set "RAG_UNSUPPORTED_BROWSER_BOOLEAN=1"
  if /i "%%~G"=="-OpenBrowser:$false" set "RAG_UNSUPPORTED_BROWSER_BOOLEAN=1"
  if /i "%%~G"=="-Wear" set "RAG_MODE=-MetaDisplay -Preload"
  if /i "%%~G"=="-CheckOnly" set "RAG_CHECK_ONLY=1"
  if /i "%%~G"=="-Headless" set "AWX_HEADLESS=1"
  if /i "%%~G"=="-Headless:$true" set "AWX_HEADLESS=1"
  if /i "%%~G"=="-Headless:true" set "AWX_HEADLESS=1"
  if /i "%%~G"=="-Headless:$false" set "AWX_HEADLESS=0"
  if /i "%%~G"=="-Headless:false" set "AWX_HEADLESS=0"
)
rem Detect agent/CI/headless sessions to prevent an indefinite pause and tag the caller.
set "AWX_AGENT_OR_CI="
set "AWX_BAT_INTERACTIVE="
if defined DEVIN (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined AGENT_SESSION (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined AWX_AGENT_WORKER (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined CI (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined CONTINUOUS_INTEGRATION (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined CODEX (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined CODEX_SESSION (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined CODEX_THREAD_ID (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined ANTIGRAVITY (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined AGY_SESSION (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined NONINTERACTIVE (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined AWX_NONINTERACTIVE if not "%AWX_NONINTERACTIVE%"=="0" if not "%AWX_NONINTERACTIVE%"=="" (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if defined AWX_HEADLESS if not "%AWX_HEADLESS%"=="0" if not "%AWX_HEADLESS%"=="" (
  set "AWX_RAG_NO_PAUSE=1"
  set "AWX_AGENT_OR_CI=1"
)
if not defined AWX_AGENT_OR_CI if not defined AWX_RAG_NO_PAUSE (
  set "AWX_BAT_INTERACTIVE=1"
  if not defined AWX_CALLER set "AWX_CALLER=user"
)
if not defined AWX_CALLER if defined DEVIN set "AWX_CALLER=devin"
if not defined AWX_CALLER if defined CODEX set "AWX_CALLER=codex"
if not defined AWX_CALLER if defined CODEX_SESSION set "AWX_CALLER=codex"
if not defined AWX_CALLER if defined CODEX_THREAD_ID set "AWX_CALLER=codex"
if not defined AWX_CALLER if defined CI set "AWX_CALLER=ci"
if not defined AWX_CALLER if defined CONTINUOUS_INTEGRATION set "AWX_CALLER=ci"
if not defined AWX_CALLER if defined ANTIGRAVITY set "AWX_CALLER=agy"
if not defined AWX_CALLER if defined AGY_SESSION set "AWX_CALLER=agy"
if not defined AWX_CALLER if defined AGENT_SESSION set "AWX_CALLER=agent"
if not defined AWX_CALLER if defined AWX_AGENT_WORKER set "AWX_CALLER=agent"
if not defined AWX_CALLER if defined NONINTERACTIVE set "AWX_CALLER=agent"
if not defined AWX_CALLER if defined AWX_NONINTERACTIVE if not "%AWX_NONINTERACTIVE%"=="0" if not "%AWX_NONINTERACTIVE%"=="" set "AWX_CALLER=agent"
if not defined AWX_CALLER if defined AWX_HEADLESS if not "%AWX_HEADLESS%"=="0" if not "%AWX_HEADLESS%"=="" set "AWX_CALLER=agent"
cd /d "%~dp0"
rem [models-sync] run sync-models when chatgpt-oauth models.json is missing or <64B; non-blocking (boot continues on failure)
if not defined RAG_CHECK_ONLY (
  if not exist "%~dp0data\agent-handoff\chatgpt-oauth\models.json" (python -B "%~dp0scripts\chatgpt_oauth_flow.py" sync-models >nul 2>nul) else (for %%F in ("%~dp0data\agent-handoff\chatgpt-oauth\models.json") do if %%~zF lss 64 python -B "%~dp0scripts\chatgpt_oauth_flow.py" sync-models >nul 2>nul)
)
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
title AbandonWare Meta Display RAG Launcher
if exist "%~dp0scripts\bat_policy_preflight.cmd" call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
if defined RAG_UNSUPPORTED_BROWSER_BOOLEAN (
  echo [FAILED] reason=unsupported-browser-boolean. Windows PowerShell 5.1 -File requires a bare switch.
  echo [USAGE] Use bare -OpenBrowser. For headless operation use existing AWX_RAG_NO_PAUSE=1.
  set "RAG_EXIT=2"
  goto rag_finish
)
echo [INFO] Latest result pointer: var\rag-launcher\LATEST.json
if defined AWX_RAG_NO_PAUSE (
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_rag_stack.ps1" %RAG_MODE% %RAG_NOGPU_ARG% %*
) else (
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_rag_stack.ps1" %RAG_MODE% %RAG_OPEN_BROWSER_ARG% %RAG_NOGPU_ARG% %*
)
set "RAG_EXIT=%ERRORLEVEL%"
:rag_finish
echo.
if "%RAG_EXIT%"=="0" echo [OK] Launcher exit code: 0. Latest result pointer: var\rag-launcher\LATEST.json
if not "%RAG_EXIT%"=="0" echo [FAILED] Launcher exit code: %RAG_EXIT%. See the stage and log path above.
if not "%RAG_EXIT%"=="0" echo [HINT] Read var\rag-launcher\LATEST.json first; it points to result.json and launcher.log. Fix the recorded reason before relaunching.
echo You may close this window. Source deployment uses the central chat verification cycle.
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %RAG_EXIT%
if exist "%~dp0scripts\bat_policy_preflight.cmd" call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %RAG_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %RAG_EXIT%
