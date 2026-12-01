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
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" begin "%~nx0" %*
title AbandonWare G2 Display Debug (18790 preview)
rem G2-only diagnostics: 18790 listener, var\g2-display state files, serve-root,
rem log tails, then the read-only dev-mode registration guard (informational).
rem Never touches Meta/RAG runtimes, Meta assets, or ports 18180-18182.
rem Headless/agent mode: AWX_RAG_JSON=1, AWX_AGENT or CI skips pause.
rem AWX_RAG_NO_PAUSE skips pause alone; plain "cmd /c" retains pause unless an
rem explicit agent/headless flag is present.
set "RAG_PAUSE=1"
if defined AWX_RAG_NO_PAUSE set "RAG_PAUSE="
if defined AWX_RAG_JSON set "RAG_PAUSE="
if defined AWX_AGENT set "RAG_PAUSE="
if defined CI set "RAG_PAUSE="
if defined DEVIN set "RAG_PAUSE="
if defined AGENT_SESSION set "RAG_PAUSE="
if defined AWX_AGENT_WORKER set "RAG_PAUSE="
if defined CODEX set "RAG_PAUSE="
if defined CODEX_SESSION set "RAG_PAUSE="
if defined CODEX_THREAD_ID set "RAG_PAUSE="
if defined ANTIGRAVITY set "RAG_PAUSE="
if defined AGY_SESSION set "RAG_PAUSE="
if defined NONINTERACTIVE set "RAG_PAUSE="
set "G2_DBG_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%G2_DBG_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -Command "$run=Join-Path '%~dp0.' 'var\g2-display'; Write-Host '=== G2 preview state (127.0.0.1:18790) ==='; $l=Get-NetTCPConnection -LocalPort 18790 -State Listen -ErrorAction SilentlyContinue; if($l){Write-Host ('LISTEN 18790 pid=' + ($l.OwningProcess -join ','))}else{Write-Host 'LISTEN 18790 none'}; foreach($f in 'server.json','server.pid'){$fp=Join-Path $run $f; if(Test-Path -LiteralPath $fp){Write-Host ('FILE '+$f+': '+(Get-Content -LiteralPath $fp -Raw).Trim())}else{Write-Host ('FILE '+$f+': absent')}}; $sr=Join-Path $run 'serve-root'; if(Test-Path -LiteralPath $sr){Write-Host ('serve-root files=' + @(Get-ChildItem -LiteralPath $sr -File -ErrorAction SilentlyContinue).Count)}else{Write-Host 'serve-root absent'}; $src='%~dp0main\resources\static\assets\g2-display\index.html'; if(Test-Path -LiteralPath $src){Write-Host 'source assets index.html: present'}else{Write-Host 'source assets index.html: MISSING'}; foreach($f in 'server.out.log','server.err.log'){$fp=Join-Path $run $f; if(Test-Path -LiteralPath $fp){Write-Host ('--- tail '+$f+' ---'); Get-Content -LiteralPath $fp -Tail 8 -ErrorAction SilentlyContinue}}; $ec=0; if(-not $l){$ec=3; Write-Host 'probe skipped: no listener'}else{try{$r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:18790/index.html' -TimeoutSec 3; if($r.StatusCode -ne 200){$ec=6; Write-Host ('probe http status='+$r.StatusCode)}else{Write-Host 'probe index.html 200'}}catch{$ec=6; Write-Host ('probe fail: '+$_.Exception.Message)}}; exit $ec"
set "G2_DBG_EXIT=%ERRORLEVEL%"
if not exist "%~dp0scripts\g2\check_g2_devmode.ps1" goto :g2_nodevmode
echo.
echo === G2 dev-mode registration guard (real-device bring-up; informational, read-only) ===
"%G2_DBG_PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass %AWX_PS_WINDOW% -File "%~dp0scripts\g2\check_g2_devmode.ps1" -DevPort 18790
set "G2_DEVMODE_EXIT=%ERRORLEVEL%"
echo [INFO] devmode guard exit=%G2_DEVMODE_EXIT% (count of FAIL checks; preview exit unchanged)
:g2_nodevmode
echo.
if not "%G2_DBG_EXIT%"=="0" echo [RESULT] G2 debug exit code: %G2_DBG_EXIT% (0=preview-ready, 3=not-running, 6=checks-failed, 1=tool error). See var\g2-display\ logs.
if exist "%~dp0scripts\bat_run_hook.cmd" call "%~dp0scripts\bat_run_hook.cmd" end "%~nx0" %G2_DBG_EXIT%
if defined RAG_PAUSE pause
exit /b %G2_DBG_EXIT%
