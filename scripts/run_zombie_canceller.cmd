@echo off
setlocal
cd /d "%~dp0\.."
echo =================================================================
echo       ZOMBIE RESOURCE CANCELLER & QUANTIFICATION ENGINE
echo =================================================================
python -B scripts\zombie_canceller_master.py %*
endlocal
