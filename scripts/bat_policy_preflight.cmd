@echo off
rem bat_policy_preflight.cmd (push5h 2026-10-22, add-only diagnostics; changes no policy)
rem usage: call bat_policy_preflight.cmd pre <bat>   |   call bat_policy_preflight.cmd post <bat> <exit>
set "AWX_BATLOG=%~dp0..\var\rag-launcher\bat-failures.log"
if not exist "%~dp0..\var\rag-launcher" mkdir "%~dp0..\var\rag-launcher" >nul 2>&1
if /i "%~1"=="pre" goto :pre
if "%~3"=="0" exit /b 0
echo [FAILED] %~2 exit=%~3 (policy=%AWX_EFF_POLICY%). Failure log: %AWX_BATLOG%
>>"%AWX_BATLOG%" echo %DATE% %TIME% %~2 exit=%~3 policy=%AWX_EFF_POLICY% cmdline=%cmdcmdline%
exit /b 0
:pre
set "AWX_EFF_POLICY="
set "AWX_POLTMP=%TEMP%\awx_policy_%RANDOM%.txt"
%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoLogo -NoProfile -NonInteractive -Command Get-ExecutionPolicy <nul >"%AWX_POLTMP%" 2>nul
set /p AWX_EFF_POLICY=<"%AWX_POLTMP%"
del "%AWX_POLTMP%" >nul 2>&1
if /i "%AWX_EFF_POLICY%"=="Restricted" goto :warn
if /i "%AWX_EFF_POLICY%"=="AllSigned" goto :warn
exit /b 0
:warn
echo [PREFLIGHT] %~2: effective PowerShell ExecutionPolicy=%AWX_EFF_POLICY%. launcher applies -ExecutionPolicy Bypass (process scope only) to its powershell -File calls; scripts will run.
echo [PREFLIGHT] Machine/user policy is NOT changed by this BAT. Log: %AWX_BATLOG%
>>"%AWX_BATLOG%" echo %DATE% %TIME% %~2 PREFLIGHT policy=%AWX_EFF_POLICY% cmdline=%cmdcmdline%
exit /b 0