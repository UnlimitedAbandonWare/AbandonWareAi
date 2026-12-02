@echo off
REM Start-GrokBot-Memory.bat — one-click GrokBot memory warm-start.
REM   1) incremental sync of GrokBot sessions -> sessions_index.json / rule / doc
REM   2) build the <=2500-char 3-tier primer and copy it to the clipboard
REM Paste the clipboard at the top of a new GrokBot session.
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"

echo [GrokBot-Memory] 1/2 incremental memory sync...
python -B "%~dp0scripts\grok_to_agy_memory_bridge.py" sync --incremental
set "SYNC_EXIT=%ERRORLEVEL%"
if not "%SYNC_EXIT%"=="0" echo [GrokBot-Memory] WARN: sync exit=%SYNC_EXIT%; primer will use the last good index.

echo [GrokBot-Memory] 2/2 building primer ^(clipboard copy on^)...
python -B "%~dp0scripts\grokbot_memory_primer.py" --format markdown --copy
set "EC=%ERRORLEVEL%"
if "%EC%"=="0" if not "%SYNC_EXIT%"=="0" echo [GrokBot-Memory] DEGRADED fallback=last-good syncExit=%SYNC_EXIT% primerExit=%EC%

endlocal & exit /b %EC%
