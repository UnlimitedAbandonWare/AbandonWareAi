<#
.SYNOPSIS
  check_ports.ps1 — demo-1 core port/service status at a glance.
.DESCRIPTION
  Thin wrapper over scripts/core_service_sentinel.py.

  Default (no switch): listeners on monitored ports + service processes.
  -Health : unified health probe for rag-backend / rationale-hub /
            hermes-gateway / ollama / caddy (exit 1 if any expected service down).
  -Audit  : duplicate/zombie evaluation, dry-run unless -Apply.
  -Apply  : terminate flagged duplicate/zombie processes (with -Audit).
  -Force  : escalate terminate -> kill for stalled targets (with -Audit -Apply).
  -IncludeWhitelisted : also reclaim whitelisted-name duplicates (with -Audit -Apply).
  -Locks  : verify PID lock files (hermes gateway.pid/gateway.lock/...).
  -Ports  : comma list of ports to scan instead of the monitored set.
  -Json   : machine-readable JSON output.
.EXAMPLE
  powershell -NoProfile -File scripts\check_ports.ps1
  powershell -NoProfile -File scripts\check_ports.ps1 -Health
  powershell -NoProfile -File scripts\check_ports.ps1 -Audit          # dry-run
  powershell -NoProfile -File scripts\check_ports.ps1 -Audit -Apply   # reclaim
#>
[CmdletBinding()]
param(
  [switch]$Health,
  [switch]$Audit,
  [switch]$Apply,
  [switch]$Force,
  [switch]$IncludeWhitelisted,
  [switch]$Locks,
  [string]$Ports,
  [string]$LockFile,
  [int]$MinAge = 300,
  [switch]$Json
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Sentinel = Join-Path $PSScriptRoot 'core_service_sentinel.py'
if (-not (Test-Path $Sentinel)) {
  Write-Error "sentinel missing: $Sentinel"
  exit 2
}
$py = Get-Command 'python' -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command 'pythonw' -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error 'python not found on PATH'; exit 2 }

$argv = @('-B', $Sentinel)
if ($Health)    { $argv += 'health' }
elseif ($Audit) { $argv += 'audit'; if ($Apply) { $argv += '--apply' }
                  if ($Force) { $argv += '--force' }
                  if ($IncludeWhitelisted) { $argv += '--include-whitelisted' }
                  $argv += @('--min-age', "$MinAge") }
elseif ($Locks) { $argv += 'locks'
                  if ($LockFile) { $argv += @('--lock-file', $LockFile) } }
else            { $argv += 'scan' }
if ($Ports) { $argv += @('--ports', $Ports) }
if ($Json)  { $argv += '--json' }

& $py.Source @argv
exit $LASTEXITCODE
