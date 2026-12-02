# Release-Lock.ps1 - per-instance production release/restart mutex.
# Only one holder may restart a production instance. PowerShell 5.1.
#
# Lock file: <LockRoot>\release-<instance>.lock.json
#   {instance, holder, buildId, pid, host, acquiredAt, expiresAt}
# Atomic create via FileMode.CreateNew. History: <LockRoot>\history.jsonl.
#
# Actions:
#   acquire     -> exit 0 ok; exit 3 if held and not expired (or port-reload lock held)
#   release     -> exit 0 ok; exit 4 holder-mismatch; exit 0 no-lock
#   status      -> exit 0 always, prints state JSON
#   break-stale -> exit 0 removed; exit 5 if refused (not expired, or recorded pid alive)
#
# Interop: acquire also refuses while var\port-reload\reload.lock.json is held
# (checked via scripts\port_reload\ReloadLock.ps1 Get-RLLockState when available).
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('acquire','release','status','break-stale')][string]$Action,
    [Parameter(Mandatory=$true)][string]$Instance,
    [string]$Holder = '',
    [string]$BuildId = '',
    [int]$TtlMin = 30,
    [string]$LockRoot
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not $LockRoot) { $LockRoot = Join-Path $root 'var\debug-isolation\locks' }
$lockPath = Join-Path $LockRoot ("release-" + ($Instance -replace '[^\w-]','_') + ".lock.json")
$historyPath = Join-Path $LockRoot 'history.jsonl'
$utf8 = [Text.UTF8Encoding]::new($false)

function Write-DIJson([string]$Path, $Obj) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 8), $utf8)
}
function Read-DIJson([string]$Path) {
    try { return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}
function Add-DIHistory([string]$Evt, [string]$Result, $Lock, [string]$Reason) {
    $line = [ordered]@{
        at = (Get-Date).ToString('o'); event = $Evt; instance = $Instance
        holder = $Holder; result = $Result; reason = $Reason
        lockHolder = $null; lockPid = $null; lockExpiresAt = $null
    }
    if ($null -ne $Lock) {
        $line.lockHolder = [string]$Lock.holder; $line.lockPid = $Lock.pid; $line.lockExpiresAt = [string]$Lock.expiresAt
    }
    try {
        $dir = Split-Path -Parent $historyPath
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        [IO.File]::AppendAllText($historyPath, (($line | ConvertTo-Json -Compress) + "`r`n"), $utf8)
    } catch { }
}
function Test-DIPidAlive([int]$ProcId) {
    if ($ProcId -le 0) { return $false }
    return ($null -ne (Get-Process -Id $ProcId -ErrorAction SilentlyContinue))
}
function Get-DILockState {
    # -> @{present;held;expired;pidAlive;record}
    if (-not (Test-Path -LiteralPath $lockPath -PathType Leaf)) {
        return [pscustomobject]@{ present=$false; held=$false; expired=$false; pidAlive=$false; record=$null }
    }
    $lk = Read-DIJson $lockPath
    if ($null -eq $lk) {
        # Unparseable: treat as held while fresh to avoid racing a concurrent writer.
        $fresh = ((Get-Item -LiteralPath $lockPath).LastWriteTime -gt (Get-Date).AddSeconds(-10))
        return [pscustomobject]@{ present=$true; held=$fresh; expired=(-not $fresh); pidAlive=$false; record=$null }
    }
    $expired = $true
    try { $expired = ((Get-Date) -gt [datetime]::Parse([string]$lk.expiresAt)) } catch { $expired = $false }
    $pidAlive = $false
    try { $pidAlive = Test-DIPidAlive ([int]$lk.pid) } catch { $pidAlive = $false }
    # held = present AND not expired. The recorded pid is the acquiring script's own
    # $PID (used for in-process holds such as Start-InstanceFromJar); a dead pid does
    # NOT free an unexpired lock - it only permits break-stale once the lock expired.
    $held = -not $expired
    return [pscustomobject]@{ present=$true; held=$held; expired=$expired; pidAlive=$pidAlive; record=$lk }
}
function Test-DIReloadLockBusy {
    # Interop: refuse acquire while var\port-reload\reload.lock.json is live.
    $reloadScript = Join-Path $root 'scripts\port_reload\ReloadLock.ps1'
    if (Test-Path -LiteralPath $reloadScript -PathType Leaf) {
        try {
            . $reloadScript
            if (Get-Command Get-RLLockState -ErrorAction SilentlyContinue) {
                $ls = Get-RLLockState (Join-Path $root 'var\port-reload\reload.lock.json')
                return [bool]$ls.live
            }
        } catch { }
        return $false
    }
    # Fallback: same semantics without the helper.
    $rp = Join-Path $root 'var\port-reload\reload.lock.json'
    if (-not (Test-Path -LiteralPath $rp -PathType Leaf)) { return $false }
    $rl = Read-DIJson $rp
    if ($null -eq $rl) { return $false }
    $pidAlive = $false; try { $pidAlive = Test-DIPidAlive ([int]$rl.pid) } catch { }
    if (-not $pidAlive) { return $false }
    try { return ((Get-Date) -lt [datetime]::Parse([string]$rl.expiresAtIso)) } catch { return $true }
}

$result = [ordered]@{ ok=$false; action=$Action; instance=$Instance; holder=$Holder; lockPath=$lockPath; reason='' }

try {
    switch ($Action) {
        'status' {
            $ls = Get-DILockState
            $result.ok = $true; $result.reason = 'ok'
            $result.state = [ordered]@{ present=$ls.present; held=$ls.held; expired=$ls.expired; pidAlive=$ls.pidAlive; record=$ls.record }
            $result.reloadLockBusy = Test-DIReloadLockBusy
            Add-DIHistory 'status' 'ok' $ls.record ''
            ($result | ConvertTo-Json -Depth 8 -Compress); exit 0
        }
        'acquire' {
            if ([string]::IsNullOrWhiteSpace($Holder)) { $result.reason='holder-required'; Add-DIHistory 'acquire' 'refused' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 6 }
            if (Test-DIReloadLockBusy) { $result.reason='port-reload-lock-busy'; Add-DIHistory 'acquire' 'refused' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 3 }
            $fs = $null
            try {
                $now = Get-Date
                $rec = [ordered]@{
                    schema='awx.release-lock.v1'; instance=$Instance; holder=$Holder; buildId=$BuildId
                    pid=$PID; host=$env:COMPUTERNAME; acquiredAt=$now.ToString('o')
                    expiresAt=$now.AddMinutes($TtlMin).ToString('o')
                }
                $bytes = $utf8.GetBytes(($rec | ConvertTo-Json -Depth 8))
                $dir = Split-Path -Parent $lockPath
                if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
                $fs = [IO.File]::Open($lockPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
                $fs.Write($bytes, 0, $bytes.Length); $fs.Flush()
                $result.ok = $true; $result.reason = 'acquired'; $result.lock = $rec
                Add-DIHistory 'acquire' 'ok' $rec ''
                ($result | ConvertTo-Json -Depth 8 -Compress); exit 0
            } catch [IO.IOException] {
                # CreateNew lost the race: lock exists. Held -> exit 3; expired/dead -> report stale.
                $ls = Get-DILockState
                if ($ls.held) { $result.reason = 'lock-held'; Add-DIHistory 'acquire' 'refused' $ls.record $result.reason; ($result|ConvertTo-Json -Compress); exit 3 }
                $result.reason = 'lock-stale-present'; Add-DIHistory 'acquire' 'stale' $ls.record $result.reason
                ($result | ConvertTo-Json -Compress); exit 3
            } finally {
                if ($null -ne $fs) { try { $fs.Dispose() } catch { } }
            }
        }
        'release' {
            $ls = Get-DILockState
            if (-not $ls.present) { $result.ok=$true; $result.reason='no-lock'; Add-DIHistory 'release' 'ok' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 0 }
            $lk = $ls.record
            if ($null -eq $lk) { $result.reason='lock-unreadable'; Add-DIHistory 'release' 'refused' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 4 }
            if ([string]$lk.holder -ne $Holder) {
                $result.reason = 'holder-mismatch'; $result.heldBy = [string]$lk.holder
                Add-DIHistory 'release' 'refused' $lk $result.reason
                ($result | ConvertTo-Json -Compress); exit 4
            }
            Remove-Item -LiteralPath $lockPath -Force -ErrorAction Stop
            if (Test-Path -LiteralPath $lockPath -PathType Leaf) { $result.reason='release-failed'; Add-DIHistory 'release' 'failed' $lk $result.reason; ($result|ConvertTo-Json -Compress); exit 4 }
            $result.ok = $true; $result.reason = 'released'
            Add-DIHistory 'release' 'ok' $lk ''
            ($result | ConvertTo-Json -Depth 8 -Compress); exit 0
        }
        'break-stale' {
            $ls = Get-DILockState
            if (-not $ls.present) { $result.ok=$true; $result.reason='no-lock'; Add-DIHistory 'break-stale' 'ok' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 0 }
            $lk = $ls.record
            if ($null -eq $lk) {
                if ($ls.held) { $result.reason='lock-fresh-unreadable'; Add-DIHistory 'break-stale' 'refused' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 5 }
                Remove-Item -LiteralPath $lockPath -Force -ErrorAction Stop
                $result.ok=$true; $result.reason='removed-unreadable-stale'; Add-DIHistory 'break-stale' 'ok' $null $result.reason; ($result|ConvertTo-Json -Compress); exit 0
            }
            if (-not $ls.expired) { $result.reason='not-expired'; Add-DIHistory 'break-stale' 'refused' $lk $result.reason; ($result|ConvertTo-Json -Compress); exit 5 }
            if ($ls.pidAlive) { $result.reason='holder-pid-alive'; Add-DIHistory 'break-stale' 'refused' $lk $result.reason; ($result|ConvertTo-Json -Compress); exit 5 }
            Remove-Item -LiteralPath $lockPath -Force -ErrorAction Stop
            if (Test-Path -LiteralPath $lockPath -PathType Leaf) { $result.reason='remove-failed'; Add-DIHistory 'break-stale' 'failed' $lk $result.reason; ($result|ConvertTo-Json -Compress); exit 5 }
            $result.ok = $true; $result.reason = 'stale-removed'
            Add-DIHistory 'break-stale' 'ok' $lk ''
            ($result | ConvertTo-Json -Depth 8 -Compress); exit 0
        }
    }
} catch {
    $result.reason = "error:$($_.Exception.Message)"
    Add-DIHistory $Action 'error' $null $result.reason
    ($result | ConvertTo-Json -Compress)
    exit 2
}
