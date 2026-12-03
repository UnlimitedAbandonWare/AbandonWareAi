@echo off
REM ============================================================
REM  Git-Ship-Main.bat
REM  Double-click starts with status. Select an action from the menu.
REM  ASCII-only on purpose: the .py prints the Korean text.
REM ============================================================
chcp 65001 >nul
setlocal
title Git-Ship-Main
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
if defined AWX_GIT_EXE (
  set "GITEXE=%AWX_GIT_EXE%"
) else if exist "F:\git\mingw64\bin\git.exe" (
  set "GITEXE=F:\git\mingw64\bin\git.exe"
) else if exist "F:\git\cmd\git.exe" (
  set "GITEXE=F:\git\cmd\git.exe"
) else (
  set "GITEXE=git"
)
set "AWX_GIT_EXE=%GITEXE%"
set "SHIP_MODE="
if "%~1"=="" if not defined AWX_NONINTERACTIVE if not defined AWX_RAG_NO_PAUSE set "SHIP_MODE=--menu"
where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 -B "%PROJECT_ROOT%\scripts\git_ship_reviewed_main.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
) else (
  python -B "%PROJECT_ROOT%\scripts\git_ship_reviewed_main.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
)
set "EXITCODE=%ERRORLEVEL%"
if "%AWX_RAG_NO_PAUSE%"=="" if "%AWX_NONINTERACTIVE%"=="" pause
exit /b %EXITCODE%
