@echo off
rem awx.bat_run hook (devin-bat-run-ledger-58a6f2c1).
rem   call "%~dp0bat_run_hook.cmd" begin "%~nx0" <args...>
rem   call "%~dp0bat_run_hook.cmd" end   "%~nx0" <exitcode>
rem Always exits 0 for caller compatibility; capture the CHILD exit before end.
rem Receipt outcome is separate: AWX_BATRUN_HOOK_STATUS/REASON and bounded stderr.
rem RECORDED means a BAT observation, never a verified runtime or actor.
rem W06: begin is ONE python spawn (begin-hook mints runKey/t0 + writes record).
set "AWX_BATRUN_HOOK_STATUS=NOT_RUN"
set "AWX_BATRUN_HOOK_REASON=phase_invalid"
set "AWX_BATRUN_HOOK_PHASE=unknown"
if /i "%~1"=="begin" set "AWX_BATRUN_HOOK_PHASE=begin"
if /i "%~1"=="end" set "AWX_BATRUN_HOOK_PHASE=end"
if "%AWX_BATRUN_HOOK_PHASE%"=="unknown" goto :hook_notify
if "%AWX_BATRUN_HOOK_PHASE%"=="begin" call :hook_clear
set "AWX_BATRUN_HOOK_REASON=bat_missing"
if "%~2"=="" goto :hook_notify
set "AWX_HOOK_PY=%~dp0bat_run_ledger.py"
set "AWX_BATRUN_HOOK_REASON=ledger_missing"
if not exist "%AWX_HOOK_PY%" goto :hook_notify
if /i "%~1"=="begin" goto :hook_begin
goto :hook_end

:hook_begin
set "AWX_BATRUN_BAT=%~nx2"
setlocal DisableDelayedExpansion
set "AWX_BATRUN_ARGS="
set "AWX_HOOK_ARG_INDEX=0"
:hook_begin_args
set "AWX_HOOK_ARG=%~3"
if not defined AWX_HOOK_ARG goto :hook_begin_args_done
set /a AWX_HOOK_ARG_INDEX+=1 >nul
setlocal EnableDelayedExpansion
rem Only log fixed switch names and the positions of omitted argument values.
set "AWX_HOOK_ARG_LABEL=arg!AWX_HOOK_ARG_INDEX!=[REDACTED]"
for %%f in (-Paths -FromPending -Owner -Reason -DryRun -NoSmoke -Json -Port -Headless -NoGpu) do (
  if /i "!AWX_HOOK_ARG!"=="%%f" set "AWX_HOOK_ARG_LABEL=%%f"
)
endlocal & set "AWX_BATRUN_ARGS=%AWX_BATRUN_ARGS% %AWX_HOOK_ARG_LABEL%"
if "%AWX_HOOK_ARG_INDEX%"=="24" goto :hook_begin_args_done
shift
goto :hook_begin_args
:hook_begin_args_done
endlocal & set "AWX_BATRUN_ARGS=%AWX_BATRUN_ARGS%"
:hook_begin_go
set "AWX_BATRUN_HOOK_REASON=receipt_temp_unavailable"
if not defined TEMP goto :hook_notify
set "AWX_BATRUN_TMP=%TEMP%\awx-batrun-%RANDOM%-%RANDOM%.tmp"
set "AWX_BATRUN_HOOK_REASON=receipt_temp_exists"
if exist "%AWX_BATRUN_TMP%" goto :hook_notify
rem Capture the real child exit before parsing stdout; FOR /F alone loses it.
rem Single spawn: begin-hook mints runKey/t0 AND writes the begin record.
python -B "%AWX_HOOK_PY%" begin-hook --bat "%AWX_BATRUN_BAT%" --args "%AWX_BATRUN_ARGS%" --execution-mode headless >"%AWX_BATRUN_TMP%" 2>nul
set "AWX_BATRUN_RC=%ERRORLEVEL%"
if not "%AWX_BATRUN_RC%"=="0" goto :hook_begin_failed
for /f "usebackq tokens=1,2" %%a in ("%AWX_BATRUN_TMP%") do (
  set "AWX_BATRUN_ID=%%a"
  set "AWX_BATRUN_T0=%%b"
)
del /q "%AWX_BATRUN_TMP%" >nul 2>nul
set "AWX_BATRUN_TMP="
if not defined AWX_BATRUN_ID goto :hook_begin_failed
if not defined AWX_BATRUN_T0 goto :hook_begin_failed
set "AWX_BATRUN_HOOK_STATUS=RECORDED"
set "AWX_BATRUN_HOOK_REASON=none"
exit /b 0

:hook_end
set "AWX_BATRUN_HOOK_REASON=child_exit_missing"
if "%~3"=="" goto :hook_notify
set "AWX_BATRUN_HOOK_REASON=begin_unconfirmed"
if not defined AWX_BATRUN_ID goto :hook_notify
if not defined AWX_BATRUN_T0 goto :hook_notify
python -B "%AWX_HOOK_PY%" append --hook --phase end --bat "%~nx2" --runkey "%AWX_BATRUN_ID%" --exit "%~3" --t0 "%AWX_BATRUN_T0%" --trace-id "%AWX_BATRUN_ID%" --execution-mode headless >nul 2>nul
set "AWX_BATRUN_RC=%ERRORLEVEL%"
if not "%AWX_BATRUN_RC%"=="0" goto :hook_append_failed
set "AWX_BATRUN_HOOK_STATUS=RECORDED"
set "AWX_BATRUN_HOOK_REASON=none"
rem --hook validated this numeric child exit; never echo raw argument text.
1>&2 echo [BAT_RECEIPT] status=RECORDED reason=none phase=end childExit=%~3 runtimeEvidence=UNKNOWN
call :hook_clear
exit /b 0

:hook_begin_failed
if defined AWX_BATRUN_TMP del /q "%AWX_BATRUN_TMP%" >nul 2>nul
set "AWX_BATRUN_HOOK_STATUS=FAILED"
set "AWX_BATRUN_HOOK_REASON=begin_hook_failed"
if "%AWX_BATRUN_RC%"=="2" goto :hook_invalid_arguments
if "%AWX_BATRUN_RC%"=="13" set "AWX_BATRUN_HOOK_REASON=ledger_access_denied"
if "%AWX_BATRUN_RC%"=="9009" goto :hook_python_unavailable
goto :hook_notify

:hook_append_failed
set "AWX_BATRUN_HOOK_STATUS=FAILED"
set "AWX_BATRUN_HOOK_REASON=append_failed"
if "%AWX_BATRUN_RC%"=="2" goto :hook_invalid_arguments
if "%AWX_BATRUN_RC%"=="3" goto :hook_begin_unconfirmed
if "%AWX_BATRUN_RC%"=="13" set "AWX_BATRUN_HOOK_REASON=ledger_access_denied"
if "%AWX_BATRUN_RC%"=="9009" goto :hook_python_unavailable
goto :hook_notify

:hook_invalid_arguments
set "AWX_BATRUN_HOOK_STATUS=NOT_RUN"
set "AWX_BATRUN_HOOK_REASON=invalid_hook_arguments"
goto :hook_notify

:hook_begin_unconfirmed
set "AWX_BATRUN_HOOK_STATUS=NOT_RUN"
set "AWX_BATRUN_HOOK_REASON=begin_unconfirmed"
goto :hook_notify

:hook_python_unavailable
set "AWX_BATRUN_HOOK_STATUS=NOT_RUN"
set "AWX_BATRUN_HOOK_REASON=python_unavailable"

:hook_notify
if not "%AWX_BATRUN_HOOK_PHASE%"=="unknown" call :hook_clear
1>&2 echo [BAT_RECEIPT] status=%AWX_BATRUN_HOOK_STATUS% reason=%AWX_BATRUN_HOOK_REASON% phase=%AWX_BATRUN_HOOK_PHASE% runtimeEvidence=UNKNOWN
exit /b 0

:hook_clear
set "AWX_BATRUN_ID="
set "AWX_BATRUN_T0="
set "AWX_BATRUN_ARGS="
set "AWX_BATRUN_BAT="
set "AWX_BATRUN_TMP="
exit /b 0
