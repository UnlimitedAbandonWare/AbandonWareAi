# New-AgentWorktree.ps1 - create a per-agent git worktree under C:\AbandonWare\worktrees,
# snapshot the MAIN working tree into it (HEAD diff + untracked files), and lease a port slot.
# PowerShell 5.1, runnable via powershell -NoProfile. See README-worktree.md for the contract.
# Exit codes: 0 ok | 2 usage/validation | 3 lease/exists refused | 4 git failure | 5 snapshot failure
[CmdletBinding()]
param(
    [string]$Agent,
    [string]$Task,
    [switch]$Branch,
    [switch]$NoSnapshot,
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
    # native stderr under EAP=Stop can become a terminating RemoteException in this host;
    # run with EAP=Continue and send stderr to a file instead of merging it.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($ErrFile) { $out = & git -C $RepoDir @GitArgs 2>$ErrFile }
        else          { $out = & git -C $RepoDir @GitArgs }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prev }
    return @{ out = $out; code = $code }
}
function New-DbgIsoLeaseEntry([int]$Slot, [string]$Agent, [string]$Task, [string]$Worktree) {
    $ports = Get-DbgIsoPorts $Slot
    return [ordered]@{ slot = $Slot; agent = $Agent; task = $Task; worktree = $Worktree;
        serverPort = $ports.server; managementPort = $ports.management; nettyPort = $ports.netty;
        leasedAt = ([datetime]::UtcNow.ToString('o')) }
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
function Test-DbgIsoSnapshotSkip([string]$RelPath, [long]$Size) {
    # Brief rule: skip >20MB; top-level data/ var/ logs/ Downloads/ uploads/; any build/ or
    # node_modules segment; anything named .env*, *.secrets*, or auth.json.
    if ($Size -gt 20MB) { return $true }
    $p = $RelPath -replace '\\', '/'
    if ($p -match '^(data|var|logs|downloads|uploads)(/|$)') { return $true }
    if ($p -match '(^|/)(build|node_modules)(/|$)') { return $true }
    $leaf = ($p -split '/')[-1]
    if ($leaf -match '^\.env' -or $leaf -match '\.secrets' -or $leaf -ieq 'auth.json') { return $true }
    return $false
}

# ---------- main ----------
if ($MyInvocation.InvocationName -eq '.') { return }

# Role mode extends this entry point without snapshotting the shared dirty tree.
if ($PSBoundParameters.ContainsKey('Role')) {
    if ($Task -or $Branch -or $NoSnapshot) { Write-Output '{"status":"REFUSED","reason":"role-mode-option-conflict"}'; exit 2 }
    $manager = Join-Path (Split-Path $PSScriptRoot -Parent) 'agent_worktree.py'
    & python -B $manager new $Agent $Role
    exit $LASTEXITCODE
}

function Fail([int]$Code, [string]$Msg) {
    @{ status = 'FAILED'; error = $Msg; script = 'New-AgentWorktree.ps1' } | ConvertTo-Json -Compress | Write-Host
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

if (Test-Path -LiteralPath $wt) { Fail 3 "worktree-path-exists: $wt" }
$existing = (Invoke-DbgIsoGit $main @('worktree','list','--porcelain') $null).out
if ($existing -match [regex]::Escape($wt)) { Fail 3 "worktree-already-registered: $wt" }

# 1) lease a port slot first so a git failure can release it cleanly.
$fs = Open-DbgIsoLeaseLock
$leaseEntry = $null
try {
    $leases = Read-DbgIsoLeaseStream $fs
    $slot = Find-DbgIsoFreeSlot $leases
    if ($slot -lt 0) { Fail 3 'dbgiso-no-free-slot' }
    $ports = Get-DbgIsoPorts $slot
    try { Assert-DbgIsoPortsNotReserved @($ports.server, $ports.management, $ports.netty) } catch { Fail 3 $_.Exception.Message }
    $leaseEntry = New-DbgIsoLeaseEntry $slot $A $T $wt
    Write-DbgIsoLeaseStream $fs (@($leases) + @($leaseEntry))
} finally { $fs.Dispose() }

$created = $false
try {
    # 2) create the worktree at HEAD (default --detach; -Branch makes agent/<a>/<t>).
    $errTmp = Join-Path $env:TEMP ('awx-wt-git-' + [guid]::NewGuid().ToString('N') + '.err')
    if ($Branch) { $r = Invoke-DbgIsoGit $main @('worktree','add',$wt,'-b',"agent/$A/$T") $errTmp }
    else         { $r = Invoke-DbgIsoGit $main @('worktree','add','--detach',$wt,'HEAD') $errTmp }
    if ($r.code -ne 0) {
        $detail = if (Test-Path -LiteralPath $errTmp) { (Get-Content -LiteralPath $errTmp -Tail 3) -join ' ' } else { '' }
        Fail 4 "git-worktree-add-exit-$($r.code) $detail"
    }
    $created = $true
    $base = [string](Invoke-DbgIsoGit $wt @('rev-parse','HEAD') $null).out
    $base = $base.Trim()

    # 3) snapshot the live working tree: HEAD diff + untracked files (brief contract).
    $snapshotSha = $null
    $copied = 0; $skipped = 0
    if (-not $NoSnapshot) {
        $patch = Join-Path $env:TEMP ('awx-wtsnap-' + [guid]::NewGuid().ToString('N') + '.patch')
        try {
            $r = Invoke-DbgIsoGit $main @('diff','HEAD','--binary',"--output=$patch") $errTmp
            if ($r.code -ne 0) { throw "git-diff-exit-$($r.code)" }
            if ((Get-Item -LiteralPath $patch).Length -gt 0) {
                $snapshotSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $patch).Hash.ToLowerInvariant()
                $r = Invoke-DbgIsoGit $wt @('apply','--whitespace=nowarn',$patch) $errTmp
                if ($r.code -ne 0) {
                    $detail = if (Test-Path -LiteralPath $errTmp) { (Get-Content -LiteralPath $errTmp -Tail 3) -join ' ' } else { '' }
                    throw "git-apply-exit-$($r.code) $detail"
                }
            }
        } finally { Remove-Item -LiteralPath $patch -Force -ErrorAction SilentlyContinue }
        $raw = (Invoke-DbgIsoGit $main @('ls-files','--others','--exclude-standard','-z') $null).out
        if ($raw) {
            foreach ($rel in ($raw -split "`0")) {
                if ([string]::IsNullOrWhiteSpace($rel)) { continue }
                $srcFile = Join-Path $main ($rel -replace '/', '\')
                if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) { continue }
                $size = (Get-Item -LiteralPath $srcFile).Length
                if (Test-DbgIsoSnapshotSkip $rel $size) { $skipped++; continue }
                $dstFile = Join-Path $wt ($rel -replace '/', '\')
                $dstDir = Split-Path $dstFile -Parent
                if (-not (Test-Path -LiteralPath $dstDir)) { New-Item -ItemType Directory -Force $dstDir | Out-Null }
                Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
                $copied++
            }
        }
        # [grok-ignoredcfg 2026-11-12] gitignored runtime config (e.g. application-local.yml with ddl-auto=update,
        # application.properties) is not in a worktree; without it a fresh H2 boot fails (nova_focus_profile missing).
        # Copy only these config files (never read/print them); .env* stays excluded.
        $cfgRaw = (Invoke-DbgIsoGit $main @('ls-files','--others','--ignored','--exclude-standard','-z','--','main/resources') $null).out
        $cfgCopied = 0
        if ($cfgRaw) {
            foreach ($rel in ($cfgRaw -split "`0")) {
                if ([string]::IsNullOrWhiteSpace($rel)) { continue }
                if ($rel -notmatch '^main/resources/(application[^/]*\.(ya?ml|properties)|bootstrap[^/]*\.properties|logback[^/]*\.xml)$') { continue }
                if ($rel -match '\.bak|\.env') { continue }
                $srcFile = Join-Path $main ($rel -replace '/', '\')
                $dstFile = Join-Path $wt ($rel -replace '/', '\')
                if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) { continue }
                Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
                $cfgCopied++
            }
        }
        $copied += $cfgCopied
    }

    # 4) receipt inside the worktree.
    $meta = [ordered]@{ schemaVersion = 'awx.worktree.v1'; agent = $A; task = $T; path = $wt;
        base = $base; snapshotSha = $snapshotSha; createdAt = ([datetime]::UtcNow.ToString('o'));
        portSlot = $leaseEntry.slot;
        ports = [ordered]@{ server = $leaseEntry.serverPort; management = $leaseEntry.managementPort; netty = $leaseEntry.nettyPort };
        copiedUntracked = $copied; skippedUntracked = $skipped }
    Write-DbgIsoJsonFile (Join-Path $wt '.awx-worktree.json') $meta

    @{ status = 'CREATED'; worktree = $wt; agent = $A; task = $T; base = $base;
        snapshotSha = $snapshotSha; copiedUntracked = $copied; skippedUntracked = $skipped;
        portSlot = $leaseEntry.slot; serverPort = $leaseEntry.serverPort;
        managementPort = $leaseEntry.managementPort; nettyPort = $leaseEntry.nettyPort;
        leaseFile = (Get-DbgIsoLeasePath) } | ConvertTo-Json -Compress | Write-Host
    exit 0
} catch {
    # rollback: drop the worktree and the lease, keep the main tree untouched.
    if ($created) { $null = Invoke-DbgIsoGit $main @('worktree','remove','--force',$wt) $null }
    $fs2 = Open-DbgIsoLeaseLock
    try {
        $keep = @(Read-DbgIsoLeaseStream $fs2 | Where-Object { -not ($_.agent -eq $A -and $_.task -eq $T) })
        Write-DbgIsoLeaseStream $fs2 $keep
    } finally { $fs2.Dispose() }
    if ($_.Exception.Message -match '^git-apply') { Fail 5 $_.Exception.Message }
    Fail 4 $_.Exception.Message
}
