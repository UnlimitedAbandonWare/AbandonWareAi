@echo off
set "ERRORLEVEL="
REM ============================================================
REM  Git-Ship-Main.bat
REM  Double-click starts with status. Select an action from the menu.
REM  ASCII-only on purpose: the .py prints the Korean text.
REM ============================================================
chcp 65001 >nul
setlocal
title Git-Ship-Main
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
set "EXITCODE=4"
set "HAS_ARGS=0"
set "SAW_ONE_CLICK=0"
if not "%~1"=="" set "HAS_ARGS=1"

:scan_args
if "%~1"=="" goto scan_args_done
set "HAS_ARGS=1"
if /i "%~1"=="--one-click" set "SAW_ONE_CLICK=1"
shift
goto scan_args

:scan_args_done
set "SHIP_MODE="
if "%HAS_ARGS%"=="0" set "SHIP_MODE=--menu"
if "%SAW_ONE_CLICK%"=="1" set "SHIP_MODE="

cd /d "%PROJECT_ROOT%" 2>nul
if errorlevel 1 (
  echo [Git-Ship-Main] ERROR: cannot enter project root: %PROJECT_ROOT%
  echo [Git-Ship-Main] Run this file from its original project folder.
  goto finish
)
if not exist "%PROJECT_ROOT%\scripts\git_ship_reviewed_main.py" (
  echo [Git-Ship-Main] ERROR: missing script: %PROJECT_ROOT%\scripts\git_ship_reviewed_main.py
  echo [Git-Ship-Main] Restore scripts\git_ship_reviewed_main.py, then run this file again.
  goto finish
)

if defined AWX_GIT_EXE goto explicit_git
set "GITEXE="
if exist "F:\git\mingw64\bin\git.exe" (
  call :validate_git_exe "F:\git\mingw64\bin\git.exe"
  if not errorlevel 1 set "GITEXE=F:\git\mingw64\bin\git.exe"
)
if not defined GITEXE (
  if exist "F:\git\cmd\git.exe" (
    call :validate_git_exe "F:\git\cmd\git.exe"
    if not errorlevel 1 set "GITEXE=F:\git\cmd\git.exe"
  )
)
if not defined GITEXE (
  set "GITEXE=git"
  call :validate_git_exe "git"
  if errorlevel 1 (
    echo [Git-Ship-Main] ERROR: no runnable Git executable was found.
    echo [Git-Ship-Main] Install Git for Windows or set AWX_GIT_EXE to an existing git.exe path.
    goto finish
  )
)
goto git_ready

:explicit_git
set "GITEXE=%AWX_GIT_EXE%"
call :validate_git_exe "%GITEXE%"
if not errorlevel 1 goto git_ready
echo [Git-Ship-Main] ERROR: AWX_GIT_EXE is not a runnable Git executable: %GITEXE%
echo [Git-Ship-Main] Set AWX_GIT_EXE to an existing git.exe path, or unset it to use the default search.
goto finish

:git_ready
set "AWX_GIT_EXE=%GITEXE%"
set "PYTHON_KIND="
py -3 -c "import sys; sys.exit(0 if sys.version_info[0]>=3 else 1)" >nul 2>nul
if not errorlevel 1 goto use_py_launcher
python -c "import sys; sys.exit(0 if sys.version_info[0]>=3 else 1)" >nul 2>nul
if not errorlevel 1 goto use_python
echo [Git-Ship-Main] ERROR: no usable Python 3 interpreter was found.
echo [Git-Ship-Main] Install Python 3 or repair the py launcher; the Microsoft Store alias is not enough.
goto finish

:use_py_launcher
set "PYTHON_KIND=py"
goto invoke_python

:use_python
set "PYTHON_KIND=python"

:invoke_python
if "%PYTHON_KIND%"=="py" goto invoke_py
python -B "%PROJECT_ROOT%\scripts\git_ship_reviewed_main.py" --git-exe "%GITEXE%" %SHIP_MODE% %*
goto child_done

:invoke_py
py -3 -B "%PROJECT_ROOT%\scripts\git_ship_reviewed_main.py" --git-exe "%GITEXE%" %SHIP_MODE% %*

:child_done
set "EXITCODE=%ERRORLEVEL%"
goto finish

:validate_git_exe
set "GSM_CAND=%~1"
if not exist "%GSM_CAND%" goto validate_git_path_lookup
goto validate_git_probe

:validate_git_path_lookup
if not "%GSM_CAND%"=="%GSM_CAND:\=%" exit /b 1
if not "%GSM_CAND%"=="%GSM_CAND:/=%" exit /b 1
REM A bare command name is resolved by the probe below through PATH.

:validate_git_probe
"%GSM_CAND%" --version >nul 2>nul
if errorlevel 1 exit /b 1
exit /b 0

:finish
if "%AWX_RAG_NO_PAUSE%"=="" if "%AWX_NONINTERACTIVE%"=="" pause
exit /b %EXITCODE%
