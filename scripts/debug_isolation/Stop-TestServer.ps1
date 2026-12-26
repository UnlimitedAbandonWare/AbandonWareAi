# Stop-TestServer.ps1 - stop only the test server recorded in <wt>\var\test-server\server.json.
# Only this launch's wrapper and application JVM qualify. A shared path proves no ownership.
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
    return $Port -notin [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
}
function Write-DbgIsoJsonFile([string]$Path, $Value) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 8), $script:DbgIsoUtf8)
}
function Get-DbgIsoServerStatePath([string]$Worktree) { Join-Path $Worktree 'var\test-server\server.json' }
function Test-DbgIsoServerJvm($Process, $Receipt) {
    if (-not $Process -or $Process.Name -ne 'java.exe' -or -not $Receipt.runId) { return $false }
    $started = [DateTimeOffset]::Parse($Receipt.startedUtc).UtcDateTime
    if ($Process.CreationDate.ToUniversalTime() -lt $started) { return $false }
    $line = [string]$Process.CommandLine
    if ($Receipt.mode -eq 'classes') {
        $name = if ($Receipt.runId -match '-[a-f0-9]{32}$') { "$($Receipt.runId).args" } else { 'java-args.txt' }
        $argPath = Join-Path $Receipt.worktree "var\test-server\$name"
        return ($line -match ('\s@"?' + [regex]::Escape($argPath) + '"?\s*$'))
    }
    return ($line -match ('(?:^|\s)"?--awx\.runtime\.run-id=' + [regex]::Escape($Receipt.runId) + '"?(?:\s|$)') -and
            $line -match '\scom\.example\.lms\.LmsApplication\s')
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
    $cmdFile = Join-Path $wt 'var\test-server\run-server.cmd'
    if ($rootProc -and ($rootProc.Name -ne 'cmd.exe' -or
        $rootProc.CreationDate.ToUniversalTime() -ne [DateTimeOffset]::Parse($receipt.startedUtc).UtcDateTime -or
        $rootProc.CommandLine -notmatch ('/c\s+"?' + [regex]::Escape($cmdFile) + '"?\s*$'))) {
        Fail 3 "recorded-pid-not-owned: $($receipt.pid)"
    }
    $owned = @(Get-CimInstance Win32_Process -Filter "Name='java.exe'" | Where-Object { Test-DbgIsoServerJvm $_ $receipt })
    if ($owned.Count -gt 1) { Fail 3 'ambiguous-test-server-jvm' }
    if ($rootProc) { $owned += $rootProc }
    foreach ($proc in $owned) {
        $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.ProcessId)"
        if (-not $current) { continue }
        if ($current.CreationDate -ne $proc.CreationDate) { Fail 3 'test-server-pid-reused' }
        Stop-Process -Id ([int]$proc.ProcessId) -Force -ErrorAction Stop
        $killed += [int]$proc.ProcessId
    }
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
