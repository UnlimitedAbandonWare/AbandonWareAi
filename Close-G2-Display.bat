@echo off
setlocal
rem G2 (Even Realities) static preview stopper - 127.0.0.1:18790 only.
rem Stops only PIDs whose cmdline proves g2-display+18790 (foreign PID safe).
rem Never touches Meta/RAG runtimes, Meta BATs/assets, or ports 18180-18182.
cd /d "%~dp0"
title AbandonWare G2 Display Stopper
call "%~dp0scripts\bat_policy_preflight.cmd" pre "%~nx0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\g2\Stop-G2Display-18790.ps1"
set "G2_EXIT=%ERRORLEVEL%"
echo.
if not "%G2_EXIT%"=="0" echo [FAILED] Stop exit code: %G2_EXIT% (0=stopped-or-free, 1=still-listening). See var\g2-display\ logs.
call "%~dp0scripts\bat_policy_preflight.cmd" post "%~nx0" %G2_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
exit /b %G2_EXIT%
