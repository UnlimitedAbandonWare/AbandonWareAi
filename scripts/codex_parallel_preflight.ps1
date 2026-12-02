#requires -Version 5.1
<#
.SYNOPSIS
    Thin wrapper for scripts/codex_parallel_preflight.py (SSOT is Python).

.DESCRIPTION
    Read-only parallel-lane preflight: same-goal duplicates, role verdict,
    live writers, unclaimed edits, stale claims, quota, next commands.
    Exit 0 advisory; -Strict exits 7 when the requested write scope is blocked.

.EXAMPLE
    powershell -NoProfile -File .\scripts\codex_parallel_preflight.ps1 `
        -GoalKey 'DEMO1-X' -Lane 'plan-ab12cd34/A' -Scope 'a.java,b.java' -Agent codex-a
#>
[CmdletBinding()]
param(
    [string]$Root = '',
    [string]$GoalKey = '',
    [string]$Lane = '',
    [string]$Scope = '',
    [string]$Agent = '',
    [string]$Task = '',
    [int]$LiveMinutes = 20,
    [int]$EditMinutes = 30,
    [int]$StaleHours = 24,
    [switch]$Strict
)
if (-not $Root) { $Root = Split-Path $PSScriptRoot -Parent }  # omitted: anchor to repo root, not caller cwd
$py = Join-Path $PSScriptRoot 'codex_parallel_preflight.py'
$pyExe = $null; $pyPre = @()
$cmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
if ($cmd) { & $cmd.Source -c 'import sys' 2>$null; if ($LASTEXITCODE -eq 0) { $pyExe = $cmd.Source } }
if (-not $pyExe) {
    $cmd = Get-Command py -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { & $cmd.Source -3 -c 'import sys' 2>$null; if ($LASTEXITCODE -eq 0) { $pyExe = $cmd.Source; $pyPre = @('-3') } }
}
if (-not $pyExe) {
    Write-Output '{"schemaVersion":"awx.parallel-preflight.v1","ok":false,"reason":"python-not-found-or-unusable"}'
    exit 2
}
$argv = $pyPre + @('-B', $py, '--root', $Root, '--json',
          '--live-minutes', $LiveMinutes, '--edit-minutes', $EditMinutes,
          '--stale-hours', $StaleHours)
if ($GoalKey) { $argv += @('--goal-key', $GoalKey) }
if ($Lane) { $argv += @('--lane', $Lane) }
if ($Scope) { $argv += @('--scope', $Scope) }
if ($Agent) { $argv += @('--agent', $Agent) }
if ($Task) { $argv += @('--task', $Task) }
if ($Strict) { $argv += '--strict' }
try {
    & $pyExe @argv
    $code = $LASTEXITCODE
} catch {
    Write-Output '{"schemaVersion":"awx.parallel-preflight.v1","ok":false,"reason":"python-launch-failed"}'
    exit 2
}
exit $code
