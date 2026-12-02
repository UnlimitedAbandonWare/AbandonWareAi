@echo off
REM ============================================================
REM  Start-Vibe.bat - Alias for Vibe.bat
REM ============================================================
call "%~dp0Vibe.bat" %*
exit /b %ERRORLEVEL%
