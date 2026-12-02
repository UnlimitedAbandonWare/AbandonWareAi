#requires -Version 5.1
<#
.SYNOPSIS
  pc_audit one-shot collector - read-only snapshot emitted as JSON.
.DESCRIPTION
  Collects the same items auto_watch_check.ps1 checks (18180, guest-demo,
  live-test, 1819x, leases, mouse_nudge, Grok/Codex/Devin STATUS) into a JSON
  document. Exits immediately after collection (no resident loop). No secret
  values are collected (command lines are masked and truncated).
#>
[CmdletBinding()]
param(
    [string]$Root = '.',
    [string]$Out = '',
    [int]$RecentWriteMinutes = 40,
    [switch]$SkipWatchcamBackupInventory
)
$ErrorActionPreference = 'Continue'
$sw = [Diagnostics.Stopwatch]::StartNew()
$rootPath = [IO.Path]::GetFullPath($Root)

$o = [ordered]@{
    schema = 'awx.pc-audit.collect.v1'
    ts     = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
    root   = $rootPath
}

function Mask-Cmd([string]$s) {
    if ([string]::IsNullOrEmpty($s)) { return '' }
    $m = [regex]::Replace($s, '(?i)(token|api[-_]?key|secret|password|authorization|bearer)\s*[:=]\s*\S+', '$1=<red>')
    if ($m.Length -gt 240) { $m = $m.Substring(0, 240) }
    return $m
}

function Get-ReaperTaskStatus {
    $status = [ordered]@{
        status = 'unavailable'; state = $null; logonType = $null; runLevel = $null
        logonTrigger = $null; repetitionIntervals = @(); lastTaskResult = $null
    }
    try {
        $task = Get-ScheduledTask -TaskPath '\' -TaskName 'Demo1-StaleProcReaper' -ErrorAction Stop
    } catch {
        if ($_.CategoryInfo.Category -eq 'ObjectNotFound') { $status.status = 'missing' }
        return $status
    }
    if (-not $task) { $status.status = 'missing'; return $status }

    $status.status = 'available'
    if ($task.State -in 'Unknown','Disabled','Queued','Ready','Running') { $status.state = [string]$task.State }
    if ($task.Principal.LogonType -in 'None','Password','S4U','Interactive','Group','ServiceAccount','InteractiveOrPassword') {
        $status.logonType = [string]$task.Principal.LogonType
    }
    if ($task.Principal.RunLevel -in 'Limited','Highest') { $status.runLevel = [string]$task.Principal.RunLevel }
    $status.logonTrigger = @($task.Triggers | Where-Object {
        $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' -and $_.Enabled
    }).Count -gt 0
    $status.repetitionIntervals = @($task.Triggers | Where-Object Enabled |
        ForEach-Object { $_.Repetition.Interval } | Where-Object {
            $_ -match '^PT(?=\d)(?:\d{1,4}H)?(?:\d{1,4}M)?(?:\d{1,4}S)?$'
        } | Sort-Object -Unique)
    try { $status.lastTaskResult = ($task | Get-ScheduledTaskInfo -ErrorAction Stop).LastTaskResult } catch {}
    return $status
}

function Get-StaleReaperSummary([string]$ProjectRoot, [datetimeoffset]$Now) {
    $summary = [ordered]@{
        freshness = 'unknown'; lastTickAt = $null; lastTickAgeMinutes = $null
        outcomesStatus = 'unavailable'; lastOutcomes = $null
    }
    $dir = Join-Path $ProjectRoot 'var\stale-proc-reaper'
    try {
        $state = Get-Content -LiteralPath (Join-Path $dir 'strikes.json') -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    } catch { return $summary }

    $tick = [datetimeoffset]::MinValue
    if (-not [datetimeoffset]::TryParseExact([string]$state.lastTickAt, 'o',
        [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$tick)) {
        return $summary
    }
    $summary.lastTickAt = $tick.ToUniversalTime().ToString('o')
    $age = ($Now - $tick).TotalMinutes
    if ($age -lt 0) { return $summary }
    $summary.lastTickAgeMinutes = [long][math]::Floor($age)
    # Allow one missed tick at the normal 30-minute cadence.
    $summary.freshness = if ($age -le 60) { 'fresh' } else { 'stale' }

    $auditPath = Join-Path $dir ('audit-{0:yyyyMMdd}.jsonl' -f $tick)
    $tailLimit = 2049
    try { $lines = @(Get-Content -LiteralPath $auditPath -Tail $tailLimit -Encoding UTF8 -ErrorAction Stop) } catch { return $summary }
    $outcomes = [ordered]@{
        killed = 0; stoppedTestServer = 0; terminationFailed = 0
        skipped = 0; kept = 0; vanished = 0; candidate = 0; other = 0
    }
    $matched = $false
    $firstLineMatches = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if (-not $lines[$i].Contains([string]$state.lastTickAt)) { continue }
        try { $row = ConvertFrom-Json -InputObject $lines[$i] -ErrorAction Stop } catch { continue }
        if ($row.ts -cne $state.lastTickAt) { continue }
        $matched = $true
        if ($i -eq 0) { $firstLineMatches = $true }
        if ($row.tickSummary -eq 'no-judged-rows' -or -not $row.result) { continue }
        switch -Wildcard ([string]$row.result) {
            'killed-*'            { $outcomes.killed++ }
            'stopped-test-server' { $outcomes.stoppedTestServer++ }
            'termination-failed'  { $outcomes.terminationFailed++ }
            'skip-*'              { $outcomes.skipped++ }
            'keep-*'              { $outcomes.kept++ }
            'vanished'            { $outcomes.vanished++ }
            'candidate'           { $outcomes.candidate++ }
            default               { $outcomes.other++ }
        }
    }
    if ($matched) {
        $summary.lastOutcomes = $outcomes
        $summary.outcomesStatus = if ($firstLineMatches -and $lines.Count -eq $tailLimit) { 'partial' } else { 'available' }
    }
    return $summary
}

function Get-ProcessLifecycle([string]$ProjectRoot, [array]$Snapshot, [bool]$InventoryAvailable, [datetimeoffset]$Now) {
    $counts = [ordered]@{}
    foreach ($name in 'conhost','python','pythonw','node','node_repl','cmd','powershell','pwsh','codex','devin') {
        $counts[$name] = [ordered]@{ count = $null; ageKnownCount = $null; oldestAgeMinutes = $null }
        if ($InventoryAvailable) {
            $counts[$name].count = 0
            $counts[$name].ageKnownCount = 0
        }
    }
    if ($InventoryAvailable) {
        foreach ($process in $Snapshot) {
            $name = ([string]$process.Name -replace '\.exe$', '').ToLowerInvariant()
            if (-not $counts.Contains($name)) { continue }
            $entry = $counts[$name]
            $entry.count++
            if ($process.CreationDate -isnot [datetime]) { continue }
            $age = ($Now - [datetimeoffset]::new($process.CreationDate.ToUniversalTime())).TotalMinutes
            if ($age -lt 0) { continue }
            $entry.ageKnownCount++
            $minutes = [long][math]::Floor($age)
            if ($null -eq $entry.oldestAgeMinutes -or $minutes -gt $entry.oldestAgeMinutes) {
                $entry.oldestAgeMinutes = $minutes
            }
        }
    }
    return [ordered]@{
        inventoryStatus = $(if ($InventoryAvailable) { 'available' } else { 'unavailable' })
        executables = $counts
        orphanAssessment = 'not-evaluated'
        staleReaper = Get-StaleReaperSummary $ProjectRoot $Now
        scheduledTask = Get-ReaperTaskStatus
    }
}


# 1) interesting processes (name/start/masked cmdline)
$wantNames = @('java', 'javaw', 'caddy', 'ollama', 'python', 'pythonw', 'node', 'codex', 'grok', 'grok bot', 'cloudflared')
$processReadErrors = @()
$snapshot = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue -ErrorVariable processReadErrors)
$snapshotAt = [datetimeoffset]::Now
$o.processes = @(
    $snapshot |
    Where-Object { $wantNames -contains ($_.Name -replace '\.exe$', '').ToLower() } |
    ForEach-Object {
        [pscustomobject]@{
            pid     = $_.ProcessId
            name    = $_.Name
            started = $(try { $_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') } catch { '' })
            cmd     = (Mask-Cmd $_.CommandLine)
        }
    }
)

$o.processLifecycle = Get-ProcessLifecycle $rootPath $snapshot ($processReadErrors.Count -eq 0) $snapshotAt

# 2) LISTEN ports
$watchPorts = @(18180, 18181, 18182) + @(18190..18199) + @(11434, 11435)
$lis = @()
foreach ($p in $watchPorts) {
    $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { $lis += [pscustomobject]@{ port = $p; pid = $c.OwningProcess } }
}
$o.listeners = $lis

# 3) HTTP probes (short timeouts - whole collection < 60s)
#    $maxRed 0 = do not follow (guest probes); 5 = follow redirects like auto_watch main check
function Probe([string]$u, [int]$t, [int]$maxRed) {
    try {
        $r = Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec $t -MaximumRedirection $maxRed
        return [pscustomobject]@{ status = [int]$r.StatusCode; err = $null }
    } catch {
        if ($_.Exception.Response) {
            return [pscustomobject]@{ status = [int]$_.Exception.Response.StatusCode; err = $null }
        }
        $msg = ($_.Exception.Message -replace '\s+', ' ')
        if ($msg.Length -gt 120) { $msg = $msg.Substring(0, 120) }
        return [pscustomobject]@{ status = $null; err = $msg }
    }
}
$o.probes = [ordered]@{
    main18180             = Probe 'http://127.0.0.1:18180/' 5 5
    chatLocal             = Probe 'http://127.0.0.1:18180/chat' 5 5
    guestNovaLocal        = Probe 'http://127.0.0.1:18180/demo/nova' 3 0
    guestNovaLocalConfig  = Probe 'http://127.0.0.1:18180/demo/nova/config' 3 0
    guestNovaPublic       = Probe 'https://abandonwareai.kro.kr/demo/nova' 5 0
    guestNovaPublicConfig = Probe 'https://abandonwareai.kro.kr/demo/nova/config' 5 0
    chatPublic            = Probe 'https://abandonwareai.kro.kr/chat' 5 5
    ollamaTags            = Probe 'http://127.0.0.1:11434/api/tags' 3 5
}

# 4) live-test active.json
$ltPath = Join-Path $rootPath 'var\live-test\active.json'
$o.liveTest = [pscustomobject]@{ exists = (Test-Path $ltPath); data = $null }
if ($o.liveTest.exists) {
    try { $o.liveTest.data = (Get-Content $ltPath -Raw -ErrorAction Stop | ConvertFrom-Json) } catch {}
}

# 5) port-lease state (existing script read-mode, 20s cap)
$o.portLeases = [pscustomobject]@{ ok = $false; leases = @() }
$py = (Get-Command python.exe -ErrorAction SilentlyContinue)
if ($py) {
    $job = Start-Job -ScriptBlock {
        param($pyPath, $root)
        & $pyPath -B "$root\scripts\agent_port_lease.py" status --root $root 2>$null
    } -ArgumentList $py.Source, $rootPath
    if (Wait-Job $job -Timeout 20) {
        $raw = (Receive-Job $job) -join "`n"
        try {
            $pl = $raw | ConvertFrom-Json
            $o.portLeases.ok = $true
            $o.portLeases.leases = @($pl.leases | ForEach-Object {
                [pscustomobject]@{ port = $_.port; state = $_.state; owner = $_.owner; service = $_.service }
            })
        } catch {}
    }
    Remove-Job $job -Force -ErrorAction SilentlyContinue
}

# 6) source-edit lease locks
$lockDir = Join-Path $rootPath '__patch_drop__\source-edit-locks'
$o.editLeases = @()
if (Test-Path $lockDir) {
    $o.editLeases = @(
        Get-ChildItem $lockDir -Directory -ErrorAction SilentlyContinue |
        ForEach-Object {
            $lj = Join-Path $_.FullName 'lease.json'
            if (Test-Path $lj) {
                try {
                    $j = Get-Content $lj -Raw | ConvertFrom-Json
                    $st = 'unknown'
                    if ($j.expiresAtUtc) {
                        $st = if ([datetime]$j.expiresAtUtc -gt (Get-Date).ToUniversalTime()) { 'active' } else { 'expired' }
                    }
                    [pscustomobject]@{ topic = $_.Name -replace '\.lock$', ''; status = $st; expiresAtUtc = $j.expiresAtUtc }
                } catch { [pscustomobject]@{ topic = $_.Name; status = 'corrupt'; expiresAtUtc = $null } }
            }
        }
    )
}

# 7) auxiliary lease dirs (auto_watch parity: var\leases, var\agent-leases, .leases)
$o.leaseDirs = @()
foreach ($d in @('var\leases', 'var\agent-leases', '.leases')) {
    $p = Join-Path $rootPath $d
    if (Test-Path $p) {
        Get-ChildItem $p -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending |
            Select-Object -First 6 | ForEach-Object {
                $o.leaseDirs += [pscustomobject]@{ dir = $d; name = $_.Name; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
            }
    }
}

# 8) root STATUS/FOR_CODEX + newest handoff (auto_watch parity)
$o.statusFiles = @()
foreach ($n in @('FOR_CODEX.md', 'STATUS.md', 'STATUS', 'docs\FOR_CODEX.md', 'docs\STATUS.md')) {
    $p = Join-Path $rootPath $n
    if (Test-Path $p) {
        $i = Get-Item $p
        $o.statusFiles += [pscustomobject]@{ path = $n; mtime = $i.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'); size = $i.Length }
    }
}
# 8b) keyword hits in root STATUS/FOR_CODEX (auto_watch parity: nova-guest|guest-probe|PASS|approved)
$o.statusHits = @()
foreach ($n in @('FOR_CODEX.md', 'STATUS.md', 'STATUS')) {
    $p = Join-Path $rootPath $n
    if (Test-Path $p) {
        $hit = Select-String -Path $p -Pattern 'nova-guest|guest-probe|PASS|approved' -ErrorAction SilentlyContinue |
               Select-Object -First 5
        foreach ($h in $hit) {
            $line = $h.Line.Trim()
            if ($line.Length -gt 160) { $line = $line.Substring(0, 160) }
            $o.statusHits += [pscustomobject]@{ file = $n; line = $h.LineNumber; text = $line }
        }
    }
}
$hand = Join-Path $rootPath 'data\agent-handoff'
$o.handoff = [pscustomobject]@{ dirs = @(); files = @() }
if (Test-Path $hand) {
    $o.handoff.dirs = @(Get-ChildItem $hand -Directory -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 8 | ForEach-Object {
            [pscustomobject]@{ name = $_.Name; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
        })
    # newest 8 dirs only, non-recursive (full -Recurse over 80k files is too slow)
    $o.handoff.files = @($o.handoff.dirs | ForEach-Object {
            $d = Join-Path $hand $_.name
            Get-ChildItem $d -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match '^(STATUS|FOR_CODEX|journal\.json)' } |
                ForEach-Object { [pscustomobject]@{ path = $_.FullName.Substring($rootPath.Length + 1); mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') } }
        } | Sort-Object mtime -Descending | Select-Object -First 12)
}

# 9) ledger scan - journal status vs STATUS file verdict (<48h, max 40)
$o.ledgerScan = @()
$cut = (Get-Date).AddHours(-48)
$autoDir = Join-Path $hand 'codex-autonomy'
if (Test-Path $autoDir) {
    $dirs = Get-ChildItem $autoDir -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $cut } | Sort-Object LastWriteTime -Descending | Select-Object -First 40
    foreach ($d in $dirs) {
        $rec = [pscustomobject]@{ task = $d.Name; journalStatus = $null; journalMtime = $null; statusVerdict = $null; statusMtime = $null }
        $jp = Join-Path $d.FullName 'journal.json'
        if (Test-Path $jp) {
            try { $rec.journalStatus = ((Get-Content $jp -Raw | ConvertFrom-Json).status) } catch { $rec.journalStatus = 'unreadable' }
            $rec.journalMtime = (Get-Item $jp).LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
        }
        $sf = Get-ChildItem $d.FullName -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^(STATUS|FOR_CODEX)' } |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($sf) {
            $rec.statusMtime = $sf.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
            $head = (Get-Content $sf.FullName -TotalCount 40 -ErrorAction SilentlyContinue) -join ' '
            if ($head -match '(?i)\b(DONE|verified|closed|superseded|abandoned)\b') { $rec.statusVerdict = 'closed' }
            elseif ($head -match '(?i)\b(HOLD|blocked|PARTIAL|in_progress)\b') { $rec.statusVerdict = 'open' }
        }
        $o.ledgerScan += $rec
    }
}

# 10) watchcam backups + Downloads briefs (auto_watch parity)
#     -Filter (no -Include) keeps the single walk cheap even over large trees
if ($SkipWatchcamBackupInventory) {
    $o.watchcamBaks = @()
    $o.watchcamBackupInventoryStatus = 'skipped'
} else {
    $o.watchcamBaks = @(Get-ChildItem $rootPath -Recurse -Filter '*.bak-watchcam-*' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object {
            [pscustomobject]@{ path = $_.FullName.Substring($rootPath.Length + 1); mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
        })
}
$dl = 'C:\Users\nninn\Downloads'
$o.downloadsBriefs = @()
foreach ($pat in @('*watch-camera*', '*nova-guest*', 'PASTE_*watch*')) {
    Get-ChildItem $dl -Filter $pat -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending |
        Select-Object -First 5 | ForEach-Object {
            $o.downloadsBriefs += [pscustomobject]@{ name = $_.Name; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
        }
}

# 11) var\debug size + recent writes (churn detection; sha256 only <5MB)
$o.varDebug = [pscustomobject]@{ bytes = 0; newest = $null }
$dbg = Join-Path $rootPath 'var\debug'
if (Test-Path $dbg) {
    $files = Get-ChildItem $dbg -Recurse -File -ErrorAction SilentlyContinue
    $o.varDebug.bytes = ($files | Measure-Object Length -Sum).Sum
    $nw = $files | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($nw) { $o.varDebug.newest = $nw.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
}
$o.recentWrites = @()
$recentCut = (Get-Date).AddMinutes(-$RecentWriteMinutes)
$scanDirs = @('logs', 'var\debug', 'var\live-test')
foreach ($sd in $scanDirs) {
    $p = Join-Path $rootPath $sd
    if (Test-Path $p) {
        Get-ChildItem $p -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $recentCut } |
            Select-Object -First 50 | ForEach-Object {
                $rel = $_.FullName.Substring($rootPath.Length + 1)
                $sha = $null
                if ($_.Length -lt 5MB) { try { $sha = (Get-FileHash -Algorithm SHA256 $_.FullName -ErrorAction Stop).Hash } catch {} }
                $o.recentWrites += [pscustomobject]@{ path = $rel; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'); size = $_.Length; sha256 = $sha }
            }
    }
}
# handoff top-level dir mtimes (bounded - no deep scan)
if (Test-Path $hand) {
    Get-ChildItem $hand -Directory -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $recentCut } |
        Select-Object -First 20 | ForEach-Object {
            $o.recentWrites += [pscustomobject]@{ path = "data\agent-handoff\" + $_.Name + " [dir]"; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'); size = 0; sha256 = $null }
        }
}

# 12) disk free
try {
    $drv = Get-PSDrive -Name ([IO.Path]::GetPathRoot($rootPath).TrimEnd('\').TrimEnd(':')) -ErrorAction Stop
    $o.disk = [pscustomobject]@{ freeGB = [math]::Round($drv.Free / 1GB, 2); usedGB = [math]::Round($drv.Used / 1GB, 2) }
} catch { $o.disk = [pscustomobject]@{ freeGB = $null; usedGB = $null } }

# 13) derived Grok Bot / mouse_nudge fields
$grokAll = @($o.processes | Where-Object { $_.name -eq 'Grok Bot.exe' })
$grokMain = @($grokAll | Where-Object { $_.cmd -notmatch '--type=' })
$grokConns = 0
if ($grokAll.Count -gt 0) {
    $grokConns = @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue |
        Where-Object { $grokAll.pid -contains $_.OwningProcess }).Count
}
$o.grokBot = [pscustomobject]@{ mainPids = @($grokMain.pid); total = $grokAll.Count; conns = $grokConns }
$o.mouseNudge = [pscustomobject]@{
    units = @($o.processes | Where-Object { $_.name -match '^pythonw?\.exe$' -and $_.cmd -like '*mouse_nudge.py*' }).Count
}

$o.elapsedMs = $sw.ElapsedMilliseconds
$json = $o | ConvertTo-Json -Depth 6
if ($Out) {
    $dir = Split-Path -Parent $Out
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Out, $json, [Text.UTF8Encoding]::new($false))
    Write-Output "WROTE $Out"
} else {
    Write-Output $json
}
