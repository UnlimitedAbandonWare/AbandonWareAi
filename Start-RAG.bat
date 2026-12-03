@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
set "ERRORLEVEL="
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
rem Keep bare switches and quoted arguments in their original order.
set "RAG_NOGPU_ARG=-NoGpu"
set "RAG_OPEN_BROWSER_ARG=-OpenBrowser"
set "RAG_UNSUPPORTED_BROWSER_BOOLEAN="
set "RAG_MODE=-ManagedMain -MetaDisplay"
set "RAG_CHECK_ONLY="
set "RAG_ARGS="
set "RAG_REWRITE_ARGS="
set "RAG_NOGPU_DISABLED="
set "RAG_HEADLESS_BARE="
set RAG_REMAINING=%*
:rag_parse_args
if not defined RAG_REMAINING goto rag_args_ready
call :rag_next_arg
if not defined RAG_TOKEN goto rag_args_ready
set "RAG_ARG=%RAG_TOKEN:"=%"
if /i "%RAG_ARG%"=="-NoGpu" set "RAG_NOGPU_ARG="
if /i "%RAG_ARG%"=="-OpenBrowser" set "RAG_OPEN_BROWSER_ARG="
if /i "%RAG_ARG%"=="-Wear" set "RAG_MODE=-MetaDisplay -Preload"
if /i "%RAG_ARG%"=="-CheckOnly" set "RAG_CHECK_ONLY=1"
if /i "%RAG_ARG%"=="-Headless" set "RAG_HEADLESS_BARE=1"
if /i "%RAG_ARG%"=="-NoGpu:$true" (
  set "RAG_NOGPU_DISABLED="
  goto rag_strip_arg
)
if /i "%RAG_ARG%"=="-NoGpu:$false" (
  set "RAG_NOGPU_DISABLED=1"
  goto rag_strip_arg
)
if /i "%RAG_ARG%"=="-Headless:$true" goto rag_headless_on
if /i "%RAG_ARG%"=="-Headless:true" goto rag_headless_on
if /i "%RAG_ARG%"=="-Headless:$false" goto rag_headless_off
if /i "%RAG_ARG%"=="-Headless:false" goto rag_headless_off
rem Windows PowerShell 5.1 -File requires bare switch parameters.
if not "%RAG_ARG:~0,1%"=="-" goto rag_keep_arg
if "%RAG_ARG::=%"=="%RAG_ARG%" goto rag_keep_arg
for /f "tokens=1 delims=:" %%S in ("%RAG_ARG%") do (
  if /i "%%S"=="-OpenBrowser" set "RAG_UNSUPPORTED_BROWSER_BOOLEAN=1"
  for %%T in (-MetaDisplay -ManagedMain -Wear -CheckOnly -OpenBrowser -ForceRestart -DevWatch -Preload -NoGpu -SkipBuildCheck -ClearManualStop -UserRequestedRestart -NoReapConflicts -Headless) do (
    if /i "%%S"=="%%T" goto rag_invalid_switch
  )
)
:rag_keep_arg
set RAG_ARGS=%RAG_ARGS% %RAG_TOKEN%
goto rag_parse_args
:rag_headless_on
set "AWX_HEADLESS=1"
goto rag_strip_arg
:rag_headless_off
set "AWX_HEADLESS=0"
:rag_strip_arg
set "RAG_REWRITE_ARGS=1"
goto rag_parse_args
:rag_args_ready
if not defined RAG_REWRITE_ARGS set RAG_ARGS=%*
if defined RAG_NOGPU_DISABLED set "RAG_NOGPU_ARG="
if defined RAG_HEADLESS_BARE set "AWX_HEADLESS=1"
if /i "%AWX_HEADLESS%"=="false" set "AWX_HEADLESS=0"
if /i "%AWX_HEADLESS%"=="true" set "AWX_HEADLESS=1"
if /i "%AWX_NONINTERACTIVE%"=="false" set "AWX_NONINTERACTIVE=0"
if /i "%AWX_NONINTERACTIVE%"=="true" set "AWX_NONINTERACTIVE=1"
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
cd /d "%~dp0" || (
  echo [FAILED] reason=launcher-directory-unavailable.
  exit /b 1
)
if not exist "scripts\start_rag_stack.ps1" (
  echo [FAILED] reason=launcher-script-missing. Expected scripts\start_rag_stack.ps1.
  exit /b 1
)
rem A JSON catalog is sufficient; repair a missing or invalid one on a best-effort basis.
if not defined RAG_CHECK_ONLY if exist "scripts\chatgpt_oauth_flow.py" call :rag_sync_models
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
title AbandonWare Meta Display RAG Launcher
if exist "%~dp0scripts\bat_policy_preflight.cmd" call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
echo [INFO] Latest result pointer: var\rag-launcher\LATEST.json
if defined AWX_RAG_NO_PAUSE (
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_rag_stack.ps1" %RAG_MODE% %RAG_NOGPU_ARG% %RAG_ARGS%
) else (
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_rag_stack.ps1" %RAG_MODE% %RAG_OPEN_BROWSER_ARG% %RAG_NOGPU_ARG% %RAG_ARGS%
)
set "RAG_EXIT=%ERRORLEVEL%"
echo.
if "%RAG_EXIT%"=="0" echo [OK] Launcher exit code: 0. Latest result pointer: var\rag-launcher\LATEST.json
if not "%RAG_EXIT%"=="0" echo [FAILED] Launcher exit code: %RAG_EXIT%. See the stage and log path above.
if not "%RAG_EXIT%"=="0" echo [HINT] Read var\rag-launcher\LATEST.json first; it points to result.json and launcher.log. Fix the recorded reason before relaunching.
echo You may close this window. Source deployment uses the central chat verification cycle.
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %RAG_EXIT%
if exist "%~dp0scripts\bat_policy_preflight.cmd" call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %RAG_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %RAG_EXIT%

:rag_invalid_switch
if defined RAG_UNSUPPORTED_BROWSER_BOOLEAN (
  echo [FAILED] reason=unsupported-browser-boolean. Windows PowerShell 5.1 -File requires a bare switch.
  echo [USAGE] Use bare -OpenBrowser. For headless operation use existing AWX_RAG_NO_PAUSE=1.
) else (
  echo [FAILED] reason=unsupported-switch-value. Windows PowerShell 5.1 -File requires a bare switch.
  echo [USAGE] Use bare switches, or use supported boolean values for -NoGpu and -Headless.
)
echo [FAILED] Launcher exit code: 2. See usage above.
exit /b 2

:rag_sync_models
python -B -c "import json,sys; catalog=json.load(open(sys.argv[1], encoding='utf-8-sig')); sys.exit(0 if isinstance(catalog,dict) and isinstance(catalog.get('models'),list) else 1)" "data\agent-handoff\chatgpt-oauth\models.json" >nul 2>nul
if not errorlevel 1 exit /b 0
python -B -c "import subprocess,sys; subprocess.run([sys.executable,'-B',sys.argv[1],'sync-models'],timeout=45)" "scripts\chatgpt_oauth_flow.py" >nul 2>nul
exit /b 0

:rag_next_arg
rem CMD SHIFT splits commas, semicolons and equals signs inside unquoted values.
rem Split the raw command line on unquoted whitespace to preserve those values.
setlocal EnableDelayedExpansion
set "RAG_TOKEN="
set "RAG_QUOTE=""
set "RAG_QUOTED="
set "RAG_BACKSLASH="
:rag_arg_char
if not defined RAG_REMAINING goto rag_arg_return
set "RAG_CHAR=!RAG_REMAINING:~0,1!"
if not defined RAG_QUOTED if "!RAG_CHAR!"==" " goto rag_arg_space
if not defined RAG_QUOTED if "!RAG_CHAR!"=="	" goto rag_arg_space
if "!RAG_CHAR!"=="!RAG_QUOTE!" if not defined RAG_BACKSLASH (
  if defined RAG_QUOTED (set "RAG_QUOTED=") else set "RAG_QUOTED=1"
)
if "!RAG_CHAR!"=="\" (
  if defined RAG_BACKSLASH (set "RAG_BACKSLASH=") else set "RAG_BACKSLASH=1"
) else set "RAG_BACKSLASH="
set "RAG_TOKEN=!RAG_TOKEN!!RAG_CHAR!"
set "RAG_REMAINING=!RAG_REMAINING:~1!"
goto rag_arg_char
:rag_arg_space
set "RAG_REMAINING=!RAG_REMAINING:~1!"
if not defined RAG_TOKEN goto rag_arg_char
:rag_arg_return
for /f "delims=" %%G in ("x!RAG_TOKEN!") do for /f "delims=" %%H in ("x!RAG_REMAINING!") do (
  endlocal
  set RAG_TOKEN=%%G
  set RAG_REMAINING=%%H
)
set RAG_TOKEN=%RAG_TOKEN:~1%
set RAG_REMAINING=%RAG_REMAINING:~1%
exit /b 0
