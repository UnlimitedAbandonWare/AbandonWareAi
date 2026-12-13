#requires -Version 5.1
<#
.SYNOPSIS
  demo-1 잔여 프로세스·기록 자동 정리기 (stale-proc-reaper) — 지시서 v2 20261011.
.DESCRIPTION
  후보 = 현재 사용자 소유 AND 시작 시각이 now-window_max_h ~ now-window_min_h
  AND 이름이 대상 목록 AND (고아 | oneshot 명령줄) AND 유휴(CPU 시간 증가 없음).
  older_than_window=include_if_idle 이면 max_h 초과도 유휴일 때 함께 정리.
  보호 규칙이 항상 이긴다: 보호 포트 LISTEN PID+조상, 보호 이름/명령줄 PID+후손,
  Grok/Cursor/Devin/ChatGPT 계열, active.json 소유 PID, live lease 18190-18199
  LISTEN PID+조상, 자기 자신+조상, 비-현재-사용자 프로세스.
  기본은 DryRun(후보 CSV만). -Apply만 실제 종료+아카이브.
  로그: <log_dir>\<ts>.csv (후보) · <ts>-protected.csv · <ts>-records.csv · <ts>-summary.json
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$DryRun,
    [string]$Root = '',
    [string]$ConfigPath = '',
    [datetime]$Now = [datetime]::MinValue,
    [object]$OnlyPids = @(),
    [object]$ExtraProtectedPorts = @(),
    [int]$IdleSampleIntervalSec = -1,
    [int]$GracefulWaitSec = -1,
    [string]$HealthUrl = '',
    [string]$LogDir = '',
    [string[]]$RecordRoots = @(),
    [string]$ArchiveDir = '',
    [switch]$SkipRecords,
    [switch]$SkipProcesses,
    [switch]$Quiet,
    [switch]$Tick,
    [switch]$ReapTracked,
    [int]$TrackChildPid = 0,
    [switch]$TrackSessionHelper
)

$ErrorActionPreference = 'Stop'
$script:ReaperExitCode = 0

# ---------- 설정 읽기 (평탄 YAML 부분집합: key: scalar / key: + - item) ----------
function Convert-CfgScalar([string]$v) {
    $t = $v.Trim()
    if ($t -match '^".*"$' -or $t -match "^'.*'$") { return $t.Substring(1, $t.Length - 2) }
    if ($t -match '^\d+$') { return [int]$t }
    if ($t -eq 'true') { return $true }
    if ($t -eq 'false') { return $false }
    return $t
}

function Read-ReaperConfig([string]$Path) {
    $cfg = @{}
    $curList = $null
    foreach ($raw in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        $line = $raw -replace '\s+#.*$', ''
        if ($line -match '^\s*$') { continue }
        if ($line -match '^\s*-\s+(.+)$') {
            if ($null -ne $curList) { $cfg[$curList] = @($cfg[$curList]) + (Convert-CfgScalar $Matches[1]) }
            continue
        }
        if ($line -match '^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$') {
            $k = $Matches[1]; $v = $Matches[2].Trim()
            if ($v -eq '') { $cfg[$k] = @(); $curList = $k }
            else { $curList = $null; $cfg[$k] = Convert-CfgScalar $v }
        }
    }
    return $cfg
}

function Join-Patterns($list) {
    if ($null -eq $list -or @($list).Count -eq 0) { return $null }
    return (@($list) | ForEach-Object { "($($_))" }) -join '|'
}

function ConvertTo-IntList($v) {
    # -File 호출 시 배열이 풀려 positional 오류가 나므로 int[]·CSV 문자열 모두 허용
    $out = @()
    foreach ($x in @($v)) {
        foreach ($s in ('' + $x) -split ',') {
            $t = $s.Trim(); if ($t -match '^\d+$') { $out += [int]$t }
        }
    }
    return ,$out
}

# ---------- 프로세스 테이블 ----------
function Get-ProcTable {
    Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, Name,
        CommandLine, ExecutablePath, CreationDate, KernelModeTime, UserModeTime, WorkingSetSize, SessionId
}

function Get-OwnerMap {
    param([int[]]$Pids, [int]$TimeoutSec = 15)
    # 비관리자: Win32_Process.GetOwner를 예비후보 PID로만 좁혀 조회한다.
    # Start-Job 래핑은 이 머신에서 빈 맵을 돌려주므로, per-pid OperationTimeoutSec
    # 2초 + 전체 데드라인으로 직접 조회한다. 실패 = owner $null → 안전하게 제외.
    $map = @{}
    if (-not $Pids -or $Pids.Count -eq 0) { return $map }
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    foreach ($id in $Pids) {
        if ((Get-Date) -gt $deadline) { break }
        try {
            $p = Get-CimInstance Win32_Process -Filter ("ProcessId=" + [int]$id) -OperationTimeoutSec 2 -ErrorAction Stop
            if ($p) {
                $r = Invoke-CimMethod -InputObject $p -MethodName GetOwner -OperationTimeoutSec 2 -ErrorAction Stop
                if ($r.ReturnValue -eq 0 -and $r.User) { $map[[int]$id] = ($r.Domain + '\' + $r.User) }
            }
        } catch {}
    }
    return $map
}

# ---------- 프로세스 맵/조상 ----------

function Build-ProcMaps($procs) {
    $byId = @{}; $byParent = @{}
    foreach ($p in $procs) {
        $byId[[int]$p.ProcessId] = $p
        $pp = [int]$p.ParentProcessId
        if (-not $byParent.ContainsKey($pp)) { $byParent[$pp] = @() }
        $byParent[$pp] += $p
    }
    return @{ byId = $byId; byParent = $byParent }
}

function Get-AncestorPidList($proc, $byId) {
    $out = New-Object 'System.Collections.Generic.List[int]'
    $cur = $proc; $guard = 0
    while ($cur -and $guard -lt 16) {
        $p = $byId[[int]$cur.ParentProcessId]
        if (-not $p) { break }
        $out.Add([int]$p.ProcessId); $cur = $p; $guard++
    }
    return $out
}

function Get-SubtreePidList($rootPid, $byParent) {
    $out = New-Object 'System.Collections.Generic.List[int]'
    $stack = New-Object 'System.Collections.Generic.Stack[int]'
    $seen = @{}
    $stack.Push([int]$rootPid)
    # 부모 PID 재사용으로 생기는 사이클 방어: 방문 pid는 한 번만
    while ($stack.Count -gt 0) {
        $cur = $stack.Pop()
        if ($byParent.ContainsKey($cur)) {
            foreach ($c in $byParent[$cur]) {
                $cid = [int]$c.ProcessId
                if (-not $seen.ContainsKey($cid)) { $seen[$cid] = $true; $out.Add($cid); $stack.Push($cid) }
            }
        }
    }
    return $out
}

# ---------- 보호 집합 구성 ----------
function Get-ListenerPidMap([int[]]$ports) {
    # 반환: port -> pid (LISTEN만)
    $map = @{}
    try {
        $conns = Get-NetTCPConnection -State Listen -ErrorAction Stop
        foreach ($c in $conns) {
            if ($ports -contains [int]$c.LocalPort -and -not $map.ContainsKey([int]$c.LocalPort)) {
                $map[[int]$c.LocalPort] = [int]$c.OwningProcess
            }
        }
    } catch {
        foreach ($line in (netstat -ano -p tcp 2>$null)) {
            if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$') {
                $port = [int]$Matches[1]
                if ($ports -contains $port -and -not $map.ContainsKey($port)) { $map[$port] = [int]$Matches[2] }
            }
        }
    }
    return $map
}

function Get-LeasePorts([string]$leaseDir, [int]$min, [int]$max, [datetime]$now) {
    $ports = @(); $pids = @()
    if (-not (Test-Path -LiteralPath $leaseDir)) { return @{ ports = $ports; pids = $pids } }
    foreach ($f in (Get-ChildItem -LiteralPath $leaseDir -Filter '*.json' -ErrorAction SilentlyContinue)) {
        try { $j = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        if ($null -eq $j.port) { continue }
        $port = [int]$j.port
        if ($port -lt $min -or $port -gt $max) { continue }
        $state = ('' + $j.state).ToLowerInvariant()
        if ($state -in 'released','closed','expired','stopped','aborted') { continue }
        $exp = $null
        if ($j.expiresAt) { try { $exp = [datetime]::Parse($j.expiresAt).ToUniversalTime() } catch {} }
        if ($exp -and $exp -lt $now.ToUniversalTime()) { continue }
        $ports += $port
        if ($j.pid) { $pids += [int]$j.pid }
    }
    return @{ ports = $ports; pids = $pids }
}

function Get-ActiveJsonPids([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return @() }
    try { $raw = Get-Content -LiteralPath $path -Raw -Encoding UTF8 } catch { return @() }
    $pids = @()
    foreach ($m in [regex]::Matches($raw, '"[A-Za-z_]*pid[A-Za-z_]*"\s*:\s*(\d+)', 'IgnoreCase')) {
        $pids += [int]$m.Groups[1].Value
    }
    return $pids
}

function Get-ProtectedSet {
    param(
        $Procs, $Cfg, [int]$SelfPid,
        [hashtable]$ListenerPidMap,   # port -> pid (보호 포트 + lease 포트)
        [int[]]$LeasePids,
        [int[]]$LiveTestPids,
        [int[]]$ExtraSelfPids = @()
    )
    $maps = Build-ProcMaps $Procs
    $byId = $maps.byId; $byParent = $maps.byParent
    $set = @{}; $why = @{}; $structural = @{}; $backupVss = @{}
    $mark = {
        param($procId, $reason)
        $procId = [int]$procId
        if ($reason -notmatch '^(name/path/cmd|cmd):') { $structural[$procId] = $true }
        if (-not $set.ContainsKey($procId)) { $set[$procId] = $true; $why[$procId] = $reason }
    }
    $markSub = { param($procId, $reason) & $mark $procId $reason; foreach ($d in (Get-SubtreePidList $procId $byParent)) { & $mark $d $reason } }
    $markBackupSub = {
        param($procId, $reason)
        & $mark $procId $reason
        $backupVss[[int]$procId] = $true
        foreach ($d in (Get-SubtreePidList $procId $byParent)) {
            & $mark $d $reason
            $backupVss[[int]$d] = $true
        }
    }
    $markAnc = { param($procId, $reason) $pp = $byId[[int]$procId]; if ($pp) { foreach ($a in (Get-AncestorPidList $pp $byId)) { & $mark $a $reason } } }

    $backupNameSet = @{}
    $cfgBackupNames = if ($Cfg -and $Cfg.ContainsKey('protected_backup_names') -and @($Cfg.protected_backup_names).Count -gt 0) {
        @($Cfg.protected_backup_names)
    } else {
        @('backupper', 'abcore', 'abcorehlp', 'ambackup', 'abservice', 'vsscom', 'vssvc')
    }
    foreach ($bn in $cfgBackupNames) { $backupNameSet[(('' + $bn) -replace '\.exe$', '').ToLowerInvariant()] = $true }
    $nameRx = Join-Patterns $Cfg.protected_match_patterns
    $cmdRx  = Join-Patterns $Cfg.protected_cmd_patterns

    foreach ($p in $Procs) {
        $procId = [int]$p.ProcessId
        $nm = ('' + $p.Name); $cl = ('' + $p.CommandLine); $ep = ('' + $p.ExecutablePath)
        $baseNm = ($nm -replace '\.exe$', '').ToLowerInvariant()
        if ($backupNameSet.ContainsKey($baseNm)) { & $markBackupSub $procId "backup-vss:$nm"; continue }
        $hay = "$nm|$ep|$cl"
        if ($nameRx -and $hay -match $nameRx) { & $markSub $procId "name/path/cmd:$($Matches[0])"; continue }
        if ($cmdRx -and $cl -match $cmdRx) { & $markSub $procId "cmd:$($Matches[0])"; continue }
    }
    foreach ($port in $ListenerPidMap.Keys) {
        $lp = [int]$ListenerPidMap[$port]
        & $markSub $lp "listen:$port"; & $markAnc $lp "ancestor-of-listen:$port"
    }
    foreach ($lp in @($LeasePids)) { & $markSub $lp 'lease-pid'; & $markAnc $lp 'ancestor-of-lease' }
    foreach ($ap in @($LiveTestPids)) { & $markSub $ap 'live-test-active.json' }
    & $mark $SelfPid 'self'; & $markAnc $SelfPid 'self-ancestor'
    foreach ($sp in @($ExtraSelfPids)) { & $mark $sp 'self-extra' }
    return @{ set = $set; why = $why; structural = $structural; backupVss = $backupVss; byId = $byId; byParent = $byParent }
}

# ---------- 후보 선정 ----------
function Select-ReaperCandidates {
    param(
        $Procs, $Cfg, $ProtectedInfo, [hashtable]$CpuDeltaNs,
        [datetime]$Now, [string[]]$CurrentUsers, [int[]]$OnlyPids
    )
    $byId = $ProtectedInfo.byId
    $nameSet = @{}
    foreach ($n in @($Cfg.candidate_names)) { $nameSet[('' + $n).ToLowerInvariant()] = $true }
    $browserSet = @{}
    foreach ($n in @($Cfg.browser_names)) { $browserSet[('' + $n).ToLowerInvariant()] = $true }
    $browserRx = Join-Patterns $Cfg.browser_candidate_cmd_patterns
    $oneshotRx = Join-Patterns $Cfg.oneshot_cmd_patterns
    $minH = [double]$Cfg.window_min_h; $maxH = [double]$Cfg.window_max_h
    $olderMode = ('' + $Cfg.older_than_window)
    $only = @{}; foreach ($i in @($OnlyPids)) { $only[[int]$i] = $true }
    $limitOnly = ($only.Count -gt 0)

    $cands = New-Object 'System.Collections.Generic.List[object]'
    $excl  = New-Object 'System.Collections.Generic.List[object]'
    $ex = { param($p, $reason, $band) $excl.Add((New-Object PSObject -Property ([ordered]@{ pid = [int]$p.ProcessId; name = $p.Name; reason = $reason; band = $band }))) }

    foreach ($p in $Procs) {
        $procId = [int]$p.ProcessId
        if ($limitOnly -and -not $only.ContainsKey($procId)) { continue }
        $base = (('' + $p.Name) -replace '\.exe$', '').ToLowerInvariant()
        $isTarget = $nameSet.ContainsKey($base)
        $isBrowser = $browserSet.ContainsKey($base)
        $cl = ('' + $p.CommandLine)
        if (-not $isTarget -and -not $isBrowser) { continue }
        if ($isBrowser -and -not ($browserRx -and $cl -match $browserRx)) { & $ex $p 'browser-no-playwright' ''; continue }
        if ($ProtectedInfo.set.ContainsKey($procId)) { & $ex $p ("protected:" + $ProtectedInfo.why[$procId]) ''; continue }
        $owner = if ($null -ne $p.PSObject.Properties['Owner']) { $p.Owner } else { $null }
        if (@($CurrentUsers).Count -gt 0 -and ($null -eq $owner -or $CurrentUsers -notcontains $owner)) { & $ex $p 'foreign-owner' ''; continue }
        if ($null -eq $p.CreationDate) { & $ex $p 'no-start-time' ''; continue }
        $ageH = ($Now - $p.CreationDate).TotalHours
        $band = ''
        if ($ageH -lt $minH) { & $ex $p 'too-recent' 'lt-min'; continue }
        elseif ($ageH -le $maxH) { $band = '10-20h' }
        else {
            if ($olderMode -eq 'include_if_idle') { $band = 'older-idle' }
            else { & $ex $p 'older-skip' 'older'; continue }
        }
        $parent = $byId[[int]$p.ParentProcessId]
        $parentAlive = ($null -ne $parent -and $parent.CreationDate -le $p.CreationDate)
        $orphan = -not $parentAlive
        $oneshot = ($oneshotRx -and $cl -match $oneshotRx)
        if (-not $orphan -and -not $oneshot) { & $ex $p 'parent-alive-not-oneshot' $band; continue }
        $delta = $null
        if ($null -ne $CpuDeltaNs -and $CpuDeltaNs.ContainsKey($procId)) { $delta = $CpuDeltaNs[$procId] }
        if ($null -eq $delta) { & $ex $p 'cpu-unreadable' $band; continue }
        if ([double]$delta -gt 0) { & $ex $p 'busy-cpu-increased' $band; continue }
        $cands.Add((New-Object PSObject -Property ([ordered]@{
            pid = $procId; name = $p.Name; startedAt = $p.CreationDate.ToString('yyyy-MM-dd HH:mm:ss')
            ageH = [math]::Round($ageH, 1); ppid = [int]$p.ParentProcessId; ppidAlive = $parentAlive
            reason = $(if ($oneshot -and -not $orphan) { 'oneshot-cmd' } elseif ($oneshot) { 'orphan+oneshot-cmd' } else { 'orphan' })
            band = $band; wsMB = [math]::Round(($p.WorkingSetSize / 1MB)); cpuDeltaMs = [math]::Round([double]$delta / 10000.0, 2); result = ''
        })))
    }
    return @{ candidates = $cands; excluded = $excl }
}

# ---------- health ----------
function Get-HealthStatus([string]$url, [int]$timeoutSec) {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $timeoutSec -Method Get
        return @{ ok = ($r.StatusCode -eq 200); code = [int]$r.StatusCode; err = '' }
    } catch {
        $code = 0
        if ($_.Exception.Response) { try { $code = [int]$_.Exception.Response.StatusCode } catch {} }
        return @{ ok = $false; code = $code; err = $_.Exception.Message }
    }
}

# ---------- 기록 아카이브 (W3b) ----------
function Test-FileLocked([string]$path) {
    try {
        $fs = [IO.File]::Open($path, 'Open', 'ReadWrite', 'None'); $fs.Close(); return $false
    } catch { return $true }
}

function Test-ItemLocked([string]$path) {
    if (Test-Path -LiteralPath $path -PathType Leaf) { return (Test-FileLocked $path) }
    foreach ($f in (Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue)) {
        if (Test-FileLocked $f.FullName) { return $true }
    }
    return $false
}

function Get-ItemMtime($item) {
    if (-not $item.PSIsContainer) { return $item.LastWriteTime }
    $latest = $item.LastWriteTime
    foreach ($f in (Get-ChildItem -LiteralPath $item.FullName -Recurse -File -Force -ErrorAction SilentlyContinue)) {
        if ($f.LastWriteTime -gt $latest) { $latest = $f.LastWriteTime }
    }
    return $latest
}

function Invoke-RecordArchive {
    param(
        $Cfg, [datetime]$Now, [string[]]$Roots, [string]$ArchiveRoot,
        [bool]$DoApply, [string]$RunStamp, [string]$LogPath
    )
    $minH = [double]$Cfg.record_window_min_h; $maxH = [double]$Cfg.record_window_max_h
    $olderInc = (('' + $Cfg.record_older) -eq 'include')
    $denyRx = Join-Patterns $Cfg.record_deny_patterns
    $rows = New-Object 'System.Collections.Generic.List[object]'
    $toMove = New-Object 'System.Collections.Generic.List[object]'

    foreach ($root in @($Roots)) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $rootItem = Get-Item -LiteralPath $root -Force
        foreach ($item in (Get-ChildItem -LiteralPath $root -Force -ErrorAction SilentlyContinue)) {
            $rel = ($item.FullName.Substring($rootItem.FullName.Length)).TrimStart('\', '/')
            $name = $item.Name
            if ($denyRx -and "$name/$rel" -match $denyRx) {
                $rows.Add((New-Object PSObject -Property ([ordered]@{ path = $item.FullName; mtime = ''; ageH = ''; action = 'denied'; note = 'deny-pattern' }))); continue
            }
            $mtime = Get-ItemMtime $item
            $ageH = ($Now - $mtime).TotalHours
            $inWindow = ($ageH -ge $minH -and $ageH -le $maxH)
            $older = ($ageH -gt $maxH)
            if (-not $inWindow -and -not ($older -and $olderInc)) {
                $rows.Add((New-Object PSObject -Property ([ordered]@{ path = $item.FullName; mtime = $mtime.ToString('yyyy-MM-dd HH:mm:ss'); ageH = [math]::Round($ageH, 1); action = 'skip'; note = 'fresh' }))); continue
            }
            if (Test-ItemLocked $item.FullName) {
                $rows.Add((New-Object PSObject -Property ([ordered]@{ path = $item.FullName; mtime = $mtime.ToString('yyyy-MM-dd HH:mm:ss'); ageH = [math]::Round($ageH, 1); action = 'skip'; note = 'locked-open-handle' }))); continue
            }
            $rows.Add((New-Object PSObject -Property ([ordered]@{ path = $item.FullName; mtime = $mtime.ToString('yyyy-MM-dd HH:mm:ss'); ageH = [math]::Round($ageH, 1); action = $(if ($DoApply) { 'archive-pending' } else { 'would-archive' }); note = $(if ($older) { 'older' } else { 'in-window' }) })))
            $toMove.Add((New-Object PSObject -Property ([ordered]@{ entry = $item; row = $rows[$rows.Count - 1]; rootName = $rootItem.Name })))
        }
    }

    $zipPath = ''
    if ($DoApply -and $toMove.Count -gt 0) {
        $dayDir = Join-Path $ArchiveRoot (Get-Date $Now -Format 'yyyyMMdd')
        if (-not (Test-Path -LiteralPath $dayDir)) { New-Item -ItemType Directory -Path $dayDir -Force | Out-Null }
        $byRoot = @{}
        foreach ($t in $toMove) { if (-not $byRoot.ContainsKey($t.rootName)) { $byRoot[$t.rootName] = @() }; $byRoot[$t.rootName] += $t }
        $zipPaths = @()
        foreach ($rn in $byRoot.Keys) {
            $zp = Join-Path $dayDir ("records-{0}-{1}.zip" -f $rn, $RunStamp)
            $arcPaths = @($byRoot[$rn] | ForEach-Object { $_.entry.FullName })
            Compress-Archive -LiteralPath $arcPaths -DestinationPath $zp -CompressionLevel Optimal -Force
            $zipPaths += $zp
        }
        foreach ($zp in $zipPaths) {
            if (-not (Test-Path -LiteralPath $zp) -or (Get-Item $zp).Length -le 0) {
                foreach ($t in $toMove) { $t.row.action = 'failed'; $t.row.note = 'zip-failed' }
                Write-Utf8Csv $rows $LogPath
                return @{ zipPath = ''; moved = 0; failed = $true }
            }
        }
        $moved = 0
        foreach ($t in $toMove) {
            try {
                Remove-Item -LiteralPath $t.entry.FullName -Recurse -Force -ErrorAction Stop
                $t.row.action = 'archived'; $t.row.note = 'moved-to-zip'; $moved++
            } catch { $t.row.action = 'failed'; $t.row.note = $_.Exception.Message }
        }
        $zipPath = ($zipPaths -join ';')
    }
    Write-Utf8Csv $rows $LogPath
    return @{ zipPath = $zipPath; moved = $(if ($toMove.Count) { @($rows | Where-Object { $_.action -eq 'archived' }).Count } else { 0 }); failed = $false }
}

# ---------- 출력 ----------
function Write-Utf8Csv($rows, [string]$path) {
    $enc = New-Object System.Text.UTF8Encoding($false)
    if ($rows.Count -eq 0) { [IO.File]::WriteAllText($path, '', $enc); return }
    $csv = ($rows | ConvertTo-Csv -NoTypeInformation) -join "`r`n"
    [IO.File]::WriteAllText($path, $csv + "`r`n", $enc)
}

function Write-Utf8Json($obj, [string]$path) {
    $enc = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($path, ($obj | ConvertTo-Json -Depth 6), $enc)
}

# ---------- 종료 단계 ----------
function Invoke-IdentityBoundReap {
    param([int]$ProcessId, [long]$CreationUtc, [int]$GraceSec, $Tracked, [long]$ExpectedCpu)
    if ($ProcessId -le 0 -or $ProcessId -eq $PID -or $CreationUtc -le 0) { return 'skip-identity-missing' }
    $gp = $null
    try {
        $gp = Get-Process -Id $ProcessId -ErrorAction Stop
        # Pin the process object before reading its identity. CIM has microsecond precision.
        $handle = $gp.Handle
        if ($gp.HasExited) { return 'vanished' }
        $actual = $gp.StartTime.ToUniversalTime().Ticks
        if ([math]::Abs($actual - $CreationUtc) -ge 10) { return 'skip-pid-reuse' }
        if (-not ('Demo1.ReaperProcessHandle' -as [type])) {
            Add-Type -ErrorAction Stop -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace Demo1 {
    public static class ReaperProcessHandle {
        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool TerminateProcess(IntPtr handle, uint exitCode);
    }
}
'@
        }
        $owners = Get-OwnerMap -Pids @($ProcessId)
        if ($owners[$ProcessId] -ne [Security.Principal.WindowsIdentity]::GetCurrent().Name) { return 'skip-owner-unverified' }
        $conns = Get-ConnPidMap
        if (-not $conns.complete) { return 'skip-network-unknown' }
        if ($conns.listen.ContainsKey($ProcessId) -or $conns.estab.ContainsKey($ProcessId)) { return 'skip-network-active' }
        if ($Tracked) {
            $gate = Test-ReaperHelperAtStop $Tracked $ExpectedCpu
            if ($gate) { return $gate }
            $conns = Get-ConnPidMap
            if (-not $conns.complete) { return 'skip-network-unknown' }
            if ($conns.listen.ContainsKey($ProcessId) -or $conns.estab.ContainsKey($ProcessId)) { return 'skip-network-active' }
        }
        if ($gp.HasExited) { return 'vanished' }
        if ($gp.MainWindowHandle -ne [IntPtr]::Zero) { return 'skip-gui-active' }
        # Never re-resolve the numeric PID or ask Windows to expand a live process tree.
        if (-not [Demo1.ReaperProcessHandle]::TerminateProcess($handle, 1)) {
            if ($gp.HasExited) { return 'vanished' }
            return 'termination-failed'
        }
        if ($gp.WaitForExit(([math]::Min(5, [math]::Max(1, $GraceSec)) * 1000))) { return 'killed-force' }
        return 'exit-unconfirmed'
    } catch {
        return 'skip-process-unverified'
    } finally {
        if ($gp) { $gp.Dispose() }
    }
}

function Test-ReaperHelperAtStop($Receipt, [long]$ExpectedCpu) {
    $id = [int]$Receipt.pid
    $target = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction Stop
    if (-not $target) { return 'vanished' }
    if ($target.Name -ine 'powershell.exe' -or -not $target.CommandLine -or -not $target.CreationDate -or
        $target.CreationDate.ToUniversalTime().Ticks -ne [long]$Receipt.creationUtc -or
        $target.ParentProcessId -ne [int]$Receipt.launcherPid) { return 'skip-helper-identity' }
    if ($null -eq $target.KernelModeTime -or $null -eq $target.UserModeTime -or
        ([long]$target.KernelModeTime + [long]$target.UserModeTime) -ne $ExpectedCpu) { return 'skip-helper-busy' }
    foreach ($guard in $Receipt.guards) {
        $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$guard.pid) -ErrorAction Stop
        if ($p -and (-not $p.CreationDate -or $p.CreationDate.ToUniversalTime().Ticks -eq [long]$guard.creationUtc)) {
            return 'skip-helper-guard-active'
        }
    }
    $consoleExe = Join-Path $env:SystemRoot 'System32\conhost.exe'
    foreach ($child in (Get-CimInstance Win32_Process -Filter "ParentProcessId=$id" -ErrorAction Stop)) {
        if ($child.ExecutablePath -ine $consoleExe -or
            (Get-CimInstance Win32_Process -Filter ('ParentProcessId=' + [int]$child.ProcessId) -ErrorAction Stop)) {
            return 'skip-helper-dependent'
        }
    }
    if (@(Get-NetUDPEndpoint -ErrorAction Stop | Where-Object OwningProcess -eq $id).Count) { return 'skip-network-active' }
    if (Get-CimInstance Win32_Service -Filter "ProcessId=$id" -ErrorAction Stop) { return 'skip-service-owned' }
    return ''
}

function Get-TrackedReaperDirectory([string]$StateDir) {
    $path = Join-Path $StateDir 'tracked'
    for ($part = [IO.DirectoryInfo]::new([IO.Path]::GetFullPath($path)); $part; $part = $part.Parent) {
        $item = Get-Item -LiteralPath $part.FullName -ErrorAction SilentlyContinue
        if ($item -and (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
            throw 'invalid-tracked-directory'
        }
    }
    return $path
}

function Remove-ExpiredReaperReceipts([string]$StateDir, [datetime]$CutoffUtc, [int]$Limit) {
    $stats = @{ removed = 0; bytes = 0L; skipped = 0 }
    $dir = Get-TrackedReaperDirectory $StateDir
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $stats }
    $terminal = '^(?<id>[1-9][0-9]{0,9})-(?<birth>[1-9][0-9]{0,18})\.(vanished|skip-pid-reuse|killed-force|stopped-test-server|released-exited-test-server|skip-server-replaced)\.json$'
    $examined = 0
    foreach ($file in ([IO.DirectoryInfo]::new($dir).EnumerateFiles('*.json'))) {
        if ($examined -ge $Limit) { break }
        if ($file.Name -cnotmatch $terminal -or $file.LastWriteTimeUtc -ge $CutoffUtc -or
            $file.Length -gt 2048 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
        $expectedId = $Matches['id']; $expectedBirth = $Matches['birth']
        $examined++
        try {
            $size = $file.Length; $mtime = $file.LastWriteTimeUtc
            $stream = [IO.File]::Open($file.FullName, 'Open', 'Read', 'None')
            try {
                if ($stream.Length -ne $size) { throw 'receipt-size-changed' }
                $reader = [IO.StreamReader]::new($stream)
                try { $receipt = $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop }
                finally { $reader.Dispose() }
            } finally { $stream.Dispose() }
            if ($receipt.schema -notin @('demo1.reaper-child.v1','demo1.reaper-child.v2') -or
                [string]$receipt.pid -cne $expectedId -or [string]$receipt.creationUtc -cne $expectedBirth) {
                throw 'receipt-identity-mismatch'
            }
            $file.Refresh()
            if (-not $file.Exists -or $file.Length -ne $size -or $file.LastWriteTimeUtc -ne $mtime -or
                ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'receipt-changed' }
            $file.Delete()
            $stats.removed++
            $stats.bytes += $size
        } catch { $stats.skipped++ }
    }
    return $stats
}

function Get-ReaperSessionGuards($Launcher) {
    [int]$ownerPid = 0; [long]$ownerStart = 0
    if (-not [int]::TryParse($env:AWX_REAPER_SESSION_PID, [ref]$ownerPid) -or $ownerPid -le 0 -or
        -not [long]::TryParse($env:AWX_REAPER_SESSION_START, [ref]$ownerStart) -or $ownerStart -le 0) {
        throw 'invalid-session-owner'
    }
    $chain = @()
    $current = $Launcher
    for ($i = 0; $i -lt 16; $i++) {
        $id = [int]$current.ProcessId
        $start = $current.CreationDate.ToUniversalTime().Ticks
        $chain += @{ pid = $id; creationUtc = $start }
        if ($id -eq $ownerPid) {
            $owners = Get-OwnerMap -Pids @($ownerPid)
            if ([math]::Abs($start - $ownerStart) -ge 10 -or
                $owners[$id] -ne [Security.Principal.WindowsIdentity]::GetCurrent().Name) { break }
            return $chain
        }
        $parent = Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$current.ParentProcessId) -ErrorAction Stop
        if (-not $parent -or -not $parent.CreationDate -or $parent.CreationDate -gt $current.CreationDate -or
            $parent.SessionId -ne $Launcher.SessionId) { break }
        $current = $parent
    }
    throw 'session-owner-not-in-launch-chain'
}

function Find-ReaperTestServer($Child, [string]$Session) {
    $root = Split-Path -Parent $PSScriptRoot
    $dir = Join-Path $root 'var\agent-test-server'
    foreach ($folder in (Get-ChildItem -LiteralPath $dir -Directory -ErrorAction Stop)) {
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $file = Get-Item -LiteralPath (Join-Path $folder.FullName 'server.json') -ErrorAction SilentlyContinue
        if (-not $file -or $file.Length -gt 16384 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
        try { $server = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json } catch { continue }
        if ($server.schema -eq 'awx.agent-test-server.v1' -and $server.session -ceq $Session -and
            $server.controlRoot -eq $root -and $server.agent -ceq $folder.Name -and
            [int]$server.pid -eq [int]$Child.ProcessId -and
            [math]::Abs([long]$server.processStartTicks - $Child.CreationDate.ToUniversalTime().Ticks) -lt 10) {
            return $server
        }
    }
    throw 'test-server-receipt-not-bound'
}

function Register-ReaperChild([int]$ChildPid, [string]$StateDir, [switch]$SessionHelper) {
    # A launcher opts in only a direct child it created, from its own PowerShell process.
    if ($ChildPid -le 0 -or $ChildPid -eq $PID) { throw 'not-direct-child' }
    $child = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $ChildPid) -ErrorAction Stop
    $me = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $PID) -ErrorAction Stop
    if (-not $me -or -not $child -or -not $child.CreationDate -or -not $child.CommandLine -or
        $child.ParentProcessId -ne $PID -or $child.SessionId -le 0 -or $child.SessionId -ne $me.SessionId -or
        $child.CreationDate -lt $me.CreationDate) { throw 'not-direct-owned-child' }
    $owners = Get-OwnerMap -Pids @($ChildPid)
    if (-not $owners.ContainsKey($ChildPid)) { $owners = Get-OwnerMap -Pids @($ChildPid) }
    if ($owners[$ChildPid] -ne [Security.Principal.WindowsIdentity]::GetCurrent().Name) { throw 'child-owner-unverified' }
    $dir = Get-TrackedReaperDirectory $StateDir
    [void][IO.Directory]::CreateDirectory($dir)
    $creation = $child.CreationDate.ToUniversalTime().Ticks
    $path = Join-Path $dir ("{0}-{1}.pending.json" -f $ChildPid, $creation)
    $receipt = @{ schema = 'demo1.reaper-child.v1'; pid = $ChildPid; creationUtc = $creation; launcherPid = $PID }
    # ATS passes its JVM options through the staged Java argument file.
    $testServer = $env:AWX_REAPER_SESSION_PID -and $child.Name -ieq 'java.exe' -and
        $child.CommandLine -match '\s@"?[^"\r\n]+[\\/]agent-test-server[\\/](ats-[a-f0-9]{32})[\\/]java\.args"?\s*$'
    if ($testServer -or $SessionHelper) {
        if ($testServer) {
            $server = Find-ReaperTestServer $child $Matches[1]
            $receipt.kind = 'test-server'
            $receipt.agent = $server.agent; $receipt.session = $server.session
            $receipt.processStartTicks = [long]$server.processStartTicks
        } else {
            if ($env:AWX_REAPER_SESSION_PID -ne [string]$PID -or $child.Name -ine 'powershell.exe') {
                throw 'invalid-session-helper'
            }
            $receipt.kind = 'helper'
        }
        $receipt.guards = @(Get-ReaperSessionGuards $me)
        $receipt.schema = 'demo1.reaper-child.v2'
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($receipt | ConvertTo-Json -Compress))
    $stream = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
    return $receipt
}

function Stop-ReaperTestServer($Tracked, [switch]$TargetWasObserved) {
    $root = Split-Path -Parent $PSScriptRoot
    $agentId = [string]$Tracked.agent
    if ($agentId -cnotmatch '^[a-z0-9][a-z0-9_-]{0,47}$' -or $Tracked.session -cnotmatch '^ats-[a-f0-9]{32}$') {
        return 'skip-server-binding'
    }
    try {
        . (Join-Path $root 'scripts\agent_test_server.ps1') -Action stop -Agent $agentId
        $context = New-AtsContext $agentId '' $root
        $lock = Enter-AtsLock $context
        try {
            $server = Read-AtsReceipt $context
            if (-not $server -or $server.session -cne $Tracked.session -or [int]$server.pid -ne [int]$Tracked.pid -or
                [long]$server.processStartTicks -ne [long]$Tracked.processStartTicks) { return 'skip-server-replaced' }
            if (-not $server.PSObject.Properties['reaper'] -or -not $server.reaper -or
                $server.reaper.schema -ne 'demo1.reaper-child.v2' -or
                [int]$server.reaper.launcherPid -ne [int]$Tracked.launcherPid -or
                [long]$server.reaper.creationUtc -ne [long]$Tracked.creationUtc) { return 'skip-server-binding' }
            $publishedGuards = @($server.reaper.guards | ForEach-Object { '{0}:{1}' -f $_.pid, $_.creationUtc })
            $trackedGuards = @($Tracked.guards | ForEach-Object { '{0}:{1}' -f $_.pid, $_.creationUtc })
            if (($publishedGuards -join ',') -cne ($trackedGuards -join ',')) { return 'skip-server-binding' }
            foreach ($g in $Tracked.guards) {
                $currentGuard = Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$g.pid) -ErrorAction Stop
                if ($currentGuard -and (-not $currentGuard.CreationDate -or
                    $currentGuard.CreationDate.ToUniversalTime().Ticks -eq [long]$g.creationUtc)) { return 'skip-server-guard-active' }
            }
            # ATS exposes a health check but has no cooperative stop endpoint. Only release an exited instance.
            if ($TargetWasObserved -or (Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$server.pid) -ErrorAction Stop)) {
                return 'keep-live-test-server-owner-stop-required'
            }
            $connections = @(Get-NetTCPConnection -ErrorAction Stop | Where-Object OwningProcess -eq $server.pid)
            if (@($connections | Where-Object State -in @('Established','SynSent','SynReceived','CloseWait')).Count) { return 'skip-server-network-active' }
            $listeners = @($connections | Where-Object State -eq 'Listen')
            if (@($listeners | Where-Object { $_.LocalPort -notin @($server.port, $server.managementPort) -or
                $_.LocalAddress -notin @('127.0.0.1','::1') }).Count -gt 0) { return 'skip-server-foreign-listener' }
            $result = Stop-AtsServer $context $server -ExitedOnly
            if ($result.ok -and $result.leaseReleased) { return 'released-exited-test-server' }
            return 'server-stop-unconfirmed'
        } finally { $lock.Dispose() }
    } catch {
        if ($_.Exception.Message -in @('lease-release-lease-heartbeat-live-or-unverified','lease-heartbeat-live-or-unverified','process-still-live')) {
            return 'keep-server-owner-or-lease-active'
        }
        return 'server-stop-unconfirmed'
    }
}

function Get-ReaperHelperObservation($Process, [string]$ReceiptHash, $Observation, [switch]$Preview) {
    if (-not $Observation -or $Process.Name -ine 'powershell.exe' -or
        $null -eq $Process.KernelModeTime -or $null -eq $Process.UserModeTime) { return $null }
    $cpu = [long]$Process.KernelModeTime + [long]$Process.UserModeTime
    $now = ([datetime]$Observation.now).ToUniversalTime().Ticks
    $prior = $Observation.previous[$ReceiptHash]
    $first = $now
    if ($prior -and ($prior.cpu -is [long] -or $prior.cpu -is [int]) -and [long]$prior.cpu -eq $cpu -and
        $prior.first -is [long] -and $prior.last -is [long] -and
        [long]$prior.first -gt 0 -and [long]$prior.first -le [long]$prior.last -and
        $now -ge [long]$prior.last -and ($now - [long]$prior.last) -le [TimeSpan]::FromMinutes(45).Ticks) {
        $first = [long]$prior.first
    }
    if (-not $Preview) { $Observation.next[$ReceiptHash] = @{ first = $first; last = $now; cpu = $cpu } }
    return @{ ready = ($now - $first -ge [TimeSpan]::FromMinutes(20).Ticks); cpu = $cpu }
}

function Invoke-TrackedReaper($Prot, [string]$StateDir, [int]$Limit, [int]$GraceSec, [switch]$Preview, $Observation) {
    $dir = Get-TrackedReaperDirectory $StateDir
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return }
    $attempts = 0
    foreach ($file in (Get-ChildItem -LiteralPath $dir -Filter '*.pending.json' -File | Sort-Object Name)) {
        if ($file.Length -gt 2048 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
        try {
            $raw = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 -ErrorAction Stop
            $r = $raw | ConvertFrom-Json
            if ($r.schema -notin @('demo1.reaper-child.v1','demo1.reaper-child.v2') -or [int]$r.pid -le 0 -or [long]$r.creationUtc -le 0 -or
                [int]$r.launcherPid -le 0 -or $r.launcherPid -eq $r.pid -or
                $file.Name -cne ("{0}-{1}.pending.json" -f [int]$r.pid, [long]$r.creationUtc)) { continue }
            $scoped = $r.schema -eq 'demo1.reaper-child.v2'
            if ($scoped) {
                if ($r.kind -notin @('helper','test-server') -or @($r.guards).Count -lt 1 -or
                    [int]$r.guards[0].pid -ne [int]$r.launcherPid -or
                    @($r.guards | Where-Object { [int]$_.pid -le 0 -or [long]$_.creationUtc -le 0 }).Count) { continue }
                $liveGuards = @($r.guards | Where-Object {
                    $guard = $Prot.byId[[int]$_.pid]
                    $guard -and (-not $guard.CreationDate -or $guard.CreationDate.ToUniversalTime().Ticks -eq [long]$_.creationUtc)
                })
                if ($liveGuards.Count) {
                    [pscustomobject]@{ pid = [int]$r.pid; creationUtc = [long]$r.creationUtc; result = 'keep-live-guard' }
                    continue
                }
            }
        } catch { continue }
        $id = [int]$r.pid
        $p = $Prot.byId[$id]
        $matchesIdentity = $p -and $p.CreationDate -and $p.CreationDate.ToUniversalTime().Ticks -eq [long]$r.creationUtc
        if ($p -and (-not $p.CreationDate -or $p.ParentProcessId -ne [int]$r.launcherPid -or
            $Prot.byId.ContainsKey([int]$p.ParentProcessId))) {
            [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'keep-parent-or-identity-unverified' }
            continue
        }
        if (-not $scoped -and $p -and $Prot.set.ContainsKey($id)) {
            [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'keep-protected' }
            continue
        }
        if ($scoped -and $p) {
            # A test server's own registered listen/lease protection is validated under the ATS lock.
            if (($r.kind -eq 'helper' -and $Prot.structural.ContainsKey($id)) -or
                ($r.kind -eq 'test-server' -and $Prot.trackedActivity -and $Prot.trackedActivity.ContainsKey($id))) {
                [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'keep-protected' }
                continue
            }
        }
        if ($scoped -and $r.kind -eq 'helper' -and $p) {
            # Windows can attach a console host even to a hidden PowerShell helper.
            # A system console leaf exits with the client; every other child defers cleanup.
            $consoleExe = Join-Path $env:SystemRoot 'System32\conhost.exe'
            $otherChildren = @($Prot.byParent[$id] | Where-Object { $_ -and
                ($_.ExecutablePath -ine $consoleExe -or $Prot.byParent.ContainsKey([int]$_.ProcessId)) })
            if ($otherChildren.Count) {
                [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'keep-dependent-child' }
                continue
            }
        }
        if ($matchesIdentity) {
            if (-not $scoped -or $r.kind -ne 'helper') {
                $reason = if ($scoped) { 'keep-live-test-server-owner-stop-required' } else { 'keep-legacy-no-session-proof' }
                [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = $reason }
                continue
            }
            if ($Prot.trackedNetwork -and ($Prot.trackedNetwork.listen.ContainsKey($id) -or $Prot.trackedNetwork.estab.ContainsKey($id))) {
                [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'keep-network-active' }
                continue
            }
            $sha = [Security.Cryptography.SHA256]::Create()
            try { $receiptHash = [Convert]::ToBase64String($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($raw))) }
            finally { $sha.Dispose() }
            $sample = Get-ReaperHelperObservation $p $receiptHash $Observation -Preview:$Preview
            if (-not $sample -or -not $sample.ready) {
                [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = 'watch-idle' }
                continue
            }
        }
        if ($Preview) {
            $outcome = if (-not $p) { 'record-only-process-not-observed' }
                elseif ($p.CreationDate.ToUniversalTime().Ticks -ne [long]$r.creationUtc) { 'record-only-identity-mismatch' }
                else { 'candidate-live-recheck-required' }
            [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = $outcome }
            continue
        }
        if ($scoped -and $r.kind -eq 'test-server') {
            if ($p -and $p.CreationDate.ToUniversalTime().Ticks -ne [long]$r.creationUtc) { continue }
            $retryKey = 'server:' + $file.Name
            $retryAt = if ($Observation) { [long]$Observation.previous[$retryKey].retryAt } else { 0L }
            $observedAt = if ($Observation) { ([datetime]$Observation.now).ToUniversalTime().Ticks } else { 0L }
            if ($retryAt -gt $observedAt) {
                $Observation.next[$retryKey] = @{ retryAt = $retryAt }
                continue
            }
            if ($attempts -ge $Limit) { continue }
            $attempts++
            $outcome = Stop-ReaperTestServer $r -TargetWasObserved:([bool]$p)
            if ($Observation -and $outcome -notin @('released-exited-test-server','skip-server-replaced')) {
                $Observation.next[$retryKey] = @{ retryAt = $observedAt + [TimeSpan]::FromHours(1).Ticks }
            }
        }
        elseif (-not $p) { $outcome = 'vanished' }
        elseif ($p.CreationDate.ToUniversalTime().Ticks -ne [long]$r.creationUtc) { $outcome = 'skip-pid-reuse' }
        else {
            if ($attempts -ge $Limit) { continue }
            if ([IO.File]::ReadAllText($file.FullName) -cne $raw) { continue }
            $attempts++
            $outcome = Invoke-IdentityBoundReap -ProcessId $id -CreationUtc $r.creationUtc -GraceSec $GraceSec -Tracked $r -ExpectedCpu $sample.cpu
            if ($outcome -notin @('killed-force','vanished','skip-pid-reuse')) { $Observation.next.Remove($receiptHash) }
        }
        $recorded = $false
        if ($outcome -in 'killed-force','vanished','skip-pid-reuse','released-exited-test-server','skip-server-replaced') {
            $terminal = Join-Path $dir ($file.Name -replace '\.pending\.json$', ".$outcome.json")
            try {
                [IO.File]::Move($file.FullName, $terminal)
                [IO.File]::SetLastWriteTimeUtc($terminal, [datetime]::UtcNow)
                $recorded = $true
            } catch { Write-Warning 'tracked-terminal-record-unconfirmed' }
        }
        [pscustomobject]@{ pid = $id; creationUtc = [long]$r.creationUtc; result = $outcome; terminalRecorded = $recorded }
    }
}

function Invoke-CandidateKill {
    param($Candidates, $ProtectedInfo, [int]$GracefulWait, [bool]$DoApply)
    foreach ($c in $Candidates) {
        $c.result = 'candidate'
        if (-not $DoApply) { continue }
        $procId = [int]$c.pid
        $snapshot = $ProtectedInfo.byId[$procId]
        if (-not $snapshot -or -not $snapshot.CreationDate -or $ProtectedInfo.set.ContainsKey($procId)) {
            $c.result = 'skip-identity-missing-or-protected'; continue
        }
        $c.result = Invoke-IdentityBoundReap -ProcessId $procId -CreationUtc $snapshot.CreationDate.ToUniversalTime().Ticks -GraceSec $GracefulWait
    }
}

# ---------- 메인 파이프라인 ----------
function Invoke-Reaper {
    param($BoundParams)
    $Root0 = $BoundParams.Root
    if ([string]::IsNullOrWhiteSpace($Root0)) { $Root0 = Split-Path -Parent $PSScriptRoot }
    $rootPath = [IO.Path]::GetFullPath($Root0)
    if (-not (Test-Path -LiteralPath (Join-Path $rootPath 'AGENTS.md'))) { Write-Warning "root sanity failed: $rootPath"; $script:ReaperExitCode = 2; return }
    $cfgPath = $BoundParams.ConfigPath
    if ([string]::IsNullOrWhiteSpace($cfgPath)) { $cfgPath = Join-Path $rootPath 'configs\stale-proc-reaper.yaml' }
    if (-not (Test-Path -LiteralPath $cfgPath)) { Write-Warning "config not found: $cfgPath"; $script:ReaperExitCode = 2; return }
    $cfg = Read-ReaperConfig $cfgPath

    $now = $BoundParams.Now; if ($now -eq [datetime]::MinValue) { $now = Get-Date }
    $stamp = $now.ToString('yyyyMMdd-HHmmss')
    $logDir0 = $BoundParams.LogDir; if ([string]::IsNullOrWhiteSpace($logDir0)) { $logDir0 = Join-Path $rootPath $Cfg.log_dir }
    $healthUrl0 = $BoundParams.HealthUrl; if ([string]::IsNullOrWhiteSpace($healthUrl0)) { $healthUrl0 = '' + $cfg.health_url }
    $idleSec = if ($BoundParams.IdleSampleIntervalSec -ge 0) { $BoundParams.IdleSampleIntervalSec } else { [int]$cfg.idle_sample_interval_sec }
    $graceSec = if ($BoundParams.GracefulWaitSec -ge 0) { $BoundParams.GracefulWaitSec } else { [int]$cfg.graceful_wait_sec }
    $archDir = $BoundParams.ArchiveDir; if ([string]::IsNullOrWhiteSpace($archDir)) { $archDir = Join-Path $rootPath $Cfg.archive_dir }
    $recRoots = @($BoundParams.RecordRoots); if ($recRoots.Count -eq 0) { $recRoots = @($cfg.record_roots | ForEach-Object { Join-Path $rootPath $_ }) }

    if (-not (Test-Path -LiteralPath $logDir0)) { New-Item -ItemType Directory -Path $logDir0 -Force | Out-Null }
    $flagPath = Join-Path $logDir0 $Cfg.degraded_flag_name
    $degraded = Test-Path -LiteralPath $flagPath
    $doApply = ($BoundParams.Apply -and -not $BoundParams.DryRun -and -not $degraded)
    $mode = if ($doApply) { 'apply' } elseif ($degraded) { 'degraded-dryrun' } else { 'dryrun' }

    $currentUser = @("$env:USERDOMAIN\$env:USERNAME", "$env:COMPUTERNAME\$env:USERNAME") | Select-Object -Unique
    $runRows = New-Object 'System.Collections.Generic.List[object]'
    $protAudit = New-Object 'System.Collections.Generic.List[object]'
    $killed = 0; $cpuFreed = 0.0; $memFreed = 0L
    $healthPre = $null; $healthPost = $null

    # ---- 프로세스 정리 ----
    if (-not $BoundParams.SkipProcesses) {
        if ($doApply) {
            $healthPre = Get-HealthStatus $healthUrl0 ([int]$cfg.health_timeout_sec)
            if (-not $healthPre.ok) {
                Write-Output ("APPLY-ABORT health-pre-failed url={0} code={1}" -f $healthUrl0, $healthPre.code)
                $script:ReaperExitCode = 11; return
            }
        }
        $tA = Get-ProcTable
        $cpuA = @{}
        foreach ($p in $tA) { $cpuA[[int]$p.ProcessId] = ([double]$p.KernelModeTime + [double]$p.UserModeTime) }
        if ($idleSec -gt 0) { Start-Sleep -Seconds $idleSec }
        $procs = Get-ProcTable
        $cpuDelta = @{}
        foreach ($p in $procs) {
            $procId = [int]$p.ProcessId
            if ($cpuA.ContainsKey($procId)) { $cpuDelta[$procId] = ([double]$p.KernelModeTime + [double]$p.UserModeTime) - $cpuA[$procId] }
            else { $cpuDelta[$procId] = $null }
        }

        $listenPorts = @([int[]]$cfg.protected_ports) + (ConvertTo-IntList $BoundParams.ExtraProtectedPorts)
        $leaseInfo = Get-LeasePorts (Join-Path $rootPath $Cfg.lease_dir) ([int]$cfg.lease_port_min) ([int]$cfg.lease_port_max) $now
        $listenAll = @($listenPorts) + @($leaseInfo.ports)
        $listenerMap = Get-ListenerPidMap $listenAll
        $liveTestPids = Get-ActiveJsonPids (Join-Path $rootPath $Cfg.live_test_flag)
        $prot = Get-ProtectedSet -Procs $procs -Cfg $cfg -SelfPid $PID -ListenerPidMap $listenerMap -LeasePids $leaseInfo.pids -LiveTestPids $liveTestPids

        # 1차 선정(소유자 미적용) → 예비후보 소유자만 타임아웃 조회 → 2차 소유자 필터
        $sel = Select-ReaperCandidates -Procs $procs -Cfg $cfg -ProtectedInfo $prot -CpuDeltaNs $cpuDelta -Now $now -CurrentUsers @() -OnlyPids (ConvertTo-IntList $BoundParams.OnlyPids)
        $prePids = @($sel.candidates | ForEach-Object { [int]$_.pid })
        $ownerMap = Get-OwnerMap -Pids $prePids -TimeoutSec 15
        $finalList = New-Object 'System.Collections.Generic.List[object]'
        foreach ($c in $sel.candidates) {
            $o = $ownerMap[[int]$c.pid]
            if ($null -eq $o -or ($currentUser -notcontains $o)) {
                $sel.excluded.Add((New-Object PSObject -Property ([ordered]@{ pid = [int]$c.pid; name = $c.name; reason = 'foreign-owner'; band = $c.band })))
            } else { $finalList.Add($c) }
        }
        $cands = @($finalList | Select-Object -First ([int]$cfg.max_kill_per_run))
        foreach ($e in $sel.excluded) {
            if ($e.reason -like 'protected:*') { $protAudit.Add((New-Object PSObject -Property ([ordered]@{ pid = $e.pid; name = $e.name; reason = $e.reason }))) }
        }

        Invoke-CandidateKill -Candidates $cands -ProtectedInfo $prot -GracefulWait $graceSec -DoApply $doApply
        foreach ($c in $cands) {
            if ($c.result -like 'killed-*') { $killed++; $memFreed += [long]($c.wsMB * 1MB) }
            $runRows.Add($c)
        }
        if ($doApply) {
            $healthPost = Get-HealthStatus $healthUrl0 ([int]$cfg.health_timeout_sec)
            if (-not $healthPost.ok) {
                $enc = New-Object System.Text.UTF8Encoding($false)
                [IO.File]::WriteAllText($flagPath, (@{ at = $now.ToString('o'); reason = "health-post-failed code=$($healthPost.code)"; url = $healthUrl0 } | ConvertTo-Json), $enc)
                Write-Output ("DEGRADED health-post-failed url={0} code={1} — 이후 회차는 DryRun 강등" -f $healthUrl0, $healthPost.code)
                $mode = 'degraded'
            }
        }
    }

    # ---- 기록 아카이브 ----
    $archMoved = 0; $archZip = ''
    if (-not $BoundParams.SkipRecords) {
        $recLog = Join-Path $logDir0 "$stamp-records.csv"
        $ar = Invoke-RecordArchive -Cfg $cfg -Now $now -Roots $recRoots -ArchiveRoot $archDir -DoApply $doApply -RunStamp $stamp -LogPath $recLog
        $archMoved = [int]$ar.moved; $archZip = '' + $ar.zipPath
    }

    # ---- 로그 회전(자기 로그 7일) + 아카이브 회전(7일) ----
    foreach ($old in (Get-ChildItem -LiteralPath $logDir0 -Filter '*.csv' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt $now.AddDays(-[int]$cfg.log_retention_days) })) {
        Remove-Item -LiteralPath $old.FullName -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $archDir) {
        foreach ($old in (Get-ChildItem -LiteralPath $archDir -Recurse -File -Filter '*.zip' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt $now.AddDays(-[int]$cfg.archive_retention_days) })) {
            Remove-Item -LiteralPath $old.FullName -Force -ErrorAction SilentlyContinue
        }
    }

    # ---- 결과 기록 ----
    Write-Utf8Csv $runRows (Join-Path $logDir0 "$stamp.csv")
    Write-Utf8Csv $protAudit (Join-Path $logDir0 "$stamp-protected.csv")
    $summary = [ordered]@{
        schema = 'demo1.stale-proc-reaper.v1'; mode = $mode; runStamp = $stamp
        now = $now.ToString('o'); root = $rootPath
        candidates = $runRows.Count; killed = $killed
        wsFreedMB = [math]::Round($memFreed / 1MB, 1)
        recordsArchived = $archMoved; archiveZip = $archZip
        healthPre = $healthPre; healthPost = $healthPost; degraded = $degraded
    }
    Write-Utf8Json $summary (Join-Path $logDir0 "$stamp-summary.json")
    if (-not $BoundParams.Quiet) {
        Write-Output ("mode={0} candidates={1} killed={2} freedMB={3} recordsArchived={4} log={5}" -f $mode, $runRows.Count, $killed, [math]::Round($memFreed / 1MB, 1), $archMoved, (Join-Path $logDir0 "$stamp.csv"))
    }
    if ($mode -eq 'degraded') { $script:ReaperExitCode = 12 }
}

# ---------- tick 모드 (30분 two-strike·포트 리포트·기본 DRY-RUN) ----------
function Get-TickCfg($Cfg) {
    @{
        interval_min = $(if ($Cfg.tick_interval_min) { [int]$Cfg.tick_interval_min } else { 30 })
        min_age_h = $(if ($null -ne $Cfg.tick_min_age_h) { [double]$Cfg.tick_min_age_h } else { 6 })
        max_gap_min = $(if ($Cfg.tick_max_gap_min) { [int]$Cfg.tick_max_gap_min } else { 45 })
        strikes_required = $(if ($Cfg.tick_strikes_required) { [int]$Cfg.tick_strikes_required } else { 2 })
        max_action = $(if ($Cfg.tick_max_action_per_tick) { [int]$Cfg.tick_max_action_per_tick } else { 5 })
        dryrun_ticks = $(if ($null -ne $Cfg.tick_dryrun_ticks_before_apply) { [int]$Cfg.tick_dryrun_ticks_before_apply } else { 4 })
        apply_flag = $(if ($Cfg.tick_apply_approved_flag) { '' + $Cfg.tick_apply_approved_flag } else { 'APPLY_APPROVED' })
        kill_flag = $(if ($Cfg.tick_kill_switch_flag) { '' + $Cfg.tick_kill_switch_flag } else { 'DISABLED' })
        state_file = $(if ($Cfg.tick_state_file) { '' + $Cfg.tick_state_file } else { 'strikes.json' })
    }
}

function Read-TickState([string]$path) {
    $st = @{ tickCount = 0; lastTickAt = ''; lastArchiveAt = ''; lastReceiptRetentionAt = ''; lastChanSig = ''; prevListen = -1; entries = @{}; tracked = @{} }
    if (Test-Path -LiteralPath $path) {
        try { $j = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $st }
        foreach ($k in 'tickCount','lastTickAt','lastArchiveAt','lastReceiptRetentionAt','lastChanSig','prevListen') {
            if ($null -ne $j.$k) { $st[$k] = $j.$k }
        }
        if ($j.entries) { foreach ($pr in $j.entries.PSObject.Properties) { $st.entries[$pr.Name] = $pr.Value } }
        if ($j.tracked) { foreach ($pr in $j.tracked.PSObject.Properties) { $st.tracked[$pr.Name] = $pr.Value } }
    }
    return $st
}

function Test-TickReceiptRetentionDue($State, [datetime]$Now) {
    $last = [datetimeoffset]::MinValue
    if (-not [datetimeoffset]::TryParse([string]$State.lastReceiptRetentionAt, [ref]$last)) { return $true }
    $elapsed = $Now.ToUniversalTime() - $last.UtcDateTime
    return ($elapsed.TotalMinutes -ge 30 -or $elapsed.TotalSeconds -lt 0)
}

function Get-TickKey($p) {
    $cmd = '' + $p.CommandLine
    $sha = [System.Security.Cryptography.SHA1]::Create()
    $h = ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($cmd)) | ForEach-Object { $_.ToString('x2') }) -join ''
    $cd = if ($p.CreationDate) { $p.CreationDate.ToUniversalTime().Ticks } else { 0 }
    "{0}:{1}:{2}" -f [int]$p.ProcessId, $cd, $h.Substring(0, 12)
}

function Get-ConnPidMap {
    # 반환 @{estab=@{pid=@(port)}, listen=@{pid=@(port)}} — Get-NetTCPConnection 우선, netstat 폴백
    $estab = @{}; $listen = @{}; $complete = $true
    $addL = { param($m, $pid0, $port) if (-not $m[[int]$pid0]) { $m[[int]$pid0] = @() }; $m[[int]$pid0] += [int]$port }
    try {
        foreach ($c in (Get-NetTCPConnection -ErrorAction Stop)) {
            if ('' + $c.State -eq 'Listen') { & $addL $listen $c.OwningProcess $c.LocalPort }
            elseif (('' + $c.State) -in @('Established','SynSent','SynReceived','CloseWait')) { & $addL $estab $c.OwningProcess $c.LocalPort }
        }
    } catch {
        $rows = @(netstat.exe -ano -p tcp 2>$null)
        # Diagnostic fallback is useful for reporting; it cannot authorize a stop.
        $complete = $false
        foreach ($line in $rows) {
            if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$') { & $addL $listen $Matches[2] $Matches[1] }
            elseif ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+ESTABLISHED\s+(\d+)\s*$') { & $addL $estab $Matches[2] $Matches[1] }
        }
    }
    return @{ estab = $estab; listen = $listen; complete = $complete }
}

function Get-ExternProtectedPids([string]$RootPath) {
    # t9: devin-dispatch locks·활성 runs·lease·live-test·scope-claim 저널에 적힌 PID
    $pids = @()
    $dirs = @(
        (Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\locks'),
        (Join-Path $RootPath 'var\agent-port-lease\leases'),
        (Join-Path $RootPath 'var\agent-scope-claim'),
        (Join-Path $RootPath 'var\codex-claims')
    )
    $runRoot = Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\runs'
    if (Test-Path -LiteralPath $runRoot) {
        # Dispatch retention moves only exited, unlocked runs to _archive. Their numeric PIDs can be reused.
        foreach ($rd in (Get-ChildItem -LiteralPath $runRoot -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne '_archive' -and $_.LastWriteTime -gt (Get-Date).AddDays(-1) })) { $dirs += $rd.FullName }
    }
    $skipRx = '"(status|state|result)"\s*:\s*"(done|released|closed|expired|stopped|aborted|finished|complete)"'
    foreach ($d in $dirs) {
        if (-not (Test-Path -LiteralPath $d)) { continue }
        foreach ($f in (Get-ChildItem -LiteralPath $d -Recurse -File -Filter '*.json' -ErrorAction SilentlyContinue)) {
            $raw = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
            if (-not $raw -or $raw -match $skipRx) { continue }
            foreach ($m in [regex]::Matches($raw, '"[A-Za-z_]*pid[A-Za-z_]*"\s*:\s*(\d+)', 'IgnoreCase')) { $pids += [int]$m.Groups[1].Value }
        }
    }
    return @($pids | Select-Object -Unique)
}

function Get-GuiPidList($Procs, $Cfg) {
    # 후보 이름군만 좁혀 Get-Process.MainWindowHandle 조회 (비용 상한)
    $nameSet = @{}
    foreach ($n in @($Cfg.candidate_names) + @($Cfg.browser_names)) { $nameSet[('' + $n).ToLowerInvariant()] = $true }
    $ids = @{}
    foreach ($p in $Procs) {
        $base = (('' + $p.Name) -replace '\.exe$', '').ToLowerInvariant()
        if ($nameSet.ContainsKey($base)) { $ids[[int]$p.ProcessId] = $true }
    }
    $gui = @()
    foreach ($gp in (Get-Process -ErrorAction SilentlyContinue)) {
        if ($ids.ContainsKey([int]$gp.Id) -and $gp.MainWindowHandle -ne 0) { $gui += [int]$gp.Id }
    }
    return $gui
}

function Get-TickProtectedSet {
    param(
        $Procs, $Cfg, [int]$SelfPid,
        [hashtable]$ListenerPidMap, [int[]]$LeasePids, [int[]]$LiveTestPids,
        [int[]]$ExternPids = @(), [int[]]$GuiPids = @()
    )
    $prot = Get-ProtectedSet -Procs $Procs -Cfg $Cfg -SelfPid $SelfPid -ListenerPidMap $ListenerPidMap -LeasePids $LeasePids -LiveTestPids $LiveTestPids
    $set = $prot.set; $why = $prot.why; $byId = $prot.byId; $byParent = $prot.byParent
    $structural = $prot.structural
    $activity = @{}
    $prot.trackedActivity = $activity
    $mark = {
        param($id, $r, [bool]$IsStructural = $true)
        $id = [int]$id
        if ($IsStructural) { $structural[$id] = $true }
        if (-not $set.ContainsKey($id)) { $set[$id] = $true; $why[$id] = $r }
    }
    $markSub = {
        param($id, $r)
        foreach ($target in @([int]$id) + @(Get-SubtreePidList $id $byParent)) {
            & $mark $target $r
            $activity[[int]$target] = $true
        }
    }
    foreach ($p in $Procs) {
        $cl = $p.CommandLine
        if ($null -eq $cl -or ('' + $cl).Trim() -eq '') { & $markSub ([int]$p.ProcessId) 'cmd-unreadable' }
    }
    foreach ($g in @($GuiPids)) { & $markSub $g 'gui-window' }
    foreach ($e in @($ExternPids)) { & $markSub $e 'extern-pid' }
    foreach ($e in @($LiveTestPids)) { & $markSub $e 'live-test-active.json' }
    if ($prot.backupVss) {
        foreach ($bp in @($prot.backupVss.Keys)) { $activity[[int]$bp] = $true }
    }
    # 보호된 자손이 하나라도 있으면 조상 전부 보호 (마지막 패스 — 사유 ancestor-of-protected)
    foreach ($sp in @($set.Keys)) {
        $node = $byId[[int]$sp]
        if ($node) {
            $structuralSource = $structural.ContainsKey([int]$sp)
            foreach ($a in (Get-AncestorPidList $node $byId)) {
                & $mark $a 'ancestor-of-protected' $structuralSource
                if ($activity.ContainsKey([int]$sp)) { $activity[[int]$a] = $true }
            }
        }
    }
    return $prot
}

function Resolve-TickMode {
    param([bool]$ApplySwitch, $State, [string]$FlagDir, $TCfg, [bool]$Degraded)
    if (Test-Path -LiteralPath (Join-Path $FlagDir $TCfg.kill_flag)) { return 'disabled' }
    if ($Degraded) { return 'degraded' }
    if (-not $ApplySwitch) { return 'dryrun' }
    if ([int]$State.tickCount -lt [int]$TCfg.dryrun_ticks) { return 'dryrun-gated' }
    if (-not (Test-Path -LiteralPath (Join-Path $FlagDir $TCfg.apply_flag))) { return 'dryrun-gated' }
    return 'apply'
}

function Invoke-TickJudge {
    param(
        $Procs, $Conns, $Prot, $Cfg, $TCfg, $PrevEntries,
        [datetime]$Now, $OwnerMap, [string[]]$CurrentUsers
    )
    $byId = $Prot.byId
    $nameSet = @{}; foreach ($n in @($Cfg.candidate_names)) { $nameSet[('' + $n).ToLowerInvariant()] = $true }
    $browserSet = @{}; foreach ($n in @($Cfg.browser_names)) { $browserSet[('' + $n).ToLowerInvariant()] = $true }
    $browserRx = Join-Patterns $Cfg.browser_candidate_cmd_patterns
    $estabMap = $Conns.estab; $listenMap = $Conns.listen
    $seenPid = @{}; foreach ($k in $PrevEntries.Keys) { if ($k -match '^(\d+):') { $seenPid[[int]$Matches[1]] = $true } }
    $cap = [int]$TCfg.max_action; $req = [int]$TCfg.strikes_required
    $gap = [double]$TCfg.max_gap_min; $minAge = [double]$TCfg.min_age_h
    $entries = @{}; $rows = New-Object 'System.Collections.Generic.List[object]'
    $protCounts = @{}; $s2 = 0
    foreach ($p in $Procs) {
        $procId = [int]$p.ProcessId
        $base = (('' + $p.Name) -replace '\.exe$', '').ToLowerInvariant()
        if (-not $nameSet.ContainsKey($base) -and -not $browserSet.ContainsKey($base)) { continue }
        $cl = '' + $p.CommandLine
        if ($browserSet.ContainsKey($base) -and -not ($browserRx -and $cl -match $browserRx)) { continue }
        $sess = if ($p.PSObject.Properties['SessionId'] -and $null -ne $p.SessionId) { [int]$p.SessionId } else { -1 }
        if ($sess -le 0) { continue }
        $key = Get-TickKey $p
        $prev = $PrevEntries[$key]
        $cpuNow = [double]$p.KernelModeTime + [double]$p.UserModeTime
        $estabN = if ($estabMap[$procId]) { @($estabMap[$procId]).Count } else { 0 }
        $listenN = if ($listenMap[$procId]) { @($listenMap[$procId]).Count } else { 0 }
        $ageH = if ($p.CreationDate) { ($Now - $p.CreationDate).TotalHours } else { -1 }
        $row = [ordered]@{ pid = $procId; name = $p.Name; ageH = [math]::Round($ageH, 1)
            strike = 0; decision = 'watch'; reason = 'first-idle'; estab = $estabN; listen = $listenN
            creationUtc = $(if ($p.CreationDate) { $p.CreationDate.ToUniversalTime().Ticks } else { 0 }) }
        if ($Prot.set.ContainsKey($procId)) {
            $row.decision = 'protect'; $row.reason = 'protected:' + $Prot.why[$procId]
            $rw = ('' + $Prot.why[$procId]) -replace ':.*$', ''
            $protCounts[$rw] = $(if ($protCounts[$rw]) { $protCounts[$rw] + 1 } else { 1 })
            $entries[$key] = @{ pid = $procId; strike = 0; cpuNs = $cpuNow; lastSeen = $Now.ToString('o'); name = '' + $p.Name }
            $rows.Add((New-Object PSObject -Property $row))
            continue
        }
        $owner = if ($p.PSObject.Properties['Owner'] -and $p.Owner) { $p.Owner } else { $OwnerMap[$procId] }
        if ($null -eq $owner) {
            $row.decision = 'skip'; $row.reason = 'owner-unreadable'
            $rows.Add((New-Object PSObject -Property $row)); continue
        }
        if (@($CurrentUsers).Count -gt 0 -and $CurrentUsers -notcontains $owner) {
            $row.decision = 'skip'; $row.reason = 'foreign-owner'
            $rows.Add((New-Object PSObject -Property $row)); continue
        }
        if ($null -eq $p.CreationDate) { continue }
        if ($ageH -lt $minAge) { continue }
        if ($null -eq $p.KernelModeTime -or $null -eq $p.UserModeTime) {
            $row.decision = 'skip'; $row.reason = 'cpu-unreadable'
            $rows.Add((New-Object PSObject -Property $row)); continue
        }
        if ($true) {
            $parent = $byId[[int]$p.ParentProcessId]
            $parentAlive = ($null -ne $parent -and $parent.CreationDate -le $p.CreationDate)
            if ($parentAlive) { $row.reason = 'parent-alive' }
            elseif ($listenN -gt 0) { $row.reason = 'listening' }
            elseif ($estabN -gt 0) { $row.reason = 'established' }
            elseif ($null -eq $prev -and $seenPid.ContainsKey($procId)) { $row.reason = 'pid-reuse' }
            else {
                $strike = 1
                if ($null -ne $prev) {
                    $gapMin = 0.0
                    try { $gapMin = ($Now - [datetime]::Parse('' + $prev.lastSeen)).TotalMinutes } catch { $gapMin = $gap + 1 }
                    if ($gapMin -gt $gap) { $strike = 1; $row.reason = 'gap-restart' }
                    elseif ([double]$prev.cpuNs -lt $cpuNow) { $strike = 0; $row.reason = 'cpu-increased' }
                    else { $strike = [int]$prev.strike + 1; $row.reason = 'idle-tick' }
                }
                $row.strike = $strike
                if ($strike -ge $req) {
                    if ($s2 -lt $cap) { $row.decision = 'action'; $s2++ } else { $row.decision = 'action-capped' }
                }
            }
        }
        $entries[$key] = @{ pid = $procId; strike = $row.strike; cpuNs = $cpuNow; lastSeen = $Now.ToString('o'); name = '' + $p.Name }
        $rows.Add((New-Object PSObject -Property $row))
    }
    return @{ entries = $entries; rows = $rows; protectedCounts = $protCounts }
}

function Invoke-TickAction {
    param($Rows, $Prot, [string]$LogDir, [datetime]$Now, [int]$GraceSec)
    $qpath = Join-Path $LogDir ("quarantine-{0}.jsonl" -f $Now.ToString('yyyyMMdd'))
    $enc = New-Object System.Text.UTF8Encoding($false)
    foreach ($a in $Rows) {
        $procId = [int]$a.pid
        if ($Prot.set.ContainsKey($procId)) { $a.result = 'skip-protected'; continue }
        $q = [ordered]@{ ts = $Now.ToString('o'); pid = $procId; name = $a.name; creationUtc = $a.creationUtc; event = 'attempt' }
        [IO.File]::AppendAllText($qpath, (($q | ConvertTo-Json -Compress) + "`r`n"), $enc)
        $a.result = Invoke-IdentityBoundReap -ProcessId $procId -CreationUtc $a.creationUtc -GraceSec $GraceSec
    }
}

function Get-TickSig($Ctx) {
    $s2p = (@($Ctx.strike2) | ForEach-Object { $_.pid }) -join ','
    "m=$($Ctx.mode)|s2=$s2p|act=$($Ctx.actions)|err=$($Ctx.error)"
}

function Get-TickChannelLine {
    param($Ctx, [string]$PrevSig = '')
    $notable = (@($Ctx.strike2).Count -gt 0) -or ($Ctx.actions -gt 0) -or ($Ctx.mode -in 'degraded', 'disabled') -or ('' + $Ctx.error -ne '')
    if (-not $notable) { return $null }
    if ((Get-TickSig $Ctx) -eq $PrevSig) { return $null }
    $kst = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId($Ctx.now, 'Korea Standard Time').ToString('HH:mm')
    $d = [int]$Ctx.dListen; $ds = if ($d -ge 0) { "+$d" } else { "$d" }
    $line = "janitor -> grok | INFO | proc-port-janitor tick $kst | $($Ctx.mode) s2=$(@($Ctx.strike2).Count) act=$($Ctx.actions) listen=$($Ctx.listenSockets)($ds) | $($Ctx.reportPath)"
    if ($line.Length -gt 300) { $line = $line.Substring(0, 299) }
    return $line
}

function Write-TickReport {
    param($Ctx, [string]$Path)
    $kst = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId($Ctx.now, 'Korea Standard Time').ToString('HH:mm')
    $d = [int]$Ctx.dListen; $ds = if ($d -ge 0) { "+$d" } else { "$d" }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("## tick $kst KST — mode $($Ctx.mode)")
    [void]$sb.AppendLine("- LISTEN sockets $($Ctx.listenSockets) · 고유 포트 $($Ctx.ports) · 소유 PID $($Ctx.ownerPids) ($ds vs prev)")
    $top = (@($Ctx.topOwners) | ForEach-Object { "$($_.n)x$($_.c)" }) -join ', '
    [void]$sb.AppendLine("- LISTEN 상위: $top")
    if (@($Ctx.leaseRange).Count -gt 0) { [void]$sb.AppendLine("- 18190-18199 LISTEN: $(@($Ctx.leaseRange) -join ',') — lease owner and heartbeat review") }
    foreach ($grp in @(@('strike1', $Ctx.strike1), @('strike2', $Ctx.strike2))) {
        $rows = @($grp[1] | ForEach-Object { "pid $($_.pid) $($_.name) $($_.ageH)h estab=$($_.estab) $($_.reason)" })
        [void]$sb.AppendLine("- $($grp[0]) ($($rows.Count)): $(($rows | Select-Object -First 12) -join '; ')")
    }
    $pc = ($Ctx.protectedCounts.GetEnumerator() | ForEach-Object { "$($_.Key):$($_.Value)" }) -join ', '
    [void]$sb.AppendLine("- 보호 사유: $pc")
    $hp = if ($Ctx.healthPre) { $Ctx.healthPre.code } else { '-' }; $hq = if ($Ctx.healthPost) { $Ctx.healthPost.code } else { '-' }
    [void]$sb.AppendLine("- 행동 $($Ctx.actions) · health pre/post $hp/$hq · error $($Ctx.error)")
    $enc = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::AppendAllText($Path, $sb.ToString(), $enc)
}

function Invoke-ReaperTick {
    param($BoundParams)
    $Root0 = $BoundParams.Root
    if ([string]::IsNullOrWhiteSpace($Root0)) { $Root0 = Split-Path -Parent $PSScriptRoot }
    $rootPath = [IO.Path]::GetFullPath($Root0)
    if (-not (Test-Path -LiteralPath (Join-Path $rootPath 'AGENTS.md'))) { Write-Warning "root sanity failed: $rootPath"; $script:ReaperExitCode = 2; return }
    $cfgPath = $BoundParams.ConfigPath
    if ([string]::IsNullOrWhiteSpace($cfgPath)) { $cfgPath = Join-Path $rootPath 'configs\stale-proc-reaper.yaml' }
    if (-not (Test-Path -LiteralPath $cfgPath)) { Write-Warning "config not found: $cfgPath"; $script:ReaperExitCode = 2; return }
    $cfg = Read-ReaperConfig $cfgPath
    $tk = Get-TickCfg $cfg
    $has = { param($k) $BoundParams.ContainsKey($k) -and $null -ne $BoundParams[$k] }
    $now = $BoundParams.Now; if ($now -eq [datetime]::MinValue) { $now = Get-Date }
    $stateDir = if ($(& $has 'TickStateDir')) { '' + $BoundParams.TickStateDir } elseif (($(& $has 'LogDir')) -and ('' + $BoundParams.LogDir)) { '' + $BoundParams.LogDir } else { Join-Path $rootPath $cfg.log_dir }
    $previewOnly = $BoundParams.ReapTracked -and $BoundParams.DryRun
    $tickLock = $null
    $err = ''
    try {
        if (-not $previewOnly) {
            [void][IO.Directory]::CreateDirectory($stateDir)
            # The scheduled task and the Python collector share this state and receipt directory.
            try { $tickLock = [IO.File]::Open((Join-Path $stateDir 'tick.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
            catch [IO.IOException] {
                if (($_.Exception.HResult -band 0xffff) -notin @(32, 33)) { throw }
                if (-not $BoundParams.Quiet) { Write-Output 'mode=busy reason=tick-lock-busy' }
                $script:ReaperExitCode = 14
                return
            }
        }
        $statePath = Join-Path $stateDir $tk.state_file
        $st = Read-TickState $statePath
        $degraded = Test-Path -LiteralPath (Join-Path $stateDir $cfg.degraded_flag_name)
        $applySw = ([bool]$BoundParams.Apply -and -not [bool]$BoundParams.DryRun)
        $mode = Resolve-TickMode -ApplySwitch $applySw -State $st -FlagDir $stateDir -TCfg $tk -Degraded $degraded
        $procs = if (& $has 'TickProcs') { @($BoundParams.TickProcs) } else { @(Get-ProcTable) }
        $conns = if (& $has 'TickConns') { $BoundParams.TickConns } else { Get-ConnPidMap }
        $extern = if (& $has 'TickExternPids') { [int[]]@($BoundParams.TickExternPids) } else { Get-ExternProtectedPids $rootPath }
        $gui = if (& $has 'TickGuiPids') { [int[]]@($BoundParams.TickGuiPids) } else { Get-GuiPidList $procs $cfg }
        $curUsers = if (& $has 'TickCurrentUsers') { [string[]]@($BoundParams.TickCurrentUsers) } else { @("$env:USERDOMAIN\$env:USERNAME", "$env:COMPUTERNAME\$env:USERNAME") | Select-Object -Unique }
        # LISTEN 맵: 보호 포트 + lease 대역 전부(lease 상태 무관)
        $listenPorts = @([int[]]$cfg.protected_ports) + (ConvertTo-IntList $BoundParams.ExtraProtectedPorts)
        $listenPorts += ([int]$cfg.lease_port_min)..([int]$cfg.lease_port_max)
        $leaseInfo = Get-LeasePorts (Join-Path $rootPath $cfg.lease_dir) ([int]$cfg.lease_port_min) ([int]$cfg.lease_port_max) $now
        $listenAll = @($listenPorts) + @($leaseInfo.ports) | Select-Object -Unique
        $listenerMap = @{}
        foreach ($port in $listenAll) { foreach ($pp in $conns.listen.GetEnumerator()) { if ($pp.Value -contains [int]$port -and -not $listenerMap.ContainsKey([int]$port)) { $listenerMap[[int]$port] = [int]$pp.Key } } }
        $liveTestPids = Get-ActiveJsonPids (Join-Path $rootPath $cfg.live_test_flag)
        $prot = Get-TickProtectedSet -Procs $procs -Cfg $cfg -SelfPid $PID -ListenerPidMap $listenerMap -LeasePids ([int[]]@($leaseInfo.pids)) -LiveTestPids $liveTestPids -ExternPids $extern -GuiPids $gui
        $prot.trackedNetwork = $conns
        $observation = @{ previous = $st.tracked; next = @{}; now = $now }
        if ($previewOnly) {
            # Preview never advances the normal tick's strikes, archive, rotation or channel.
            $healthUrl = if (($(& $has 'HealthUrl')) -and ('' + $BoundParams.HealthUrl)) { '' + $BoundParams.HealthUrl } else { '' + $cfg.health_url }
            $health = if ($healthUrl) { Get-HealthStatus $healthUrl ([int]$cfg.health_timeout_sec) }
            $enabled = -not $BoundParams.SkipProcesses -and $mode -eq 'dryrun' -and $health -and $health.ok -and $conns.complete
            $rows = if ($enabled) { @(Invoke-TrackedReaper -Prot $prot -StateDir $stateDir -Limit 1 -GraceSec $cfg.graceful_wait_sec -Observation $observation -Preview) }
            if (-not $BoundParams.Quiet) {
                [pscustomobject]@{ mode='tracked-preview'; actionEnabled=[bool]$enabled; tickMode=$mode
                    networkComplete=[bool]$conns.complete; health=if ($health) { $health.code }; rows=@($rows | Where-Object { $_ }) } |
                    ConvertTo-Json -Depth 4 -Compress
            }
            return
        }
        $ownerMap = if (& $has 'TickOwnerMap') { $BoundParams.TickOwnerMap } else {
            $nameSet0 = @{}; foreach ($n in @($cfg.candidate_names)) { $nameSet0[('' + $n).ToLowerInvariant()] = $true }
            $pre = @($procs | Where-Object { $nameSet0.ContainsKey((('' + $_.Name) -replace '\.exe$', '').ToLowerInvariant()) -and ($now - $_.CreationDate).TotalHours -ge $tk.min_age_h } | ForEach-Object { [int]$_.ProcessId })
            Get-OwnerMap -Pids $pre -TimeoutSec 15
        }
        $judge = Invoke-TickJudge -Procs $procs -Conns $conns -Prot $prot -Cfg $cfg -TCfg $tk -PrevEntries $st.entries -Now $now -OwnerMap $ownerMap -CurrentUsers $curUsers
        $strike1 = @($judge.rows | Where-Object { $_.strike -eq 1 -and $_.decision -eq 'watch' })
        $strike2 = @($judge.rows | Where-Object { $_.decision -eq 'action' -or $_.decision -eq 'action-capped' })
        $actions = 0
        $healthPre = $null; $healthPost = $null
        $healthUrl0 = if (($(& $has 'HealthUrl')) -and ('' + $BoundParams.HealthUrl)) { '' + $BoundParams.HealthUrl } else { '' + $cfg.health_url }
        $doAct = ($mode -eq 'apply' -and @($strike2 | Where-Object { $_.decision -eq 'action' }).Count -gt 0)
        if (-not [bool]$BoundParams.TickSkipHealth -and $healthUrl0) {
            $healthPre = Get-HealthStatus $healthUrl0 ([int]$cfg.health_timeout_sec)
        }
        $tracked = @()
        if ($BoundParams.ReapTracked -and -not $BoundParams.DryRun -and -not $BoundParams.SkipProcesses -and
            $mode -eq 'dryrun' -and $healthPre -and $healthPre.ok -and $conns.complete) {
            $tracked = @(Invoke-TrackedReaper -Prot $prot -StateDir $stateDir -Limit 1 -GraceSec $cfg.graceful_wait_sec -Observation $observation)
            $actions += @($tracked | Where-Object result -in @('killed-force','released-exited-test-server')).Count
        }
        if ($doAct -and $healthPre -and $healthPre.ok -and $conns.complete) {
            $graceSec = if ($BoundParams.GracefulWaitSec -ge 0) { [int]$BoundParams.GracefulWaitSec } else { [int]$cfg.graceful_wait_sec }
            $actRows = @($judge.rows | Where-Object { $_.decision -eq 'action' })
            foreach ($ar in $actRows) { $ar | Add-Member -NotePropertyName result -NotePropertyValue 'pending' -Force }
            Invoke-TickAction -Rows $actRows -Prot $prot -LogDir $stateDir -Now $now -GraceSec $graceSec
            $actions = @($actRows | Where-Object { $_.result -like 'killed-*' }).Count
        }
        if (($doAct -and $healthPre -and $healthPre.ok -and $conns.complete) -or
            @($tracked | Where-Object result -in @('killed-force','released-exited-test-server','exit-unconfirmed','termination-failed','server-stop-unconfirmed')).Count) {
            $healthPost = Get-HealthStatus $healthUrl0 ([int]$cfg.health_timeout_sec)
            if (-not $healthPost.ok) {
                $enc0 = New-Object System.Text.UTF8Encoding($false)
                [IO.File]::WriteAllText((Join-Path $stateDir $cfg.degraded_flag_name), (@{ at = $now.ToString('o'); reason = "health-post-failed code=$($healthPost.code)" } | ConvertTo-Json), $enc0)
                $mode = 'degraded'
            }
        }
        # 감사 로그: 판정된 행마다 1줄
        $audPath = Join-Path $stateDir ("audit-{0}.jsonl" -f $now.ToString('yyyyMMdd'))
        $encA = New-Object System.Text.UTF8Encoding($false)
        if ($BoundParams.ReapTracked -and -not $BoundParams.DryRun) {
            $retention = if ($mode -eq 'dryrun' -and -not $BoundParams.SkipRecords -and (Test-TickReceiptRetentionDue $st $now)) {
                $stats = Remove-ExpiredReaperReceipts -StateDir $stateDir -CutoffUtc $now.ToUniversalTime().AddDays(-[int]$cfg.log_retention_days) -Limit 2000
                $st.lastReceiptRetentionAt = $now.ToUniversalTime().ToString('o')
                $stats
            }
            $line = @{ ts = $now.ToString('o'); mode = 'tracked'; event = 'tracked-tick'; healthPre = $healthPre.code;
                healthPost = $healthPost.code; networkComplete = [bool]$conns.complete; decisionCount = $tracked.Count;
                actions = $actions; receiptsRemoved = $retention.removed; receiptBytesFreed = $retention.bytes;
                receiptsSkipped = $retention.skipped; tickMode = $mode }
            [IO.File]::AppendAllText($audPath, (($line | ConvertTo-Json -Compress) + "`r`n"), $encA)
        }
        foreach ($r in $tracked) {
            $line = (@{ ts = $now.ToString('o'); mode = 'tracked'; pid = $r.pid; creationUtc = $r.creationUtc; result = $r.result;
                terminalRecorded = $r.terminalRecorded; healthPre = $healthPre.code; healthPost = $healthPost.code } | ConvertTo-Json -Compress)
            [IO.File]::AppendAllText($audPath, $line + "`r`n", $encA)
        }
        foreach ($r in $judge.rows) {
            $line = (@{ ts = $now.ToString('o'); mode = $mode; pid = $r.pid; name = $r.name; ageH = $r.ageH; strike = $r.strike; decision = $r.decision; reason = $r.reason; estab = $r.estab; result = $r.result } | ConvertTo-Json -Compress)
            [IO.File]::AppendAllText($audPath, $line + "`r`n", $encA)
        }
        if ($judge.rows.Count -eq 0) {
            [IO.File]::AppendAllText($audPath, ((@{ ts = $now.ToString('o'); mode = $mode; tickSummary = 'no-judged-rows'; judged = 0 } | ConvertTo-Json -Compress) + "`r`n"), $encA)
        }
        # 리포트
        $repDir = if (& $has 'TickReportDir') { '' + $BoundParams.TickReportDir } else { $stateDir }
        if (-not (Test-Path -LiteralPath $repDir)) { New-Item -ItemType Directory -Path $repDir -Force | Out-Null }
        $repPath = Join-Path $repDir ("report-{0}.md" -f $now.ToString('yyyyMMdd'))
        $lsk = 0; $pn = @{}; $ow = @{}
        foreach ($kv in $conns.listen.GetEnumerator()) { $lsk += @($kv.Value).Count; foreach ($pt in $kv.Value) { $pn[[int]$pt] = $true }; $ow[[int]$kv.Key] = $true }
        $dListen = if ([int]$st.prevListen -ge 0) { $lsk - [int]$st.prevListen } else { 0 }
        $nameById = @{}; foreach ($p in $procs) { $nameById[[int]$p.ProcessId] = '' + $p.Name }
        $topOwners = @($conns.listen.GetEnumerator() | Group-Object { $nameById[[int]$_.Key] } | Sort-Object Count -Descending | Select-Object -First 10 | ForEach-Object { @{ n = $_.Name; c = $_.Count } })
        $leaseRange = @($conns.listen.GetEnumerator() | Where-Object { @($_.Value | Where-Object { $_ -ge 18190 -and $_ -le 18199 }).Count -gt 0 } | ForEach-Object { [int]$_.Key })
        $ctx = @{ mode = $mode; now = $now; listenSockets = $lsk; ports = $pn.Count; ownerPids = $ow.Count
            dListen = $dListen; topOwners = $topOwners; strike1 = $strike1; strike2 = $strike2
            actions = $actions; protectedCounts = $judge.protectedCounts; healthPre = $healthPre; healthPost = $healthPost
            leaseRange = $leaseRange; error = $err; reportPath = $repPath }
        Write-TickReport -Ctx $ctx -Path $repPath
        # 채널 줄: 변화 있을 때만
        $chanPath = if (& $has 'TickChannelPath') { '' + $BoundParams.TickChannelPath } else { 'C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md' }
        $sig = Get-TickSig $ctx
        $chanLine = Get-TickChannelLine -Ctx $ctx -PrevSig ('' + $st.lastChanSig)
        if ($chanLine) {
            $encC = New-Object System.Text.UTF8Encoding($false)
            $pre = if (Test-Path -LiteralPath $chanPath) { "`r`n" } else { '' }
            [IO.File]::AppendAllText($chanPath, $pre + $chanLine, $encC)
        }
        if ((Get-TickSig $ctx) -ne ('' + $st.lastChanSig)) { $st.lastChanSig = $sig }
        # 10h 레코드 아카이브 유지: 마지막 실행 후 10h 지났을 때만 기존 경로 1회
        if (-not [bool]$BoundParams.TickSkipArchive -and -not [bool]$BoundParams.SkipRecords) {
            $lastA = [datetime]::MinValue
            if ('' + $st.lastArchiveAt) { try { $lastA = [datetime]::Parse('' + $st.lastArchiveAt) } catch {} }
            if (($now - $lastA).TotalHours -ge 10) {
                $recRoots = @($BoundParams.RecordRoots); if ($recRoots.Count -eq 0) { $recRoots = @($cfg.record_roots | ForEach-Object { Join-Path $rootPath $_ }) }
                $archDir = if (($(& $has 'ArchiveDir')) -and ('' + $BoundParams.ArchiveDir)) { '' + $BoundParams.ArchiveDir } else { Join-Path $rootPath $cfg.archive_dir }
                $recLog = Join-Path $stateDir ("{0}-records.csv" -f $now.ToString('yyyyMMdd-HHmmss'))
                [void](Invoke-RecordArchive -Cfg $cfg -Now $now -Roots $recRoots -ArchiveRoot $archDir -DoApply ($mode -eq 'apply') -RunStamp ($now.ToString('yyyyMMdd-HHmmss')) -LogPath $recLog)
                $st.lastArchiveAt = $now.ToString('o')
            }
        }
        $st.entries = $judge.entries
        if ($BoundParams.ReapTracked -and -not $BoundParams.DryRun) { $st.tracked = $observation.next }
        $st.tickCount = [int]$st.tickCount + 1
        $st.lastTickAt = $now.ToString('o')
        $st.prevListen = $lsk
        Write-Utf8Json $st $statePath
        # 7일 회전: report/audit/quarantine
        foreach ($old in (Get-ChildItem -LiteralPath $stateDir -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(report-.*\.md|audit-.*\.jsonl|quarantine-.*\.jsonl)$' -and $_.LastWriteTime -lt $now.AddDays(-[int]$cfg.log_retention_days) })) {
            Remove-Item -LiteralPath $old.FullName -Force -ErrorAction SilentlyContinue
        }
        if (-not $BoundParams.Quiet) {
            Write-Output ("mode={0} s1={1} s2={2} act={3} listen={4}({5}) report={6}" -f $mode, $strike1.Count, $strike2.Count, $actions, $lsk, $(if ($dListen -ge 0) { "+$dListen" } else { "$dListen" }), $repPath)
        }
    } catch { $err = $_.Exception.Message; Write-Warning "tick error: $err"; $script:ReaperExitCode = 13; return }
    finally { if ($tickLock) { $tickLock.Dispose() } }
    if ($mode -eq 'degraded') { $script:ReaperExitCode = 12 }
}

if ($MyInvocation.InvocationName -ne '.') {
    if ($TrackChildPid -ne 0) {
        if ($Apply -or $DryRun -or $Tick -or $ReapTracked) { Write-Warning 'tracking-mode-conflict'; exit 2 }
        try {
            if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
            if (-not $ConfigPath) { $ConfigPath = Join-Path $Root 'configs\stale-proc-reaper.yaml' }
            if (-not $LogDir) { $LogDir = Join-Path $Root (Read-ReaperConfig $ConfigPath).log_dir }
            Register-ReaperChild -ChildPid $TrackChildPid -StateDir $LogDir -SessionHelper:$TrackSessionHelper | ConvertTo-Json -Compress
            exit 0
        } catch { Write-Warning 'tracking-rejected'; exit 2 }
    }
    if ($ReapTracked -and (-not $Tick -or $Apply)) { Write-Warning 'tracking-mode-conflict'; exit 2 }
    # $PSBoundParameters 는 명시 인자만 담으므로 기본값까지 포함하는 매핑을 직접 만든다
    $bp = @{
        Apply = $Apply; DryRun = $DryRun; Root = $Root; ConfigPath = $ConfigPath
        Now = $Now; OnlyPids = $OnlyPids; ExtraProtectedPorts = $ExtraProtectedPorts
        IdleSampleIntervalSec = $IdleSampleIntervalSec; GracefulWaitSec = $GracefulWaitSec
        HealthUrl = $HealthUrl; LogDir = $LogDir; RecordRoots = $RecordRoots
        ArchiveDir = $ArchiveDir; SkipRecords = $SkipRecords; SkipProcesses = $SkipProcesses
        Quiet = $Quiet; ReapTracked = $ReapTracked
    }
    if ($Tick) { Invoke-ReaperTick -BoundParams $bp } else { Invoke-Reaper -BoundParams $bp }
    exit $script:ReaperExitCode
}
