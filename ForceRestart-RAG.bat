@echo off
setlocal
rem 에이전트/CI 비대화형 세션 자동 감지 (무한 pause 방지)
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
echo %cmdcmdline% | findstr /i /c:"/c " >nul && set "AWX_RAG_NO_PAUSE=1"
set "AWX_ARGS=%*"
if defined AWX_ARGS set "AWX_ARGS=%AWX_ARGS:--no-pause=%"
if defined AWX_ARGS set "AWX_ARGS=%AWX_ARGS:-NoPause=%"
if not "%AWX_ARGS%"=="%*" set "AWX_RAG_NO_PAUSE=1"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
set "AWX_PS_WINDOW="
if defined AWX_HEADLESS_MODE set "AWX_PS_WINDOW=-WindowStyle Hidden"
cd /d "%~dp0"
title AbandonWare RAG Force Restart (no browser)
rem Usage: ForceRestart-RAG.bat [extra start_rag_stack.ps1 args]
rem Set AWX_FORCE_RESTART_DRY=1 to print the planned commands without touching the runtime.
if defined AWX_FORCE_RESTART_DRY (
  echo [DRY] powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\stop_rag_stack.ps1" -MetaDisplay
  echo [DRY] powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\start_rag_stack.ps1" -MetaDisplay -ForceRestart -DevWatch %AWX_ARGS%
  exit /b 0
)
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
where.exe python.exe >nul 2>&1
if errorlevel 1 goto :python_missing
echo [INFO] Requesting RAG restart through the lifecycle bridge...
python -B "%~dp0scripts\rag_bat_controller_bridge.py" restart --target main --stack-launcher --reason ForceRestart-RAG -- %AWX_ARGS%
set "AWX_START_EXIT=%ERRORLEVEL%"
goto :result

:python_missing
rem With no Python, allow only a guarded cold legacy start on an empty port tuple.
echo [INFO] Python unavailable. Checking whether a cold legacy start is safe...
set "AWX_START_EXIT=2"
if defined AWX_ARGS goto :result
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -Command "$ErrorActionPreference='Stop'; $locks=@(); try { foreach($p in @('var/rag-launcher/lifecycle.lock','run/g2-runtime/operation.lock','var/central-coord/state.lock','var/central-coord/port-authority.lock')) { $full=[IO.Path]::GetFullPath((Join-Path (Get-Location).Path $p)); $null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($full)); $f=[IO.File]::Open($full,'OpenOrCreate','ReadWrite','ReadWrite'); $locks+= $f; $f.Lock(0,1) }; if (Test-Path 'run/g2-runtime/current.json') { exit 2 }; $ms='var/rag-launcher/manual-stop.json'; $guard='var/post-boot-restart-guard/state.json'; $coord='var/central-coord/state.json'; if ((Test-Path $ms) -and (Get-Content $ms -Raw | ConvertFrom-Json).active) { exit 2 }; if (Test-Path $guard) { $s=(Get-Content $guard -Raw | ConvertFrom-Json).services.'rag-backend-18180'; if ($s.manualStop -or $s.status -eq 'HOLD_MANUAL_STOP') { exit 2 } }; if ((Test-Path $coord) -and (Get-Content $coord -Raw | ConvertFrom-Json).portAuth) { exit 2 }; if (@(Get-NetTCPConnection -ErrorAction Stop | Where-Object { $_.State -eq 'Listen' -and $_.LocalPort -in @(18180,18181,18182) }).Count) { exit 2 }; & '.\scripts\start_rag_stack.ps1' -MetaDisplay -DevWatch -NoReapConflicts; exit $LASTEXITCODE } catch { exit 2 } finally { for($i=$locks.Count-1;$i -ge 0;$i--){$locks[$i].Dispose()} }"
set "AWX_START_EXIT=%ERRORLEVEL%"

:result
echo.
if "%AWX_START_EXIT%"=="0" (
  echo [RESULT] RAG stack ready. Verify with Debug-RAG.bat or Verify-RAG.
) else (
  echo [RESULT] RAG lifecycle exit code: %AWX_START_EXIT%
)
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %AWX_START_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %AWX_START_EXIT%
