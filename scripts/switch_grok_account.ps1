# switch_grok_account.ps1 - one-click Grok Bot account slot switcher.
# Usage: .\scripts\switch_grok_account.ps1 -Slot 5 [-Session "opaque-tag"] [-FreshEyes] [-NoClip] [-NoMemsync]
# Writes a conduction packet (prev slot -> new slot) to the relay chain,
# refreshes GROK_SESSION_CHANGED.flag, runs memsync tick by default, and
# copies the compact bootstrap prompt to the clipboard; paste it (Ctrl+V)
# into the new Grok Bot account chat window.
param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 5)]
    [int]$Slot,
    [string]$Label,
    [string]$Note,
    [string]$Task,
    [string]$Session,
    [switch]$FreshEyes,
    [switch]$NoClip,
    [switch]$NoMemsync
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$env:PYTHONIOENCODING = 'utf-8'

# The switch writes and delivers the same generation while holding the hub lock.
$switchArgs = @('-B', 'scripts\grokbot_account_hub.py', 'switch', '--slot', "$Slot")
if ($Label) { $switchArgs += @('--label', $Label) }
if ($Note) { $switchArgs += @('--note', $Note) }
if ($Task) { $switchArgs += @('--task', $Task) }
if ($Session) { $switchArgs += @('--session', $Session) }
if ($FreshEyes) { $switchArgs += '--fresh-eyes' }
if ($NoMemsync) { $switchArgs += '--no-memsync' }
if ($NoClip) { $switchArgs += '--print-bootstrap' }
else { $switchArgs += '--clip' }
& python @switchArgs
$switchExit = $LASTEXITCODE
if ($switchExit -ne 0 -and $switchExit -ne 3) { throw "hub switch failed (exit $switchExit)" }

# The switch already emitted the reload path and relay ID.
Write-Host ""
Write-Host "[OK] Grok Bot account -> slot$Slot"
if ($NoClip) {
    Write-Host "     Bootstrap printed above (clipboard skipped by -NoClip)."
} elseif ($switchExit -eq 0) {
    Write-Host "     Bootstrap prompt is on the clipboard."
    Write-Host "     Press Ctrl+V in the new Grok Bot chat."
} else {
    Write-Host "     [WARN] Local switch saved. Open the reload TXT path shown above."
}
exit $switchExit
