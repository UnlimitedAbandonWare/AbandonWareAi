#Requires -Version 5.1
<#
.SYNOPSIS
  CONTEXT_PACK.md freshness check and conditional rebuild (toolopt1101-ctxpack-refresh).

.DESCRIPTION
  Runs: python -B scripts/build_codex_context_pack.py --check --out <Out>
    exit 0 -> fresh: append one log line, exit 0.
    exit 3 -> stale/missing: rebuild, then re-check; fresh -> exit 0 else exit 1.
    other  -> error line, exit 1.
  Concurrent runs are blocked by an exclusive lock file (FileShare.None);
  a contending run logs result=skipped and exits 4.
  Log: data/agent-handoff/toolopt1101-ctxpack-refresh/refresh.log (UTF-8, no BOM).

.EXIT CODES
  0 = fresh, or stale -> rebuilt -> fresh
  1 = check/build unexpected failure, or still stale after rebuild
  2 = python or builder script missing
  4 = skipped (lock held by another run)
#>
[CmdletBinding()]
param(
    [string]$Root = '',
    [string]$Out,
    [string]$LogPath,
    [string]$LockPath
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if (-not $Root) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Root = Split-Path -Parent $scriptDir
}

if (-not $Out)      { $Out      = Join-Path $Root 'data\agent-handoff\toolopt1101-context-pack\CONTEXT_PACK.md' }
if (-not $LogPath)  { $LogPath  = Join-Path $Root 'data\agent-handoff\toolopt1101-ctxpack-refresh\refresh.log' }
if (-not $LockPath) { $LockPath = Join-Path (Split-Path -Parent $LogPath) 'refresh.lock' }

$builder = Join-Path $Root 'scripts\build_codex_context_pack.py'

function ConvertTo-Note($lines) {
    if (-not $lines) { return '-' }
    $last = ($lines | Select-Object -Last 1).ToString().Trim()
    if (-not $last) { return '-' }
    return ($last -replace '\s+', '_')
}

function Write-RefreshLog([string]$result, [string]$detail) {
    $dir = Split-Path -Parent $LogPath
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $stamp = [DateTimeOffset]::Now.ToString('yyyy-MM-dd HH:mm:ss zzz')
    $line  = "[$stamp] result=$result $detail out=$Out"
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::AppendAllText($LogPath, $line + "`r`n", $enc)
    Write-Output $line
}

$lockDir = Split-Path -Parent $LockPath
if (-not (Test-Path $lockDir)) { New-Item -ItemType Directory -Force -Path $lockDir | Out-Null }

$fs = $null
try {
    $fs = [System.IO.File]::Open($LockPath, [System.IO.FileMode]::OpenOrCreate,
                                 [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
} catch [System.IO.IOException] {
    Write-RefreshLog 'skipped' 'reason=lock-held'
    exit 4
}

try {
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCmd) { Write-RefreshLog 'error' 'reason=python-missing'; exit 2 }
    if (-not (Test-Path $builder)) { Write-RefreshLog 'error' 'reason=builder-missing'; exit 2 }
    $python = $pythonCmd.Source

    $checkOut = & $python -B $builder --check --out $Out 2>&1
    $check = $LASTEXITCODE

    if ($check -eq 0) {
        Write-RefreshLog 'fresh' ("check=0 note=" + (ConvertTo-Note $checkOut))
        exit 0
    }
    if ($check -ne 3) {
        Write-RefreshLog 'error' ("check=$check note=" + (ConvertTo-Note $checkOut))
        exit 1
    }

    $buildOut = & $python -B $builder --out $Out 2>&1
    $build = $LASTEXITCODE
    if ($build -ne 0) {
        Write-RefreshLog 'error' ("check=3 build=$build note=" + (ConvertTo-Note $buildOut))
        exit 1
    }

    $recheckOut = & $python -B $builder --check --out $Out 2>&1
    $recheck = $LASTEXITCODE
    if ($recheck -eq 0) {
        Write-RefreshLog 'rebuilt' "check=3 build=0 recheck=0"
        exit 0
    }
    Write-RefreshLog 'error' ("check=3 build=0 recheck=$recheck note=" + (ConvertTo-Note $recheckOut))
    exit 1
} finally {
    if ($fs) { $fs.Dispose() }
}
