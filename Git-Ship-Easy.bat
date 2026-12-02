@echo off
REM ============================================================
REM  Git-Ship-Easy.bat
REM  Double-click helper -> scripts\git_ship_easy.py
REM  One-click ship by default. Use --interactive for the Korean menu.
REM  ASCII-only on purpose: the .py prints the Korean text.
REM ============================================================
chcp 65001 >nul
setlocal
title Git-Ship-Easy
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
if "%~1"=="" if "%AWX_NONINTERACTIVE%"=="" set "SHIP_MODE=--one-click"
if "%~1"=="" if "%AWX_NONINTERACTIVE%"=="0" set "SHIP_MODE=--one-click"
if "%SHIP_MODE%"=="--one-click" echo [Git-Ship-Easy] Starting automatic GitHub sync...
where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 -B "%PROJECT_ROOT%\scripts\git_ship_easy.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
) else (
  python -B "%PROJECT_ROOT%\scripts\git_ship_easy.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
)
set "EXITCODE=%ERRORLEVEL%"
if "%AWX_RAG_NO_PAUSE%"=="" if "%AWX_NONINTERACTIVE%"=="" pause
exit /b %EXITCODE%
