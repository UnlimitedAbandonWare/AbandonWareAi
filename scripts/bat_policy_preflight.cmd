@echo off
rem bat_policy_preflight.cmd (push5h 2026-10-22, add-only diagnostics; changes no policy)
rem usage: call bat_policy_preflight.cmd pre <bat>   |   call bat_policy_preflight.cmd post <bat> <exit>
rem Headless runs (AWX_HEADLESS!=0) keep the probe window hidden.
setlocal DisableDelayedExpansion
set "AWX_BATLOG=%~dp0..\var\rag-launcher\bat-failures.log"
set "AWX_BAT_NAME=%~nx2"
set "AWX_BAT_EXIT=%~3"
set "AWX_BAT_PHASE=%~1"
setlocal EnableDelayedExpansion
set "AWX_HEADLESS_LOG=unset"
set "AWX_BATLOG_WINDOW="
if defined AWX_HEADLESS set "AWX_HEADLESS_LOG=1"
if "!AWX_HEADLESS!"=="0" set "AWX_HEADLESS_LOG=0"
if "!AWX_HEADLESS_LOG!"=="1" set "AWX_BATLOG_WINDOW=-WindowStyle Hidden"
if not exist "%~dp0..\var\rag-launcher" mkdir "%~dp0..\var\rag-launcher" >nul 2>&1
if /i "!AWX_BAT_PHASE!"=="pre" goto :pre
if /i not "!AWX_BAT_PHASE!"=="post" exit /b 0
if "!AWX_BAT_EXIT!"=="0" exit /b 0
set "AWX_BAT_EXIT_DIGITS=!AWX_BAT_EXIT!"
if "!AWX_BAT_EXIT:~0,1!"=="-" set "AWX_BAT_EXIT_DIGITS=!AWX_BAT_EXIT:~1!"
if "!AWX_BAT_EXIT:~0,1!"=="+" set "AWX_BAT_EXIT_DIGITS=!AWX_BAT_EXIT:~1!"
if not defined AWX_BAT_EXIT_DIGITS set "AWX_BAT_EXIT=unknown"
for /f "eol=0 delims=0123456789" %%d in ("!AWX_BAT_EXIT_DIGITS!") do set "AWX_BAT_EXIT=unknown"
call :safe_policy
echo [FAILED] !AWX_BAT_NAME! exit=!AWX_BAT_EXIT! headless=!AWX_HEADLESS_LOG! policy=!AWX_SAFE_POLICY!. Failure log: !AWX_BATLOG!
>>"!AWX_BATLOG!" echo !AWX_BAT_NAME! exit=!AWX_BAT_EXIT! headless=!AWX_HEADLESS_LOG! policy=!AWX_SAFE_POLICY! classification=launcher_failure
exit /b 0
:pre
set "AWX_EFF_POLICY="
set "AWX_POLTMP=%TEMP%\awx_policy_%RANDOM%.txt"
"!SystemRoot!\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive %AWX_BATLOG_WINDOW% -Command Get-ExecutionPolicy <nul >"!AWX_POLTMP!" 2>nul
set /p AWX_EFF_POLICY=<"!AWX_POLTMP!"
del "!AWX_POLTMP!" >nul 2>&1
call :safe_policy
if "!AWX_SAFE_POLICY!"=="Restricted" goto :warn
if "!AWX_SAFE_POLICY!"=="AllSigned" goto :warn
goto :pre_done
:warn
echo [PREFLIGHT] !AWX_BAT_NAME! effective PowerShell ExecutionPolicy=!AWX_SAFE_POLICY! headless=!AWX_HEADLESS_LOG!. The launcher uses process-scoped ExecutionPolicy Bypass.
echo [PREFLIGHT] Log: !AWX_BATLOG!
>>"!AWX_BATLOG!" echo !AWX_BAT_NAME! policy=!AWX_SAFE_POLICY! headless=!AWX_HEADLESS_LOG! classification=policy_warning
:pre_done
endlocal & endlocal & set "AWX_EFF_POLICY=%AWX_SAFE_POLICY%"
exit /b 0

:safe_policy
set "AWX_SAFE_POLICY=unknown"
for %%p in (AllSigned Bypass Default RemoteSigned Restricted Undefined Unrestricted) do (
  if /i "!AWX_EFF_POLICY!"=="%%p" set "AWX_SAFE_POLICY=%%p"
)
exit /b 0
