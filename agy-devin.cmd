@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
python -B "%~dp0scripts\agy_devin.py" %*
set "EC=%ERRORLEVEL%"
endlocal & exit /b %EC%
