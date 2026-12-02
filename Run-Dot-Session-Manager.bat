@echo off
setlocal DisableDelayedExpansion
rem ====================================================================
rem Run-Dot-Session-Manager.bat — dot & Devin 통합 원키 세션 관리 런처
rem ====================================================================
chcp 65001 >nul
set "AWX_RAG_NO_PAUSE=1"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

title [demo-1] dot ^& Devin 통합 세션 매니저 (Enter to Run)

echo.
echo ====================================================================
echo  [demo-1] dot (Codex SOL 6.1) ^& Devin 통합 세션 관리 런처
echo ====================================================================
echo.

python -B "%~dp0scripts\dot_devin_session_manager.py" %*
set "EC=%ERRORLEVEL%"

echo.
echo [알림] 세션 관리가 종료되었습니다. 아무 키나 누르면 창을 닫습니다.
pause >nul
endlocal & exit /b %EC%
