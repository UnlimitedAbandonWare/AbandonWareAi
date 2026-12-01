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
title AbandonWare G2 Display Verify (18790 preview)
rem G2-only: checks the 127.0.0.1:18790 preview listener and GETs /index.html.
rem Never touches Meta/RAG runtimes, Meta assets, or ports 18180-18182.
rem Exit codes mirror Meta Verify: 0=verified, 3=not-running, 6=checks-failed, 1=tool error.
rem Headless/agent mode: AWX_RAG_JSON=1, AWX_AGENT or CI emits one JSON doc on
rem stdout and skips pause. AWX_RAG_NO_PAUSE skips pause alone; a "cmd /c"
rem launcher (non-interactive agent shell) is also treated as headless.
set "G2_JSON="
if defined AWX_RAG_JSON set "G2_JSON=1"
if defined AWX_AGENT set "G2_JSON=1"
if defined CI set "G2_JSON=1"
set "RAG_PAUSE=1"
if defined AWX_RAG_NO_PAUSE set "RAG_PAUSE="
if defined G2_JSON set "RAG_PAUSE="
if defined RAG_PAUSE echo %cmdcmdline% | findstr /i /c:"/c " >nul && set "RAG_PAUSE="
set "G2_VRF_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%G2_VRF_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -Command "$j=[bool]($env:AWX_RAG_JSON -or $env:AWX_AGENT -or $env:CI); $l=Get-NetTCPConnection -LocalPort 18790 -State Listen -ErrorAction SilentlyContinue; if(-not $l){ if($j){[pscustomobject]@{g2Verify='not-running';port=18790}|ConvertTo-Json -Compress}else{Write-Host 'G2-VERIFY not-running: nothing listening on 127.0.0.1:18790 (var\g2-display\server.json may be stale)'}; exit 3 }; try{$r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:18790/index.html' -TimeoutSec 3}catch{ if($j){[pscustomobject]@{g2Verify='probe-failed';port=18790;detail='http-request-error'}|ConvertTo-Json -Compress}else{Write-Host ('G2-VERIFY FAIL probe: '+$_.Exception.Message)}; exit 6 }; if($r.StatusCode -ne 200){ if($j){[pscustomobject]@{g2Verify='http-not-200';port=18790;status=$r.StatusCode}|ConvertTo-Json -Compress}else{Write-Host ('G2-VERIFY FAIL http status='+$r.StatusCode)}; exit 6 }; $pids=($l.OwningProcess -join ','); if($j){[pscustomobject]@{g2Verify='verified';port=18790;pid=$pids;indexHtml=200}|ConvertTo-Json -Compress}else{Write-Host ('G2-VERIFY OK http://127.0.0.1:18790/index.html 200 pid='+$pids)}; exit 0"
set "G2_VRF_EXIT=%ERRORLEVEL%"
if defined G2_JSON (
  if not "%G2_VRF_EXIT%"=="0" echo [RESULT] G2 verify exit code: %G2_VRF_EXIT% ^(0=verified, 3=not-running, 6=checks-failed, 1=tool error^). See var\g2-display\ logs. 1>&2
) else (
  echo.
  if not "%G2_VRF_EXIT%"=="0" echo [RESULT] G2 verify exit code: %G2_VRF_EXIT% ^(0=verified, 3=not-running, 6=checks-failed, 1=tool error^). See var\g2-display\ logs.
)
if defined RAG_PAUSE pause
exit /b %G2_VRF_EXIT%
