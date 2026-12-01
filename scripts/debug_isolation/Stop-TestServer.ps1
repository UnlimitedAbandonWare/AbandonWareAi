# Stop-TestServer.ps1 - stop only the test server recorded in <wt>\var\test-server\server.json.
# Kills the recorded cmd wrapper, its descendant processes, and any JVM whose command line
# carries this worktree's run-id or path. Never touches 18180-18199 or foreign processes.
# Exit codes: 0 ok/not-running | 2 usage/validation | 3 owner-mismatch refused | 4 still-listening
[CmdletBinding()]
param(
    [string]$Agent,
    [string]$Task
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
function Write-DbgIsoJsonFile([string]$Path, $Value) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 8), $script:DbgIsoUtf8)
}
function Get-DbgIsoServerStatePath([string]$Worktree) { Join-Path $Worktree 'var\test-server\server.json' }
function Get-DbgIsoOwnedTargets([int]$RootPid, [string]$Worktree, [string]$RunId) {
    # descendants of the recorded pid + any process whose command line names this worktree/run-id.
    $all = @(Get-CimInstance Win32_Process)
    $byParent = @{}
    foreach ($p in $all) { $ppk = [int]$p.ParentProcessId; if ($byParent.ContainsKey($ppk)) { $byParent[$ppk] = @($byParent[$ppk]) + $p } else { $byParent[$ppk] = @($p) } }
    $targets = @{}
    $queue = @($RootPid)
    while ($queue.Count -gt 0) {
        $cur = $queue[0]; $queue = @($queue | Select-Object -Skip 1)
        if (-not $byParent.ContainsKey($cur)) { continue }
        foreach ($child in @($byParent[$cur])) {
            $cid = [int]$child.ProcessId
            if (-not $targets.ContainsKey($cid)) { $targets[$cid] = $child; $queue += $cid }
        }
    }
    $wtMark = [regex]::Escape($Worktree)
    $idMark = if ($RunId) { [regex]::Escape($RunId) } else { 'a^' }
    foreach ($p in $all) {
        $cl = [string]$p.CommandLine
        if ($cl -and ($cl -match $wtMark -or $cl -match $idMark)) { $targets[[int]$p.ProcessId] = $p }
    }
    # deepest children first so the tree dies bottom-up.
    return @($targets.Values | Sort-Object { [int]$_.ProcessId } -Descending)
}

# ---------- main ----------
if ($MyInvocation.InvocationName -eq '.') { return }

function Fail([int]$Code, [string]$Msg) {
    @{ status = 'FAILED'; error = $Msg; script = 'Stop-TestServer.ps1' } | ConvertTo-Json -Compress | Write-Host
    exit $Code
}

$A = $null; $T = $null
try {
    $A = ConvertTo-DbgIsoName $Agent 'agent'
    $T = ConvertTo-DbgIsoName $Task 'task'
} catch { Fail 2 $_.Exception.Message }

$wt = Get-DbgIsoWorktreePath $A $T
try { $wt = Assert-DbgIsoWorktreePath $wt } catch { Fail 2 $_.Exception.Message }

$serverJsonPath = Get-DbgIsoServerStatePath $wt
if (-not (Test-Path -LiteralPath $serverJsonPath)) {
    @{ status = 'NOT_RUNNING'; worktree = $wt } | ConvertTo-Json -Compress | Write-Host
    exit 0
}
$receipt = Get-Content -LiteralPath $serverJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($receipt.worktree -ne $wt -or $receipt.agent -ne $A -or $receipt.task -ne $T) { Fail 3 'test-server-owner-mismatch' }

$killed = @()
if ($receipt.pid) {
    $rootProc = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$receipt.pid)"
    if ($rootProc -and [string]$rootProc.CommandLine -notmatch [regex]::Escape($wt) -and [string]$rootProc.CommandLine -notmatch 'run-server\.cmd') {
        Fail 3 "recorded-pid-not-owned: $($receipt.pid)"
    }
    foreach ($proc in (Get-DbgIsoOwnedTargets ([int]$receipt.pid) $wt ([string]$receipt.runId))) {
        try { Stop-Process -Id ([int]$proc.ProcessId) -Force -ErrorAction Stop; $killed += [int]$proc.ProcessId } catch { }
    }
    if ($rootProc) { try { Stop-Process -Id ([int]$receipt.pid) -Force -ErrorAction Stop; $killed += [int]$receipt.pid } catch { } }
}

$deadline = [datetime]::UtcNow.AddSeconds(30)
$ports = @()
if ($receipt.PSObject.Properties.Name -contains 'ports' -and $null -ne $receipt.ports) {
    $ports = @([int]$receipt.ports.server, [int]$receipt.ports.management, [int]$receipt.ports.netty)
}
while ([datetime]::UtcNow -lt $deadline) {
    $busy = @($ports | Where-Object { -not (Test-DbgIsoPortFree $_) })
    if ($busy.Count -eq 0) { break }
    Start-Sleep -Milliseconds 500
}
$busy = @($ports | Where-Object { -not (Test-DbgIsoPortFree $_) })
if ($busy.Count -gt 0) { Fail 4 "test-server-ports-still-listening: $($busy -join ',')" }

$receipt.status = 'stopped'
$receipt | Add-Member -NotePropertyName stoppedUtc -NotePropertyValue ([datetime]::UtcNow.ToString('o')) -Force
Write-DbgIsoJsonFile $serverJsonPath $receipt
@{ status = 'STOPPED'; worktree = $wt; killed = $killed; portsFree = $true } | ConvertTo-Json -Compress | Write-Host
exit 0
