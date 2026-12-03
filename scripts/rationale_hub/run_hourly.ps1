# run_hourly.ps1 - one hourly cycle (Task Scheduler 'GrokBot-RationaleHourly'): index backups, snapshot, ledger sync, issue flush.
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$log  = Join-Path $root 'var\rationale-hub\logs\hourly.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -LiteralPath $log -Destination "$log.1" -Force }
$env:PYTHONIOENCODING = 'utf-8'
$py = $null
if ($env:LOCALAPPDATA) {
  $hermesPy = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe'
  if (Test-Path -LiteralPath $hermesPy -PathType Leaf) { $py = $hermesPy }
}
if (-not $py) {
  $cmd = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { $py = $cmd.Source }
}
if (-not $py) { Add-Content $log "$(Get-Date -Format o) python not found"; exit 2 }
Set-Location -LiteralPath $root
$out = & $py -B (Join-Path $PSScriptRoot 'rat_cli.py') hourly 2>&1 | Out-String
$code = $LASTEXITCODE
Add-Content $log ("{0} exit={1} {2}" -f (Get-Date -Format o), $code, ($out -replace '\s+', ' ').Substring(0, [Math]::Min(600, ($out -replace '\s+', ' ').Length)))
exit $code
