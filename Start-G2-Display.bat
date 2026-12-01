@echo off
setlocal
rem G2 (Even Realities) static preview launcher - 127.0.0.1:18790 only.
rem G2-only: serves main\resources\static\assets\g2-display via var\g2-display.
rem Never calls start_rag_stack.ps1, Meta BATs/assets, or ports 18180-18182.
cd /d "%~dp0"
title AbandonWare G2 Display Launcher
call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\g2\Start-G2Display-18790.ps1"
set "G2_EXIT=%ERRORLEVEL%"
echo.
if not "%G2_EXIT%"=="0" echo [FAILED] G2 launcher exit code: %G2_EXIT% (0=ready, 1=probe-fail, 2=source-missing, 3=port-busy). See var\g2-display\server.err.log.
if not "%G2_EXIT%"=="0" echo [CHECK] Do not relaunch. Stop first: powershell -NoProfile -File scripts\g2\Stop-G2Display-18790.ps1
echo You may close this window. The G2 preview server stays up detached; Meta/RAG runtimes are unaffected.
call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %G2_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %G2_EXIT%
