@echo off
REM ============================================================
REM  Start-Agy-CLI-Yolo.bat
REM  Antigravity CLI (agy.exe) launcher with elevated permissions:
REM    --dangerously-skip-permissions (Auto-approve tool calls)
REM    --mode accept-edits (Allows workspace file modifications)
REM ============================================================
setlocal
chcp 65001 >nul

set "AWX_AGY_YOLO=1"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"

set "AGY="
if defined AGY_EXE set "AGY=%AGY_EXE%"
if not defined AGY (
    for /f "delims=" %%i in ('where agy 2^>nul') do if not defined AGY set "AGY=%%i"
)
if not defined AGY set "AGY=%LOCALAPPDATA%\agy\bin\agy.exe"

if not exist "%AGY%" (
    echo [Start-Agy-CLI-Yolo] agy.exe not found: %AGY%
    echo Install Antigravity CLI first, or set AGY_EXE to the full exe path.
    if "%AWX_RAG_NO_PAUSE%"=="" pause
    exit /b 1
)

cd /d "%PROJECT_ROOT%"

echo [Start-Agy-CLI-Yolo] cwd=%CD%
echo [Start-Agy-CLI-Yolo] exe=%AGY%
echo [Start-Agy-CLI-Yolo] MODE: High Agency / Auto-Approve (--dangerously-skip-permissions --mode accept-edits)
echo.

REM  Web-read auto-approve (idempotent, non-blocking, 2026-10-13):
REM  --check first; --repair-read-url only on demand. One status line per
REM  launch ([Start-Agy-CLI-Yolo] read_url: OK|REPAIRED|FAIL|SKIP).
set "READURL_STATE=SKIP"
where python >nul 2>&1
if errorlevel 1 (
    echo [Start-Agy-CLI-Yolo] WARN: python not found - read_url auto-approve skipped
) else if exist "%~dp0scripts\agy_websearch_install.py" (
    python -B "%~dp0scripts\agy_websearch_install.py" --check >nul 2>&1
    if errorlevel 1 (
        python -B "%~dp0scripts\agy_websearch_install.py" --repair-read-url >nul 2>&1
        if errorlevel 1 (set "READURL_STATE=FAIL") else (set "READURL_STATE=REPAIRED")
    ) else (
        set "READURL_STATE=OK"
    )
)
echo [Start-Agy-CLI-Yolo] read_url: %READURL_STATE%

if "%AWX_AGY_DRYRUN%"=="1" (
    echo [Start-Agy-CLI-Yolo] DRYRUN cmdline: "%AGY%" --dangerously-skip-permissions --mode accept-edits %*
    exit /b 0
)
"%AGY%" --dangerously-skip-permissions --mode accept-edits %*
set "EXITCODE=%ERRORLEVEL%"

echo.
echo [Start-Agy-CLI-Yolo] session ended (exit=%EXITCODE%)
if "%AWX_RAG_NO_PAUSE%"=="" pause
exit /b %EXITCODE%
