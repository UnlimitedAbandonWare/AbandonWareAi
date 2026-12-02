#requires -Version 5.1
<#
.SYNOPSIS
  Thin PowerShell wrapper for scripts\local_debug_token.py (demo-1 fixloop C5).

.DESCRIPTION
  All logic lives in local_debug_token.py so token resolution, the
  localhost-only check and redaction have a single implementation.
  This wrapper only finds a Python interpreter and forwards every argument.
  The token value is never printed by either layer.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\local_debug_token.ps1 status
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\local_debug_token.ps1 request http://127.0.0.1:18180/api/internal/db/meta/tables
#>
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'local_debug_token.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
    Write-Error "local_debug_token.py not found next to this wrapper: $script"
    exit 2
}

$py = Get-Command python -ErrorAction SilentlyContinue
$pyArgs = @('-B', $script) + $args
if (-not $py) {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if (-not $pyLauncher) {
        Write-Error 'python not found on PATH (need Python 3.10+)'
        exit 2
    }
    $pyArgs = @('-3', '-B', $script) + $args
    & $pyLauncher.Source @pyArgs
    exit $LASTEXITCODE
}
& $py.Source @pyArgs
exit $LASTEXITCODE
