@echo off
rem scripts/agent_run.cmd - repo-local entry for the unified demo-1 agent launcher.
rem Canonical implementation lives outside the repo (grokbot-tools, user 2026-10-18).
rem This shim keeps agent invocations repo-relative without forking launcher
rem behavior (UTF-8 console, PATH, fixed cwd, logging stay in one place).
setlocal
set "AWX_AGENT_RUN=C:\Users\nninn\grokbot-tools\agent-run\agent_run.cmd"
if exist "%AWX_AGENT_RUN%" (
  call "%AWX_AGENT_RUN%" %*
  exit /b %ERRORLEVEL%
)
rem Fail loud when the canonical launcher is absent - a divergent silent
rem fallback would hide launcher drift instead of surfacing it.
echo [agent_run] canonical launcher missing: %AWX_AGENT_RUN% 1>&2
exit /b 3
