@echo off
rem ==============================================================================
rem devin_3h_max_loop.cmd — 3-Hour Devin SWE-2 MAX Multi-Agent Loop Launcher
rem Runs Devin (SWE-2 MAX) + Codex (SOL 6.1 Ultra) + Antigravity (Master Conductor)
rem for 180 minutes continuously without interruption.
rem ==============================================================================

setlocal
set SCRIPT_DIR=%~dp0
python -B "%SCRIPT_DIR%devin_3h_max_loop.py" %*
exit /b %ERRORLEVEL%
