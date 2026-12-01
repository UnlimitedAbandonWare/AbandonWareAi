# run-smoke.ps1 - ultra-fast one-shot repo smoke for agents (GrokBot/dot/Devin).
# Checks: near-empty script stubs, localhost port state, source-edit lease health,
# tool/env sanity. Emits [INFO]/[TRIGGER] lines, exits 0 clean / 1 triggers.
# Read-only. No network beyond 127.0.0.1 TCP connect (500ms). Target < 3s.
[CmdletBinding()]
param(
    [int]$PortTimeoutMs = 500
)
$ErrorActionPreference = 'SilentlyContinue'
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
$triggers = New-Object 'System.Collections.Generic.List[string]'

# 1) near-empty script stubs (<=3 bytes catches 0-byte and BOM-only files)
$emptyHits = @()
foreach ($dir in @($root, (Join-Path $root 'scripts'))) {
    if (-not (Test-Path -LiteralPath $dir)) { continue }
    $emptyHits += Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -le 3 -and $_.Extension -in '.ps1', '.bat', '.cmd', '.py' } |
        ForEach-Object { $_.FullName.Substring($root.Length + 1) }
}
foreach ($rel in ($emptyHits | Sort-Object)) { $triggers.Add("[TRIGGER] empty-script $rel") }

# 2) localhost ports: 18180 main app expected up; 8080 legacy/alt; 11434 ollama
$ports = @(
    @{ Port = 18180; Name = 'app-18180';      Expected = 'open' },
    @{ Port = 8080;  Name = 'alt-8080';       Expected = 'any'  },
    @{ Port = 11434; Name = 'ollama-11434';   Expected = 'any'  }
)
foreach ($p in $ports) {
    $client = New-Object System.Net.Sockets.TcpClient
    $state = 'timeout'
    try {
        $iar = $client.BeginConnect('127.0.0.1', [int]$p.Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne($PortTimeoutMs, $false)) {
            try { $client.EndConnect($iar); $state = 'open' } catch { $state = 'closed' }
        }
    } catch { $state = 'error' } finally { $client.Close() }
    if ($p.Expected -eq 'open' -and $state -ne 'open') {
        $triggers.Add("[TRIGGER] port-$($p.Name)=$state expected=open")
    } else {
        Write-Output "[INFO] port-$($p.Name)=$state"
    }
}

# 3) source-edit leases: __patch_drop__/source-edit-locks/*/lease.json (bounded)
$lockRoot = Join-Path $root '__patch_drop__\source-edit-locks'
$live = 0; $stale = 0; $corrupt = 0; $released = 0
$now = [DateTime]::UtcNow
if (Test-Path -LiteralPath $lockRoot) {
    foreach ($dir in (Get-ChildItem -LiteralPath $lockRoot -Directory -ErrorAction SilentlyContinue)) {
        $lf = Join-Path $dir.FullName 'lease.json'
        if (-not (Test-Path -LiteralPath $lf)) { continue }
        try { $j = Get-Content -LiteralPath $lf -Raw | ConvertFrom-Json } catch { $corrupt++; continue }
        if ($j.status -and "$($j.status)" -ne 'active') { $released++; continue }
        $exp = $null
        try { $exp = [DateTime]::Parse("$($j.expiresAtUtc)").ToUniversalTime() } catch { }
        if ($exp -and $exp -lt $now) { $stale++ } else { $live++ }
    }
}
Write-Output "[INFO] leases live=$live stale=$stale released=$released corrupt=$corrupt"
if ($stale -gt 0)   { $triggers.Add("[TRIGGER] stale-leases=$stale reclaim=scripts/agent_scope_lease.py stale-reclaim") }
if ($corrupt -gt 0) { $triggers.Add("[TRIGGER] corrupt-leases=$corrupt") }

# 4) tool/env sanity (design-env problems)
foreach ($tool in 'python', 'node') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        $triggers.Add("[TRIGGER] tool-missing $tool")
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'gradlew.bat'))) {
    $triggers.Add('[TRIGGER] gradlew-missing')
}

foreach ($t in $triggers) { Write-Output $t }
$ms = [int]$sw.ElapsedMilliseconds
if ($triggers.Count -eq 0) {
    Write-Output "[OK] smoke clean elapsedMs=$ms"
    exit 0
}
Write-Output "[TRIGGER] summary count=$($triggers.Count) elapsedMs=$ms"
exit 1
