@echo off
setlocal DisableDelayedExpansion
rem 에이전트/CI 비대화형 세션 자동 감지 (무한 pause 방지)
if defined DEVIN set "AWX_RAG_NO_PAUSE=1"
if defined AGENT_SESSION set "AWX_RAG_NO_PAUSE=1"
if defined AWX_AGENT_WORKER set "AWX_RAG_NO_PAUSE=1"
if defined CI set "AWX_RAG_NO_PAUSE=1"
if defined CONTINUOUS_INTEGRATION set "AWX_RAG_NO_PAUSE=1"
set "AWX_DIGEST_ROOT=%~dp0"
set "AWX_ARGS="
:awx_arg_loop
if ""%1""=="""" goto :awx_arg_done
if /i ""%1""==""--no-pause"" goto :awx_flag_no_pause
if /i ""%1""==""-NoPause"" goto :awx_flag_no_pause
if /i ""%1""=="""--no-pause""" goto :awx_flag_no_pause
if /i ""%1""=="""-NoPause""" goto :awx_flag_no_pause
if defined AWX_ARGS goto :awx_arg_append
set AWX_ARGS=%1
shift
goto :awx_arg_loop
:awx_arg_append
set AWX_ARGS=%AWX_ARGS% %1
shift
goto :awx_arg_loop
:awx_flag_no_pause
set "AWX_RAG_NO_PAUSE=1"
shift
goto :awx_arg_loop
:awx_arg_done
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
cd /d "%AWX_DIGEST_ROOT%"
title AbandonWare Agent Signal Digest
set "AWX_SCOPE_PY=python"
where %AWX_SCOPE_PY% >nul 2>nul
if errorlevel 1 (
  echo [RESULT] python not found on PATH; run scripts\agent_signal_digest.py with a Python 3 interpreter.
  endlocal & exit /b 1
)
%AWX_SCOPE_PY% -B "%AWX_DIGEST_ROOT%scripts\agent_signal_digest.py" --root "%AWX_DIGEST_ROOT%." %AWX_ARGS%
set "AWX_DIGEST_EXIT=%ERRORLEVEL%"
echo.
if not "%AWX_DIGEST_EXIT%"=="0" echo [RESULT] agent_signal_digest exit code: %AWX_DIGEST_EXIT%
if not defined AWX_RAG_NO_PAUSE pause
endlocal & exit /b %AWX_DIGEST_EXIT%
