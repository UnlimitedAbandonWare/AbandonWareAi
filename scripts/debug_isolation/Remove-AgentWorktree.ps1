# Remove-AgentWorktree.ps1 - stop the test server, remove the agent worktree, release the lease.
# Exit codes: 0 ok | 2 usage/validation | 3 guard refused | 4 remove failed
[CmdletBinding()]
param(
    [string]$Agent,
    [string]$Task,
    [switch]$Force,
    [string]$Role
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:DbgIsoUtf8 = [Text.UTF8Encoding]::new($false)

# ---------- shared helpers (identical copies live in every debug_isolation script) ----------
function Get-DbgIsoWorktreesRoot { 'C:\AbandonWare\worktrees' }
function Get-DbgIsoMainRoot { 'C:\AbandonWare\demo-1\demo-1\src' }
function ConvertTo-DbgIsoName([string]$Value, [string]$Kind) {
    if ($null -eq $Value) { throw "dbgiso-$Kind-name-invalid" }
    $v = ($Value.Trim().ToLowerInvariant() -replace '[^a-z0-9]+', '-').Trim('-')
    if ($v.Length -eq 0 -or $v.Length -gt 40) { throw "dbgiso-$Kind-name-invalid" }
    return $v
}
function Get-DbgIsoWorktreePath([string]$Agent, [string]$Task) {
    return Join-Path (Get-DbgIsoWorktreesRoot) ('wt-' + $Agent + '-' + $Task)
}
function Assert-DbgIsoWorktreePath([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    $root = [IO.Path]::GetFullPath((Get-DbgIsoWorktreesRoot)).TrimEnd('\')
    if (-not $full.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'dbgiso-worktree-path-outside-root' }
    $leaf = Split-Path $full -Leaf
    if ($leaf -notmatch '^wt-[a-z0-9-]+$') { throw 'dbgiso-worktree-name-refused' }
    return $full
}
function Get-DbgIsoPorts([int]$Slot) {
    if ($Slot -lt 0 -or $Slot -gt 79) { throw 'dbgiso-slot-out-of-range' }
    $base = 19100 + (10 * $Slot)
    return @{ slot = $Slot; server = $base; management = $base + 1; netty = $base + 2 }
}
function Assert-DbgIsoPortsNotReserved([int[]]$Ports) {
    foreach ($p in $Ports) {
        if ($p -ge 18180 -and $p -le 18199) { throw "dbgiso-reserved-port-$p" }
        if ($p -lt 1024 -or $p -gt 19999) { throw "dbgiso-port-range-refused-$p" }
    }
}
function Test-DbgIsoPortFree([int]$Port) {
    return -not [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Get-DbgIsoLeaseDir { Join-Path (Get-DbgIsoMainRoot) 'var\debug-isolation' }
function Get-DbgIsoLeasePath { Join-Path (Get-DbgIsoLeaseDir) 'port-leases.json' }
function Open-DbgIsoLeaseLock {
    New-Item -ItemType Directory -Force (Get-DbgIsoLeaseDir) | Out-Null
    for ($i = 0; $i -lt 25; $i++) {
        try { return [IO.File]::Open((Get-DbgIsoLeasePath), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
        catch [System.IO.IOException] { Start-Sleep -Milliseconds 200 }
    }
    throw 'dbgiso-lease-lock-timeout'
}
function Read-DbgIsoLeaseStream([IO.FileStream]$Fs) {
    $Fs.Seek(0, 'Begin') | Out-Null
    $sr = New-Object IO.StreamReader($Fs, [Text.UTF8Encoding]::new($false), $true, 4096, $true)
    try { $raw = $sr.ReadToEnd() } finally { $sr.Dispose() }
    if ([string]::IsNullOrWhiteSpace($raw)) { return @() }
    $o = $raw | ConvertFrom-Json
    if ($null -eq $o -or ($o.PSObject.Properties.Name -notcontains 'leases') -or $null -eq $o.leases) { return @() }
    return @($o.leases)
}
function Write-DbgIsoLeaseStream([IO.FileStream]$Fs, [object[]]$Leases) {
    $inner = '[]'
    if ($Leases.Count -eq 1) { $inner = '[' + (@($Leases) | ConvertTo-Json -Depth 6 -Compress) + ']' }
    elseif ($Leases.Count -gt 1) { $inner = (@($Leases) | ConvertTo-Json -Depth 6 -Compress) }
    $json = '{"schemaVersion":"awx.debugiso.leases.v1","leases":' + $inner + '}'
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes($json)
    $Fs.SetLength(0); $Fs.Seek(0, 'Begin') | Out-Null; $Fs.Write($bytes, 0, $bytes.Length); $Fs.Flush()
}
function Invoke-DbgIsoGit([string]$RepoDir, [string[]]$GitArgs, [string]$ErrFile) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($ErrFile) { $out = & git -C $RepoDir @GitArgs 2>$ErrFile }
        else          { $out = & git -C $RepoDir @GitArgs }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prev }
    return @{ out = $out; code = $code }
}
function Find-DbgIsoFreeSlot([object[]]$Leases, [switch]$SkipPortCheck) {
    $used = @{}
    foreach ($l in @($Leases)) {
        if ($null -eq $l) { continue }
        if ($l -is [System.Collections.IDictionary]) { if ($l.Contains('slot')) { $used[[int]$l['slot']] = $true }; continue }
        if ($l.PSObject.Properties['slot']) { $used[[int]$l.slot] = $true }
    }
    for ($n = 0; $n -lt 80; $n++) {
        if ($used.ContainsKey($n)) { continue }
        if (-not $SkipPortCheck) {
            $ports = Get-DbgIsoPorts $n
            if (-not (Test-DbgIsoPortFree $ports.server)) { continue }
            if (-not (Test-DbgIsoPortFree $ports.management)) { continue }
            if (-not (Test-DbgIsoPortFree $ports.netty)) { continue }
        }
        return $n
    }
    return -1
}
function Write-DbgIsoJsonFile([string]$Path, $Value) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 8), $script:DbgIsoUtf8)
}
function Get-DbgIsoServerStatePath([string]$Worktree) { Join-Path $Worktree 'var\test-server\server.json' }

# ---------- main ----------
if ($MyInvocation.InvocationName -eq '.') { return }

# Managed roles always use ownership and clean-tree checks, including ignored files.
if ($PSBoundParameters.ContainsKey('Role')) {
    if ($Task -or $Force) { Write-Output '{"status":"REFUSED","reason":"role-mode-option-conflict"}'; exit 2 }
    $manager = Join-Path (Split-Path $PSScriptRoot -Parent) 'agent_worktree.py'
    & python -B $manager remove $Agent $Role
    exit $LASTEXITCODE
}

function Fail([int]$Code, [string]$Msg) {
    @{ status = 'FAILED'; error = $Msg; script = 'Remove-AgentWorktree.ps1' } | ConvertTo-Json -Compress | Write-Host
    exit $Code
}

$A = $null; $T = $null
try {
    $A = ConvertTo-DbgIsoName $Agent 'agent'
    $T = ConvertTo-DbgIsoName $Task 'task'
} catch { Fail 2 $_.Exception.Message }

$wt = Get-DbgIsoWorktreePath $A $T
try { $wt = Assert-DbgIsoWorktreePath $wt } catch { Fail 2 $_.Exception.Message }
$main = Get-DbgIsoMainRoot

if (Test-Path -LiteralPath $wt) {
    $metaPath = Join-Path $wt '.awx-worktree.json'
    if ((Test-Path -LiteralPath $metaPath) -and -not $Force) {
        $meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($meta.agent -ne $A -or $meta.task -ne $T) { Fail 3 "worktree-owner-mismatch: $($meta.agent)/$($meta.task)" }
    }
    # stop this worktree's test server first (best effort; Stop script owns the checks).
    if (Test-Path -LiteralPath (Get-DbgIsoServerStatePath $wt)) {
        & (Join-Path $PSScriptRoot 'Stop-TestServer.ps1') -Agent $A -Task $T 2>$null | Out-Null
    }

    $removed = $false
    $r = Invoke-DbgIsoGit $main @('worktree','remove',$wt) $null
    if ($r.code -eq 0) { $removed = $true }
    if (-not $removed) {
        $r = Invoke-DbgIsoGit $main @('worktree','remove','--force',$wt) $null
        if ($r.code -eq 0) { $removed = $true }
    }
    if (-not $removed -and $Force) {
        $r = Invoke-DbgIsoGit $main @('worktree','remove','--force','--force',$wt) $null
        if ($r.code -eq 0) { $removed = $true }
    }
    if (-not $removed -and $Force) {
        # last resort: guarded manual delete + prune (path already passed Assert).
        try {
            Remove-Item -LiteralPath $wt -Recurse -Force -ErrorAction Stop
            $null = Invoke-DbgIsoGit $main @('worktree','prune') $null
            $removed = -not (Test-Path -LiteralPath $wt)
        } catch { }
    }
    $still = (Invoke-DbgIsoGit $main @('worktree','list','--porcelain') $null).out
    if ($still -match [regex]::Escape($wt)) { Fail 4 "worktree-still-registered: $wt" }
    if (Test-Path -LiteralPath $wt) { Fail 4 "worktree-dir-still-present: $wt" }
    if (-not $removed) { Fail 4 "git-worktree-remove-failed: $wt" }
} else {
    $still = (Invoke-DbgIsoGit $main @('worktree','list','--porcelain') $null).out
    if ($still -match [regex]::Escape($wt)) { Fail 4 "worktree-registered-dir-missing: $wt (run git worktree prune)" }
}

$fs = Open-DbgIsoLeaseLock
$released = 0
try {
    $before = Read-DbgIsoLeaseStream $fs
    $keep = @($before | Where-Object {
        -not (($_.agent -eq $A -and $_.task -eq $T) -or ($_.PSObject.Properties.Name -contains 'worktree' -and $_.worktree -eq $wt)) })
    $released = @($before).Count - @($keep).Count
    Write-DbgIsoLeaseStream $fs $keep
} finally { $fs.Dispose() }

@{ status = 'REMOVED'; worktree = $wt; agent = $A; task = $T; releasedLeases = $released } | ConvertTo-Json -Compress | Write-Host
exit 0
