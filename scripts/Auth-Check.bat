@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0chatgpt_oauth_auth_check.ps1" %*
exit /b %ERRORLEVEL%
