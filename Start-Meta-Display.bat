@echo off
setlocal
rem Default to the existing noGPU path; do not duplicate an explicit switch.
set "RAG_NOGPU_ARG=-NoGpu"
for %%G in (%*) do (
  if /i "%%~G"=="-NoGpu" set "RAG_NOGPU_ARG="
  if /i "%%~G"=="-NoGpu:$true" set "RAG_NOGPU_ARG="
  if /i "%%~G"=="-NoGpu:$false" set "RAG_NOGPU_ARG="
)
cd /d "%~dp0"
rem [models-sync] run sync-models when chatgpt-oauth models.json is missing or <64B; non-blocking (boot continues on failure)
if not exist "%~dp0data\agent-handoff\chatgpt-oauth\models.json" (python -B "%~dp0scripts\chatgpt_oauth_flow.py" sync-models >nul 2>nul) else (for %%F in ("%~dp0data\agent-handoff\chatgpt-oauth\models.json") do if %%~zF lss 64 python -B "%~dp0scripts\chatgpt_oauth_flow.py" sync-models >nul 2>nul)
title AbandonWare Meta Display Wear Launcher
call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_rag_stack.ps1" -MetaDisplay -Wear -OpenBrowser %RAG_NOGPU_ARG% %*
set "RAG_EXIT=%ERRORLEVEL%"
echo.
if not "%RAG_EXIT%"=="0" echo [FAILED] Launcher exit code: %RAG_EXIT%. See the stage and log path above.
if not "%RAG_EXIT%"=="0" echo [CHECK] Do not relaunch. Real server state: python -B scripts\model_default_probe.py --ready
echo You may close this window. The wear runtime stays up; generic ForceRestart and DevWatch will not stop it.
call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %RAG_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %RAG_EXIT%
