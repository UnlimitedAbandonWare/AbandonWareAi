@echo off
setlocal
set SCRIPT_DIR=%~dp0

if "%~1"=="rollback" (
    shift
    python -B "%SCRIPT_DIR%devin_3h_max_loop.py" rollback %*
    exit /b %ERRORLEVEL%
)

if "%~1"=="status" (
    shift
    python -B "%SCRIPT_DIR%devin_3h_max_loop.py" status %*
    exit /b %ERRORLEVEL%
)

if "%~1"=="stop" (
    shift
    python -B "%SCRIPT_DIR%devin_3h_max_loop.py" stop %*
    exit /b %ERRORLEVEL%
)

python -B "%SCRIPT_DIR%devin_3h_max_loop.py" start --duration-min auto %*
exit /b %ERRORLEVEL%
