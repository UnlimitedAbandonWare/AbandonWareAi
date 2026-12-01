@echo off
setlocal
cd /d "%~dp0"
title AbandonWare Meta Display Wear Stopper
call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop_rag_stack.ps1" -MetaDisplay -Wear %*
set "RAG_EXIT=%ERRORLEVEL%"
echo.
if not "%RAG_EXIT%"=="0" echo [FAILED] Stop exit code: %RAG_EXIT%. See the stage and log path above.
call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %RAG_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %RAG_EXIT%
