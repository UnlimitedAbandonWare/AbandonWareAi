@echo off
REM ============================================================
REM  Git-Ship-Easy.bat
REM  Double-click helper -> scripts\git_ship_easy.py
REM  One-click ship by default. Use --interactive for the Korean menu.
REM  ASCII-only on purpose: the .py prints the Korean text.
REM ============================================================
chcp 65001 >nul 2>nul
setlocal
set ERRORLEVEL=
title Git-Ship-Easy
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
set "EXITCODE=4"
set "HAS_ARGS=0"
if not "%~1"=="" set "HAS_ARGS=1"
set "CLI_NONINTERACTIVE=0"

:scan_args
if "%~1"=="" goto scan_args_done
if /i "%~1"=="--non-interactive" set "CLI_NONINTERACTIVE=1"
if /i "%~1"=="-noninteractive" set "CLI_NONINTERACTIVE=1"
shift
goto scan_args

:scan_args_done
set "NONINTERACTIVE=0"
if /i "%AWX_NONINTERACTIVE%"=="1" set "NONINTERACTIVE=1"
if /i "%AWX_NONINTERACTIVE%"=="true" set "NONINTERACTIVE=1"
if /i "%AWX_NONINTERACTIVE%"=="yes" set "NONINTERACTIVE=1"
if /i "%AWX_NONINTERACTIVE%"=="on" set "NONINTERACTIVE=1"
if "%CLI_NONINTERACTIVE%"=="1" set "NONINTERACTIVE=1"

set "SHIP_MODE="
if "%HAS_ARGS%"=="0" if "%NONINTERACTIVE%"=="0" set "SHIP_MODE=--one-click"
if "%SHIP_MODE%"=="--one-click" echo [Git-Ship-Easy] Starting automatic GitHub sync...

cd /d "%PROJECT_ROOT%" 2>nul
if errorlevel 1 (
  echo [Git-Ship-Easy] ERROR: cannot enter project root: %PROJECT_ROOT%
  echo [Git-Ship-Easy] Run this file from its original project folder.
  goto finish
)
if not exist "%PROJECT_ROOT%\scripts\git_ship_easy.py" (
  echo [Git-Ship-Easy] ERROR: missing script: %PROJECT_ROOT%\scripts\git_ship_easy.py
  echo [Git-Ship-Easy] Restore scripts\git_ship_easy.py, then run this file again.
  goto finish
)

if defined AWX_GIT_EXE goto explicit_git
if exist "F:\git\mingw64\bin\git.exe" (
  set "GITEXE=F:\git\mingw64\bin\git.exe"
  goto git_ready
)
if exist "F:\git\cmd\git.exe" (
  set "GITEXE=F:\git\cmd\git.exe"
  goto git_ready
)
set "GITEXE=git"
goto git_ready

:explicit_git
set "GITEXE=%AWX_GIT_EXE%"
call :validate_git_exe "%GITEXE%"
if not errorlevel 1 goto git_ready
echo [Git-Ship-Easy] ERROR: AWX_GIT_EXE is not a runnable Git executable: %GITEXE%
echo [Git-Ship-Easy] Set AWX_GIT_EXE to an existing git.exe path, or unset it to use the default search.
goto finish

:git_ready
set "AWX_GIT_EXE=%GITEXE%"
set "PYTHON_KIND="
py -3 -c "import sys; sys.exit(0 if sys.version_info[0]>=3 else 1)" >nul 2>nul
if not errorlevel 1 goto use_py_launcher
python -c "import sys; sys.exit(0 if sys.version_info[0]>=3 else 1)" >nul 2>nul
if not errorlevel 1 goto use_python
echo [Git-Ship-Easy] ERROR: no usable Python 3 interpreter was found.
echo [Git-Ship-Easy] Install Python 3 or repair the py launcher; the Microsoft Store alias is not enough.
goto finish

:use_py_launcher
set "PYTHON_KIND=py"
goto invoke_python

:use_python
set "PYTHON_KIND=python"

:invoke_python
if "%PYTHON_KIND%"=="py" goto invoke_py
python -B "%PROJECT_ROOT%\scripts\git_ship_easy.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
goto child_done

:invoke_py
py -3 -B "%PROJECT_ROOT%\scripts\git_ship_easy.py" --git-exe "%GITEXE%" %SHIP_MODE% %*

:child_done
set "EXITCODE=%ERRORLEVEL%"
goto finish

:validate_git_exe
set "GSE_CAND=%~1"
if not exist "%GSE_CAND%" goto validate_git_path_lookup
goto validate_git_probe

:validate_git_path_lookup
if not "%GSE_CAND%"=="%GSE_CAND:\=%" exit /b 1
if not "%GSE_CAND%"=="%GSE_CAND:/=%" exit /b 1
REM A bare command name is resolved by the probe below through PATH.

:validate_git_probe
"%GSE_CAND%" --version >nul 2>nul
if errorlevel 1 exit /b 1
exit /b 0

:finish
if "%AWX_RAG_NO_PAUSE%"=="" if "%NONINTERACTIVE%"=="0" pause
exit /b %EXITCODE%
