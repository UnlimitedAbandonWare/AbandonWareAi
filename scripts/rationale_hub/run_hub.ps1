# run_hub.ps1 - foreground launcher for the rationale hub (Task Scheduler 'GrokBot-RationaleHub').
# Exits immediately when the hub already answers on the port (so the 5-minute re-trigger is harmless).
param([int]$Port = 18310)
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$log  = Join-Path $root 'var\rationale-hub\logs\hub.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -LiteralPath $log -Destination "$log.1" -Force }
try {
  $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri "http://127.0.0.1:$Port/healthz"
  if ($r.StatusCode -eq 200) { exit 0 }
} catch { }
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Add-Content $log "$(Get-Date -Format o) python not found"; exit 2 }
$env:PYTHONIOENCODING = 'utf-8'
$env:RAT_HUB_PORT = "$Port"
Add-Content $log "$(Get-Date -Format o) start hub py=$py port=$Port"
& $py -B (Join-Path $PSScriptRoot 'hub_server.py') *>> $log
Add-Content $log "$(Get-Date -Format o) hub exited code=$LASTEXITCODE"
exit $LASTEXITCODE
