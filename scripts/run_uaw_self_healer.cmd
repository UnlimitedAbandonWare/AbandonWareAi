@echo off
REM scripts/run_uaw_self_healer.cmd -- Quick launcher for Antigravity UAW Self-Healing Engine
setlocal
cd /d "%~dp0\.."

if "%1"=="scan" (
    python -B scripts\agy_uaw_self_healer.py --scan
) else if "%1"=="heal" (
    python -B scripts\agy_uaw_self_healer.py --heal %2 %3
) else if "%1"=="force" (
    python -B scripts\agy_uaw_self_healer.py --heal --force %2
) else if "%1"=="daemon" (
    python -B scripts\agy_uaw_self_healer.py --daemon %2 %3
) else if "%1"=="status" (
    python -B scripts\agy_uaw_self_healer.py --status
) else if "%1"=="test" (
    python -B scripts\test_agy_uaw_self_healer.py
) else (
    echo [AGY-UAW] Usage: run_uaw_self_healer.cmd {scan^|heal^|force^|daemon^|status^|test}
    python -B scripts\agy_uaw_self_healer.py --scan
)
endlocal
