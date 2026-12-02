@echo off
setlocal
cd /d "%~dp0" || exit /b 2
echo [MANUAL ONLY] A human Windows Yes confirmation is required.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0scripts\start_g2_owner_token_handoff.ps1" -ConfirmManualStart
set "G2_OWNER_EXIT=%ERRORLEVEL%"
echo [HANDOFF RESULT] exit=%G2_OWNER_EXIT%
pause
exit /b %G2_OWNER_EXIT%
