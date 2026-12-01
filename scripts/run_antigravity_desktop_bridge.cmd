@echo off
setlocal
cd /d "C:\AbandonWare\demo-1\demo-1\src"
echo === Antigravity Session Status and Handoffs ===
echo.
echo 1. Summary of Recent Sessions:
python -B scripts\antigravity_desktop_bridge.py status
echo.
echo -------------------------------------------------------------
echo Tip:
echo - Prepare a manual Antigravity handoff: python -B scripts\orchestra_paste.py --id SIGNAL_ID --agent agy
echo - Launch Devin immediately:         python -B scripts\antigravity_desktop_bridge.py auto-devin --topic "my-task" --goal "목표"
echo -------------------------------------------------------------
echo.
pause
