@echo off
setlocal
chcp 65001 >nul

REM ============================================================
REM  Vibe.bat - AbandonWare demo-1 Vibe Coding Master Launcher
REM  Fast agent launcher for DOT (Codex), GrokBot, Grok, Devin.
REM ============================================================

set "PROJECT_ROOT=%~dp0"
set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
cd /d "%PROJECT_ROOT%"
title [VIBE STUDIO] demo-1

set "JAVA_HOME=C:\jdk\jdk-17.0.13"
set "PATH=C:\jdk\jdk-17.0.13\bin;F:\git\cmd;C:\Program Files\nodejs;%APPDATA%\npm;%PATH%"
if not defined AWX_SPLIT_BUILD_OUTPUTS set "AWX_SPLIT_BUILD_OUTPUTS=1"
if not defined AWX_BUILD_HOST_ID set "AWX_BUILD_HOST_ID=desktop"

set "ARG=%~1"
if /I "%~1"=="env" goto collect_mode_args
if "%ARG%"=="" (
    set "IS_INTERACTIVE=1"
    goto menu_loop
)

:collect_mode_args
set "IS_INTERACTIVE=0"
REM  Collect args after the mode keyword into VIBE_ARGS (note: %* never
REM  reflects shift in cmd.exe, so remaining args must be rebuilt by loop).
REM  e.g. Vibe.bat grok --conversation <id> -> forwarded to the launcher.
set "RC=0"
set "VIBE_ARGS="
shift
:collect_args
if "%~1"=="" goto collect_done
set "VIBE_ARGS=%VIBE_ARGS% %1"
shift
goto collect_args
:collect_done
if /i "%ARG%"=="env"      goto run_env
if /i "%ARG%"=="dot"      goto run_dot
if /i "%ARG%"=="d"        goto run_dot
if /i "%ARG%"=="1"        goto run_dot

if /i "%ARG%"=="grok"     goto run_grokcli
if /i "%ARG%"=="g"        goto run_grokcli
if /i "%ARG%"=="2"        goto run_grokcli

if /i "%ARG%"=="grokcli"  goto run_grokcli
if /i "%ARG%"=="x"        goto run_grokcli
if /i "%ARG%"=="3"        goto run_grokcli

if /i "%ARG%"=="devin"    goto run_devin
if /i "%ARG%"=="v"        goto run_devin
if /i "%ARG%"=="4"        goto run_devin

if /i "%ARG%"=="check"    goto run_check
if /i "%ARG%"=="c"        goto run_check
if /i "%ARG%"=="5"        goto run_check

if /i "%ARG%"=="max"      goto run_max
if /i "%ARG%"=="m"        goto run_max
if /i "%ARG%"=="6"        goto run_max

if /i "%ARG%"=="rag"      goto run_rag
if /i "%ARG%"=="r"        goto run_rag
if /i "%ARG%"=="7"        goto run_rag

if /i "%ARG%"=="new-dot"  goto new_window_dot
if /i "%ARG%"=="nd"       goto new_window_dot
if /i "%ARG%"=="new-grok" goto new_window_grok
if /i "%ARG%"=="ng"       goto new_window_grok
if /i "%ARG%"=="desktop"  goto make_desktop_shortcut

if /i "%ARG%"=="help"    goto usage_ok
if /i "%ARG%"=="h"       goto usage_ok
if /i "%ARG%"=="?"       goto usage_ok
if /i "%ARG%"=="-h"      goto usage_ok
if /i "%ARG%"=="--help"  goto usage_ok
if /i "%ARG%"=="/?"      goto usage_ok

echo [Vibe] Unknown argument: %ARG%
call :print_usage
exit /b 1

:usage_ok
call :print_usage
exit /b 0

:print_usage
echo Usage: Vibe.bat [dot ^| grok ^| grokcli ^| devin ^| check ^| max ^| rag ^| new-dot ^| new-grok ^| desktop ^| help]
echo        Extra args after the mode are forwarded to the agent launcher.
echo        Vibe.bat env [recover ^| start ^| status ^| start-missing ^| resume ^| autostart ^| help] [flags]
exit /b 0

:menu_loop
set "RC=0"
cls
echo ===============================================================================
echo   [AbandonWare Vibe Studio] Master Agent Launcher (demo-1)
echo   Project Root: %PROJECT_ROOT%
echo ===============================================================================
echo.
echo   [1] DOT (Codex CLI - gpt-6.1-sol / YOLO mode)
echo   [2] Grok CLI (xAI Grok Build CLI)
echo   [3] Grok CLI (xAI Grok Build CLI)
echo   [4] Devin Fleet Status and Auto-Runner
echo   [5] Vibe Check (Port, runtime, script sanity)
echo   [6] Vibe Max Agency (-Apply relaxations)
echo   [7] Start-RAG Server (port 18180)
echo.
echo   -----------------------------------------------------------------------------
echo   [D] [New Window] Detached DOT (Codex CLI)
echo   [G] [New Window] Detached Grok CLI
echo   [S] [Shortcut] Create Desktop Shortcut (Vibe-demo1.bat)
echo   [Q] Quit
echo ===============================================================================
set "CHOICE="
set /p "CHOICE=Select an option [1-7, D, G, S, Q]: "
if not defined CHOICE goto end
set "CHOICE=%CHOICE:~0,1%"

if /i "%CHOICE%"=="1" goto run_dot
if /i "%CHOICE%"=="2" goto run_grokcli
if /i "%CHOICE%"=="3" goto run_grokcli
if /i "%CHOICE%"=="4" goto run_devin
if /i "%CHOICE%"=="5" goto run_check
if /i "%CHOICE%"=="6" goto run_max
if /i "%CHOICE%"=="7" goto run_rag

if /i "%CHOICE%"=="d" goto new_window_dot
if /i "%CHOICE%"=="g" goto new_window_grok
if /i "%CHOICE%"=="s" goto make_desktop_shortcut
if /i "%CHOICE%"=="q" goto end
goto menu_loop

:run_env
powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0scripts\post_boot_env_ctl.ps1"%VIBE_ARGS%
exit /b %ERRORLEVEL%

:run_dot
echo.
echo [Vibe] Starting DOT (Codex CLI)...
if not exist "%PROJECT_ROOT%\Start-Codex-CLI.bat" goto missing_dot
call "%PROJECT_ROOT%\Start-Codex-CLI.bat"%VIBE_ARGS%
set "RC=%ERRORLEVEL%"
goto after_action
:missing_dot
echo [Vibe] ERROR: missing launcher: %PROJECT_ROOT%\Start-Codex-CLI.bat
set "RC=2"
goto after_action

:run_grokcli
echo.
echo [Vibe] Starting Grok CLI (xAI Build CLI)...
if not exist "%PROJECT_ROOT%\Start-Grok-CLI.bat" goto missing_grokcli
call "%PROJECT_ROOT%\Start-Grok-CLI.bat"%VIBE_ARGS%
set "RC=%ERRORLEVEL%"
goto after_action
:missing_grokcli
echo [Vibe] ERROR: missing launcher: %PROJECT_ROOT%\Start-Grok-CLI.bat
set "RC=2"
goto after_action

:run_devin
echo.
echo [Vibe] Checking Devin fleet status...
python -B "%PROJECT_ROOT%\scripts\agy_devin.py" status
set "RC=%ERRORLEVEL%"
echo.
echo [Guide] To launch a new task to Devin:
echo         python -B scripts\agy_devin.py launch --topic "<topic>" --goal "<goal>" --files "<files>"
echo.
goto after_action

:run_check
echo.
echo [Vibe] Running Vibe-Check...
if not exist "%PROJECT_ROOT%\Vibe-Check.bat" goto missing_check
call "%PROJECT_ROOT%\Vibe-Check.bat"
set "RC=%ERRORLEVEL%"
goto after_action
:missing_check
echo [Vibe] ERROR: missing launcher: %PROJECT_ROOT%\Vibe-Check.bat
set "RC=2"
goto after_action

:run_max
echo.
echo [Vibe] Applying Vibe Max Agency relaxations...
if not exist "%PROJECT_ROOT%\Vibe-Max-Agency.bat" goto missing_max
call "%PROJECT_ROOT%\Vibe-Max-Agency.bat" -Apply
set "RC=%ERRORLEVEL%"
goto after_action
:missing_max
echo [Vibe] ERROR: missing launcher: %PROJECT_ROOT%\Vibe-Max-Agency.bat
set "RC=2"
goto after_action

:run_rag
echo.
echo [Vibe] Starting RAG server on port 18180 in a new window...
start "AbandonWare RAG (18180)" cmd /k call "%PROJECT_ROOT%\Start-RAG.bat"
if "%IS_INTERACTIVE%"=="1" timeout /t 2 >nul
goto after_action

:new_window_dot
echo.
echo [Vibe] Spawning detached DOT (Codex CLI) window...
start "Vibe - DOT (Codex CLI)" cmd /k call "%PROJECT_ROOT%\Start-Codex-CLI.bat"%VIBE_ARGS%
if "%IS_INTERACTIVE%"=="1" timeout /t 1 >nul
goto after_action

:new_window_grok
echo.
echo [Vibe] Spawning detached Grok CLI window...
start "Vibe - Grok CLI" cmd /k call "%PROJECT_ROOT%\Start-Grok-CLI.bat"%VIBE_ARGS%
if "%IS_INTERACTIVE%"=="1" timeout /t 1 >nul
goto after_action

:make_desktop_shortcut
set "DESKTOP_BAT=%USERPROFILE%\Desktop\Vibe-demo1.bat"
(
echo @echo off
echo cd /d "%PROJECT_ROOT%"
echo call "%PROJECT_ROOT%\Vibe.bat" %%*
) > "%DESKTOP_BAT%"
echo.
echo [Vibe] Desktop shortcut successfully created:
echo        %DESKTOP_BAT%
goto after_action

:after_action
if "%IS_INTERACTIVE%"=="0" exit /b %RC%
echo.
if not "%RC%"=="0" echo [Vibe] WARN: last action exited with code %RC%
set "RESTART_VIBE="
set /p "RESTART_VIBE=Return to Vibe menu? (Y/N, default Y): "
if defined RESTART_VIBE set "RESTART_VIBE=%RESTART_VIBE:~0,1%"
if /i "%RESTART_VIBE%"=="n" goto end
goto menu_loop

:end
echo.
echo [Vibe Studio] Goodbye! Happy vibe-coding!
exit /b 0
