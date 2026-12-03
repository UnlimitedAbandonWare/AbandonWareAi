# run_hub.ps1 - foreground launcher for the rationale hub (Task Scheduler 'GrokBot-RationaleHub').
# Exits immediately when the hub already answers on the port (so the 5-minute re-trigger is harmless).
param([int]$Port = 18310, [switch]$ProbeOnly)
$ErrorActionPreference = 'Continue'

function Get-RationalePortOwnerPids {
  param([int]$Port)
  $pids = @()
  try {
    $pids = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -ExpandProperty OwningProcess -Unique)
  } catch {
    try {
      $lines = netstat -ano -p tcp 2>$null
      foreach ($line in $lines) {
        if ($line -match ('\sTCP\s+\S+:' + $Port + '\s+\S+\s+LISTENING\s+(\d+)\s*$')) {
          $pids += [int]$Matches[1]
        }
      }
      $pids = @($pids | Select-Object -Unique)
    } catch { $pids = @() }
  }
  return $pids
}

function Test-RationaleHubProcess {
  param([int]$ProcessId)
  if ($ProcessId -le 0) { return $false }
  try {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction Stop
    $cmd = [string]$proc.CommandLine
    if ($cmd -match '(?i)hub_server\.py' -and ([string]$proc.Name) -match '(?i)^pythonw?\.exe$') { return $true }
  } catch { }
  return $false
}

function Test-RationaleHubPort {
  param([int]$Port)
  try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri "http://127.0.0.1:$Port/healthz"
    if ($r.StatusCode -eq 200 -and [string]$r.Content -match '"ok"\s*:\s*true') {
      return [pscustomobject]@{ state = 'healthy'; pid = 0; owners = @() }
    }
  } catch { }
  $owners = @(Get-RationalePortOwnerPids -Port $Port)
  foreach ($owner in $owners) {
    if (Test-RationaleHubProcess -ProcessId ([int]$owner)) {
      return [pscustomobject]@{ state = 'overlap'; pid = [int]$owner; owners = $owners }
    }
  }
  if ($owners.Count -gt 0) { return [pscustomobject]@{ state = 'foreign'; pid = [int]$owners[0]; owners = $owners } }
  return [pscustomobject]@{ state = 'free'; pid = 0; owners = @() }
}

$probe = Test-RationaleHubPort -Port $Port
if ($ProbeOnly) {
  $probe | ConvertTo-Json -Compress
  if ($probe.state -eq 'healthy' -or $probe.state -eq 'overlap') { exit 0 }
  if ($probe.state -eq 'foreign') { exit 4 }
  exit 3
}

$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$log  = Join-Path $root 'var\rationale-hub\logs\hub.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -LiteralPath $log -Destination "$log.1" -Force }
if ($probe.state -eq 'healthy' -or $probe.state -eq 'overlap') {
  Add-Content $log "$(Get-Date -Format o) rationale-hub already $($probe.state) pid=$($probe.pid) port=$Port"
  exit 0
}
if ($probe.state -eq 'foreign') {
  Add-Content $log "$(Get-Date -Format o) port $Port owned by non-rationale pid=$($probe.pid); not starting"
  exit 2
}
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Add-Content $log "$(Get-Date -Format o) python not found"; exit 2 }
$env:PYTHONIOENCODING = 'utf-8'
$env:RAT_HUB_PORT = "$Port"
Add-Content $log "$(Get-Date -Format o) start hub py=$py port=$Port"
& $py -B (Join-Path $PSScriptRoot 'hub_server.py') *>> $log
Add-Content $log "$(Get-Date -Format o) hub exited code=$LASTEXITCODE"
exit $LASTEXITCODE
