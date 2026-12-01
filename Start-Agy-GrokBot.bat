@echo off
rem Start-Agy-GrokBot.bat - launch agy in Grok Bot stand-in mode.
rem Replaces Start-Agy-CLI.bat short notice with the Grok Bot primer (-i).
rem AWX_AGY_YOLO defaults to 1; set to 0 to drop --dangerously-skip-permissions.
rem cwd is pinned to the repo root.
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

if defined AGY_EXE (set "AGY=%AGY_EXE%") else (
  where agy.exe >nul 2>nul && (set "AGY=agy.exe") || set "AGY=%LOCALAPPDATA%\agy\bin\agy.exe"
)
if not defined AGY_EFFORT set "AGY_EFFORT=%AWX_AGY_EFFORT%"
if not defined AGY_EFFORT set "AGY_EFFORT=high"

set "ARGS=--effort %AGY_EFFORT% --mode accept-edits"
if not defined AWX_AGY_YOLO set "AWX_AGY_YOLO=1"
if "%AWX_AGY_YOLO%"=="1" set "ARGS=%ARGS% --dangerously-skip-permissions"

set "PRIMER=agent-prompts\agy-grokbot-primer.md"
echo [agy-grokbot] Grok Bot 대타 모드 — primer: %PRIMER%
echo [agy-grokbot] 최근 크레딧/한도 판정: USABLE_BASE_QUOTA (2026-10-02 DV1 — cli.log 기준; G1 크레딧 0 표시와 별개로 기본 한도 동작 확인)

rem Web-read auto-approve (idempotent, non-blocking, 2026-10-13):
rem --check first; --repair-read-url only on demand. One status line per
rem launch ([Start-Agy-GrokBot] read_url: OK|REPAIRED|FAIL|SKIP).
set "READURL_STATE=SKIP"
where python >nul 2>&1
if errorlevel 1 (
    echo [Start-Agy-GrokBot] WARN: python not found - read_url auto-approve skipped
) else if exist "%~dp0scripts\agy_websearch_install.py" (
    python -B "%~dp0scripts\agy_websearch_install.py" --check >nul 2>&1
    if errorlevel 1 (
        python -B "%~dp0scripts\agy_websearch_install.py" --repair-read-url >nul 2>&1
        if errorlevel 1 (set "READURL_STATE=FAIL") else (set "READURL_STATE=REPAIRED")
    ) else (
        set "READURL_STATE=OK"
    )
)
echo [Start-Agy-GrokBot] read_url: %READURL_STATE%

rem -c / --conversation 는 그대로 통과
if "%AWX_AGY_DRYRUN%"=="1" (
    echo [Start-Agy-GrokBot] DRYRUN cmdline: "%AGY%" %ARGS% -i "%PRIMER%" %*
    exit /b 0
)
"%AGY%" %ARGS% -i "%PRIMER%" %*
set "EXITCODE=%ERRORLEVEL%"
exit /b %EXITCODE%
